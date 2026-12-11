"""Sub-Agent 3: Deterministic Transaction Profiler (reads alert_id from session state)."""

from __future__ import annotations

import time
from typing import Any

from google.adk.agents import LlmAgent
from google.adk.tools import ToolContext

from aml_tms_agent.config import build_gemini_model
from aml_tms_agent.contracts import (
    AuditStep,
    DataQualityStatus,
    EvidenceRef,
    TransactionProfileOutput,
)
from aml_tms_agent.tools import query_transaction_profile, utc_now_iso

AGENT_NAME = "transaction_profiler_agent"


def profile_customer_transactions(tool_context: ToolContext) -> dict[str, Any]:
    """Compute deterministic holistic & alert-mapped transaction metrics using alert_id from session state."""
    alert_error = tool_context.state.get("alert_error")
    alert_id = tool_context.state.get("alert_id")

    if alert_error or not alert_id:
        return {
            "skipped": True,
            "reason": alert_error or "No valid alert_id found in session state.",
        }

    started_at = utc_now_iso()
    t0 = time.perf_counter()

    prof = query_transaction_profile(alert_id)
    warnings: list[str] = []
    if prof["txn_count"] == 0:
        data_quality = DataQualityStatus.UNAVAILABLE
        warnings.append(f"No customer transactions found in lookback window for {alert_id}.")
    else:
        data_quality = DataQualityStatus.COMPLETE

    summary = (
        f"Profiled {prof['txn_count']} holistic customer transaction(s) "
        f"({prof['alerted_txn_count']} linked to alert {alert_id}) totalling "
        f"AUD {prof['total_amount']:,.2f} ({prof['volume_vs_expected_ratio']:.2f}x expected "
        f"monthly volume). Flags: {prof['near_threshold_txn_count']} structured, "
        f"{prof['wire_txn_count']} wire, {prof['international_txn_count']} international, "
        f"{prof['highrisk_country_txn_count']} high-risk country, "
        f"{prof['extremerisk_country_txn_count']} extreme-risk country."
    )

    output = TransactionProfileOutput(
        agent_name=AGENT_NAME,
        data_quality=data_quality,
        warnings=warnings,
        evidence_refs=[EvidenceRef.model_validate(ref) for ref in prof["evidence_refs"]],
        summary=summary,
        txn_count=prof["txn_count"],
        alerted_txn_count=prof["alerted_txn_count"],
        total_amount=prof["total_amount"],
        alerted_amount=prof["alerted_amount"],
        inbound_amount=prof["inbound_amount"],
        outbound_amount=prof["outbound_amount"],
        avg_txn_amount=prof["avg_txn_amount"],
        max_txn_amount=prof["max_txn_amount"],
        volume_vs_expected_ratio=prof["volume_vs_expected_ratio"],
        txn_count_vs_expected_ratio=prof["txn_count_vs_expected_ratio"],
        near_threshold_txn_count=prof["near_threshold_txn_count"],
        cash_txn_count=prof["cash_txn_count"],
        highrisk_country_txn_count=prof["highrisk_country_txn_count"],
        extremerisk_country_txn_count=prof["extremerisk_country_txn_count"],
        wire_txn_count=prof["wire_txn_count"],
        international_txn_count=prof["international_txn_count"],
        credit_txn_count=prof["credit_txn_count"],
        debit_txn_count=prof["debit_txn_count"],
        channel_breakdown=prof["channel_breakdown"],
        country_breakdown=prof["country_breakdown"],
        distinct_counterparty_count=prof["distinct_counterparty_count"],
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
    tool_context.state["transaction_profile"] = payload
    trail = list(tool_context.state.get("audit_trail") or [])
    trail.append(audit_step.model_dump())
    tool_context.state["audit_trail"] = trail
    return payload


def build_transaction_profiler_agent(model: str | None = None) -> LlmAgent:
    """Create the independent Deterministic Transaction Profiler sub-agent."""
    return LlmAgent(
        name=AGENT_NAME,
        model=build_gemini_model(model),
        description=(
            "Profiles holistic and alert-mapped customer transaction behaviour using "
            "deterministic Python/SQL aggregations (GR-03) and stores results in session state."
        ),
        instruction=(
            "You are the AML Transaction Profiler sub-agent. Call "
            "profile_customer_transactions() immediately (it reads alert_id from session state "
            "and computes all metrics deterministically). Never perform independent arithmetic: "
            "cite the exact counts, amounts, ratios, channel/country breakdowns, and property_* "
            "flags returned by the tool, and write a concise behavioural narrative without "
            "emitting a final disposition."
        ),
        tools=[profile_customer_transactions],
        output_key="transaction_profile_summary",
        disallow_transfer_to_parent=True,
        disallow_transfer_to_peers=True,
    )


transaction_profiler_agent = build_transaction_profiler_agent()
