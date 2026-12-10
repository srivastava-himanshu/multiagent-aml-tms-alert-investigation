"""Google ADK Web entry point (`adk web src`) exporting `root_agent`.

Usage:
    # Live ADK 2.0 + Gemini Flash mode (requires GOOGLE_API_KEY)
    $env:PYTHONPATH = "src"
    $env:GOOGLE_API_KEY = "your-gemini-api-key"
    python -m google.adk.cli web src

    # Zero-credential deterministic offline mode inside ADK Web UI
    $env:PYTHONPATH = "src"
    $env:AML_TMS_EXECUTION_MODE = "offline"
    python -m google.adk.cli web src
"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncGenerator

from google.adk.agents import BaseAgent, InvocationContext, SequentialAgent
from google.adk.events import Event, EventActions
from google.genai import types
from pydantic import PrivateAttr

from aml_tms.agents import build_sub_agents
from aml_tms.cli import format_readable_summary
from aml_tms.config import DEFAULT_DB_PATH, DEFAULT_GEMINI_MODEL, InvestigationConfig
from aml_tms.contracts import (
    AuditStep,
    AutoAlertOutput,
    CustomerInvestigationOutput,
    ExecutionMode,
    InvestigationDossier,
    NegativeMediaOutput,
    TransactionProfileOutput,
)
from aml_tms.coordinator import (
    InvestigationCoordinator,
    _build_executive_summary,
    _dedupe_preserve_order,
    derive_advisory_signal,
)
from aml_tms.database import init_and_seed_database
from aml_tms.exceptions import AlertNotFoundError
from aml_tms.tools import ReadOnlyToolbox

_ALERT_ID_PATTERN = re.compile(r"\bALT-\d+\b", re.IGNORECASE)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _coerce_contract(raw: Any, model_cls: type[Any]) -> Any:
    if isinstance(raw, model_cls):
        return raw
    if isinstance(raw, str):
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            lines = cleaned.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            cleaned = "\n".join(lines).strip()
        raw = json.loads(cleaned)
    return model_cls.model_validate(raw)


class DossierAssemblerAgent(BaseAgent):
    """Deterministic final stage that validates all four sub-agent outputs into an InvestigationDossier."""

    async def _run_async_impl(
        self, ctx: InvocationContext
    ) -> AsyncGenerator[Event, None]:
        state = ctx.session.state
        now_iso = _utc_now_iso()

        auto_alert = _coerce_contract(state["auto_alert"], AutoAlertOutput)
        customer_inv = _coerce_contract(
            state["customer_investigation"], CustomerInvestigationOutput
        )
        txn_profile = _coerce_contract(
            state["transaction_profile"], TransactionProfileOutput
        )
        neg_media = _coerce_contract(state["negative_media"], NegativeMediaOutput)

        all_warnings = _dedupe_preserve_order(
            auto_alert.warnings
            + customer_inv.warnings
            + txn_profile.warnings
            + neg_media.warnings
        )
        advisory_signal = derive_advisory_signal(
            auto_alert, customer_inv, txn_profile, neg_media
        )
        executive_summary = _build_executive_summary(
            advisory_signal,
            auto_alert,
            customer_inv,
            txn_profile,
            neg_media,
            all_warnings,
        )

        audit_trail = [
            AuditStep(
                agent_name=sub.agent_name,
                execution_mode=ExecutionMode.ADK_GEMINI,
                status="SUCCESS",
                started_at=now_iso,
                completed_at=now_iso,
                duration_ms=0,
                evidence_refs=list(sub.evidence_refs),
                warnings=list(sub.warnings),
            )
            for sub in (auto_alert, customer_inv, txn_profile, neg_media)
        ]

        dossier = InvestigationDossier(
            dossier_id=f"DOS-{auto_alert.alert_id}-{uuid.uuid4().hex[:8].upper()}",
            alert_id=auto_alert.alert_id,
            customer_id=auto_alert.customer_id,
            execution_mode=ExecutionMode.ADK_GEMINI,
            generated_at=now_iso,
            disposition_authority="HUMAN_REQUIRED",
            advisory_signal=advisory_signal,
            auto_alert=auto_alert,
            customer_investigation=customer_inv,
            transaction_profile=txn_profile,
            negative_media=neg_media,
            warnings=all_warnings,
            executive_summary=executive_summary,
            audit_trail=audit_trail,
        )

        dossier_dict = dossier.model_dump()
        rendered = (
            format_readable_summary(dossier)
            + "\n\n```json\n"
            + dossier.model_dump_json(indent=2)
            + "\n```"
        )
        yield Event(
            invocation_id=ctx.invocation_id,
            author=self.name,
            actions=EventActions(state_delta={"investigation_dossier": dossier_dict}),
            content=types.Content(
                role="model",
                parts=[types.Part.from_text(text=rendered)],
            ),
        )


class OfflineInvestigationAgent(BaseAgent):
    """Zero-credential ADK BaseAgent running the deterministic offline coordinator in ADK Web UI."""

    _db_path: Path = PrivateAttr()

    def __init__(self, *, db_path: Path, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._db_path = db_path

    async def _run_async_impl(
        self, ctx: InvocationContext
    ) -> AsyncGenerator[Event, None]:
        user_text = ""
        if ctx.user_content and ctx.user_content.parts:
            user_text = " ".join(
                part.text for part in ctx.user_content.parts if getattr(part, "text", None)
            )

        state_delta: dict[str, Any] = {}
        match = _ALERT_ID_PATTERN.search(user_text)
        if not match:
            response_text = (
                "Please specify a TMS alert ID to investigate — for example: "
                "`Investigate ALT-1001`, `Investigate ALT-1002`, or `Investigate ALT-1003`."
            )
        else:
            alert_id = match.group(0).upper()
            coordinator = InvestigationCoordinator(
                InvestigationConfig(
                    db_path=self._db_path,
                    execution_mode=ExecutionMode.OFFLINE,
                )
            )
            try:
                dossier = coordinator.investigate(alert_id)
            except AlertNotFoundError as exc:
                response_text = f"ERROR: {exc}"
            else:
                state_delta["investigation_dossier"] = dossier.model_dump()
                response_text = (
                    format_readable_summary(dossier)
                    + "\n\n```json\n"
                    + dossier.model_dump_json(indent=2)
                    + "\n```"
                )

        yield Event(
            invocation_id=ctx.invocation_id,
            author=self.name,
            actions=EventActions(state_delta=state_delta),
            content=types.Content(
                role="model",
                parts=[types.Part.from_text(text=response_text)],
            ),
        )


def build_root_agent(
    *,
    db_path: str | Path | None = None,
    execution_mode: ExecutionMode | str | None = None,
    gemini_model: str | None = None,
) -> BaseAgent:
    """Build the ADK Web `root_agent` (auto-seeding the SQLite database if needed)."""
    resolved_db = Path(
        db_path if db_path is not None else os.getenv("AML_TMS_DB_PATH", str(DEFAULT_DB_PATH))
    )
    if not resolved_db.exists():
        init_and_seed_database(resolved_db, reset=True)

    raw_mode = (
        execution_mode
        if execution_mode is not None
        else os.getenv("AML_TMS_EXECUTION_MODE", ExecutionMode.ADK_GEMINI.value)
    )
    resolved_mode = raw_mode if isinstance(raw_mode, ExecutionMode) else ExecutionMode(raw_mode)

    if resolved_mode == ExecutionMode.OFFLINE:
        return OfflineInvestigationAgent(
            name="aml_tms_investigation_offline",
            description=(
                "Zero-credential deterministic AML TMS alert investigation agent for ADK Web UI."
            ),
            db_path=resolved_db,
        )

    resolved_model = (
        gemini_model
        if gemini_model is not None
        else os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)
    )
    toolbox = ReadOnlyToolbox(resolved_db)
    bundle = build_sub_agents(toolbox, model=resolved_model)
    assembler = DossierAssemblerAgent(
        name="dossier_assembler_agent",
        description=(
            "Deterministically validates all four sub-agent outputs, enforces HUMAN_REQUIRED "
            "guardrails (GR-01), derives the AdvisorySignal, and formats the InvestigationDossier."
        ),
    )

    return SequentialAgent(
        name="aml_tms_investigation_pipeline",
        description=(
            "Bounded, human-in-the-loop multi-agent AML TMS alert investigation pipeline. "
            "Prompt with an alert ID such as 'Investigate ALT-1001', 'ALT-1002', or 'ALT-1003'."
        ),
        sub_agents=[
            bundle.auto_alert_agent,
            bundle.customer_investigation_agent,
            bundle.transaction_profiler_agent,
            bundle.negative_media_agent,
            assembler,
        ],
    )


# Exported for `adk web src` auto-discovery
root_agent: BaseAgent = build_root_agent()
