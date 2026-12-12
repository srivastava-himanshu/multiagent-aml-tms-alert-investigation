"""Tests for the 6-table SQLite schema, engine-level read-only enforcement, and Pydantic contracts."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from pydantic import ValidationError

from aml_tms_agent.contracts import (
    EvidenceRef,
    InvestigationDossier,
    NegativeMediaHit,
)
from aml_tms_agent.database import init_and_seed_database, open_readonly_connection


def test_six_tables_exist_and_transactions_decoupled_from_alerts(seeded_db: Path) -> None:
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

        mapped = [
            r["txn_id"]
            for r in conn.execute(
                "SELECT txn_id FROM alert_transaction_mapping WHERE alert_id = 'ALT-1001' ORDER BY txn_id"
            ).fetchall()
        ]
        assert mapped == ["TXN-101", "TXN-102", "TXN-103", "TXN-104"]


def test_readonly_connection_blocks_mutations_gr02(seeded_db: Path) -> None:
    with open_readonly_connection(seeded_db) as conn:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("UPDATE alerts SET alert_status = 'CLOSED' WHERE alert_id = 'ALT-1001'")


def test_seed_loader_is_idempotent(tmp_path: Path) -> None:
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


def test_evidence_ref_strips_null_llm_noise_but_preserves_gr01() -> None:
    cleaned = EvidenceRef.model_validate(
        {
            "source_table": "transactions",
            "record_id": "TXN-101",
            "timestamp": "2026-11-26T09:15:00Z",
            "source_table_override": None,
        }
    )
    assert cleaned.record_id == "TXN-101"

    with pytest.raises(ValidationError):
        EvidenceRef.model_validate(
            {
                "source_table": "transactions",
                "record_id": "TXN-101",
                "timestamp": None,
                "source_table_override": "other",
            }
        )

    with pytest.raises(ValidationError):
        EvidenceRef.model_validate(
            {
                "source_table": "transactions",
                "record_id": "TXN-101",
                "timestamp": None,
                "auto_closed": None,
            }
        )


def test_dossier_enforces_non_disposition_guardrails_ac04(seeded_db: Path, tool_context) -> None:
    import asyncio

    from aml_tms_agent.sub_agents.auto_alert_agent import collect_alert_details
    from aml_tms_agent.sub_agents.customer_investigation_agent import investigate_alerted_customer
    from aml_tms_agent.sub_agents.negative_media_agent import screen_customer_negative_media
    from aml_tms_agent.sub_agents.summary_agent import build_investigation_dossier
    from aml_tms_agent.sub_agents.transaction_profiler_agent import profile_customer_transactions

    collect_alert_details("ALT-1001", tool_context)
    investigate_alerted_customer(tool_context)
    profile_customer_transactions(tool_context)
    screen_customer_negative_media(tool_context)
    payload = asyncio.run(build_investigation_dossier(tool_context))

    with pytest.raises(ValidationError):
        InvestigationDossier.model_validate({**payload, "advisory_signal": "CLOSE_ALERT"})

    with pytest.raises(ValidationError):
        InvestigationDossier.model_validate({**payload, "disposition_authority": "AUTO_APPROVED"})

    for forbidden in ("auto_closed", "smr_filed", "account_blocked"):
        with pytest.raises(ValidationError):
            InvestigationDossier.model_validate({**payload, forbidden: True})
