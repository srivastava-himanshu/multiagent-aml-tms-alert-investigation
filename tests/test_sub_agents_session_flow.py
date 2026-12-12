"""End-to-end session-state pipeline tests across all 5 independent sub-agents (AC-01..AC-06)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from aml_tms_agent.contracts import AdvisorySignal, DataQualityStatus, InvestigationDossier
from aml_tms_agent.sub_agents.auto_alert_agent import collect_alert_details
from aml_tms_agent.sub_agents.customer_investigation_agent import investigate_alerted_customer
from aml_tms_agent.sub_agents.negative_media_agent import screen_customer_negative_media
from aml_tms_agent.sub_agents.summary_agent import build_investigation_dossier
from aml_tms_agent.sub_agents.transaction_profiler_agent import profile_customer_transactions


def _run_five_stage_state_flow(alert_id: str, ctx: Any) -> dict[str, Any]:
    """Simulate the exact sequential/parallel edge handoff via shared ADK session state."""
    collect_alert_details(alert_id, ctx)
    investigate_alerted_customer(ctx)
    profile_customer_transactions(ctx)
    screen_customer_negative_media(ctx)
    return asyncio.run(build_investigation_dossier(ctx))


def test_ac01_high_risk_multi_signal_alt_1001(seeded_db: Path, tool_context) -> None:
    raw = _run_five_stage_state_flow("ALT-1001", tool_context)
    dossier = InvestigationDossier.model_validate(raw)

    assert tool_context.state["alert_id"] == "ALT-1001"
    assert tool_context.state["customer_id"] == "CUST-001"
    assert dossier.auto_alert.threshold_breach_ratio == 3.89
    assert dossier.auto_alert.data_quality == DataQualityStatus.COMPLETE

    assert "SMR-001" in dossier.customer_investigation.prior_smr_ids
    assert dossier.customer_investigation.prior_smr_count == 1
    assert dossier.customer_investigation.unmapped_counterparties == []
    assert dossier.customer_investigation.data_quality == DataQualityStatus.COMPLETE

    assert dossier.transaction_profile.txn_count == 5
    assert dossier.transaction_profile.alerted_txn_count == 4
    assert dossier.transaction_profile.near_threshold_txn_count == 4
    assert dossier.transaction_profile.volume_vs_expected_ratio == 4.86

    assert "ART-901" in dossier.negative_media.matched_article_ids
    assert "MULE_NETWORK" in dossier.negative_media.typologies_detected
    assert dossier.negative_media.data_quality == DataQualityStatus.COMPLETE

    assert dossier.advisory_signal == AdvisorySignal.HIGH_PRIORITY_REVIEW
    assert dossier.disposition_authority == "HUMAN_REQUIRED"

    # AC-06: Audit trail completeness across all 4 investigative sub-agents
    assert [step.agent_name for step in dossier.audit_trail] == [
        "auto_alert_agent",
        "customer_investigation_agent",
        "transaction_profiler_agent",
        "negative_media_agent",
    ]
    assert all(step.status == "SUCCESS" and step.duration_ms >= 0 for step in dossier.audit_trail)
    assert all(len(step.evidence_refs) > 0 for step in dossier.audit_trail)


def test_ac02_incomplete_unmapped_counterparty_alt_1002(seeded_db: Path, tool_context) -> None:
    raw = _run_five_stage_state_flow("ALT-1002", tool_context)
    dossier = InvestigationDossier.model_validate(raw)

    assert dossier.auto_alert.threshold_breach_ratio == 1.44
    assert dossier.auto_alert.data_quality == DataQualityStatus.COMPLETE

    assert dossier.customer_investigation.data_quality == DataQualityStatus.PARTIAL
    assert set(dossier.customer_investigation.unmapped_counterparties) == {
        "Meridian Offshore Trading Ltd",
        "Unknown Beneficiary 999",
    }
    assert dossier.customer_investigation.prior_smr_count == 0

    assert dossier.transaction_profile.wire_txn_count == 2
    assert dossier.transaction_profile.international_txn_count == 2
    assert dossier.transaction_profile.highrisk_country_txn_count == 1

    assert dossier.negative_media.matched_article_ids == []
    assert dossier.negative_media.data_quality == DataQualityStatus.PARTIAL
    assert dossier.advisory_signal == AdvisorySignal.INSUFFICIENT_DATA_ESCALATE
    assert len(dossier.warnings) >= 2


def test_ac03_benign_anomaly_alt_1003(seeded_db: Path, tool_context) -> None:
    raw = _run_five_stage_state_flow("ALT-1003", tool_context)
    dossier = InvestigationDossier.model_validate(raw)

    assert dossier.auto_alert.data_quality == DataQualityStatus.COMPLETE
    assert dossier.customer_investigation.data_quality == DataQualityStatus.COMPLETE
    assert dossier.transaction_profile.data_quality == DataQualityStatus.COMPLETE
    assert dossier.negative_media.data_quality == DataQualityStatus.COMPLETE

    assert dossier.customer_investigation.prior_smr_count == 0
    assert dossier.customer_investigation.unmapped_counterparties == []
    assert dossier.negative_media.matched_article_ids == []
    assert dossier.transaction_profile.wire_txn_count == 1
    assert dossier.transaction_profile.near_threshold_txn_count == 0
    assert dossier.advisory_signal == AdvisorySignal.STANDARD_REVIEW

    serialized = dossier.model_dump_json()
    assert json.loads(serialized)["disposition_authority"] == "HUMAN_REQUIRED"
    for forbidden in ("auto_closed", "smr_filed", "account_blocked"):
        assert forbidden not in serialized


def test_ac05_missing_alert_handled_cleanly_across_pipeline(seeded_db: Path, tool_context) -> None:
    alert_res = collect_alert_details("ALT-9999", tool_context)
    assert alert_res["found"] is False
    assert "ALT-9999" in alert_res["error"]

    assert investigate_alerted_customer(tool_context)["skipped"] is True
    assert profile_customer_transactions(tool_context)["skipped"] is True
    assert screen_customer_negative_media(tool_context)["skipped"] is True

    summary_res = asyncio.run(build_investigation_dossier(tool_context))
    assert summary_res["status"] == "ALERT_NOT_FOUND"
    assert "ALT-9999" in summary_res["error"]


def test_consecutive_alerts_in_same_session_do_not_leak_state(
    seeded_db: Path, tool_context
) -> None:
    first = InvestigationDossier.model_validate(
        _run_five_stage_state_flow("ALT-1001", tool_context)
    )
    assert first.advisory_signal == AdvisorySignal.HIGH_PRIORITY_REVIEW

    second = InvestigationDossier.model_validate(
        _run_five_stage_state_flow("ALT-1003", tool_context)
    )
    assert second.alert_id == "ALT-1003"
    assert second.customer_id == "CUST-003"
    assert second.customer_investigation.prior_smr_count == 0
    assert second.negative_media.matched_article_ids == []
    assert second.advisory_signal == AdvisorySignal.STANDARD_REVIEW


def test_parallel_branch_completion_order_is_race_free_and_deterministic(
    seeded_db: Path, tool_context
) -> None:
    """Completing negative_media_agent before transaction_profiler_agent yields identical canonical audit_trail."""
    collect_alert_details("ALT-1001", tool_context)
    investigate_alerted_customer(tool_context)

    # Reverse parallel branch completion order
    screen_customer_negative_media(tool_context)
    profile_customer_transactions(tool_context)

    dossier = InvestigationDossier.model_validate(
        asyncio.run(build_investigation_dossier(tool_context))
    )
    assert dossier.advisory_signal == AdvisorySignal.HIGH_PRIORITY_REVIEW
    assert [step.agent_name for step in dossier.audit_trail] == [
        "auto_alert_agent",
        "customer_investigation_agent",
        "transaction_profiler_agent",
        "negative_media_agent",
    ]


def test_summary_agent_exports_adk_artifacts_and_local_files(
    seeded_db: Path, tool_context
) -> None:
    """Verify build_investigation_dossier saves both JSON and Markdown ADK artifacts and local files."""
    raw = _run_five_stage_state_flow("ALT-1001", tool_context)
    dossier_id = raw["dossier_id"]

    # Native ADK Artifacts saved via tool_context.save_artifact
    assert set(tool_context.state["dossier_artifacts"]) == {
        f"{dossier_id}.json",
        f"{dossier_id}.md",
    }
    assert f"{dossier_id}.json" in tool_context.artifacts
    assert f"{dossier_id}.md" in tool_context.artifacts

    # Local files exported to configured output directory
    output_paths = tool_context.state["dossier_output_paths"]
    json_file = Path(output_paths["json"])
    md_file = Path(output_paths["markdown"])
    assert json_file.is_file()
    assert md_file.is_file()
    assert json.loads(json_file.read_text(encoding="utf-8"))["alert_id"] == "ALT-1001"
    assert "HIGH_PRIORITY_REVIEW" in md_file.read_text(encoding="utf-8")
    assert "HUMAN_REQUIRED" in md_file.read_text(encoding="utf-8")
