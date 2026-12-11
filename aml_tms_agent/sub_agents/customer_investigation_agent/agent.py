"""Sub-Agent 2: Customer Investigator (reads customer_id/alert_id from session state)."""

from __future__ import annotations

import time
from typing import Any

from google.adk.agents import LlmAgent
from google.adk.tools import ToolContext

from aml_tms_agent.config import build_gemini_model
from aml_tms_agent.contracts import (
    AuditStep,
    CounterpartySummary,
    CustomerInvestigationOutput,
    DataQualityStatus,
    EvidenceRef,
    SmrRecord,
)
from aml_tms_agent.tools import (
    dedupe_preserve_order,
    query_alert_counterparties,
    query_customer_profile,
    query_customer_smr_history,
    utc_now_iso,
)

AGENT_NAME = "customer_investigation_agent"


def investigate_alerted_customer(tool_context: ToolContext) -> dict[str, Any]:
    """Use customer_id and alert_id from session state to collate KYC profile, prior SMRs, and counterparties."""
    alert_error = tool_context.state.get("alert_error")
    alert_id = tool_context.state.get("alert_id")
    customer_id = tool_context.state.get("customer_id")

    if alert_error or not alert_id or not customer_id:
        return {
            "skipped": True,
            "reason": alert_error or "No valid alert_id/customer_id found in session state.",
        }

    started_at = utc_now_iso()
    t0 = time.perf_counter()

    profile = query_customer_profile(customer_id)
    smr_data = query_customer_smr_history(customer_id)
    cp_data = query_alert_counterparties(alert_id)

    warnings: list[str] = []
    if not profile["found"]:
        data_quality = DataQualityStatus.UNAVAILABLE
        warnings.append(f"Customer profile '{customer_id}' is unavailable in customers table.")
    elif cp_data["unmapped_counterparties"]:
        data_quality = DataQualityStatus.PARTIAL
        for name in cp_data["unmapped_counterparties"]:
            warnings.append(
                f"Unmapped counterparty (counterparty_id IS NULL) on alerted payment: '{name}'."
            )
    else:
        data_quality = DataQualityStatus.COMPLETE

    evidence_refs = [
        EvidenceRef.model_validate(ref)
        for ref in (
            profile["evidence_refs"] + smr_data["evidence_refs"] + cp_data["evidence_refs"]
        )
    ]

    display_name = profile.get("display_name", "UNKNOWN")
    segment = profile.get("segment", "UNKNOWN")
    kyc_risk = profile.get("kyc_risk_rating", "UNKNOWN")
    expected_vol = float(profile.get("expected_monthly_volume", 0.0))
    expected_txns = int(profile.get("expected_monthly_txns", 0))

    summary = (
        f"Customer {display_name} ({customer_id}, {segment}, {kyc_risk} KYC risk) has "
        f"{smr_data['prior_smr_count']} prior SMR filing(s) "
        f"({', '.join(smr_data['prior_smr_ids']) or 'none'}), "
        f"{len(cp_data['mapped_counterparties'])} mapped counterparty entity/entities, and "
        f"{len(cp_data['unmapped_counterparties'])} unmapped counterparty beneficiary/beneficiaries."
    )

    output = CustomerInvestigationOutput(
        agent_name=AGENT_NAME,
        data_quality=data_quality,
        warnings=warnings,
        evidence_refs=evidence_refs,
        summary=summary,
        customer_id=customer_id,
        display_name=display_name,
        segment=segment,
        kyc_risk_rating=kyc_risk,
        expected_monthly_volume=expected_vol,
        expected_monthly_txns=expected_txns,
        prior_smr_count=smr_data["prior_smr_count"],
        prior_smr_ids=smr_data["prior_smr_ids"],
        prior_smr_records=[SmrRecord.model_validate(r) for r in smr_data["prior_smr_records"]],
        mapped_counterparties=[
            CounterpartySummary.model_validate(c) for c in cp_data["mapped_counterparties"]
        ],
        unmapped_counterparties=cp_data["unmapped_counterparties"],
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
    screen_entities = dedupe_preserve_order(
        [output.display_name] + list(cp_data["distinct_counterparty_names"])
    )
    tool_context.state["customer_investigation"] = payload
    tool_context.state["screen_entities"] = screen_entities
    tool_context.state["unmapped_counterparties"] = list(output.unmapped_counterparties)
    trail = list(tool_context.state.get("audit_trail") or [])
    trail.append(audit_step.model_dump())
    tool_context.state["audit_trail"] = trail
    return payload


def build_customer_investigation_agent(model: str | None = None) -> LlmAgent:
    """Create the independent Customer Investigator sub-agent."""
    return LlmAgent(
        name=AGENT_NAME,
        model=build_gemini_model(model),
        description=(
            "Uses customer_id and alert_id from session state to retrieve KYC risk profile, "
            "historical SMR filings, and mapped/unmapped payment counterparties."
        ),
        instruction=(
            "You are the AML Customer Investigator sub-agent. Call "
            "investigate_alerted_customer() immediately (it automatically reads customer_id "
            "and alert_id from session state). If skipped due to a missing alert, note that "
            "briefly. Otherwise summarise the customer's KYC profile, prior SMR history, "
            "mapped counterparties, and any unmapped (NULL counterparty_id) caveats without "
            "emitting any final disposition."
        ),
        tools=[investigate_alerted_customer],
        output_key="customer_investigation_summary",
        disallow_transfer_to_parent=True,
        disallow_transfer_to_peers=True,
    )


customer_investigation_agent = build_customer_investigation_agent()
