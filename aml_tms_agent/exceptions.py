"""Domain exceptions for the AML TMS alert investigation workflow."""

from __future__ import annotations


class InvestigationError(Exception):
    """Base exception for AML TMS investigation failures."""


class AlertNotFoundError(InvestigationError):
    """Raised when the requested alert_id does not exist in the alerts table."""

    def __init__(self, alert_id: str) -> None:
        self.alert_id = alert_id
        super().__init__(f"Alert '{alert_id}' was not found in the TMS alerts store.")
