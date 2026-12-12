"""Sub-Agent 5: Investigation Summary Agent (assembles validated InvestigationDossier & artifacts)."""

from __future__ import annotations

import uuid
from typing import Any

from google.adk.agents import Agent
from google.adk.tools import ToolContext
from google.genai import types

from aml_tms_agent.config import build_gemini_model, get_output_dir
from aml_tms_agent.contracts import (
    AdvisorySignal,
    AuditStep,
    AutoAlertOutput,
    CustomerInvestigationOutput,
    InvestigationDossier,
    NegativeMediaOutput,
    TransactionProfileOutput,
)
from aml_tms_agent.tools import dedupe_preserve_order, derive_advisory_signal, utc_now_iso

AGENT_NAME = "summary_agent"


def _build_executive_summary(
    advisory_signal: AdvisorySignal,
    auto_alert: AutoAlertOutput,
    customer_inv: CustomerInvestigationOutput,
    txn_profile: TransactionProfileOutput,
    neg_media: NegativeMediaOutput,
    warnings: list[str],
) -> str:
    parts = [
        (
            f"Advisory Signal: {advisory_signal.value} (Human review required). "
            f"Alert {auto_alert.alert_id} ({auto_alert.rule_id}: {auto_alert.rule_name}) "
            f"triggered for {customer_inv.display_name} ({customer_inv.customer_id}, "
            f"{customer_inv.segment}, {customer_inv.kyc_risk_rating} KYC risk) "
            f"with observed activity AUD {auto_alert.observed_amount:,.2f} vs. threshold "
            f"AUD {auto_alert.threshold_amount:,.2f} ({auto_alert.threshold_breach_ratio:.2f}x)."
        ),
        (
            f"Holistic {auto_alert.lookback_days}-day profile covers {txn_profile.txn_count} "
            f"transaction(s) ({txn_profile.alerted_txn_count} mapped to alert) totalling "
            f"AUD {txn_profile.total_amount:,.2f} "
            f"({txn_profile.volume_vs_expected_ratio:.2f}x expected monthly volume), "
            f"including {txn_profile.near_threshold_txn_count} structured, "
            f"{txn_profile.wire_txn_count} wire, and "
            f"{txn_profile.highrisk_country_txn_count} high-risk jurisdiction transaction(s)."
        ),
        (
            f"Customer history shows {customer_inv.prior_smr_count} prior SMR(s) "
            f"({', '.join(customer_inv.prior_smr_ids) or 'none'}) and "
            f"{len(neg_media.matched_article_ids)} adverse media hit(s) "
            f"({', '.join(neg_media.typologies_detected) or 'none'})."
        ),
    ]
    if warnings:
        parts.append(f"Data-quality caveats ({len(warnings)}): " + "; ".join(warnings))
    return " ".join(parts)


def _render_markdown_report(dossier: InvestigationDossier) -> str:
    """Render a clean Markdown investigator dossier for artifact download and archival."""
    aa = dossier.auto_alert
    ci = dossier.customer_investigation
    tp = dossier.transaction_profile
    nm = dossier.negative_media

    lines = [
        f"# AML TMS Investigation Dossier — `{dossier.dossier_id}`",
        "",
        "| Field | Value |",
        "| :--- | :--- |",
        f"| **Alert ID** | `{dossier.alert_id}` (`{aa.rule_id}` — {aa.rule_name}) |",
        f"| **Customer** | {ci.display_name} (`{ci.customer_id}` \\| {ci.segment} \\| KYC: {ci.kyc_risk_rating}) |",
        f"| **Generated At (UTC)** | `{dossier.generated_at}` |",
        f"| **Advisory Signal** | **`{dossier.advisory_signal.value}`** |",
        f"| **Disposition Authority** | **`{dossier.disposition_authority}`** *(Advisory only — human decision required)* |",
        "",
        "## 1. Executive Summary",
        dossier.executive_summary,
        "",
        "## 2. Alert & Threshold Context (`auto_alert_agent`)",
        f"- **Data Quality:** `{aa.data_quality.value}`",
        f"- **Lookback Window:** {aa.lookback_days} days ending `{aa.triggered_at}`",
        f"- **Observed vs. Threshold:** AUD {aa.observed_amount:,.2f} / AUD {aa.threshold_amount:,.2f} (`{aa.threshold_breach_ratio:.2f}x`)",
        "",
        "## 3. Customer, Counterparties & Prior SMRs (`customer_investigation_agent`)",
        f"- **Data Quality:** `{ci.data_quality.value}`",
        f"- **Declared Baseline:** AUD {ci.expected_monthly_volume:,.2f}/mo ({ci.expected_monthly_txns} txns/mo)",
        f"- **Prior SMRs:** {ci.prior_smr_count} ({', '.join(ci.prior_smr_ids) or 'None'})",
        f"- **Mapped Counterparties:** {', '.join(f'{c.counterparty_name} [{c.counterparty_id}]' for c in ci.mapped_counterparties) or 'None'}",
        f"- **Unmapped Counterparties (`NULL` ID):** {', '.join(ci.unmapped_counterparties) or 'None'}",
        "",
        "## 4. Deterministic Transaction Profile (`transaction_profiler_agent`)",
        f"- **Data Quality:** `{tp.data_quality.value}`",
        f"- **Holistic Activity:** {tp.txn_count} txn(s), AUD {tp.total_amount:,.2f} (`{tp.volume_vs_expected_ratio:.2f}x` expected monthly volume)",
        f"- **Alert-Mapped Activity:** {tp.alerted_txn_count} txn(s), AUD {tp.alerted_amount:,.2f}",
        (
            f"- **Risk Flags:** structured=`{tp.near_threshold_txn_count}`, wire=`{tp.wire_txn_count}`, "
            f"international=`{tp.international_txn_count}`, highrisk_country=`{tp.highrisk_country_txn_count}`, "
            f"extremerisk_country=`{tp.extremerisk_country_txn_count}`, cash=`{tp.cash_txn_count}`"
        ),
        "",
        "## 5. Negative Media Screening (`negative_media_agent`)",
        f"- **Data Quality:** `{nm.data_quality.value}`",
        f"- **Screened Entities:** {', '.join(nm.screened_entities) or 'None'}",
        f"- **Matched Articles:** {', '.join(nm.matched_article_ids) or 'None'}",
        f"- **Typologies Detected:** {', '.join(nm.typologies_detected) or 'None'}",
    ]
    for art in nm.matched_articles:
        lines.append(
            f"  - **`{art.article_id}`** ({art.entity_name} — `{art.typology}`): {art.headline} ({art.url})"
        )

    lines.extend(["", "## 6. Warnings & Data Quality Caveats"])
    if dossier.warnings:
        for warn in dossier.warnings:
            lines.append(f"- {warn}")
    else:
        lines.append("- None")

    lines.extend(
        [
            "",
            "## 7. Audit Trail",
            "| Sub-Agent | Status | Duration (ms) | Evidence Refs |",
            "| :--- | :---: | :---: | :---: |",
        ]
    )
    for step in dossier.audit_trail:
        lines.append(
            f"| `{step.agent_name}` | `{step.status}` | {step.duration_ms} | {len(step.evidence_refs)} |"
        )
    lines.append("")
    return "\n".join(lines)


async def build_investigation_dossier(tool_context: ToolContext) -> dict[str, Any]:
    """Validate all 4 sub-agent state outputs, derive AdvisorySignal, and export JSON + Markdown artifacts."""
    alert_error = tool_context.state.get("alert_error")
    if alert_error:
        return {"status": "ALERT_NOT_FOUND", "error": alert_error}

    raw_alert = tool_context.state.get("auto_alert")
    raw_customer = tool_context.state.get("customer_investigation")
    raw_profile = tool_context.state.get("transaction_profile")
    raw_media = tool_context.state.get("negative_media")

    if not all((raw_alert, raw_customer, raw_profile, raw_media)):
        return {
            "status": "INCOMPLETE_STATE",
            "error": "One or more investigative sub-agents did not populate session state.",
        }

    auto_alert = AutoAlertOutput.model_validate(raw_alert)
    customer_inv = CustomerInvestigationOutput.model_validate(raw_customer)
    txn_profile = TransactionProfileOutput.model_validate(raw_profile)
    neg_media = NegativeMediaOutput.model_validate(raw_media)

    # Assemble race-free per-agent audit steps in canonical investigative order
    audit_keys = (
        "audit_auto_alert",
        "audit_customer_investigation",
        "audit_transaction_profiler",
        "audit_negative_media",
    )
    audit_trail = [
        AuditStep.model_validate(tool_context.state[key])
        for key in audit_keys
        if tool_context.state.get(key) is not None
    ]
    tool_context.state["audit_trail"] = [step.model_dump() for step in audit_trail]

    warnings = dedupe_preserve_order(
        auto_alert.warnings
        + customer_inv.warnings
        + txn_profile.warnings
        + neg_media.warnings
    )
    advisory_signal = derive_advisory_signal(
        auto_alert, customer_inv, txn_profile, neg_media
    )
    executive_summary = _build_executive_summary(
        advisory_signal, auto_alert, customer_inv, txn_profile, neg_media, warnings
    )

    dossier = InvestigationDossier(
        dossier_id=f"DOS-{auto_alert.alert_id}-{uuid.uuid4().hex[:8].upper()}",
        alert_id=auto_alert.alert_id,
        customer_id=auto_alert.customer_id,
        generated_at=utc_now_iso(),
        disposition_authority="HUMAN_REQUIRED",
        advisory_signal=advisory_signal,
        auto_alert=auto_alert,
        customer_investigation=customer_inv,
        transaction_profile=txn_profile,
        negative_media=neg_media,
        warnings=warnings,
        executive_summary=executive_summary,
        audit_trail=audit_trail,
    )

    json_text = dossier.model_dump_json(indent=2)
    markdown_text = _render_markdown_report(dossier)
    json_filename = f"{dossier.dossier_id}.json"
    md_filename = f"{dossier.dossier_id}.md"

    # 1. Save as native ADK Artifacts (visible in ADK Web UI 'Artifacts' tab for one-click download)
    saved_artifacts: list[str] = []
    if hasattr(tool_context, "save_artifact"):
        try:
            await tool_context.save_artifact(
                filename=json_filename,
                artifact=types.Part.from_bytes(
                    data=json_text.encode("utf-8"),
                    mime_type="application/json",
                ),
            )
            saved_artifacts.append(json_filename)
            await tool_context.save_artifact(
                filename=md_filename,
                artifact=types.Part.from_bytes(
                    data=markdown_text.encode("utf-8"),
                    mime_type="text/markdown",
                ),
            )
            saved_artifacts.append(md_filename)
        except ValueError:
            # Artifact service may be disabled in minimal in-memory runner setups
            pass

    # 2. Export local copies to gitignored outputs/ directory
    output_dir = get_output_dir()
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / json_filename
    md_path = output_dir / md_filename
    json_path.write_text(json_text, encoding="utf-8")
    md_path.write_text(markdown_text, encoding="utf-8")

    payload = dossier.model_dump()
    tool_context.state["investigation_dossier"] = payload
    tool_context.state["dossier_artifacts"] = saved_artifacts
    tool_context.state["dossier_output_paths"] = {
        "json": str(json_path),
        "markdown": str(md_path),
    }
    return payload


summary_agent = Agent(
    name=AGENT_NAME,
    model=build_gemini_model(),
    description=(
        "Assembles the validated InvestigationDossier from session state, saves JSON and "
        "Markdown artifacts, and produces an advisory-only L1/L2 investigator summary."
    ),
    instruction=(
        "You are the AML Investigation Summary Agent. Call build_investigation_dossier() "
        "immediately to validate all four sub-agent outputs from session state, derive the "
        "deterministic AdvisorySignal, and export JSON/Markdown dossier artifacts. If status "
        "is ALERT_NOT_FOUND, clearly tell the investigator that the alert ID was not found "
        "and list valid demo alert IDs (ALT-1001, ALT-1002, ALT-1003). Otherwise present a "
        "clear, well-structured L1/L2 Investigator Dossier Summary covering: (1) Advisory "
        "Signal & Disposition Authority (explicitly state HUMAN_REQUIRED), (2) Alert & "
        "Threshold Context, (3) Customer KYC, Prior SMRs & Counterparties, (4) Deterministic "
        "Transaction Profile (holistic vs. alerted counts and risk flags), (5) Negative Media "
        "Hits & URLs, (6) Data Quality Warnings/Caveats, (7) Cited Evidence IDs, and "
        "(8) Note that the full JSON and Markdown dossier files (`<dossier_id>.json` and "
        "`<dossier_id>.md`) have been saved to the ADK Artifacts tab and `outputs/` folder. "
        "Never recommend or execute an autonomous final disposition (never say CLOSE_ALERT, "
        "FILE_SMR, BLOCK_ACCOUNT, or EXIT_CUSTOMER)."
    ),
    tools=[build_investigation_dossier],
    output_key="investigation_summary",
    disallow_transfer_to_parent=True,
    disallow_transfer_to_peers=True,
)
