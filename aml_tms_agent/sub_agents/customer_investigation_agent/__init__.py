"""Customer Investigator sub-agent package."""

from aml_tms_agent.sub_agents.customer_investigation_agent.agent import (
    customer_investigation_agent,
    investigate_alerted_customer,
)

__all__ = ["customer_investigation_agent", "investigate_alerted_customer"]
