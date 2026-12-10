"""Acceptance criteria verification tests (AC-01 through AC-06)."""

from __future__ import annotations

import json

import pytest

from aml_tms.contracts import AdvisorySignal, DataQualityStatus
from aml_tms.coordinator import InvestigationCoordinator
from aml_tms.exceptions import AlertNotFoundError


def test_ac01_high_risk_multi_signal_alt_1001(
    offline_coordinator: InvestigationCoordinator,
) -> None:
    """AC-01: High-Risk Multi-Signal Investigation (ALT-1001)."""
    dossier = offline_coordinator.investigate("ALT-1001")

    assert dossier.auto_alert.threshold_breach_ratio == 3.89
    assert dossier.auto_alert.data_quality == DataQualityStatus.COMPLETE

    assert "SMR-001" in dossier.customer_investigation.prior_smr_ids
    assert dossier.customer_investigation.prior_smr_count == 1
    assert dossier.customer_investigation.unmapped_counterparties == []
    assert dossier.customer_investigation.data_quality == DataQualityStatus.COMPLETE

    assert dossier.transaction_profile.txn_count == 5
    assert dossier.transaction_profile.alerted_txn_count == 4
    assert dossier.transaction_profile.near_threshold_txn_count == 4
    assert dossier.transaction_profile.volume_vs_expected_ratio == 4.86

    assert "ART-901" in dossier.negative_media.matched_article_ids
    assert "MULE_NETWORK" in dossier.negative_media.typologies_detected
    assert dossier.negative_media.data_quality == DataQualityStatus.COMPLETE

    assert dossier.advisory_signal == AdvisorySignal.HIGH_PRIORITY_REVIEW
    assert dossier.disposition_authority == "HUMAN_REQUIRED"


def test_ac02_incomplete_unmapped_counterparty_alt_1002(
    offline_coordinator: InvestigationCoordinator,
) -> None:
    """AC-02: Incomplete / Unmapped Counterparty Handling (ALT-1002)."""
    dossier = offline_coordinator.investigate("ALT-1002")

    assert dossier.auto_alert.threshold_breach_ratio == 1.44
    assert dossier.auto_alert.data_quality == DataQualityStatus.COMPLETE

    assert dossier.customer_investigation.data_quality in {
        DataQualityStatus.PARTIAL,
        DataQualityStatus.UNAVAILABLE,
    }
    assert set(dossier.customer_investigation.unmapped_counterparties) == {
        "Meridian Offshore Trading Ltd",
        "Unknown Beneficiary 999",
    }
    assert dossier.customer_investigation.prior_smr_count == 0

    assert dossier.transaction_profile.wire_txn_count == 2
    assert dossier.transaction_profile.international_txn_count == 2
    assert dossier.transaction_profile.highrisk_country_txn_count == 1

    assert dossier.negative_media.matched_article_ids == []
    assert dossier.negative_media.data_quality == DataQualityStatus.PARTIAL
    assert len(dossier.negative_media.warnings) >= 1

    assert dossier.advisory_signal == AdvisorySignal.INSUFFICIENT_DATA_ESCALATE
    assert dossier.disposition_authority == "HUMAN_REQUIRED"
    assert len(dossier.warnings) >= 2


def test_ac03_benign_anomaly_alt_1003(
    offline_coordinator: InvestigationCoordinator,
) -> None:
    """AC-03: Benign / False-Positive Anomaly (ALT-1003)."""
    dossier = offline_coordinator.investigate("ALT-1003")

    assert dossier.auto_alert.data_quality == DataQualityStatus.COMPLETE
    assert dossier.customer_investigation.data_quality == DataQualityStatus.COMPLETE
    assert dossier.transaction_profile.data_quality == DataQualityStatus.COMPLETE
    assert dossier.negative_media.data_quality == DataQualityStatus.COMPLETE

    assert dossier.customer_investigation.prior_smr_count == 0
    assert dossier.customer_investigation.unmapped_counterparties == []
    assert dossier.negative_media.matched_article_ids == []
    assert dossier.transaction_profile.wire_txn_count == 1
    assert dossier.transaction_profile.near_threshold_txn_count == 0

    assert dossier.advisory_signal == AdvisorySignal.STANDARD_REVIEW
    assert dossier.disposition_authority == "HUMAN_REQUIRED"


def test_ac04_serialized_json_has_no_autonomous_action_fields(
    offline_coordinator: InvestigationCoordinator,
) -> None:
    """AC-04: Serialized JSON enforces HUMAN_REQUIRED and omits autonomous disposition keys."""
    for alert_id in ("ALT-1001", "ALT-1002", "ALT-1003"):
        dossier = offline_coordinator.investigate(alert_id)
        raw_json = dossier.model_dump_json()
        parsed = json.loads(raw_json)

        assert parsed["disposition_authority"] == "HUMAN_REQUIRED"
        for forbidden in ("auto_closed", "smr_filed", "account_blocked", "CLOSE_ALERT", "FILE_SMR"):
            assert forbidden not in raw_json


def test_ac05_missing_alert_raises_domain_error(
    offline_coordinator: InvestigationCoordinator,
) -> None:
    """AC-05: Unknown alert_id raises clean AlertNotFoundError."""
    with pytest.raises(AlertNotFoundError, match="ALT-9999"):
        offline_coordinator.investigate("ALT-9999")


def test_ac06_audit_trail_completeness(
    offline_coordinator: InvestigationCoordinator,
) -> None:
    """AC-06: Audit trail records all four sub-agents with SUCCESS, duration_ms >= 0, and evidence_refs."""
    dossier = offline_coordinator.investigate("ALT-1001")
    expected_agents = [
        "auto_alert_agent",
        "customer_investigation_agent",
        "transaction_profiler_agent",
        "negative_media_agent",
    ]
    assert [step.agent_name for step in dossier.audit_trail] == expected_agents
    for step in dossier.audit_trail:
        assert step.status == "SUCCESS"
        assert step.duration_ms >= 0
        assert len(step.evidence_refs) > 0
