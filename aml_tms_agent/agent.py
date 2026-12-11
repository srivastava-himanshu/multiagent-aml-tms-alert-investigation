"""Root Google ADK 2.0 Workflow orchestrating sub-agents with parallel profiling & media screening.

Launch via native ADK CLI:
    adk web aml_tms_agent
    adk run aml_tms_agent "Investigate ALT-1001"
"""

from __future__ import annotations

from google.adk.workflow import START, JoinNode, Workflow

from aml_tms_agent.database import ensure_database_ready
from aml_tms_agent.sub_agents.auto_alert_agent import auto_alert_agent
from aml_tms_agent.sub_agents.customer_investigation_agent import customer_investigation_agent
from aml_tms_agent.sub_agents.negative_media_agent import negative_media_agent
from aml_tms_agent.sub_agents.summary_agent import summary_agent
from aml_tms_agent.sub_agents.transaction_profiler_agent import transaction_profiler_agent

ensure_database_ready()

join_parallel_investigations = JoinNode(
    name="join_parallel_investigations",
    description=(
        "Waits for both parallel branches (transaction_profiler_agent and "
        "negative_media_agent) to finish before invoking summary_agent."
    ),
)

root_agent = Workflow(
    name="aml_tms_investigation_workflow",
    description=(
        "Bounded, human-in-the-loop Google ADK 2.0 AML TMS Alert Investigation Workflow. "
        "Pass an alert ID (e.g. 'Investigate ALT-1001', 'ALT-1002', or 'ALT-1003') to "
        "run alert and customer investigation, then execute transaction profiling and "
        "negative media screening in parallel before assembling the advisory summary."
    ),
    edges=[
        (START, auto_alert_agent),
        (auto_alert_agent, customer_investigation_agent),
        (customer_investigation_agent, transaction_profiler_agent),
        (customer_investigation_agent, negative_media_agent),
        (transaction_profiler_agent, join_parallel_investigations),
        (negative_media_agent, join_parallel_investigations),
        (join_parallel_investigations, summary_agent),
    ],
)
