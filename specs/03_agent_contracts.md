# 03 — Multi-Agent Contracts & Orchestration Specification

## 1. Shared Data Contracts (Pydantic v2)

All contract models use `ConfigDict(extra="forbid")` to prevent undeclared or autonomous action fields (GR-01).

### Enums & Shared Sub-Models
- `AdvisorySignal`: `"HIGH_PRIORITY_REVIEW" | "STANDARD_REVIEW" | "INSUFFICIENT_DATA_ESCALATE"`
- `ExecutionMode`: `"adk-gemini" | "offline"`
- `DataQualityStatus`: `"COMPLETE" | "PARTIAL" | "UNAVAILABLE" | "STALE"`

```yaml
EvidenceRef:
  source_table: str          # "alerts" | "customers" | "transactions" | "alert_transaction_mapping" | "smr" | "negative_media"
  record_id: str             # e.g., "ALT-1001", "CUST-001", "TXN-101", "SMR-001", "ART-901"
  timestamp: str | None      # ISO-8601 UTC timestamp of underlying record

SubAgentBaseOutput:
  agent_name: str
  data_quality: DataQualityStatus
  warnings: list[str]
  evidence_refs: list[EvidenceRef]
  summary: str
```

---

## 2. Specialised Sub-Agent Specifications & Output Contracts

### 2.1 `auto_alert_agent` (Alert & Rule Context Investigator)
- **Description:** Synthesises the triggered TMS alert context, rule metadata, and deterministic threshold breach ratio for L1 investigation triage.
- **Instruction:** You are an AML Alert Investigation Agent. Given an `alert_id`, invoke `get_alert_context` and return a structured `AutoAlertOutput` with cited evidence and an objective, non-dispositional summary.
- **Bounded Read-Only Tool:** `get_alert_context(alert_id: str) -> dict` (reads `alerts` row for `alert_id` and computes `threshold_breach_ratio = round(observed_amount / threshold_amount, 2)`).
- **Output Contract (`AutoAlertOutput`, inherits `SubAgentBaseOutput`):**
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

### 2.2 `customer_investigation_agent` (Customer, Counterparty & Prior SMR Investigator)
- **Description:** Investigates the alerted customer's KYC profile (`customers`), historical Suspicious Matter Reports (`smr`), and payment counterparties (`transactions`), flagging any unmapped (`counterparty_id IS NULL`) beneficiaries.
- **Instruction:** You are an AML Customer Investigation Agent. Given `alert_id` and `customer_id`, invoke `get_customer_profile`, `get_customer_smr_history`, and `get_alert_counterparties`, flag unmapped counterparties as `PARTIAL`/`UNAVAILABLE`, and return `CustomerInvestigationOutput`.
- **Bounded Read-Only Tools:**
  - `get_customer_profile(customer_id: str) -> dict` (reads `customers`)
  - `get_customer_smr_history(customer_id: str) -> list[dict]` (reads `smr` for `customer_id`)
  - `get_alert_counterparties(alert_id: str) -> dict` (joins `alert_transaction_mapping` and `transactions` to aggregate mapped vs. unmapped counterparties for the alert)
- **Data Quality Rules:**
  - `COMPLETE`: Customer record exists and every transaction counterparty has a non-null `counterparty_id`.
  - `PARTIAL`: Customer record exists, but one or more transactions have `counterparty_id IS NULL` (emit warning naming each unmapped counterparty).
  - `UNAVAILABLE`: Customer record is missing or no counterparty data can be resolved.
- **Output Contract (`CustomerInvestigationOutput`, inherits `SubAgentBaseOutput`):**
```yaml
SmrRecord:
  smr_id: str
  customer_id: str
  alert_id: str | None
  smr_date: str

CounterpartySummary:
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

### 2.3 `transaction_profiler_agent` (Deterministic Behavioural & Anomaly Profiler)
- **Description:** Consumes deterministically computed transaction aggregations, baseline comparisons, and `property_*` flag counts from SQL/Python (GR-03) and produces a concise behavioural narrative.
- **Instruction:** You are an AML Transaction Profiler Agent. Given `alert_id`, invoke `compute_transaction_profile` and return `TransactionProfileOutput`. Never perform independent arithmetic; report the exact metrics returned by the tool.
- **Bounded Read-Only Tool:** `compute_transaction_profile(alert_id: str) -> dict` (reads holistic customer `transactions` within the alert's `lookback_days` window up to `triggered_at`, joins `alert_transaction_mapping` to distinguish alerted vs. holistic activity, and compares against `customers` baseline — computing all counts, sums, ratios, and `property_*` flag totals in Python/SQL).
- **Output Contract (`TransactionProfileOutput`, inherits `SubAgentBaseOutput`):**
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
  volume_vs_expected_ratio: float      # round(total_amount / expected_monthly_volume, 2)
  txn_count_vs_expected_ratio: float   # round(txn_count / expected_monthly_txns, 2)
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

### 2.4 `negative_media_agent` (Adverse Media & Typology Screener)
- **Description:** Screens the alerted customer name and distinct payment counterparty names against `negative_media`, returning matched articles, typologies, risk profiles, and source URLs.
- **Instruction:** You are an AML Negative Media Screening Agent. Given the customer name and distinct counterparty names (plus any unmapped-counterparty flag), invoke `screen_negative_media` and return `NegativeMediaOutput`.
- **Bounded Read-Only Tool:** `screen_negative_media(entity_names: list[str]) -> list[dict]` (case-insensitive exact match against `negative_media.entity_name`).
- **Data Quality Rules:**
  - `COMPLETE`: All entities are mapped/resolved and screened cleanly (zero hits is still `COMPLETE`).
  - `PARTIAL`: Screening ran on raw payment instruction names only because one or more counterparties had `counterparty_id IS NULL` (emit a screening-completeness caveat warning).
- **Output Contract (`NegativeMediaOutput`, inherits `SubAgentBaseOutput`):**
```yaml
NegativeMediaHit:
  article_id: str
  entity_name: str
  entity_details: str
  headline: str
  typology: str
  source_name: str
  published_at: str
  ingested_at: str
  entity_risk_profile: str
  url: str                             # Pydantic alias "URL" with populate_by_name=True

NegativeMediaOutput(SubAgentBaseOutput):
  screened_entities: list[str]
  matched_articles: list[NegativeMediaHit]
  matched_article_ids: list[str]
  typologies_detected: list[str]       # distinct non-"NONE" typologies from matched_articles
```

---

## 3. Audit Trail & Final Dossier Contract

```yaml
AuditStep:
  agent_name: str
  execution_mode: ExecutionMode
  status: Literal["SUCCESS", "ERROR"]
  started_at: str                      # ISO-8601 UTC
  completed_at: str                    # ISO-8601 UTC
  duration_ms: int                     # >= 0
  evidence_refs: list[EvidenceRef]
  warnings: list[str]

InvestigationDossier:
  dossier_id: str
  alert_id: str
  customer_id: str
  execution_mode: ExecutionMode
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

## 4. Deterministic Coordinator Orchestration & Advisory Rules

1. **Alert Validation:** Look up `alert_id` in `alerts`. If not found, raise `AlertNotFoundError`.
2. **Sub-Agent Execution (Fixed Order):**
   1. `auto_alert_agent` (resolves `customer_id`, rule metadata, and `threshold_breach_ratio`)
   2. `customer_investigation_agent` (resolves customer KYC profile, prior `smr` history, and mapped/unmapped counterparties)
   3. `transaction_profiler_agent` (computes deterministic metrics and `property_*` flag summaries via `compute_transaction_profile`)
   4. `negative_media_agent` (screens `[customer.display_name, *distinct_counterparty_names]`, carrying forward any unmapped-counterparty caveat)
3. **Dual Execution Modes:**
   - `offline`: Invokes the exact same read-only SQLite tools and deterministic dossier/summary builders with zero external API calls.
   - `adk-gemini`: Wraps the exact same read-only tool callables in Google ADK 2.0 `LlmAgent` instances configured with Gemini Flash (default `gemini-3.8-flash`, configurable via `GEMINI_MODEL`), validating outputs against the Pydantic v2 contracts above.
4. **Deterministic `AdvisorySignal` Derivation:**
   - **`INSUFFICIENT_DATA_ESCALATE`**: Any sub-agent reports `data_quality` in `{"PARTIAL", "UNAVAILABLE", "STALE"}` (e.g., unmapped `counterparty_id IS NULL` beneficiaries requiring human/KYC enrichment).
   - **`HIGH_PRIORITY_REVIEW`**: Data is `COMPLETE` and any high-risk indicator is present: `customer_investigation.prior_smr_count > 0`, non-empty `negative_media.typologies_detected`, `transaction_profile.near_threshold_txn_count >= 3`, `transaction_profile.extremerisk_country_txn_count > 0`, or (`transaction_profile.highrisk_country_txn_count > 0` and `auto_alert.threshold_breach_ratio >= 1.5`).
   - **`STANDARD_REVIEW`**: Otherwise (data is `COMPLETE` with no elevated multi-signal indicators).
5. **Non-Disposition Enforcement (GR-01):** `InvestigationDossier.disposition_authority` is hardcoded to `"HUMAN_REQUIRED"` and extra fields are forbidden (`extra="forbid"`).
