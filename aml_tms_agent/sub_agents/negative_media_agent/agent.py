"""Sub-Agent 4: Negative Media Screener (reads customer & counterparty names from session state)."""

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
    NegativeMediaHit,
    NegativeMediaOutput,
)
from aml_tms_agent.tools import query_negative_media, utc_now_iso

AGENT_NAME = "negative_media_agent"


def screen_customer_negative_media(tool_context: ToolContext) -> dict[str, Any]:
    """Screen customer and alert counterparties from session state against negative_media."""
    alert_error = tool_context.state.get("alert_error")
    entity_names = tool_context.state.get("screen_entities")

    if alert_error or not entity_names:
        return {
            "skipped": True,
            "reason": alert_error or "No screen_entities found in session state.",
        }

    started_at = utc_now_iso()
    t0 = time.perf_counter()

    unmapped: list[str] = list(tool_context.state.get("unmapped_counterparties") or [])
    screen = query_negative_media(list(entity_names))

    warnings: list[str] = []
    if unmapped:
        data_quality = DataQualityStatus.PARTIAL
        warnings.append(
            "Adverse media screening relied on raw payment instruction names for unmapped "
            f"counterparties ({', '.join(unmapped)}); entity resolution is incomplete."
        )
    else:
        data_quality = DataQualityStatus.COMPLETE

    if screen["matched_articles"]:
        summary = (
            f"Screened {len(screen['screened_entities'])} entity name(s) and found "
            f"{len(screen['matched_articles'])} adverse media match(es): "
            f"{', '.join(screen['matched_article_ids'])} "
            f"(typologies: {', '.join(screen['typologies_detected']) or 'NONE'})."
        )
    else:
        summary = (
            f"Screened {len(screen['screened_entities'])} entity name(s) against "
            "negative_media with zero matches."
        )

    output = NegativeMediaOutput(
        agent_name=AGENT_NAME,
        data_quality=data_quality,
        warnings=warnings,
        evidence_refs=[EvidenceRef.model_validate(ref) for ref in screen["evidence_refs"]],
        summary=summary,
        screened_entities=screen["screened_entities"],
        matched_articles=[
            NegativeMediaHit.model_validate(art) for art in screen["matched_articles"]
        ],
        matched_article_ids=screen["matched_article_ids"],
        typologies_detected=screen["typologies_detected"],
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
    tool_context.state["negative_media"] = payload
    trail = list(tool_context.state.get("audit_trail") or [])
    trail.append(audit_step.model_dump())
    tool_context.state["audit_trail"] = trail
    return payload


def build_negative_media_agent(model: str | None = None) -> LlmAgent:
    """Create the independent Negative Media Screener sub-agent."""
    return LlmAgent(
        name=AGENT_NAME,
        model=build_gemini_model(model),
        description=(
            "Screens the alerted customer and payment counterparties from session state "
            "against negative_media and stores matched articles and typologies in session state."
        ),
        instruction=(
            "You are the AML Negative Media Screening sub-agent. Call "
            "screen_customer_negative_media() immediately (it reads screen_entities and "
            "unmapped_counterparties from session state). Summarise all screened entities, "
            "matched article IDs, typologies, risk profiles, URLs, and any partial-screening "
            "caveats objectively without emitting a final disposition."
        ),
        tools=[screen_customer_negative_media],
        output_key="negative_media_summary",
        disallow_transfer_to_parent=True,
        disallow_transfer_to_peers=True,
    )


negative_media_agent = build_negative_media_agent()
