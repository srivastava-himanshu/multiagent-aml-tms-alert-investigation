"""Unit tests for bounded read-only SQLite tools and deterministic financial math (GR-02, GR-03)."""

from __future__ import annotations

import pytest

from aml_tms.exceptions import AlertNotFoundError
from aml_tms.tools import ReadOnlyToolbox


def test_get_alert_context_computes_deterministic_ratios(toolbox: ReadOnlyToolbox) -> None:
    alt1 = toolbox.get_alert_context("ALT-1001")
    assert alt1["threshold_breach_ratio"] == 3.89
    assert alt1["customer_id"] == "CUST-001"

    alt2 = toolbox.get_alert_context("ALT-1002")
    assert alt2["threshold_breach_ratio"] == 1.44

    alt3 = toolbox.get_alert_context("ALT-1003")
    assert alt3["threshold_breach_ratio"] == 1.13

    with pytest.raises(AlertNotFoundError):
        toolbox.get_alert_context("ALT-9999")


def test_get_alert_counterparties_uses_mapping_and_flags_nulls(toolbox: ReadOnlyToolbox) -> None:
    cp1 = toolbox.get_alert_counterparties("ALT-1001")
    assert len(cp1["mapped_counterparties"]) == 1
    assert cp1["mapped_counterparties"][0]["counterparty_id"] == "CP-501"
    assert cp1["mapped_counterparties"][0]["txn_count"] == 4
    assert cp1["mapped_counterparties"][0]["total_amount"] == 38400.0
    assert cp1["unmapped_counterparties"] == []

    cp2 = toolbox.get_alert_counterparties("ALT-1002")
    assert cp2["mapped_counterparties"] == []
    assert cp2["unmapped_counterparties"] == [
        "Meridian Offshore Trading Ltd",
        "Unknown Beneficiary 999",
    ]


def test_compute_transaction_profile_separates_holistic_and_alerted_metrics(
    toolbox: ReadOnlyToolbox,
) -> None:
    prof1 = toolbox.compute_transaction_profile("ALT-1001")
    assert prof1["txn_count"] == 5
    assert prof1["alerted_txn_count"] == 4
    assert prof1["total_amount"] == 38850.0
    assert prof1["alerted_amount"] == 38400.0
    assert prof1["volume_vs_expected_ratio"] == 4.86
    assert prof1["near_threshold_txn_count"] == 4
    assert prof1["debit_txn_count"] == 5
    assert prof1["credit_txn_count"] == 0
    assert prof1["channel_breakdown"] == {"CARD": 1, "NPP_FAST": 4}

    prof2 = toolbox.compute_transaction_profile("ALT-1002")
    assert prof2["txn_count"] == 2
    assert prof2["alerted_txn_count"] == 2
    assert prof2["wire_txn_count"] == 2
    assert prof2["international_txn_count"] == 2
    assert prof2["highrisk_country_txn_count"] == 1
    assert prof2["extremerisk_country_txn_count"] == 0


def test_screen_negative_media_case_insensitive(toolbox: ReadOnlyToolbox) -> None:
    result = toolbox.screen_negative_media(["Aiden Vance", "apex remit holdings pty ltd"])
    assert result["matched_article_ids"] == ["ART-901"]
    assert result["typologies_detected"] == ["MULE_NETWORK"]
    assert result["matched_articles"][0]["URL"] == "https://example.invalid/news/art-901"
