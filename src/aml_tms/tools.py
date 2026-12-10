"""Bounded, read-only SQLite investigation tools (GR-02 & GR-03)."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Callable

from aml_tms.database import open_readonly_connection
from aml_tms.exceptions import AlertNotFoundError


def _round_half_up(value: Decimal, places: int = 2) -> float:
    """Deterministic financial rounding using Decimal ROUND_HALF_UP."""
    quantizer = Decimal("1").scaleb(-places)
    return float(value.quantize(quantizer, rounding=ROUND_HALF_UP))


def _safe_ratio(numerator: float | Decimal, denominator: float | Decimal) -> float:
    """Compute a deterministic 2-decimal ratio safely."""
    num = Decimal(str(numerator))
    den = Decimal(str(denominator))
    if den == 0:
        return 0.0
    return _round_half_up(num / den, 2)


def _parse_iso_utc(value: str) -> datetime:
    """Parse an ISO-8601 UTC timestamp ending in Z or an offset."""
    normalized = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(normalized)
    return parsed.astimezone(timezone.utc)


def _format_iso_utc(dt: datetime) -> str:
    """Format a UTC datetime as ISO-8601 with trailing Z."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class ReadOnlyToolbox:
    """Factory of bounded read-only SQLite tool callables scoped to a single database."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path).resolve()

    def get_alert_context(self, alert_id: str) -> dict[str, Any]:
        """Fetch TMS alert rule metadata and compute deterministic threshold_breach_ratio."""
        with open_readonly_connection(self.db_path) as conn:
            row = conn.execute(
                """
                SELECT alert_id, customer_id, rule_id, rule_name, triggered_at,
                       lookback_days, threshold_amount, observed_amount, alert_status
                FROM alerts
                WHERE alert_id = ?
                """,
                (alert_id,),
            ).fetchone()

        if row is None:
            raise AlertNotFoundError(alert_id)

        threshold_amount = float(row["threshold_amount"])
        observed_amount = float(row["observed_amount"])
        ratio = _safe_ratio(observed_amount, threshold_amount)

        return {
            "alert_id": row["alert_id"],
            "customer_id": row["customer_id"],
            "rule_id": row["rule_id"],
            "rule_name": row["rule_name"],
            "triggered_at": row["triggered_at"],
            "lookback_days": int(row["lookback_days"]),
            "threshold_amount": threshold_amount,
            "observed_amount": observed_amount,
            "threshold_breach_ratio": ratio,
            "alert_status": row["alert_status"],
            "evidence_refs": [
                {
                    "source_table": "alerts",
                    "record_id": row["alert_id"],
                    "timestamp": row["triggered_at"],
                }
            ],
        }

    def get_customer_profile(self, customer_id: str) -> dict[str, Any]:
        """Fetch the alerted customer's KYC profile and declared monthly baseline."""
        with open_readonly_connection(self.db_path) as conn:
            row = conn.execute(
                """
                SELECT customer_id, display_name, segment, kyc_risk_rating,
                       expected_monthly_volume, expected_monthly_txns
                FROM customers
                WHERE customer_id = ?
                """,
                (customer_id,),
            ).fetchone()

        if row is None:
            return {
                "found": False,
                "customer_id": customer_id,
                "evidence_refs": [],
            }

        return {
            "found": True,
            "customer_id": row["customer_id"],
            "display_name": row["display_name"],
            "segment": row["segment"],
            "kyc_risk_rating": row["kyc_risk_rating"],
            "expected_monthly_volume": float(row["expected_monthly_volume"]),
            "expected_monthly_txns": int(row["expected_monthly_txns"]),
            "evidence_refs": [
                {
                    "source_table": "customers",
                    "record_id": row["customer_id"],
                    "timestamp": None,
                }
            ],
        }

    def get_customer_smr_history(self, customer_id: str) -> dict[str, Any]:
        """Fetch historical Suspicious Matter Reports (SMRs) filed for a customer."""
        with open_readonly_connection(self.db_path) as conn:
            rows = conn.execute(
                """
                SELECT smr_id, customer_id, alert_id, smr_date
                FROM smr
                WHERE customer_id = ?
                ORDER BY smr_date DESC, smr_id ASC
                """,
                (customer_id,),
            ).fetchall()

        records = [
            {
                "smr_id": r["smr_id"],
                "customer_id": r["customer_id"],
                "alert_id": r["alert_id"],
                "smr_date": r["smr_date"],
            }
            for r in rows
        ]
        evidence_refs = [
            {
                "source_table": "smr",
                "record_id": r["smr_id"],
                "timestamp": r["smr_date"],
            }
            for r in rows
        ]
        return {
            "customer_id": customer_id,
            "prior_smr_count": len(records),
            "prior_smr_ids": [r["smr_id"] for r in records],
            "prior_smr_records": records,
            "evidence_refs": evidence_refs,
        }

    def get_alert_counterparties(self, alert_id: str) -> dict[str, Any]:
        """Join alert_transaction_mapping and transactions to inspect mapped vs. unmapped counterparties."""
        with open_readonly_connection(self.db_path) as conn:
            exists = conn.execute(
                "SELECT 1 FROM alerts WHERE alert_id = ?", (alert_id,)
            ).fetchone()
            if exists is None:
                raise AlertNotFoundError(alert_id)

            rows = conn.execute(
                """
                SELECT t.txn_id, t.counterparty_id, t.counterparty_name,
                       t.amount, t.country_code, t.txn_timestamp
                FROM alert_transaction_mapping m
                JOIN transactions t ON m.txn_id = t.txn_id
                WHERE m.alert_id = ?
                ORDER BY t.txn_timestamp ASC, t.txn_id ASC
                """,
                (alert_id,),
            ).fetchall()

        mapped_buckets: dict[tuple[str, str], dict[str, Any]] = {}
        unmapped_names: list[str] = []
        distinct_names: list[str] = []
        evidence_refs: list[dict[str, Any]] = []

        for r in rows:
            cp_id = r["counterparty_id"]
            cp_name = r["counterparty_name"]
            amount = Decimal(str(r["amount"]))
            country = r["country_code"]

            if cp_name not in distinct_names:
                distinct_names.append(cp_name)

            evidence_refs.append(
                {
                    "source_table": "alert_transaction_mapping",
                    "record_id": f"{alert_id}:{r['txn_id']}",
                    "timestamp": r["txn_timestamp"],
                }
            )
            evidence_refs.append(
                {
                    "source_table": "transactions",
                    "record_id": r["txn_id"],
                    "timestamp": r["txn_timestamp"],
                }
            )

            if cp_id is None:
                if cp_name not in unmapped_names:
                    unmapped_names.append(cp_name)
            else:
                key = (cp_id, cp_name)
                if key not in mapped_buckets:
                    mapped_buckets[key] = {
                        "counterparty_id": cp_id,
                        "counterparty_name": cp_name,
                        "txn_count": 0,
                        "total_amount": Decimal("0"),
                        "countries": [],
                    }
                bucket = mapped_buckets[key]
                bucket["txn_count"] += 1
                bucket["total_amount"] += amount
                if country not in bucket["countries"]:
                    bucket["countries"].append(country)

        mapped_counterparties = [
            {
                "counterparty_id": b["counterparty_id"],
                "counterparty_name": b["counterparty_name"],
                "txn_count": b["txn_count"],
                "total_amount": _round_half_up(b["total_amount"], 2),
                "countries": b["countries"],
            }
            for b in mapped_buckets.values()
        ]

        return {
            "alert_id": alert_id,
            "mapped_counterparties": mapped_counterparties,
            "unmapped_counterparties": unmapped_names,
            "distinct_counterparty_names": distinct_names,
            "evidence_refs": evidence_refs,
        }

    def compute_transaction_profile(self, alert_id: str) -> dict[str, Any]:
        """Compute deterministic holistic and alerted transaction metrics over SQLite (GR-03)."""
        with open_readonly_connection(self.db_path) as conn:
            alert_row = conn.execute(
                """
                SELECT alert_id, customer_id, triggered_at, lookback_days
                FROM alerts
                WHERE alert_id = ?
                """,
                (alert_id,),
            ).fetchone()
            if alert_row is None:
                raise AlertNotFoundError(alert_id)

            customer_row = conn.execute(
                """
                SELECT expected_monthly_volume, expected_monthly_txns
                FROM customers
                WHERE customer_id = ?
                """,
                (alert_row["customer_id"],),
            ).fetchone()

            triggered_dt = _parse_iso_utc(alert_row["triggered_at"])
            window_start_iso = _format_iso_utc(
                triggered_dt - timedelta(days=int(alert_row["lookback_days"]))
            )
            triggered_iso = _format_iso_utc(triggered_dt)

            holistic_rows = conn.execute(
                """
                SELECT txn_id, customer_id, counterparty_id, counterparty_name,
                       direction, amount, channel, country_code, txn_timestamp,
                       property_cash_txn, property_highrisk_country_txn,
                       property_extremerisk_country_txn, property_structured_txn,
                       property_wire_txn, property_international_txn,
                       property_credit_txn, property_debit_txn
                FROM transactions
                WHERE customer_id = ?
                  AND txn_timestamp >= ?
                  AND txn_timestamp <= ?
                ORDER BY txn_timestamp ASC, txn_id ASC
                """,
                (alert_row["customer_id"], window_start_iso, triggered_iso),
            ).fetchall()

            mapped_rows = conn.execute(
                """
                SELECT txn_id
                FROM alert_transaction_mapping
                WHERE alert_id = ?
                """,
                (alert_id,),
            ).fetchall()

        mapped_txn_ids = {r["txn_id"] for r in mapped_rows}

        total_amount = Decimal("0")
        alerted_amount = Decimal("0")
        inbound_amount = Decimal("0")
        outbound_amount = Decimal("0")
        max_txn_amount = Decimal("0")

        alerted_txn_count = 0
        flag_counts: dict[str, int] = defaultdict(int)
        channel_counts: Counter[str] = Counter()
        country_counts: Counter[str] = Counter()
        distinct_counterparties: set[str] = set()
        evidence_refs: list[dict[str, Any]] = []

        for r in holistic_rows:
            amount = Decimal(str(r["amount"]))
            total_amount += amount
            if amount > max_txn_amount:
                max_txn_amount = amount
            if r["direction"] == "INBOUND":
                inbound_amount += amount
            else:
                outbound_amount += amount

            if r["txn_id"] in mapped_txn_ids:
                alerted_txn_count += 1
                alerted_amount += amount
                evidence_refs.append(
                    {
                        "source_table": "alert_transaction_mapping",
                        "record_id": f"{alert_id}:{r['txn_id']}",
                        "timestamp": r["txn_timestamp"],
                    }
                )

            evidence_refs.append(
                {
                    "source_table": "transactions",
                    "record_id": r["txn_id"],
                    "timestamp": r["txn_timestamp"],
                }
            )

            channel_counts[r["channel"]] += 1
            country_counts[r["country_code"]] += 1
            distinct_counterparties.add(r["counterparty_name"])

            for col in (
                "property_structured_txn",
                "property_cash_txn",
                "property_highrisk_country_txn",
                "property_extremerisk_country_txn",
                "property_wire_txn",
                "property_international_txn",
                "property_credit_txn",
                "property_debit_txn",
            ):
                if r[col] == "true":
                    flag_counts[col] += 1

        txn_count = len(holistic_rows)
        avg_txn_amount = _safe_ratio(total_amount, txn_count) if txn_count > 0 else 0.0

        expected_vol = float(customer_row["expected_monthly_volume"]) if customer_row else 0.0
        expected_txns = int(customer_row["expected_monthly_txns"]) if customer_row else 0

        return {
            "alert_id": alert_id,
            "customer_id": alert_row["customer_id"],
            "window_start": window_start_iso,
            "window_end": triggered_iso,
            "txn_count": txn_count,
            "alerted_txn_count": alerted_txn_count,
            "total_amount": _round_half_up(total_amount, 2),
            "alerted_amount": _round_half_up(alerted_amount, 2),
            "inbound_amount": _round_half_up(inbound_amount, 2),
            "outbound_amount": _round_half_up(outbound_amount, 2),
            "avg_txn_amount": avg_txn_amount,
            "max_txn_amount": _round_half_up(max_txn_amount, 2),
            "volume_vs_expected_ratio": _safe_ratio(total_amount, expected_vol),
            "txn_count_vs_expected_ratio": _safe_ratio(txn_count, expected_txns),
            "near_threshold_txn_count": flag_counts["property_structured_txn"],
            "cash_txn_count": flag_counts["property_cash_txn"],
            "highrisk_country_txn_count": flag_counts["property_highrisk_country_txn"],
            "extremerisk_country_txn_count": flag_counts["property_extremerisk_country_txn"],
            "wire_txn_count": flag_counts["property_wire_txn"],
            "international_txn_count": flag_counts["property_international_txn"],
            "credit_txn_count": flag_counts["property_credit_txn"],
            "debit_txn_count": flag_counts["property_debit_txn"],
            "channel_breakdown": dict(sorted(channel_counts.items())),
            "country_breakdown": dict(sorted(country_counts.items())),
            "distinct_counterparty_count": len(distinct_counterparties),
            "evidence_refs": evidence_refs,
        }

    def screen_negative_media(self, entity_names: list[str]) -> dict[str, Any]:
        """Screen distinct entity names (case-insensitive exact match) against negative_media."""
        cleaned_entities: list[str] = []
        seen_lower: set[str] = set()
        for name in entity_names:
            stripped = name.strip()
            if stripped and stripped.lower() not in seen_lower:
                seen_lower.add(stripped.lower())
                cleaned_entities.append(stripped)

        if not cleaned_entities:
            return {
                "screened_entities": [],
                "matched_articles": [],
                "matched_article_ids": [],
                "typologies_detected": [],
                "evidence_refs": [],
            }

        placeholders = ", ".join("?" for _ in cleaned_entities)
        lower_params = [name.lower() for name in cleaned_entities]

        with open_readonly_connection(self.db_path) as conn:
            rows = conn.execute(
                f"""
                SELECT article_id, entity_name, entity_details, headline, typology,
                       source_name, published_at, ingested_at, entity_risk_profile, URL
                FROM negative_media
                WHERE LOWER(entity_name) IN ({placeholders})
                ORDER BY published_at DESC, article_id ASC
                """,
                lower_params,
            ).fetchall()

        matched_articles = [
            {
                "article_id": r["article_id"],
                "entity_name": r["entity_name"],
                "entity_details": r["entity_details"],
                "headline": r["headline"],
                "typology": r["typology"],
                "source_name": r["source_name"],
                "published_at": r["published_at"],
                "ingested_at": r["ingested_at"],
                "entity_risk_profile": r["entity_risk_profile"],
                "URL": r["URL"],
            }
            for r in rows
        ]
        typologies: list[str] = []
        for art in matched_articles:
            if art["typology"] != "NONE" and art["typology"] not in typologies:
                typologies.append(art["typology"])

        evidence_refs = [
            {
                "source_table": "negative_media",
                "record_id": art["article_id"],
                "timestamp": art["published_at"],
            }
            for art in matched_articles
        ]

        return {
            "screened_entities": cleaned_entities,
            "matched_articles": matched_articles,
            "matched_article_ids": [art["article_id"] for art in matched_articles],
            "typologies_detected": typologies,
            "evidence_refs": evidence_refs,
        }

    def as_adk_callables(self) -> dict[str, Callable[..., dict[str, Any]]]:
        """Return plain function closures suitable for Google ADK 2.0 tool registration."""
        toolbox = self

        def get_alert_context(alert_id: str) -> dict[str, Any]:
            """Read-only lookup of TMS alert rule metadata and deterministic threshold breach ratio."""
            return toolbox.get_alert_context(alert_id)

        def get_customer_profile(customer_id: str) -> dict[str, Any]:
            """Read-only lookup of customer KYC risk rating and declared monthly baseline."""
            return toolbox.get_customer_profile(customer_id)

        def get_customer_smr_history(customer_id: str) -> dict[str, Any]:
            """Read-only lookup of historical Suspicious Matter Reports (SMRs) for a customer."""
            return toolbox.get_customer_smr_history(customer_id)

        def get_alert_counterparties(alert_id: str) -> dict[str, Any]:
            """Read-only lookup of mapped and unmapped payment counterparties linked to an alert."""
            return toolbox.get_alert_counterparties(alert_id)

        def compute_transaction_profile(alert_id: str) -> dict[str, Any]:
            """Compute deterministic holistic and alerted transaction metrics and property flag counts."""
            return toolbox.compute_transaction_profile(alert_id)

        def screen_negative_media(entity_names: list[str]) -> dict[str, Any]:
            """Read-only exact-match screening of entity names against negative_media records."""
            return toolbox.screen_negative_media(entity_names)

        return {
            "get_alert_context": get_alert_context,
            "get_customer_profile": get_customer_profile,
            "get_customer_smr_history": get_customer_smr_history,
            "get_alert_counterparties": get_alert_counterparties,
            "compute_transaction_profile": compute_transaction_profile,
            "screen_negative_media": screen_negative_media,
        }
