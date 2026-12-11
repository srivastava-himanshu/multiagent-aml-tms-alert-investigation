"""Sub-Agent 1: Auto Alert Investigator (collates alert details into session state)."""

from __future__ import annotations

import time
from typing import Any

from google.adk.agents import LlmAgent
from google.adk.tools import ToolContext

from aml_tms_agent.config import build_gemini_model
from aml_tms_agent.contracts import AuditStep, AutoAlertOutput, DataQualityStatus, EvidenceRef
from aml_tms_agent.exceptions import AlertNotFoundError
from aml_tms_agent.tools import query_alert_context, utc_now_iso

AGENT_NAME = "auto_alert_agent"


def collect_alert_details(alert_id: str, tool_context: ToolContext) -> dict[str, Any]:
    """Fetch TMS alert details from SQLite and store alert_id, customer_id, and auto_alert in session state."""
    started_at = utc_now_iso()
    t0 = time.perf_counter()

    # Clear prior investigation state keys so consecutive runs in the same session stay isolated
    for stale_key in (
        "alert_error",
        "alert_id",
        "customer_id",
        "auto_alert",
        "customer_investigation",
        "screen_entities",
        "unmapped_counterparties",
        "transaction_profile",
        "negative_media",
        "investigation_dossier",
        "audit_trail",
    ):
        tool_context.state[stale_key] = None

    normalized_id = alert_id.strip().upper()
    try:
        ctx = query_alert_context(normalized_id)
    except AlertNotFoundError as exc:
        tool_context.state["alert_error"] = str(exc)
        tool_context.state["alert_id"] = normalized_id
        return {"found": False, "alert_id": normalized_id, "error": str(exc)}

    summary = (
        f"Alert {ctx['alert_id']} triggered rule {ctx['rule_id']} ({ctx['rule_name']}) "
        f"with observed amount AUD {ctx['observed_amount']:,.2f} against threshold "
        f"AUD {ctx['threshold_amount']:,.2f} ({ctx['threshold_breach_ratio']:.2f}x breach ratio) "
        f"over a {ctx['lookback_days']}-day lookback window."
    )
    output = AutoAlertOutput(
        agent_name=AGENT_NAME,
        data_quality=DataQualityStatus.COMPLETE,
        warnings=[],
        evidence_refs=[EvidenceRef.model_validate(ref) for ref in ctx["evidence_refs"]],
        summary=summary,
        alert_id=ctx["alert_id"],
        customer_id=ctx["customer_id"],
        rule_id=ctx["rule_id"],
        rule_name=ctx["rule_name"],
        triggered_at=ctx["triggered_at"],
        lookback_days=ctx["lookback_days"],
        threshold_amount=ctx["threshold_amount"],
        observed_amount=ctx["observed_amount"],
        threshold_breach_ratio=ctx["threshold_breach_ratio"],
        alert_status=ctx["alert_status"],
    )

    duration_ms = max(0, int((time.perf_counter() - t0) * 1000))
    audit_step = AuditStep(
        agent_name=AGENT_NAME,
        status="SUCCESS",
        started_at=started_at,
        completed_at=utc_now_iso(),
        duration_ms=duration_ms,
        evidence_refs=list(output.evidence_refs),
        warnings=list(output.warnings),
    )

    payload = output.model_dump()
    tool_context.state["alert_id"] = output.alert_id
    tool_context.state["customer_id"] = output.customer_id
    tool_context.state["auto_alert"] = payload
    tool_context.state["audit_trail"] = [audit_step.model_dump()]
    return payload


def build_auto_alert_agent(model: str | None = None) -> LlmAgent:
    """Create the independent Auto Alert Investigator sub-agent."""
    return LlmAgent(
        name=AGENT_NAME,
        model=build_gemini_model(model),
        description=(
            "Collates triggered TMS alert metadata, rule parameters, and deterministic "
            "threshold breach ratio into session state for downstream investigation agents."
        ),
        instruction=(
            "You are the AML Auto Alert Investigator sub-agent. Extract the TMS alert ID "
            "(e.g., ALT-1001, ALT-1002, ALT-1003) from the user request and call "
            "collect_alert_details(alert_id). If the tool returns found=False, report the "
            "exact error concisely. Otherwise summarise the triggered rule, window, amounts, "
            "and deterministic threshold_breach_ratio objectively without emitting any final "
            "disposition."
        ),
        tools=[collect_alert_details],
        output_key="auto_alert_summary",
        disallow_transfer_to_parent=True,
        disallow_transfer_to_peers=True,
    )


auto_alert_agent = build_auto_alert_agent()
