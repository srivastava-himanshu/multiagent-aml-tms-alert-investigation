"""Slice 1 tests: 6-table SQLite schema, deterministic seed data, and Pydantic v2 contracts."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from pydantic import ValidationError

from aml_tms.contracts import (
    AdvisorySignal,
    AutoAlertOutput,
    DataQualityStatus,
    ExecutionMode,
    InvestigationDossier,
    NegativeMediaHit,
)
from aml_tms.database import init_and_seed_database, open_readonly_connection


def test_six_tables_exist_and_transactions_decoupled_from_alerts(seeded_db: Path) -> None:
    """Verify all 6 tables exist, transactions has no alert_id, and alert_transaction_mapping is seeded."""
    with open_readonly_connection(seeded_db) as conn:
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        assert tables == {
            "customers",
            "alerts",
            "transactions",
            "alert_transaction_mapping",
            "smr",
            "negative_media",
        }

        txn_cols = {
            row["name"] for row in conn.execute("PRAGMA table_info(transactions)").fetchall()
        }
        assert "alert_id" not in txn_cols
        assert "property_structured_txn" in txn_cols
        assert "property_highrisk_country_txn" in txn_cols

        mapped_alt_1001 = [
            row["txn_id"]
            for row in conn.execute(
                "SELECT txn_id FROM alert_transaction_mapping WHERE alert_id = 'ALT-1001' ORDER BY txn_id"
            ).fetchall()
        ]
        assert mapped_alt_1001 == ["TXN-101", "TXN-102", "TXN-103", "TXN-104"]

        cust_1_txns = [
            row["txn_id"]
            for row in conn.execute(
                "SELECT txn_id FROM transactions WHERE customer_id = 'CUST-001' ORDER BY txn_id"
            ).fetchall()
        ]
        assert cust_1_txns == ["TXN-101", "TXN-102", "TXN-103", "TXN-104", "TXN-105"]


def test_readonly_connection_blocks_mutations_gr02(seeded_db: Path) -> None:
    """GR-02: Engine-level read-only SQLite connection must reject any write attempt."""
    with open_readonly_connection(seeded_db) as conn:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("UPDATE alerts SET alert_status = 'CLOSED' WHERE alert_id = 'ALT-1001'")


def test_seed_loader_is_idempotent(tmp_path: Path) -> None:
    """Re-running init_and_seed_database produces identical deterministic row counts."""
    db_path = tmp_path / "idempotent.db"
    init_and_seed_database(db_path, reset=True)
    init_and_seed_database(db_path, reset=True)

    with open_readonly_connection(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 3
        assert conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 3
        assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 8
        assert conn.execute("SELECT COUNT(*) FROM alert_transaction_mapping").fetchone()[0] == 7
        assert conn.execute("SELECT COUNT(*) FROM smr").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM negative_media").fetchone()[0] == 1


def test_negative_media_hit_accepts_uppercase_url_alias() -> None:
    """NegativeMediaHit accepts SQLite's uppercase URL column and serializes as url."""
    hit = NegativeMediaHit.model_validate(
        {
            "article_id": "ART-901",
            "entity_name": "Apex Remit Holdings Pty Ltd",
            "entity_details": "Jurisdiction: AU",
            "headline": "Probe into remittance mule corridors",
            "typology": "MULE_NETWORK",
            "source_name": "Financial Crime Wire",
            "published_at": "2026-11-18T00:00:00Z",
            "ingested_at": "2026-11-28T00:00:00Z",
            "entity_risk_profile": "High risk",
            "URL": "https://example.invalid/news/art-901",
        }
    )
    assert hit.url == "https://example.invalid/news/art-901"
    assert "url" in hit.model_dump()


def test_contracts_reject_invalid_disposition_and_extra_fields_ac04(
    offline_coordinator,
) -> None:
    """AC-04 / GR-01: Invalid advisory_signal, invalid disposition_authority, or extra action fields fail."""
    dossier = offline_coordinator.investigate("ALT-1001")
    payload = dossier.model_dump()

    # Invalid advisory_signal
    bad_signal = dict(payload, advisory_signal="CLOSE_ALERT")
    with pytest.raises(ValidationError):
        InvestigationDossier.model_validate(bad_signal)

    # Invalid disposition_authority
    bad_authority = dict(payload, disposition_authority="AUTO_APPROVED")
    with pytest.raises(ValidationError):
        InvestigationDossier.model_validate(bad_authority)

    # Undeclared autonomous action fields forbidden (extra="forbid")
    for forbidden_field in ("auto_closed", "smr_filed", "account_blocked"):
        with pytest.raises(ValidationError):
            InvestigationDossier.model_validate({**payload, forbidden_field: True})

    # Also verify sub-agent output forbids extra fields
    with pytest.raises(ValidationError):
        AutoAlertOutput.model_validate(
            {
                **dossier.auto_alert.model_dump(),
                "auto_closed": True,
            }
        )

    assert AdvisorySignal.HIGH_PRIORITY_REVIEW == "HIGH_PRIORITY_REVIEW"
    assert DataQualityStatus.COMPLETE == "COMPLETE"
    assert ExecutionMode.OFFLINE == "offline"


def test_evidence_ref_strips_null_llm_noise_but_rejects_nonnull_and_action_keys() -> None:
    """Nested records tolerate LLM-emitted null noise keys while still enforcing GR-01."""
    from aml_tms.contracts import EvidenceRef

    cleaned = EvidenceRef.model_validate(
        {
            "source_table": "transactions",
            "record_id": "TXN-101",
            "timestamp": "2026-11-26T09:15:00Z",
            "source_table_override": None,
        }
    )
    assert cleaned.source_table == "transactions"
    assert cleaned.record_id == "TXN-101"

    # Non-null extra keys are still rejected
    with pytest.raises(ValidationError):
        EvidenceRef.model_validate(
            {
                "source_table": "transactions",
                "record_id": "TXN-101",
                "timestamp": None,
                "source_table_override": "other",
            }
        )

    # Forbidden autonomous action keys are rejected even if None
    with pytest.raises(ValidationError):
        EvidenceRef.model_validate(
            {
                "source_table": "transactions",
                "record_id": "TXN-101",
                "timestamp": None,
                "auto_closed": None,
            }
        )
