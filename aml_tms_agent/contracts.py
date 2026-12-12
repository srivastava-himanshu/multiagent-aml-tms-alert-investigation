"""Pydantic v2 data contracts enforcing GR-01 through GR-04."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator


class AdvisorySignal(StrEnum):
    """Bounded advisory triage signals (GR-01: never final dispositions)."""

    HIGH_PRIORITY_REVIEW = "HIGH_PRIORITY_REVIEW"
    STANDARD_REVIEW = "STANDARD_REVIEW"
    INSUFFICIENT_DATA_ESCALATE = "INSUFFICIENT_DATA_ESCALATE"


class DataQualityStatus(StrEnum):
    """Data completeness and reliability status emitted by each sub-agent."""

    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    UNAVAILABLE = "UNAVAILABLE"
    STALE = "STALE"


_FORBIDDEN_ACTION_KEYS = frozenset(
    {
        "auto_closed",
        "smr_filed",
        "account_blocked",
        "close_alert",
        "file_smr",
        "block_account",
        "exit_customer",
    }
)


class StrictModel(BaseModel):
    """Base contract model forbidding undeclared/autonomous action fields (GR-01)."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class NestedRecordModel(StrictModel):
    """Nested record model that strips null LLM noise keys while preserving GR-01."""

    @model_validator(mode="before")
    @classmethod
    def _strip_null_llm_noise(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        allowed = set(cls.model_fields.keys())
        for field_info in cls.model_fields.values():
            if field_info.alias:
                allowed.add(field_info.alias)
            if isinstance(field_info.validation_alias, AliasChoices):
                allowed.update(
                    choice
                    for choice in field_info.validation_alias.choices
                    if isinstance(choice, str)
                )
        return {
            key: value
            for key, value in data.items()
            if key in allowed or value is not None or key.lower() in _FORBIDDEN_ACTION_KEYS
        }


class EvidenceRef(NestedRecordModel):
    """Provenance pointer to an underlying SQLite record (GR-04)."""

    source_table: str = Field(
        description=(
            "Source SQLite table (alerts, customers, transactions, "
            "alert_transaction_mapping, smr, negative_media)."
        )
    )
    record_id: str = Field(description="Primary key or composite key of the cited record.")
    timestamp: str | None = Field(
        default=None, description="ISO-8601 UTC timestamp of the underlying record, if available."
    )


class SubAgentBaseOutput(StrictModel):
    """Common fields emitted by all investigative sub-agents."""

    agent_name: str
    data_quality: DataQualityStatus
    warnings: list[str] = Field(default_factory=list)
    evidence_refs: list[EvidenceRef] = Field(default_factory=list)
    summary: str


class AutoAlertOutput(SubAgentBaseOutput):
    """Output contract stored in session state by auto_alert_agent."""

    alert_id: str
    customer_id: str
    rule_id: str
    rule_name: str
    triggered_at: str
    lookback_days: int = Field(ge=1)
    threshold_amount: float = Field(gt=0)
    observed_amount: float = Field(ge=0)
    threshold_breach_ratio: float = Field(ge=0)
    alert_status: str


class SmrRecord(NestedRecordModel):
    """Historical Suspicious Matter Report (SMR) linked to a customer."""

    smr_id: str
    customer_id: str
    alert_id: str | None = None
    smr_date: str


class CounterpartySummary(NestedRecordModel):
    """Aggregated payment counterparty activity associated with an alert."""

    counterparty_id: str | None = None
    counterparty_name: str
    txn_count: int = Field(ge=1)
    total_amount: float = Field(ge=0)
    countries: list[str] = Field(default_factory=list)


class CustomerInvestigationOutput(SubAgentBaseOutput):
    """Output contract stored in session state by customer_investigation_agent."""

    customer_id: str
    display_name: str
    segment: str
    kyc_risk_rating: str
    expected_monthly_volume: float = Field(ge=0)
    expected_monthly_txns: int = Field(ge=0)
    prior_smr_count: int = Field(ge=0)
    prior_smr_ids: list[str] = Field(default_factory=list)
    prior_smr_records: list[SmrRecord] = Field(default_factory=list)
    mapped_counterparties: list[CounterpartySummary] = Field(default_factory=list)
    unmapped_counterparties: list[str] = Field(default_factory=list)


class TransactionProfileOutput(SubAgentBaseOutput):
    """Output contract stored in session state by transaction_profiler_agent (GR-03)."""

    txn_count: int = Field(ge=0)
    alerted_txn_count: int = Field(ge=0)
    total_amount: float = Field(ge=0)
    alerted_amount: float = Field(ge=0)
    inbound_amount: float = Field(ge=0)
    outbound_amount: float = Field(ge=0)
    avg_txn_amount: float = Field(ge=0)
    max_txn_amount: float = Field(ge=0)
    volume_vs_expected_ratio: float = Field(ge=0)
    txn_count_vs_expected_ratio: float = Field(ge=0)
    near_threshold_txn_count: int = Field(ge=0)
    cash_txn_count: int = Field(ge=0)
    highrisk_country_txn_count: int = Field(ge=0)
    extremerisk_country_txn_count: int = Field(ge=0)
    wire_txn_count: int = Field(ge=0)
    international_txn_count: int = Field(ge=0)
    credit_txn_count: int = Field(ge=0)
    debit_txn_count: int = Field(ge=0)
    channel_breakdown: dict[str, int] = Field(default_factory=dict)
    country_breakdown: dict[str, int] = Field(default_factory=dict)
    distinct_counterparty_count: int = Field(ge=0)


class NegativeMediaHit(NestedRecordModel):
    """Matched adverse media record from negative_media."""

    article_id: str
    entity_name: str
    entity_details: str
    headline: str
    typology: str
    source_name: str
    published_at: str
    ingested_at: str
    entity_risk_profile: str
    url: str = Field(validation_alias=AliasChoices("url", "URL"))


class NegativeMediaOutput(SubAgentBaseOutput):
    """Output contract stored in session state by negative_media_agent."""

    screened_entities: list[str] = Field(default_factory=list)
    matched_articles: list[NegativeMediaHit] = Field(default_factory=list)
    matched_article_ids: list[str] = Field(default_factory=list)
    typologies_detected: list[str] = Field(default_factory=list)


class AuditStep(StrictModel):
    """Execution audit entry for one sub-agent run (GR-04)."""

    agent_name: str
    status: Literal["SUCCESS", "ERROR"]
    started_at: str
    completed_at: str
    duration_ms: int = Field(ge=0)
    evidence_refs: list[EvidenceRef] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class InvestigationDossier(StrictModel):
    """Auditable, advisory-only investigation dossier for L1/L2 human review (GR-01, GR-04)."""

    dossier_id: str
    alert_id: str
    customer_id: str
    generated_at: str
    disposition_authority: Literal["HUMAN_REQUIRED"] = "HUMAN_REQUIRED"
    advisory_signal: AdvisorySignal
    auto_alert: AutoAlertOutput
    customer_investigation: CustomerInvestigationOutput
    transaction_profile: TransactionProfileOutput
    negative_media: NegativeMediaOutput
    warnings: list[str] = Field(default_factory=list)
    executive_summary: str
    audit_trail: list[AuditStep] = Field(default_factory=list)
