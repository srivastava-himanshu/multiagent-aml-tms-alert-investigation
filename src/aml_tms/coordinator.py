"""Deterministic coordinator orchestrating the four AML TMS investigation sub-agents."""

from __future__ import annotations

import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, TypeVar

from google.adk.agents import LlmAgent
from pydantic import BaseModel

from aml_tms.agents import AgentBundle, build_sub_agents, run_adk_agent
from aml_tms.config import InvestigationConfig
from aml_tms.contracts import (
    AdvisorySignal,
    AuditStep,
    AutoAlertOutput,
    CounterpartySummary,
    CustomerInvestigationOutput,
    DataQualityStatus,
    EvidenceRef,
    ExecutionMode,
    InvestigationDossier,
    NegativeMediaHit,
    NegativeMediaOutput,
    SmrRecord,
    SubAgentBaseOutput,
    TransactionProfileOutput,
)
from aml_tms.tools import ReadOnlyToolbox

TModel = TypeVar("TModel", bound=BaseModel)
AdkRunnerFn = Callable[[LlmAgent, str, type[TModel]], TModel]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dedupe_preserve_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def derive_advisory_signal(
    auto_alert: AutoAlertOutput,
    customer_investigation: CustomerInvestigationOutput,
    transaction_profile: TransactionProfileOutput,
    negative_media: NegativeMediaOutput,
) -> AdvisorySignal:
    """Derive the bounded advisory signal deterministically (specs/03_agent_contracts.md §4)."""
    incomplete_statuses = {
        DataQualityStatus.PARTIAL,
        DataQualityStatus.UNAVAILABLE,
        DataQualityStatus.STALE,
    }
    if any(
        sub.data_quality in incomplete_statuses
        for sub in (auto_alert, customer_investigation, transaction_profile, negative_media)
    ):
        return AdvisorySignal.INSUFFICIENT_DATA_ESCALATE

    high_risk_triggers = (
        customer_investigation.prior_smr_count > 0
        or bool(negative_media.typologies_detected)
        or transaction_profile.near_threshold_txn_count >= 3
        or transaction_profile.extremerisk_country_txn_count > 0
        or (
            transaction_profile.highrisk_country_txn_count > 0
            and auto_alert.threshold_breach_ratio >= 1.5
        )
    )
    if high_risk_triggers:
        return AdvisorySignal.HIGH_PRIORITY_REVIEW

    return AdvisorySignal.STANDARD_REVIEW


def _build_executive_summary(
    advisory_signal: AdvisorySignal,
    auto_alert: AutoAlertOutput,
    customer_investigation: CustomerInvestigationOutput,
    transaction_profile: TransactionProfileOutput,
    negative_media: NegativeMediaOutput,
    warnings: list[str],
) -> str:
    """Synthesise a concise, non-dispositional executive summary for L1/L2 investigators."""
    parts = [
        (
            f"Advisory Signal: {advisory_signal.value} (Human review required). "
            f"Alert {auto_alert.alert_id} ({auto_alert.rule_id}: {auto_alert.rule_name}) "
            f"triggered for {customer_investigation.display_name} ({customer_investigation.customer_id}, "
            f"{customer_investigation.segment}, {customer_investigation.kyc_risk_rating} KYC risk) "
            f"with observed activity AUD {auto_alert.observed_amount:,.2f} vs. threshold "
            f"AUD {auto_alert.threshold_amount:,.2f} ({auto_alert.threshold_breach_ratio:.2f}x)."
        ),
        (
            f"Holistic {auto_alert.lookback_days}-day profile covers {transaction_profile.txn_count} "
            f"transaction(s) ({transaction_profile.alerted_txn_count} mapped to alert) totalling "
            f"AUD {transaction_profile.total_amount:,.2f} "
            f"({transaction_profile.volume_vs_expected_ratio:.2f}x expected monthly volume), "
            f"including {transaction_profile.near_threshold_txn_count} structured, "
            f"{transaction_profile.wire_txn_count} wire, and "
            f"{transaction_profile.highrisk_country_txn_count} high-risk jurisdiction transaction(s)."
        ),
        (
            f"Customer history shows {customer_investigation.prior_smr_count} prior SMR(s) "
            f"({', '.join(customer_investigation.prior_smr_ids) or 'none'}) and "
            f"{len(negative_media.matched_article_ids)} adverse media hit(s) "
            f"({', '.join(negative_media.typologies_detected) or 'none'})."
        ),
    ]
    if warnings:
        parts.append(f"Data-quality caveats ({len(warnings)}): " + "; ".join(warnings))
    return " ".join(parts)


class InvestigationCoordinator:
    """Deterministic orchestrator running all four sub-agents in `offline` or `adk-gemini` mode."""

    def __init__(
        self,
        config: InvestigationConfig,
        *,
        adk_runner_fn: AdkRunnerFn[Any] | None = None,
    ) -> None:
        self.config = config
        self.toolbox = ReadOnlyToolbox(config.db_path)
        self._adk_runner_fn = adk_runner_fn
        self._agents: AgentBundle | None = None

    def get_adk_agents(self) -> AgentBundle:
        """Build (and cache) the four Google ADK 2.0 LlmAgent instances."""
        if self._agents is None:
            self._agents = build_sub_agents(
                self.toolbox,
                model=self.config.gemini_model,
            )
        return self._agents

    def _invoke_adk(
        self,
        agent: LlmAgent,
        prompt: str,
        output_model: type[TModel],
    ) -> TModel:
        if self._adk_runner_fn is not None:
            result = self._adk_runner_fn(agent, prompt, output_model)
            return result if isinstance(result, output_model) else output_model.model_validate(result)
        return run_adk_agent(agent, prompt, output_model, app_name=self.config.app_name)

    def _record_step(
        self,
        agent_name: str,
        fn: Callable[[], TModel],
    ) -> tuple[TModel, AuditStep]:
        started_at = _utc_now_iso()
        t0 = time.perf_counter()
        output = fn()
        duration_ms = max(0, int((time.perf_counter() - t0) * 1000))
        completed_at = _utc_now_iso()

        assert isinstance(output, SubAgentBaseOutput)
        audit_step = AuditStep(
            agent_name=agent_name,
            execution_mode=self.config.execution_mode,
            status="SUCCESS",
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=duration_ms,
            evidence_refs=list(output.evidence_refs),
            warnings=list(output.warnings),
        )
        return output, audit_step

    # ------------------------------------------------------------------
    # Offline deterministic sub-agent executors (using exact same tools)
    # ------------------------------------------------------------------

    def _run_auto_alert_offline(self, alert_id: str) -> AutoAlertOutput:
        ctx = self.toolbox.get_alert_context(alert_id)
        summary = (
            f"Alert {ctx['alert_id']} triggered rule {ctx['rule_id']} ({ctx['rule_name']}) "
            f"with observed amount AUD {ctx['observed_amount']:,.2f} against threshold "
            f"AUD {ctx['threshold_amount']:,.2f} ({ctx['threshold_breach_ratio']:.2f}x breach ratio) "
            f"over a {ctx['lookback_days']}-day lookback window."
        )
        return AutoAlertOutput(
            agent_name="auto_alert_agent",
            data_quality=DataQualityStatus.COMPLETE,
            warnings=[],
            evidence_refs=[EvidenceRef.model_validate(ref) for ref in ctx["evidence_refs"]],
            summary=summary,
            alert_id=ctx["alert_id"],
            customer_id=ctx["customer_id"],
            rule_id=ctx["rule_id"],
            rule_name=ctx["rule_name"],
            triggered_at=ctx["triggered_at"],
            lookback_days=ctx["lookback_days"],
            threshold_amount=ctx["threshold_amount"],
            observed_amount=ctx["observed_amount"],
            threshold_breach_ratio=ctx["threshold_breach_ratio"],
            alert_status=ctx["alert_status"],
        )

    def _run_customer_investigation_offline(
        self, alert_id: str, customer_id: str
    ) -> CustomerInvestigationOutput:
        profile = self.toolbox.get_customer_profile(customer_id)
        smr_data = self.toolbox.get_customer_smr_history(customer_id)
        cp_data = self.toolbox.get_alert_counterparties(alert_id)

        warnings: list[str] = []
        if not profile["found"]:
            data_quality = DataQualityStatus.UNAVAILABLE
            warnings.append(f"Customer profile '{customer_id}' is unavailable in customers table.")
        elif cp_data["unmapped_counterparties"]:
            data_quality = DataQualityStatus.PARTIAL
            for name in cp_data["unmapped_counterparties"]:
                warnings.append(
                    f"Unmapped counterparty (counterparty_id IS NULL) on alerted payment: '{name}'."
                )
        else:
            data_quality = DataQualityStatus.COMPLETE

        evidence_refs = [
            EvidenceRef.model_validate(ref)
            for ref in (
                profile["evidence_refs"] + smr_data["evidence_refs"] + cp_data["evidence_refs"]
            )
        ]

        display_name = profile.get("display_name", "UNKNOWN")
        segment = profile.get("segment", "UNKNOWN")
        kyc_risk = profile.get("kyc_risk_rating", "UNKNOWN")
        expected_vol = float(profile.get("expected_monthly_volume", 0.0))
        expected_txns = int(profile.get("expected_monthly_txns", 0))

        summary = (
            f"Customer {display_name} ({customer_id}, {segment}, {kyc_risk} KYC risk) has "
            f"{smr_data['prior_smr_count']} prior SMR filing(s) "
            f"({', '.join(smr_data['prior_smr_ids']) or 'none'}), "
            f"{len(cp_data['mapped_counterparties'])} mapped counterparty entity/entities, and "
            f"{len(cp_data['unmapped_counterparties'])} unmapped counterparty beneficiary/beneficiaries."
        )

        return CustomerInvestigationOutput(
            agent_name="customer_investigation_agent",
            data_quality=data_quality,
            warnings=warnings,
            evidence_refs=evidence_refs,
            summary=summary,
            customer_id=customer_id,
            display_name=display_name,
            segment=segment,
            kyc_risk_rating=kyc_risk,
            expected_monthly_volume=expected_vol,
            expected_monthly_txns=expected_txns,
            prior_smr_count=smr_data["prior_smr_count"],
            prior_smr_ids=smr_data["prior_smr_ids"],
            prior_smr_records=[SmrRecord.model_validate(r) for r in smr_data["prior_smr_records"]],
            mapped_counterparties=[
                CounterpartySummary.model_validate(c) for c in cp_data["mapped_counterparties"]
            ],
            unmapped_counterparties=cp_data["unmapped_counterparties"],
        )

    def _run_transaction_profiler_offline(self, alert_id: str) -> TransactionProfileOutput:
        prof = self.toolbox.compute_transaction_profile(alert_id)
        warnings: list[str] = []
        if prof["txn_count"] == 0:
            data_quality = DataQualityStatus.UNAVAILABLE
            warnings.append(f"No customer transactions found in lookback window for {alert_id}.")
        else:
            data_quality = DataQualityStatus.COMPLETE

        summary = (
            f"Profiled {prof['txn_count']} holistic customer transaction(s) "
            f"({prof['alerted_txn_count']} linked to alert {alert_id}) totalling "
            f"AUD {prof['total_amount']:,.2f} ({prof['volume_vs_expected_ratio']:.2f}x expected "
            f"monthly volume). Flags: {prof['near_threshold_txn_count']} structured, "
            f"{prof['wire_txn_count']} wire, {prof['international_txn_count']} international, "
            f"{prof['highrisk_country_txn_count']} high-risk country, "
            f"{prof['extremerisk_country_txn_count']} extreme-risk country."
        )

        return TransactionProfileOutput(
            agent_name="transaction_profiler_agent",
            data_quality=data_quality,
            warnings=warnings,
            evidence_refs=[EvidenceRef.model_validate(ref) for ref in prof["evidence_refs"]],
            summary=summary,
            txn_count=prof["txn_count"],
            alerted_txn_count=prof["alerted_txn_count"],
            total_amount=prof["total_amount"],
            alerted_amount=prof["alerted_amount"],
            inbound_amount=prof["inbound_amount"],
            outbound_amount=prof["outbound_amount"],
            avg_txn_amount=prof["avg_txn_amount"],
            max_txn_amount=prof["max_txn_amount"],
            volume_vs_expected_ratio=prof["volume_vs_expected_ratio"],
            txn_count_vs_expected_ratio=prof["txn_count_vs_expected_ratio"],
            near_threshold_txn_count=prof["near_threshold_txn_count"],
            cash_txn_count=prof["cash_txn_count"],
            highrisk_country_txn_count=prof["highrisk_country_txn_count"],
            extremerisk_country_txn_count=prof["extremerisk_country_txn_count"],
            wire_txn_count=prof["wire_txn_count"],
            international_txn_count=prof["international_txn_count"],
            credit_txn_count=prof["credit_txn_count"],
            debit_txn_count=prof["debit_txn_count"],
            channel_breakdown=prof["channel_breakdown"],
            country_breakdown=prof["country_breakdown"],
            distinct_counterparty_count=prof["distinct_counterparty_count"],
        )

    def _run_negative_media_offline(
        self,
        entity_names: list[str],
        unmapped_counterparties: list[str],
    ) -> NegativeMediaOutput:
        screen = self.toolbox.screen_negative_media(entity_names)
        warnings: list[str] = []
        if unmapped_counterparties:
            data_quality = DataQualityStatus.PARTIAL
            warnings.append(
                "Adverse media screening relied on raw payment instruction names for unmapped "
                f"counterparties ({', '.join(unmapped_counterparties)}); entity resolution is incomplete."
            )
        else:
            data_quality = DataQualityStatus.COMPLETE

        if screen["matched_articles"]:
            summary = (
                f"Screened {len(screen['screened_entities'])} entity name(s) and found "
                f"{len(screen['matched_articles'])} adverse media match(es): "
                f"{', '.join(screen['matched_article_ids'])} "
                f"(typologies: {', '.join(screen['typologies_detected']) or 'NONE'})."
            )
        else:
            summary = (
                f"Screened {len(screen['screened_entities'])} entity name(s) against "
                "negative_media with zero matches."
            )

        return NegativeMediaOutput(
            agent_name="negative_media_agent",
            data_quality=data_quality,
            warnings=warnings,
            evidence_refs=[EvidenceRef.model_validate(ref) for ref in screen["evidence_refs"]],
            summary=summary,
            screened_entities=screen["screened_entities"],
            matched_articles=[
                NegativeMediaHit.model_validate(art) for art in screen["matched_articles"]
            ],
            matched_article_ids=screen["matched_article_ids"],
            typologies_detected=screen["typologies_detected"],
        )

    # ------------------------------------------------------------------
    # Main orchestration entry point
    # ------------------------------------------------------------------

    def investigate(self, alert_id: str) -> InvestigationDossier:
        """Run all four sub-agents for alert_id and assemble an auditable InvestigationDossier."""
        # Step 0: Validate alert exists upfront (raises AlertNotFoundError if unknown — AC-05)
        self.toolbox.get_alert_context(alert_id)

        audit_trail: list[AuditStep] = []

        if self.config.execution_mode == ExecutionMode.OFFLINE:
            auto_alert, step1 = self._record_step(
                "auto_alert_agent",
                lambda: self._run_auto_alert_offline(alert_id),
            )
            audit_trail.append(step1)

            customer_inv, step2 = self._record_step(
                "customer_investigation_agent",
                lambda: self._run_customer_investigation_offline(alert_id, auto_alert.customer_id),
            )
            audit_trail.append(step2)

            txn_profile, step3 = self._record_step(
                "transaction_profiler_agent",
                lambda: self._run_transaction_profiler_offline(alert_id),
            )
            audit_trail.append(step3)

            entities_to_screen = _dedupe_preserve_order(
                [customer_inv.display_name]
                + [cp.counterparty_name for cp in customer_inv.mapped_counterparties]
                + list(customer_inv.unmapped_counterparties)
            )
            neg_media, step4 = self._record_step(
                "negative_media_agent",
                lambda: self._run_negative_media_offline(
                    entities_to_screen, customer_inv.unmapped_counterparties
                ),
            )
            audit_trail.append(step4)
        else:
            agents = self.get_adk_agents()

            auto_alert, step1 = self._record_step(
                "auto_alert_agent",
                lambda: self._invoke_adk(
                    agents.auto_alert_agent,
                    f"Investigate AML TMS alert_id='{alert_id}' using get_alert_context.",
                    AutoAlertOutput,
                ),
            )
            audit_trail.append(step1)

            customer_inv, step2 = self._record_step(
                "customer_investigation_agent",
                lambda: self._invoke_adk(
                    agents.customer_investigation_agent,
                    (
                        f"Investigate customer_id='{auto_alert.customer_id}' for "
                        f"alert_id='{alert_id}' using get_customer_profile, "
                        "get_customer_smr_history, and get_alert_counterparties."
                    ),
                    CustomerInvestigationOutput,
                ),
            )
            audit_trail.append(step2)

            txn_profile, step3 = self._record_step(
                "transaction_profiler_agent",
                lambda: self._invoke_adk(
                    agents.transaction_profiler_agent,
                    f"Compute and summarise the transaction profile for alert_id='{alert_id}'.",
                    TransactionProfileOutput,
                ),
            )
            audit_trail.append(step3)

            entities_to_screen = _dedupe_preserve_order(
                [customer_inv.display_name]
                + [cp.counterparty_name for cp in customer_inv.mapped_counterparties]
                + list(customer_inv.unmapped_counterparties)
            )
            neg_media, step4 = self._record_step(
                "negative_media_agent",
                lambda: self._invoke_adk(
                    agents.negative_media_agent,
                    (
                        f"Screen entity_names={entities_to_screen!r} using screen_negative_media. "
                        f"Unmapped counterparties: {customer_inv.unmapped_counterparties!r}."
                    ),
                    NegativeMediaOutput,
                ),
            )
            audit_trail.append(step4)

        all_warnings = _dedupe_preserve_order(
            auto_alert.warnings
            + customer_inv.warnings
            + txn_profile.warnings
            + neg_media.warnings
        )
        advisory_signal = derive_advisory_signal(
            auto_alert, customer_inv, txn_profile, neg_media
        )
        executive_summary = _build_executive_summary(
            advisory_signal,
            auto_alert,
            customer_inv,
            txn_profile,
            neg_media,
            all_warnings,
        )

        return InvestigationDossier(
            dossier_id=f"DOS-{alert_id}-{uuid.uuid4().hex[:8].upper()}",
            alert_id=alert_id,
            customer_id=auto_alert.customer_id,
            execution_mode=self.config.execution_mode,
            generated_at=_utc_now_iso(),
            disposition_authority="HUMAN_REQUIRED",
            advisory_signal=advisory_signal,
            auto_alert=auto_alert,
            customer_investigation=customer_inv,
            transaction_profile=txn_profile,
            negative_media=neg_media,
            warnings=all_warnings,
            executive_summary=executive_summary,
            audit_trail=audit_trail,
        )
