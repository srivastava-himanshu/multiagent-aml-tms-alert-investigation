"""AC-07: Google ADK 2.0 + Gemini Flash wiring verification tests."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from google.adk.agents import LlmAgent
from google.adk.models import Gemini

from aml_tms.config import DEFAULT_GEMINI_MODEL, InvestigationConfig
from aml_tms.contracts import (
    AdvisorySignal,
    AutoAlertOutput,
    CustomerInvestigationOutput,
    ExecutionMode,
    NegativeMediaOutput,
    TransactionProfileOutput,
)
from aml_tms.coordinator import InvestigationCoordinator


def test_ac07_adk_agents_configured_with_latest_gemini_flash_and_readonly_tools(
    seeded_db: Path,
) -> None:
    """Verify ADK 2.0 LlmAgent construction, model defaults/overrides, and bounded tools."""
    config = InvestigationConfig(
        db_path=seeded_db,
        execution_mode=ExecutionMode.ADK_GEMINI,
    )
    coordinator = InvestigationCoordinator(config)
    bundle = coordinator.get_adk_agents()

    agents = [
        bundle.auto_alert_agent,
        bundle.customer_investigation_agent,
        bundle.transaction_profiler_agent,
        bundle.negative_media_agent,
    ]
    assert [a.name for a in agents] == [
        "auto_alert_agent",
        "customer_investigation_agent",
        "transaction_profiler_agent",
        "negative_media_agent",
    ]

    for agent in agents:
        assert isinstance(agent, LlmAgent)
        assert isinstance(agent.model, Gemini)
        assert agent.model.model == DEFAULT_GEMINI_MODEL == "gemini-3.8-flash"
        assert agent.model.retry_options is not None
        assert agent.model.retry_options.attempts == 5
        assert 503 in (agent.model.retry_options.http_status_codes or [])
        assert 429 in (agent.model.retry_options.http_status_codes or [])
        assert agent.disallow_transfer_to_parent is True
        assert agent.disallow_transfer_to_peers is True
        assert len(agent.tools) >= 1
        assert agent.output_schema is not None

    # Verify exact bounded tool names registered per agent (GR-02)
    assert [t.__name__ for t in bundle.auto_alert_agent.tools] == ["get_alert_context"]
    assert [t.__name__ for t in bundle.customer_investigation_agent.tools] == [
        "get_customer_profile",
        "get_customer_smr_history",
        "get_alert_counterparties",
    ]
    assert [t.__name__ for t in bundle.transaction_profiler_agent.tools] == [
        "compute_transaction_profile"
    ]
    assert [t.__name__ for t in bundle.negative_media_agent.tools] == ["screen_negative_media"]

    # Verify GEMINI_MODEL env override works cleanly
    custom_cfg = InvestigationConfig.from_env(
        db_path=seeded_db,
        execution_mode=ExecutionMode.ADK_GEMINI,
        gemini_model="gemini-3.8-flash-custom",
    )
    custom_bundle = InvestigationCoordinator(custom_cfg).get_adk_agents()
    assert isinstance(custom_bundle.auto_alert_agent.model, Gemini)
    assert custom_bundle.auto_alert_agent.model.model == "gemini-3.8-flash-custom"


def test_ac07_adk_gemini_mode_end_to_end_with_mocked_runner(seeded_db: Path) -> None:
    """Execute coordinator in adk-gemini mode via mocked ADK runner calling the real tools."""
    invoked_agents: list[str] = []

    offline_helper = InvestigationCoordinator(
        InvestigationConfig(db_path=seeded_db, execution_mode=ExecutionMode.OFFLINE)
    )

    def fake_adk_runner(agent: LlmAgent, prompt: str, output_model: type[Any]) -> Any:
        invoked_agents.append(agent.name)
        assert isinstance(agent, LlmAgent)
        assert isinstance(agent.model, Gemini)
        assert agent.model.model == "gemini-3.8-flash"

        # Invoke the real bounded read-only tool callables registered on each ADK agent
        if output_model is AutoAlertOutput:
            assert agent.tools[0]("ALT-1001")["threshold_breach_ratio"] == 3.89
            return offline_helper._run_auto_alert_offline("ALT-1001")
        if output_model is CustomerInvestigationOutput:
            assert agent.tools[0]("CUST-001")["found"] is True
            return offline_helper._run_customer_investigation_offline("ALT-1001", "CUST-001")
        if output_model is TransactionProfileOutput:
            assert agent.tools[0]("ALT-1001")["near_threshold_txn_count"] == 4
            return offline_helper._run_transaction_profiler_offline("ALT-1001")
        if output_model is NegativeMediaOutput:
            screen = agent.tools[0](["Aiden Vance", "Apex Remit Holdings Pty Ltd"])
            assert screen["matched_article_ids"] == ["ART-901"]
            return offline_helper._run_negative_media_offline(
                ["Aiden Vance", "Apex Remit Holdings Pty Ltd"], []
            )
        raise AssertionError(f"Unexpected output model: {output_model}")

    adk_config = InvestigationConfig(
        db_path=seeded_db,
        execution_mode=ExecutionMode.ADK_GEMINI,
    )
    coordinator = InvestigationCoordinator(adk_config, adk_runner_fn=fake_adk_runner)
    dossier = coordinator.investigate("ALT-1001")

    assert invoked_agents == [
        "auto_alert_agent",
        "customer_investigation_agent",
        "transaction_profiler_agent",
        "negative_media_agent",
    ]
    assert dossier.execution_mode == ExecutionMode.ADK_GEMINI
    assert dossier.advisory_signal == AdvisorySignal.HIGH_PRIORITY_REVIEW
    assert dossier.disposition_authority == "HUMAN_REQUIRED"
    assert all(step.execution_mode == ExecutionMode.ADK_GEMINI for step in dossier.audit_trail)


def test_adk_web_root_agent_sequential_and_offline_modes(seeded_db: Path) -> None:
    """Verify `src/aml_tms/agent.py` exports a valid ADK Web root_agent in both modes."""
    import asyncio
    import uuid

    from google.adk.agents import SequentialAgent
    from google.adk.runners import InMemoryRunner
    from google.genai import types

    from aml_tms.agent import build_root_agent

    # 1. Default adk-gemini mode builds 5-stage SequentialAgent pipeline
    live_root = build_root_agent(db_path=seeded_db, execution_mode=ExecutionMode.ADK_GEMINI)
    assert isinstance(live_root, SequentialAgent)
    assert [a.name for a in live_root.sub_agents] == [
        "auto_alert_agent",
        "customer_investigation_agent",
        "transaction_profiler_agent",
        "negative_media_agent",
        "dossier_assembler_agent",
    ]

    # 2. Offline mode executes end-to-end through ADK's real InMemoryRunner with zero API key
    offline_root = build_root_agent(db_path=seeded_db, execution_mode=ExecutionMode.OFFLINE)

    async def _run_offline_via_adk_runner() -> tuple[str, dict[str, Any]]:
        runner = InMemoryRunner(agent=offline_root, app_name="aml_web_test")
        session_id = f"s-{uuid.uuid4().hex[:8]}"
        await runner.session_service.create_session(
            app_name="aml_web_test", user_id="reviewer", session_id=session_id
        )
        msg = types.Content(role="user", parts=[types.Part.from_text(text="Investigate ALT-1001")])
        text_out = ""
        async for ev in runner.run_async(user_id="reviewer", session_id=session_id, new_message=msg):
            if ev.content and ev.content.parts:
                text_out = "".join(p.text for p in ev.content.parts if getattr(p, "text", None))
        session = await runner.session_service.get_session(
            app_name="aml_web_test", user_id="reviewer", session_id=session_id
        )
        assert session is not None
        return text_out, session.state["investigation_dossier"]

    rendered, dossier_dict = asyncio.run(_run_offline_via_adk_runner())
    assert "HIGH_PRIORITY_REVIEW" in rendered
    assert "HUMAN_REQUIRED" in rendered
    assert dossier_dict["alert_id"] == "ALT-1001"
    assert dossier_dict["advisory_signal"] == "HIGH_PRIORITY_REVIEW"

