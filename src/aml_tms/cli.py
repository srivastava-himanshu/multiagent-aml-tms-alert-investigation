"""CLI entry point for the AML TMS multi-agent investigation prototype."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from aml_tms.config import DEFAULT_DB_PATH, DEFAULT_GEMINI_MODEL, InvestigationConfig
from aml_tms.contracts import ExecutionMode, InvestigationDossier
from aml_tms.coordinator import InvestigationCoordinator
from aml_tms.database import init_and_seed_database
from aml_tms.exceptions import AlertNotFoundError, InvestigationError


def format_readable_summary(dossier: InvestigationDossier) -> str:
    """Render a concise, human-readable L1/L2 Financial Crime Investigator summary."""
    aa = dossier.auto_alert
    ci = dossier.customer_investigation
    tp = dossier.transaction_profile
    nm = dossier.negative_media

    lines = [
        "=" * 78,
        f"AML TMS INVESTIGATION DOSSIER  |  {dossier.dossier_id}",
        "=" * 78,
        f"Alert ID              : {dossier.alert_id} ({aa.rule_id} - {aa.rule_name})",
        f"Customer              : {ci.display_name} ({ci.customer_id} | {ci.segment} | KYC: {ci.kyc_risk_rating})",
        f"Execution Mode        : {dossier.execution_mode.value}",
        f"Generated At (UTC)    : {dossier.generated_at}",
        f"Advisory Signal       : {dossier.advisory_signal.value}",
        f"Disposition Authority : {dossier.disposition_authority} (Advisory only - human decision required)",
        "-" * 78,
        "1. EXECUTIVE SUMMARY",
        f"   {dossier.executive_summary}",
        "",
        "2. ALERT & THRESHOLD CONTEXT (auto_alert_agent)",
        f"   Data Quality : {aa.data_quality.value}",
        f"   Window       : {aa.lookback_days} days ending {aa.triggered_at}",
        f"   Observed/Thr : AUD {aa.observed_amount:,.2f} / AUD {aa.threshold_amount:,.2f} ({aa.threshold_breach_ratio:.2f}x)",
        "",
        "3. CUSTOMER, COUNTERPARTIES & PRIOR SMRs (customer_investigation_agent)",
        f"   Data Quality : {ci.data_quality.value}",
        f"   Baseline     : AUD {ci.expected_monthly_volume:,.2f}/mo ({ci.expected_monthly_txns} txns/mo)",
        f"   Prior SMRs   : {ci.prior_smr_count} ({', '.join(ci.prior_smr_ids) or 'None'})",
        f"   Mapped CPs   : {', '.join(f'{c.counterparty_name} [{c.counterparty_id}]' for c in ci.mapped_counterparties) or 'None'}",
        f"   Unmapped CPs : {', '.join(ci.unmapped_counterparties) or 'None'}",
        "",
        "4. DETERMINISTIC TRANSACTION PROFILE (transaction_profiler_agent)",
        f"   Data Quality : {tp.data_quality.value}",
        f"   Holistic     : {tp.txn_count} txn(s), AUD {tp.total_amount:,.2f} ({tp.volume_vs_expected_ratio:.2f}x expected monthly vol)",
        f"   Alert-Mapped : {tp.alerted_txn_count} txn(s), AUD {tp.alerted_amount:,.2f}",
        (
            f"   Risk Flags   : structured={tp.near_threshold_txn_count}, wire={tp.wire_txn_count}, "
            f"intl={tp.international_txn_count}, highrisk_ctry={tp.highrisk_country_txn_count}, "
            f"extremerisk_ctry={tp.extremerisk_country_txn_count}, cash={tp.cash_txn_count}"
        ),
        "",
        "5. NEGATIVE MEDIA SCREENING (negative_media_agent)",
        f"   Data Quality : {nm.data_quality.value}",
        f"   Screened     : {', '.join(nm.screened_entities) or 'None'}",
        f"   Matches      : {', '.join(nm.matched_article_ids) or 'None'}",
        f"   Typologies   : {', '.join(nm.typologies_detected) or 'None'}",
    ]
    for art in nm.matched_articles:
        lines.append(
            f"   - [{art.article_id}] {art.entity_name} ({art.typology}): {art.headline} | {art.url}"
        )

    lines.append("")
    lines.append("6. WARNINGS & DATA QUALITY CAVEATS")
    if dossier.warnings:
        for warn in dossier.warnings:
            lines.append(f"   ! {warn}")
    else:
        lines.append("   None")

    lines.append("")
    lines.append("7. AUDIT TRAIL")
    for step in dossier.audit_trail:
        lines.append(
            f"   - {step.agent_name:<30} | {step.status:<7} | {step.duration_ms:>4} ms | "
            f"{len(step.evidence_refs)} evidence ref(s)"
        )
    lines.append("=" * 78)
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aml-investigate",
        description=(
            "Run a bounded, human-in-the-loop multi-agent AML TMS alert investigation "
            "(Google ADK 2.0 + Gemini Flash or deterministic offline mode)."
        ),
    )
    parser.add_argument(
        "--alert-id",
        required=True,
        help="Target TMS alert ID to investigate (e.g., ALT-1001, ALT-1002, ALT-1003).",
    )
    parser.add_argument(
        "--mode",
        choices=[m.value for m in ExecutionMode],
        default=ExecutionMode.OFFLINE.value,
        help="Execution mode: 'offline' (zero-credential fallback) or 'adk-gemini' (live ADK 2.0 + Gemini Flash).",
    )
    parser.add_argument(
        "--model",
        default=None,
        help=f"Gemini model ID for adk-gemini mode (default: $GEMINI_MODEL or '{DEFAULT_GEMINI_MODEL}').",
    )
    parser.add_argument(
        "--db",
        default=str(DEFAULT_DB_PATH),
        help=f"Path to SQLite database file (default: {DEFAULT_DB_PATH}). Auto-seeded if missing.",
    )
    parser.add_argument(
        "--reseed",
        action="store_true",
        help="Reset and re-seed the SQLite database with deterministic synthetic demo data before running.",
    )
    parser.add_argument(
        "--format",
        choices=["both", "summary", "json"],
        default="both",
        help="Output format printed to stdout (default: both).",
    )
    parser.add_argument(
        "--json-out",
        default=None,
        help="Optional file path to write the structured InvestigationDossier JSON.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    db_path = Path(args.db)
    if args.reseed or not db_path.exists():
        init_and_seed_database(db_path, reset=True)

    config = InvestigationConfig.from_env(
        db_path=db_path,
        execution_mode=args.mode,
        gemini_model=args.model,
    )
    coordinator = InvestigationCoordinator(config)

    try:
        dossier = coordinator.investigate(args.alert_id)
    except AlertNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except InvestigationError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    json_payload = dossier.model_dump_json(indent=2)

    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json_payload, encoding="utf-8")

    if args.format in ("summary", "both"):
        print(format_readable_summary(dossier))
    if args.format == "both":
        print("\nSTRUCTURED JSON DOSSIER:")
    if args.format in ("json", "both"):
        print(json_payload)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
