"""SQLite 6-table schema and deterministic synthetic seed loader (specs/02_data_model_and_seed.md)."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from aml_tms_agent.config import get_db_path

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS customers (
    customer_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    segment TEXT NOT NULL CHECK (segment IN ('RETAIL', 'SME', 'PRIVATE')),
    kyc_risk_rating TEXT NOT NULL CHECK (kyc_risk_rating IN ('LOW', 'MEDIUM', 'HIGH')),
    expected_monthly_volume REAL NOT NULL,
    expected_monthly_txns INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS alerts (
    alert_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL,
    rule_id TEXT NOT NULL,
    rule_name TEXT NOT NULL,
    triggered_at TEXT NOT NULL,
    lookback_days INTEGER NOT NULL,
    threshold_amount REAL NOT NULL,
    observed_amount REAL NOT NULL,
    alert_status TEXT NOT NULL,
    FOREIGN KEY (customer_id) REFERENCES customers(customer_id)
);

CREATE TABLE IF NOT EXISTS transactions (
    txn_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL,
    counterparty_id TEXT,
    counterparty_name TEXT NOT NULL,
    direction TEXT NOT NULL CHECK (direction IN ('INBOUND', 'OUTBOUND')),
    amount REAL NOT NULL,
    channel TEXT NOT NULL CHECK (channel IN ('NPP_FAST', 'WIRE_SWIFT', 'CASH_BRANCH', 'CARD')),
    country_code TEXT NOT NULL,
    txn_timestamp TEXT NOT NULL,
    property_cash_txn TEXT NOT NULL CHECK (property_cash_txn IN ('true', 'false')),
    property_highrisk_country_txn TEXT NOT NULL CHECK (property_highrisk_country_txn IN ('true', 'false')),
    property_extremerisk_country_txn TEXT NOT NULL CHECK (property_extremerisk_country_txn IN ('true', 'false')),
    property_structured_txn TEXT NOT NULL CHECK (property_structured_txn IN ('true', 'false')),
    property_wire_txn TEXT NOT NULL CHECK (property_wire_txn IN ('true', 'false')),
    property_international_txn TEXT NOT NULL CHECK (property_international_txn IN ('true', 'false')),
    property_credit_txn TEXT NOT NULL CHECK (property_credit_txn IN ('true', 'false')),
    property_debit_txn TEXT NOT NULL CHECK (property_debit_txn IN ('true', 'false')),
    FOREIGN KEY (customer_id) REFERENCES customers(customer_id)
);

CREATE TABLE IF NOT EXISTS alert_transaction_mapping (
    alert_id TEXT NOT NULL,
    txn_id TEXT NOT NULL,
    PRIMARY KEY (alert_id, txn_id),
    FOREIGN KEY (alert_id) REFERENCES alerts(alert_id),
    FOREIGN KEY (txn_id) REFERENCES transactions(txn_id)
);

CREATE TABLE IF NOT EXISTS smr (
    smr_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL,
    alert_id TEXT,
    smr_date TEXT NOT NULL,
    FOREIGN KEY (customer_id) REFERENCES customers(customer_id)
);

CREATE TABLE IF NOT EXISTS negative_media (
    article_id TEXT PRIMARY KEY,
    entity_name TEXT NOT NULL,
    entity_details TEXT NOT NULL,
    headline TEXT NOT NULL,
    typology TEXT NOT NULL CHECK (typology IN ('MULE_NETWORK', 'FRAUD_SCAM', 'SANCTIONS_EVASION', 'NONE')),
    source_name TEXT NOT NULL,
    published_at TEXT NOT NULL,
    ingested_at TEXT NOT NULL,
    entity_risk_profile TEXT NOT NULL,
    URL TEXT NOT NULL
);
"""

SEED_CUSTOMERS: list[tuple[Any, ...]] = [
    ("CUST-001", "Aiden Vance", "RETAIL", "MEDIUM", 8000.0, 12),
    ("CUST-002", "Bayside Imports Group", "SME", "HIGH", 25000.0, 15),
    ("CUST-003", "Claire Novak", "PRIVATE", "LOW", 30000.0, 10),
]

SEED_ALERTS: list[tuple[Any, ...]] = [
    (
        "ALT-1001",
        "CUST-001",
        "RULE-STRUCT-01",
        "Rapid Sub-Threshold Outbound Structuring",
        "2026-11-30T14:20:00Z",
        7,
        10000.0,
        38850.0,
        "OPEN_FOR_TRIAGE",
    ),
    (
        "ALT-1002",
        "CUST-002",
        "RULE-CROSSBORDER-04",
        "High-Risk Jurisdiction Wire Spike",
        "2026-11-30T18:00:00Z",
        14,
        50000.0,
        72000.0,
        "OPEN_FOR_TRIAGE",
    ),
    (
        "ALT-1003",
        "CUST-003",
        "RULE-VOL-02",
        "Single-Window Volume Deviation",
        "2026-11-29T09:15:00Z",
        7,
        40000.0,
        45000.0,
        "OPEN_FOR_TRIAGE",
    ),
]

SEED_TRANSACTIONS: list[tuple[Any, ...]] = [
    # Scenario A: ALT-1001 (4 structured NPP_FAST transfers + 1 unalerted CARD debit)
    (
        "TXN-101",
        "CUST-001",
        "CP-501",
        "Apex Remit Holdings Pty Ltd",
        "OUTBOUND",
        9600.0,
        "NPP_FAST",
        "AU",
        "2026-11-26T09:15:00Z",
        "false",
        "false",
        "false",
        "true",
        "false",
        "false",
        "false",
        "true",
    ),
    (
        "TXN-102",
        "CUST-001",
        "CP-501",
        "Apex Remit Holdings Pty Ltd",
        "OUTBOUND",
        9600.0,
        "NPP_FAST",
        "AU",
        "2026-11-27T11:30:00Z",
        "false",
        "false",
        "false",
        "true",
        "false",
        "false",
        "false",
        "true",
    ),
    (
        "TXN-103",
        "CUST-001",
        "CP-501",
        "Apex Remit Holdings Pty Ltd",
        "OUTBOUND",
        9600.0,
        "NPP_FAST",
        "AU",
        "2026-11-28T16:45:00Z",
        "false",
        "false",
        "false",
        "true",
        "false",
        "false",
        "false",
        "true",
    ),
    (
        "TXN-104",
        "CUST-001",
        "CP-501",
        "Apex Remit Holdings Pty Ltd",
        "OUTBOUND",
        9600.0,
        "NPP_FAST",
        "AU",
        "2026-11-29T10:05:00Z",
        "false",
        "false",
        "false",
        "true",
        "false",
        "false",
        "false",
        "true",
    ),
    (
        "TXN-105",
        "CUST-001",
        "CP-502",
        "Metro Grocer Sydney",
        "OUTBOUND",
        450.0,
        "CARD",
        "AU",
        "2026-11-29T18:20:00Z",
        "false",
        "false",
        "false",
        "false",
        "false",
        "false",
        "false",
        "true",
    ),
    # Scenario B: ALT-1002 (2 international wires with unmapped NULL counterparty_id)
    (
        "TXN-201",
        "CUST-002",
        None,
        "Meridian Offshore Trading Ltd",
        "OUTBOUND",
        40000.0,
        "WIRE_SWIFT",
        "PA",
        "2026-11-22T08:10:00Z",
        "false",
        "true",
        "false",
        "false",
        "true",
        "true",
        "false",
        "true",
    ),
    (
        "TXN-202",
        "CUST-002",
        None,
        "Unknown Beneficiary 999",
        "OUTBOUND",
        32000.0,
        "WIRE_SWIFT",
        "AE",
        "2026-11-28T13:40:00Z",
        "false",
        "false",
        "false",
        "false",
        "true",
        "true",
        "false",
        "true",
    ),
    # Scenario C: ALT-1003 (1 benign domestic wire)
    (
        "TXN-301",
        "CUST-003",
        "CP-503",
        "Harbour Conveyancing Trust Account",
        "OUTBOUND",
        45000.0,
        "WIRE_SWIFT",
        "AU",
        "2026-11-28T15:00:00Z",
        "false",
        "false",
        "false",
        "false",
        "true",
        "false",
        "false",
        "true",
    ),
]

SEED_ALERT_TRANSACTION_MAPPING: list[tuple[str, str]] = [
    ("ALT-1001", "TXN-101"),
    ("ALT-1001", "TXN-102"),
    ("ALT-1001", "TXN-103"),
    ("ALT-1001", "TXN-104"),
    ("ALT-1002", "TXN-201"),
    ("ALT-1002", "TXN-202"),
    ("ALT-1003", "TXN-301"),
]

SEED_SMR: list[tuple[Any, ...]] = [
    ("SMR-001", "CUST-001", "ALT-0912", "2026-09-14T10:00:00Z"),
]

SEED_NEGATIVE_MEDIA: list[tuple[Any, ...]] = [
    (
        "ART-901",
        "Apex Remit Holdings Pty Ltd",
        "Jurisdiction: AU; Sector: Remittance / Money Service",
        "ASIC and law enforcement probe unlicensed remittance mule corridors",
        "MULE_NETWORK",
        "Financial Crime Wire",
        "2026-11-18T00:00:00Z",
        "2026-11-28T00:00:00Z",
        "High risk of money mule facilitation and sub-threshold payment aggregation",
        "https://example.invalid/news/art-901",
    ),
]


def open_readonly_connection(db_path: str | Path) -> sqlite3.Connection:
    """Open a strictly read-only SQLite connection (enforces GR-02 at engine level)."""
    resolved = Path(db_path).resolve()
    conn = sqlite3.connect(f"file:{resolved.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON;")
    return conn


def init_and_seed_database(db_path: str | Path, *, reset: bool = True) -> Path:
    """Create the 6-table AML TMS SQLite schema and load deterministic seed data."""
    resolved = Path(db_path)
    resolved.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(resolved)
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.executescript(SCHEMA_SQL)

        if reset:
            conn.execute("DELETE FROM alert_transaction_mapping;")
            conn.execute("DELETE FROM smr;")
            conn.execute("DELETE FROM negative_media;")
            conn.execute("DELETE FROM transactions;")
            conn.execute("DELETE FROM alerts;")
            conn.execute("DELETE FROM customers;")

        conn.executemany(
            """
            INSERT OR REPLACE INTO customers (
                customer_id, display_name, segment, kyc_risk_rating,
                expected_monthly_volume, expected_monthly_txns
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            SEED_CUSTOMERS,
        )
        conn.executemany(
            """
            INSERT OR REPLACE INTO alerts (
                alert_id, customer_id, rule_id, rule_name, triggered_at,
                lookback_days, threshold_amount, observed_amount, alert_status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            SEED_ALERTS,
        )
        conn.executemany(
            """
            INSERT OR REPLACE INTO transactions (
                txn_id, customer_id, counterparty_id, counterparty_name,
                direction, amount, channel, country_code, txn_timestamp,
                property_cash_txn, property_highrisk_country_txn,
                property_extremerisk_country_txn, property_structured_txn,
                property_wire_txn, property_international_txn,
                property_credit_txn, property_debit_txn
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            SEED_TRANSACTIONS,
        )
        conn.executemany(
            """
            INSERT OR REPLACE INTO alert_transaction_mapping (alert_id, txn_id)
            VALUES (?, ?)
            """,
            SEED_ALERT_TRANSACTION_MAPPING,
        )
        conn.executemany(
            """
            INSERT OR REPLACE INTO smr (smr_id, customer_id, alert_id, smr_date)
            VALUES (?, ?, ?, ?)
            """,
            SEED_SMR,
        )
        conn.executemany(
            """
            INSERT OR REPLACE INTO negative_media (
                article_id, entity_name, entity_details, headline, typology,
                source_name, published_at, ingested_at, entity_risk_profile, URL
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            SEED_NEGATIVE_MEDIA,
        )
        conn.commit()
    finally:
        conn.close()

    return resolved


def ensure_database_ready(db_path: str | Path | None = None) -> Path:
    """Ensure the SQLite database exists and is seeded, returning its resolved path."""
    resolved = Path(db_path) if db_path is not None else get_db_path()
    if not resolved.exists():
        init_and_seed_database(resolved, reset=True)
    return resolved
