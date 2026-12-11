"""Google ADK 2.0 specialised sub-agent builders and runner adapter."""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass
from typing import Any, TypeVar

from google.adk.agents import LlmAgent
from google.adk.models import Gemini
from google.adk.runners import InMemoryRunner
from google.genai import types
from pydantic import BaseModel

from aml_tms.config import DEFAULT_GEMINI_MODEL
from aml_tms.contracts import (
    AutoAlertOutput,
    CustomerInvestigationOutput,
    NegativeMediaOutput,
    TransactionProfileOutput,
)
from aml_tms.exceptions import AgentExecutionError
from aml_tms.tools import ReadOnlyToolbox

TModel = TypeVar("TModel", bound=BaseModel)


@dataclass(frozen=True)
class AgentBundle:
    """The four Google ADK 2.0 specialised sub-agents for AML TMS investigation."""

    auto_alert_agent: LlmAgent
    customer_investigation_agent: LlmAgent
    transaction_profiler_agent: LlmAgent
    negative_media_agent: LlmAgent


def build_gemini_model(model: str = DEFAULT_GEMINI_MODEL) -> Gemini:
    """Wrap Gemini Flash with exponential-backoff retries for transient 429/5xx spikes."""
    return Gemini(
        model=model,
        retry_options=types.HttpRetryOptions(
            attempts=5,
            initial_delay=1.0,
            max_delay=16.0,
            exp_base=2.0,
            http_status_codes=[429, 500, 503, 504],
        ),
    )


def build_sub_agents(
    toolbox: ReadOnlyToolbox,
    *,
    model: str = DEFAULT_GEMINI_MODEL,
) -> AgentBundle:
    """Construct the four bounded Google ADK 2.0 LlmAgent instances configured with Gemini Flash."""
    tools = toolbox.as_adk_callables()
    gemini_model = build_gemini_model(model)

    auto_alert_agent = LlmAgent(
        name="auto_alert_agent",
        model=gemini_model,
        description=(
            "Synthesises triggered TMS alert metadata, rule parameters, and deterministic "
            "threshold breach ratio for L1 investigation triage."
        ),
        instruction=(
            "You are an AML Alert Investigation Agent. Given an alert_id, call "
            "get_alert_context(alert_id) and return a valid AutoAlertOutput JSON object. "
            "Set agent_name='auto_alert_agent', data_quality='COMPLETE', copy all numeric "
            "values and evidence_refs verbatim from the tool without independent arithmetic, "
            "and write a concise, objective, non-dispositional summary. Never emit a final "
            "disposition (CLOSE_ALERT, FILE_SMR, BLOCK_ACCOUNT, EXIT_CUSTOMER)."
        ),
        tools=[tools["get_alert_context"]],
        output_schema=AutoAlertOutput,
        output_key="auto_alert",
        disallow_transfer_to_parent=True,
        disallow_transfer_to_peers=True,
    )

    customer_investigation_agent = LlmAgent(
        name="customer_investigation_agent",
        model=gemini_model,
        description=(
            "Investigates the alerted customer's KYC profile, historical SMR filings, and "
            "payment counterparties, flagging unmapped (NULL counterparty_id) beneficiaries."
        ),
        instruction=(
            "You are an AML Customer Investigation Agent. Identify alert_id and customer_id "
            "from the prompt or the prior auto_alert_agent output, then call "
            "get_customer_profile(customer_id), get_customer_smr_history(customer_id), "
            "and get_alert_counterparties(alert_id). Set agent_name='customer_investigation_agent'. "
            "Set data_quality='UNAVAILABLE' if the customer profile is not found; set "
            "data_quality='PARTIAL' and add a clear warning naming each unmapped counterparty "
            "if unmapped_counterparties is non-empty; otherwise set data_quality='COMPLETE'. "
            "Combine evidence_refs from all tools and return a valid CustomerInvestigationOutput "
            "JSON object with an objective, non-dispositional summary."
        ),
        tools=[
            tools["get_customer_profile"],
            tools["get_customer_smr_history"],
            tools["get_alert_counterparties"],
        ],
        output_schema=CustomerInvestigationOutput,
        output_key="customer_investigation",
        disallow_transfer_to_parent=True,
        disallow_transfer_to_peers=True,
    )

    transaction_profiler_agent = LlmAgent(
        name="transaction_profiler_agent",
        model=gemini_model,
        description=(
            "Consumes deterministically computed transaction aggregations, baseline ratios, "
            "and property_* flag counts and synthesises a concise behavioural narrative."
        ),
        instruction=(
            "You are an AML Transaction Profiler Agent. Given an alert_id, call "
            "compute_transaction_profile(alert_id) and return a valid TransactionProfileOutput "
            "JSON object. Set agent_name='transaction_profiler_agent'. Never perform independent "
            "arithmetic: copy every numeric count, sum, ratio, breakdown, and evidence_refs "
            "verbatim from the tool output, keeping only schema-defined keys (each evidence_ref "
            "must contain only source_table, record_id, and timestamp). Set data_quality='COMPLETE' "
            "(or 'UNAVAILABLE' if txn_count == 0), and write a concise behavioural narrative "
            "without emitting a final case disposition."
        ),
        tools=[tools["compute_transaction_profile"]],
        output_schema=TransactionProfileOutput,
        output_key="transaction_profile",
        disallow_transfer_to_parent=True,
        disallow_transfer_to_peers=True,
    )

    negative_media_agent = LlmAgent(
        name="negative_media_agent",
        model=gemini_model,
        description=(
            "Screens the primary customer and distinct payment counterparty names against "
            "negative_media, returning matched articles, typologies, risk profiles, and URLs."
        ),
        instruction=(
            "You are an AML Negative Media Screening Agent. Collect the customer display_name "
            "and distinct counterparty names (plus any unmapped_counterparties) from the prompt "
            "or the prior customer_investigation_agent output, then call "
            "screen_negative_media(entity_names) and return a valid NegativeMediaOutput JSON "
            "object. Set agent_name='negative_media_agent'. If unmapped_counterparties is "
            "non-empty, set data_quality='PARTIAL' and include a screening-completeness caveat "
            "warning; otherwise set data_quality='COMPLETE'. Copy matched articles, typologies, "
            "and evidence_refs verbatim from the tool output and provide a concise, "
            "non-dispositional summary."
        ),
        tools=[tools["screen_negative_media"]],
        output_schema=NegativeMediaOutput,
        output_key="negative_media",
        disallow_transfer_to_parent=True,
        disallow_transfer_to_peers=True,
    )

    return AgentBundle(
        auto_alert_agent=auto_alert_agent,
        customer_investigation_agent=customer_investigation_agent,
        transaction_profiler_agent=transaction_profiler_agent,
        negative_media_agent=negative_media_agent,
    )


def _extract_json_payload(raw_text: str) -> Any:
    """Parse a JSON object from an ADK response, stripping optional markdown fences."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    return json.loads(cleaned)


async def _run_adk_agent_async(
    agent: LlmAgent,
    prompt: str,
    output_model: type[TModel],
    *,
    app_name: str,
) -> TModel:
    """Execute one Google ADK 2.0 LlmAgent via InMemoryRunner and validate its Pydantic output."""
    runner = InMemoryRunner(agent=agent, app_name=app_name)
    user_id = "aml_coordinator"
    session_id = f"{agent.name}-{uuid.uuid4().hex[:8]}"

    await runner.session_service.create_session(
        app_name=app_name,
        user_id=user_id,
        session_id=session_id,
    )

    message = types.Content(role="user", parts=[types.Part.from_text(text=prompt)])
    final_text: str | None = None

    async for event in runner.run_async(
        user_id=user_id,
        session_id=session_id,
        new_message=message,
    ):
        if event.content and event.content.parts:
            text_chunks = [part.text for part in event.content.parts if getattr(part, "text", None)]
            if text_chunks:
                final_text = "".join(text_chunks)

    session = await runner.session_service.get_session(
        app_name=app_name,
        user_id=user_id,
        session_id=session_id,
    )

    candidate: Any = None
    if session and agent.output_key and agent.output_key in session.state:
        candidate = session.state[agent.output_key]
    elif final_text:
        candidate = final_text

    if candidate is None:
        raise AgentExecutionError(agent.name, "ADK runner returned no structured output.")

    if isinstance(candidate, output_model):
        return candidate
    if isinstance(candidate, str):
        try:
            candidate = _extract_json_payload(candidate)
        except json.JSONDecodeError as exc:
            raise AgentExecutionError(
                agent.name, f"ADK output was not valid JSON: {exc}"
            ) from exc

    return output_model.model_validate(candidate)


def run_adk_agent(
    agent: LlmAgent,
    prompt: str,
    output_model: type[TModel],
    *,
    app_name: str = "aml_tms_investigation",
) -> TModel:
    """Synchronous wrapper around Google ADK 2.0 InMemoryRunner execution."""
    return asyncio.run(
        _run_adk_agent_async(agent, prompt, output_model, app_name=app_name)
    )
