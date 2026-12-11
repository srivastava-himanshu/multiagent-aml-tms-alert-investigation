# 03 — Multi-Agent Contracts, Session State & ADK 2.0 Workflow Specification

## 1. Shared Data Contracts (Pydantic v2)

All contract models inherit `StrictModel` (`ConfigDict(extra="forbid", populate_by_name=True)`) to prevent undeclared or autonomous action fields (`GR-01`).

Nested evidence/record models (`EvidenceRef`, `SmrRecord`, `CounterpartySummary`, `NegativeMediaHit`) inherit `NestedRecordModel(StrictModel)`, which strips unknown extra keys **only when their value is `None`** (defending against LLM-emitted null noise keys) while still strictly rejecting any non-`None` extra key and any forbidden autonomous action key (`auto_closed`, `smr_filed`, `account_blocked`, `close_alert`, `file_smr`, `block_account`, `exit_customer`) even if `None`.

### Enums & Shared Sub-Models
- `AdvisorySignal`: `"HIGH_PRIORITY_REVIEW" | "STANDARD_REVIEW" | "INSUFFICIENT_DATA_ESCALATE"`
- `DataQualityStatus`: `"COMPLETE" | "PARTIAL" | "UNAVAILABLE" | "STALE"`

```yaml
EvidenceRef(NestedRecordModel):
  source_table: str          # "alerts" | "customers" | "transactions" | "alert_transaction_mapping" | "smr" | "negative_media"
  record_id: str             # e.g., "ALT-1001", "CUST-001", "TXN-101", "ALT-1001:TXN-101", "SMR-001", "ART-901"
  timestamp: str | None      # ISO-8601 UTC timestamp of underlying record

SubAgentBaseOutput(StrictModel):
  agent_name: str
  data_quality: DataQualityStatus
  warnings: list[str]
  evidence_refs: list[EvidenceRef]
  summary: str
```

---

## 2. Independent Sub-Agent Specifications (`aml_tms_agent/sub_agents/`)

Each sub-agent is defined declaratively at module level using `from google.adk.agents import Agent` inside its own independent folder (`aml_tms_agent/sub_agents/<agent_name>/agent.py`), with `disallow_transfer_to_parent=True`, `disallow_transfer_to_peers=True`, and a retry-configured `Gemini` model (`build_gemini_model()`).

### 2.1 `auto_alert_agent` (`sub_agents/auto_alert_agent/agent.py`)
- **Role:** Collates triggered TMS alert metadata, rule parameters, and deterministic `threshold_breach_ratio` into session state.
- **Tool:** `collect_alert_details(alert_id: str, tool_context: ToolContext) -> dict`
  - Resets prior investigation session keys to isolate consecutive runs.
  - Queries `alerts` (read-only) and computes `threshold_breach_ratio` using `Decimal` `ROUND_HALF_UP`.
  - On missing alert: writes `alert_error` and returns `{"found": False, "alert_id": ..., "error": ...}`.
  - On match: validates `AutoAlertOutput` and writes `alert_id`, `customer_id`, `auto_alert`, and `audit_auto_alert` to `tool_context.state`.
- **ADK `output_key`:** `"auto_alert_summary"`
- **State Contract (`AutoAlertOutput`, inherits `SubAgentBaseOutput`):**
```yaml
AutoAlertOutput(SubAgentBaseOutput):
  alert_id: str
  customer_id: str
  rule_id: str
  rule_name: str
  triggered_at: str
  lookback_days: int
  threshold_amount: float
  observed_amount: float
  threshold_breach_ratio: float
  alert_status: str
```

### 2.2 `customer_investigation_agent` (`sub_agents/customer_investigation_agent/agent.py`)
- **Role:** Uses `customer_id` and `alert_id` from session state to retrieve the customer's KYC profile (`customers`), prior SMRs (`smr`), and alert-linked payment counterparties (`alert_transaction_mapping JOIN transactions`), flagging unmapped (`counterparty_id IS NULL`) beneficiaries.
- **Tool:** `investigate_alerted_customer(tool_context: ToolContext) -> dict`
  - Reads `alert_id`, `customer_id`, and `alert_error` from `tool_context.state`.
  - Short-circuits with `{"skipped": True, ...}` if `alert_error` is present.
  - Validates `CustomerInvestigationOutput`, writes `customer_investigation`, `screen_entities` (`[display_name, *distinct_counterparty_names]`), `unmapped_counterparties`, and `audit_customer_investigation` to `tool_context.state`.
- **ADK `output_key`:** `"customer_investigation_summary"`
- **Data Quality Rules:**
  - `COMPLETE`: Customer exists and all alert counterparties have a non-null `counterparty_id`.
  - `PARTIAL`: Customer exists, but one or more alerted payments have `counterparty_id IS NULL` (emit warning naming each unmapped counterparty).
  - `UNAVAILABLE`: Customer record is missing.
- **State Contract (`CustomerInvestigationOutput`, inherits `SubAgentBaseOutput`):**
```yaml
SmrRecord(NestedRecordModel):
  smr_id: str
  customer_id: str
  alert_id: str | None
  smr_date: str

CounterpartySummary(NestedRecordModel):
  counterparty_id: str | None
  counterparty_name: str
  txn_count: int
  total_amount: float
  countries: list[str]

CustomerInvestigationOutput(SubAgentBaseOutput):
  customer_id: str
  display_name: str
  segment: str
  kyc_risk_rating: str
  expected_monthly_volume: float
  expected_monthly_txns: int
  prior_smr_count: int
  prior_smr_ids: list[str]
  prior_smr_records: list[SmrRecord]
  mapped_counterparties: list[CounterpartySummary]
  unmapped_counterparties: list[str]
```

### 2.3 `transaction_profiler_agent` (`sub_agents/transaction_profiler_agent/agent.py`)
- **Role:** Profiles holistic customer activity across the alert's `lookback_days` window up to `triggered_at`, distinguishing alert-mapped transactions (`alert_transaction_mapping`) from unalerted baseline transactions and counting all 8 `property_*` boolean flags deterministically (`GR-03`).
- **Tool:** `profile_customer_transactions(tool_context: ToolContext) -> dict`
  - Reads `alert_id` and `alert_error` from `tool_context.state`.
  - Computes all sums, ratios (`Decimal` `ROUND_HALF_UP`), breakdowns, and `property_*` flag counts in Python/SQL.
  - Validates `TransactionProfileOutput` and writes `transaction_profile` and `audit_transaction_profiler` to `tool_context.state`.
- **ADK `output_key`:** `"transaction_profile_summary"`
- **State Contract (`TransactionProfileOutput`, inherits `SubAgentBaseOutput`):**
```yaml
TransactionProfileOutput(SubAgentBaseOutput):
  txn_count: int                       # holistic customer transactions in lookback window
  alerted_txn_count: int               # transactions mapped via alert_transaction_mapping
  total_amount: float                  # holistic total amount in lookback window
  alerted_amount: float                # sum of transactions mapped via alert_transaction_mapping
  inbound_amount: float
  outbound_amount: float
  avg_txn_amount: float
  max_txn_amount: float
  volume_vs_expected_ratio: float      # Decimal ROUND_HALF_UP(total_amount / expected_monthly_volume, 2)
  txn_count_vs_expected_ratio: float   # Decimal ROUND_HALF_UP(txn_count / expected_monthly_txns, 2)
  near_threshold_txn_count: int        # count where property_structured_txn == "true"
  cash_txn_count: int                  # count where property_cash_txn == "true"
  highrisk_country_txn_count: int      # count where property_highrisk_country_txn == "true"
  extremerisk_country_txn_count: int   # count where property_extremerisk_country_txn == "true"
  wire_txn_count: int                  # count where property_wire_txn == "true"
  international_txn_count: int         # count where property_international_txn == "true"
  credit_txn_count: int                # count where property_credit_txn == "true"
  debit_txn_count: int                 # count where property_debit_txn == "true"
  channel_breakdown: dict[str, int]
  country_breakdown: dict[str, int]
  distinct_counterparty_count: int
```

### 2.4 `negative_media_agent` (`sub_agents/negative_media_agent/agent.py`)
- **Role:** Screens the alerted customer and distinct payment counterparty names against `negative_media`.
- **Tool:** `screen_customer_negative_media(tool_context: ToolContext) -> dict`
  - Reads `screen_entities`, `unmapped_counterparties`, and `alert_error` from `tool_context.state`.
  - Runs case-insensitive exact matching against `negative_media.entity_name`.
  - Validates `NegativeMediaOutput` and writes `negative_media` and `audit_negative_media` to `tool_context.state`.
- **ADK `output_key`:** `"negative_media_summary"`
- **Data Quality Rules:**
  - `COMPLETE`: All entities are mapped/resolved and screened cleanly (zero hits is still `COMPLETE`).
  - `PARTIAL`: Screening ran on raw payment instruction names because one or more counterparties had `counterparty_id IS NULL` (emit a screening-completeness caveat warning).
- **State Contract (`NegativeMediaOutput`, inherits `SubAgentBaseOutput`):**
```yaml
NegativeMediaHit(NestedRecordModel):
  article_id: str
  entity_name: str
  entity_details: str
  headline: str
  typology: str
  source_name: str
  published_at: str
  ingested_at: str
  entity_risk_profile: str
  url: str                             # Pydantic validation_alias AliasChoices("url", "URL")

NegativeMediaOutput(SubAgentBaseOutput):
  screened_entities: list[str]
  matched_articles: list[NegativeMediaHit]
  matched_article_ids: list[str]
  typologies_detected: list[str]       # distinct non-"NONE" typologies from matched_articles
```

### 2.5 `summary_agent` (`sub_agents/summary_agent/agent.py`)
- **Role:** Validates all four investigative sub-agent outputs from session state, derives `AdvisorySignal` deterministically, builds `InvestigationDossier` with `disposition_authority = "HUMAN_REQUIRED"`, and synthesises a concise, evidence-cited L1/L2 investigator summary.
- **Tool:** `build_investigation_dossier(tool_context: ToolContext) -> dict`
  - If `alert_error` is set in state, returns `{"status": "ALERT_NOT_FOUND", "error": ...}`.
  - Otherwise validates `auto_alert`, `customer_investigation`, `transaction_profile`, `negative_media`, and `audit_trail`, derives `advisory_signal`, constructs `InvestigationDossier`, writes `investigation_dossier` to `tool_context.state`, and returns the dossier dict.
- **ADK `output_key`:** `"investigation_summary"`

---

## 3. Audit Trail & Final Dossier Contract

```yaml
AuditStep(StrictModel):
  agent_name: str
  status: Literal["SUCCESS", "ERROR"]
  started_at: str                      # ISO-8601 UTC
  completed_at: str                    # ISO-8601 UTC
  duration_ms: int                     # >= 0
  evidence_refs: list[EvidenceRef]
  warnings: list[str]

InvestigationDossier(StrictModel):
  dossier_id: str
  alert_id: str
  customer_id: str
  generated_at: str                    # ISO-8601 UTC
  disposition_authority: Literal["HUMAN_REQUIRED"] = "HUMAN_REQUIRED"
  advisory_signal: AdvisorySignal
  auto_alert: AutoAlertOutput
  customer_investigation: CustomerInvestigationOutput
  transaction_profile: TransactionProfileOutput
  negative_media: NegativeMediaOutput
  warnings: list[str]                  # deduplicated warnings aggregated from all sub-agents
  executive_summary: str
  audit_trail: list[AuditStep]
```

---

## 4. Native ADK 2.0 Root `Workflow` & Session-State Orchestration

1. **Root Workflow Definition (`aml_tms_agent/agent.py`):**
   - Calls `ensure_database_ready()` on load to ensure `data/aml_tms.db` exists and is seeded.
   - Exports `root_agent = Workflow(name="aml_tms_investigation_workflow", edges=[...])` executing `transaction_profiler_agent` and `negative_media_agent` in parallel with a `JoinNode` barrier (`join_parallel_investigations`) before `summary_agent`:
     ```python
     edges = [
         (START, auto_alert_agent),
         (auto_alert_agent, customer_investigation_agent),
         (customer_investigation_agent, transaction_profiler_agent),
         (customer_investigation_agent, negative_media_agent),
         (transaction_profiler_agent, join_parallel_investigations),
         (negative_media_agent, join_parallel_investigations),
         (join_parallel_investigations, summary_agent),
     ]
     ```
2. **Session-State Handoff Keys (Disjoint & Parallel-Safe):**
   - `auto_alert_agent` → resets all investigation keys; writes `alert_id`, `customer_id`, `auto_alert`, `audit_auto_alert` (or `alert_error`).
   - `customer_investigation_agent` → reads `alert_id`, `customer_id`; writes `customer_investigation`, `screen_entities`, `unmapped_counterparties`, `audit_customer_investigation`.
   - `transaction_profiler_agent` *(parallel branch A)* → reads `alert_id`; writes `transaction_profile`, `audit_transaction_profiler`.
   - `negative_media_agent` *(parallel branch B)* → reads `screen_entities`, `unmapped_counterparties`; writes `negative_media`, `audit_negative_media`.
   - `summary_agent` *(after `JoinNode`)* → reads all four payloads + per-agent `audit_*` keys, assembles `audit_trail` in canonical order, writes `investigation_dossier`, and outputs `investigation_summary`.
3. **Deterministic `AdvisorySignal` Derivation (`derive_advisory_signal`):**
   - **`INSUFFICIENT_DATA_ESCALATE`**: Any sub-agent reports `data_quality` in `{"PARTIAL", "UNAVAILABLE", "STALE"}` (e.g., unmapped `counterparty_id IS NULL` beneficiaries requiring human/KYC enrichment).
   - **`HIGH_PRIORITY_REVIEW`**: Data is `COMPLETE` and any high-risk indicator is present: `customer_investigation.prior_smr_count > 0`, non-empty `negative_media.typologies_detected`, `transaction_profile.near_threshold_txn_count >= 3`, `transaction_profile.extremerisk_country_txn_count > 0`, or (`transaction_profile.highrisk_country_txn_count > 0` and `auto_alert.threshold_breach_ratio >= 1.5`).
   - **`STANDARD_REVIEW`**: Otherwise (data is `COMPLETE` with no elevated multi-signal indicators).
4. **Non-Disposition Enforcement (`GR-01`):** `InvestigationDossier.disposition_authority` is hardcoded to `"HUMAN_REQUIRED"` and undeclared fields are forbidden (`extra="forbid"`).
