"""Domain exceptions for the AML TMS alert investigation system."""

from __future__ import annotations


class InvestigationError(Exception):
    """Base exception for AML TMS investigation failures."""


class AlertNotFoundError(InvestigationError):
    """Raised when the requested alert_id does not exist in the alerts table."""

    def __init__(self, alert_id: str) -> None:
        self.alert_id = alert_id
        super().__init__(f"Alert '{alert_id}' was not found in the TMS alerts store.")


class AgentExecutionError(InvestigationError):
    """Raised when a sub-agent fails to produce a valid contract output."""

    def __init__(self, agent_name: str, message: str) -> None:
        self.agent_name = agent_name
        super().__init__(f"Sub-agent '{agent_name}' failed: {message}")
