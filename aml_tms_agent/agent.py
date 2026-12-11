"""Root Google ADK 2.0 Workflow orchestrating all sub-agents via sequential edges.

Launch via native ADK CLI:
    adk web aml_tms_agent
    adk run aml_tms_agent "Investigate ALT-1001"
"""

from __future__ import annotations

from google.adk.workflow import START, Workflow

from aml_tms_agent.database import ensure_database_ready
from aml_tms_agent.sub_agents.auto_alert_agent import (
    auto_alert_agent,
    build_auto_alert_agent,
)
from aml_tms_agent.sub_agents.customer_investigation_agent import (
    build_customer_investigation_agent,
    customer_investigation_agent,
)
from aml_tms_agent.sub_agents.negative_media_agent import (
    build_negative_media_agent,
    negative_media_agent,
)
from aml_tms_agent.sub_agents.summary_agent import (
    build_summary_agent,
    summary_agent,
)
from aml_tms_agent.sub_agents.transaction_profiler_agent import (
    build_transaction_profiler_agent,
    transaction_profiler_agent,
)


def build_investigation_workflow(model: str | None = None) -> Workflow:
    """Build the ADK 2.0 root Workflow connecting all five sub-agents via sequential edges."""
    ensure_database_ready()

    if model is None:
        alert_node = auto_alert_agent
        customer_node = customer_investigation_agent
        profiler_node = transaction_profiler_agent
        media_node = negative_media_agent
        summary_node = summary_agent
    else:
        alert_node = build_auto_alert_agent(model=model)
        customer_node = build_customer_investigation_agent(model=model)
        profiler_node = build_transaction_profiler_agent(model=model)
        media_node = build_negative_media_agent(model=model)
        summary_node = build_summary_agent(model=model)

    return Workflow(
        name="aml_tms_investigation_workflow",
        description=(
            "Bounded, human-in-the-loop Google ADK 2.0 AML TMS Alert Investigation Workflow. "
            "Pass an alert ID (e.g. 'Investigate ALT-1001', 'ALT-1002', or 'ALT-1003') to "
            "execute sequential alert, customer, transaction profiling, negative media, and "
            "advisory summary sub-agents over shared session state."
        ),
        edges=[
            (START, alert_node),
            (alert_node, customer_node),
            (customer_node, profiler_node),
            (profiler_node, media_node),
            (media_node, summary_node),
        ],
    )


# Exported for `adk web aml_tms_agent` and `adk run aml_tms_agent`
root_agent: Workflow = build_investigation_workflow()
