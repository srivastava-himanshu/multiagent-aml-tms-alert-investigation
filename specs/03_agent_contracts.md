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

Every sub-agent tool below includes a **Code-LLM-verifiable Behavioral Tool Contract** (Signature, Preconditions, Read-Only Queries & Deterministic Math, Branch Postconditions, Session-State Writes, and Invariants) so any implementation or refactor can be validated line-by-line against this specification.

---

### 2.1 `auto_alert_agent` (`sub_agents/auto_alert_agent/agent.py`)
- **Role:** Collates triggered TMS alert metadata, rule parameters, and deterministic `threshold_breach_ratio` into session state.
- **ADK `output_key`:** `"auto_alert_summary"`

#### Tool Contract: `collect_alert_details`
- **Signature:** `collect_alert_details(alert_id: str, tool_context: ToolContext) -> dict[str, Any]`
- **Inputs & Normalization:**
  - `alert_id`: trimmed and uppercased (`alert_id.strip().upper()`).
  - `tool_context`: ADK-injected `ToolContext` (hidden from Gemini tool schema).
- **Step 1 — Session State Reset (Isolation Precondition):**
  - Before querying SQLite, reset **all 17** prior investigation keys in `tool_context.state` to `None` so consecutive runs in the same session never leak stale data:
    `["alert_error", "alert_id", "customer_id", "auto_alert", "customer_investigation", "screen_entities", "unmapped_counterparties", "transaction_profile", "negative_media", "investigation_dossier", "dossier_artifacts", "dossier_output_paths", "audit_auto_alert", "audit_customer_investigation", "audit_transaction_profiler", "audit_negative_media", "audit_trail"]`.
- **Step 2 — Bounded Read-Only Lookup & Deterministic Math (`GR-02`, `GR-03`):**
  - Capture `started_at = utc_now_iso()` and monotonic timer `t0 = time.perf_counter()`.
  - Call `query_alert_context(normalized_id)` over an engine-enforced read-only SQLite connection (`mode=ro` + `PRAGMA query_only = ON`) reading `alerts` (`WHERE alert_id = ?`).
  - Compute `threshold_breach_ratio = Decimal(observed_amount) / Decimal(threshold_amount)` rounded to 2 d.p. with `ROUND_HALF_UP`.
  - Attach provenance `EvidenceRef(source_table="alerts", record_id=alert_id, timestamp=triggered_at)`.
- **Step 3A — Error Path (`AlertNotFoundError`):**
  - Write `tool_context.state["alert_error"] = str(exc)` and `tool_context.state["alert_id"] = normalized_id`.
  - Return `{"found": False, "alert_id": normalized_id, "error": str(exc)}` (do **not** raise an unhandled exception to ADK; downstream sub-agents inspect `alert_error` and short-circuit).
- **Step 3B — Success Path (Validation, Audit & State Postconditions):**
  - Validate output via `AutoAlertOutput` (`agent_name="auto_alert_agent"`, `data_quality=DataQualityStatus.COMPLETE`, `warnings=[]`, `evidence_refs=[EvidenceRef.model_validate(ref) for ref in ctx["evidence_refs"]]`, objective non-dispositional `summary`).
  - Construct `AuditStep` (`agent_name="auto_alert_agent"`, `status="SUCCESS"`, `started_at`, `completed_at=utc_now_iso()`, `duration_ms >= 0`, `evidence_refs`, `warnings`).
  - Serialize via `payload = output.model_dump()`.
  - Write to `tool_context.state`:
    - `alert_id = output.alert_id`
    - `customer_id = output.customer_id`
    - `auto_alert = payload`
    - `audit_auto_alert = audit_step.model_dump()`
  - Return `payload`.
- **Invariants:**
  - Zero SQL writes (`GR-02`); no binary float `round()` (`GR-03`); never mutates shared `audit_trail` directly (writes disjoint `audit_auto_alert`); never emits disposition keywords (`GR-01`).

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

---

### 2.2 `customer_investigation_agent` (`sub_agents/customer_investigation_agent/agent.py`)
- **Role:** Uses `customer_id` and `alert_id` from session state to retrieve the customer's KYC profile (`customers`), prior SMRs (`smr`), and alert-linked payment counterparties (`alert_transaction_mapping JOIN transactions`), flagging unmapped (`counterparty_id IS NULL`) beneficiaries.
- **ADK `output_key`:** `"customer_investigation_summary"`

#### Tool Contract: `investigate_alerted_customer`
- **Signature:** `investigate_alerted_customer(tool_context: ToolContext) -> dict[str, Any]`
- **Session State Reads (Preconditions):**
  - Reads `alert_error`, `alert_id`, and `customer_id` from `tool_context.state`.
- **Step 1 — Short-Circuit Guard:**
  - If `alert_error` is truthy or either `alert_id` or `customer_id` is missing, return `{"skipped": True, "reason": alert_error or "No valid alert_id/customer_id found in session state."}` without querying SQLite or writing state.
- **Step 2 — Bounded Read-Only Queries (`GR-02`, `GR-03`):**
  - Capture `started_at = utc_now_iso()` and `t0 = time.perf_counter()`.
  - Call `query_customer_profile(customer_id)` (reads `customers`).
  - Call `query_customer_smr_history(customer_id)` (reads `smr` ordered by `smr_date DESC, smr_id ASC`).
  - Call `query_alert_counterparties(alert_id)` (joins `alert_transaction_mapping` and `transactions`, aggregating mapped counterparties with `Decimal` `ROUND_HALF_UP` totals and listing distinct `unmapped_counterparties` where `counterparty_id IS NULL`).
- **Step 3 — Data Quality & Warning Derivation:**
  - `UNAVAILABLE`: `profile["found"] is False` → append warning naming missing `customer_id`; fall back to `"UNKNOWN"` / `0.0` / `0` for profile fields.
  - `PARTIAL`: `profile["found"] is True` and `unmapped_counterparties` is non-empty → append one explicit warning per unmapped counterparty name (`counterparty_id IS NULL`).
  - `COMPLETE`: `profile["found"] is True` and `unmapped_counterparties` is empty.
- **Step 4 — Validation, Audit & State Postconditions:**
  - Combine and validate `evidence_refs` from `profile`, `smr_data`, and `cp_data` (`customers`, `smr`, `alert_transaction_mapping`, `transactions`).
  - Validate `SmrRecord` items, `CounterpartySummary` items, and `CustomerInvestigationOutput`.
  - Construct `AuditStep` (`agent_name="customer_investigation_agent"`, `status="SUCCESS"`, `duration_ms >= 0`).
  - Build deduplicated `screen_entities = dedupe_preserve_order([output.display_name] + list(cp_data["distinct_counterparty_names"]))`.
  - Serialize via `payload = output.model_dump()`.
  - Write to `tool_context.state`:
    - `customer_investigation = payload`
    - `screen_entities = screen_entities`
    - `unmapped_counterparties = list(output.unmapped_counterparties)`
    - `audit_customer_investigation = audit_step.model_dump()`
  - Return `payload`.
- **Invariants:**
  - Zero SQL writes (`GR-02`); counterparties are strictly scoped via `alert_transaction_mapping` (not unalerted customer transactions); writes disjoint `audit_customer_investigation`; never emits disposition keywords (`GR-01`).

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

---

### 2.3 `transaction_profiler_agent` (`sub_agents/transaction_profiler_agent/agent.py`)
- **Role:** Profiles holistic customer activity across the alert's `lookback_days` window up to `triggered_at`, distinguishing alert-mapped transactions (`alert_transaction_mapping`) from unalerted baseline transactions and counting all 8 `property_*` boolean flags deterministically (`GR-03`). Executes **in parallel** with `negative_media_agent`.
- **ADK `output_key`:** `"transaction_profile_summary"`

#### Tool Contract: `profile_customer_transactions`
- **Signature:** `profile_customer_transactions(tool_context: ToolContext) -> dict[str, Any]`
- **Session State Reads (Preconditions):**
  - Reads `alert_error` and `alert_id` from `tool_context.state`.
- **Step 1 — Short-Circuit Guard:**
  - If `alert_error` is truthy or `alert_id` is missing, return `{"skipped": True, "reason": alert_error or "No valid alert_id found in session state."}`.
- **Step 2 — Bounded Read-Only Query & Deterministic Profiling (`GR-02`, `GR-03`):**
  - Capture `started_at = utc_now_iso()` and `t0 = time.perf_counter()`.
  - Call `query_transaction_profile(alert_id)`:
    - Reads alert window (`triggered_at - lookback_days` to `triggered_at`) and customer baseline (`expected_monthly_volume`, `expected_monthly_txns`).
    - Reads **holistic** `transactions` for `customer_id` within `[window_start, triggered_at]` AND mapped `txn_id`s from `alert_transaction_mapping`.
    - Computes all totals, averages, ratios (`Decimal` `ROUND_HALF_UP`), sorted `channel_breakdown` / `country_breakdown`, `distinct_counterparty_count`, and counts of all 8 `"true"` `property_*` flags deterministically in Python.
    - Attaches `EvidenceRef` for every profiled `transactions` row and `alert_transaction_mapping` link.
- **Step 3 — Data Quality Derivation:**
  - `UNAVAILABLE`: `txn_count == 0` → append warning that no customer transactions were found in the lookback window.
  - `COMPLETE`: `txn_count > 0`.
- **Step 4 — Validation, Audit & State Postconditions:**
  - Validate `TransactionProfileOutput` and construct `AuditStep` (`agent_name="transaction_profiler_agent"`, `status="SUCCESS"`, `duration_ms >= 0`).
  - Serialize via `payload = output.model_dump()`.
  - Write to `tool_context.state`:
    - `transaction_profile = payload`
    - `audit_transaction_profiler = audit_step.model_dump()`
  - Return `payload`.
- **Invariants:**
  - Zero SQL writes (`GR-02`); zero LLM arithmetic (`GR-03`); must have **zero read/write overlap** with `negative_media_agent` state keys so both parallel branches are race-free; writes disjoint `audit_transaction_profiler`.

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

---

### 2.4 `negative_media_agent` (`sub_agents/negative_media_agent/agent.py`)
- **Role:** Screens the alerted customer and distinct payment counterparty names against `negative_media`. Executes **in parallel** with `transaction_profiler_agent`.
- **ADK `output_key`:** `"negative_media_summary"`

#### Tool Contract: `screen_customer_negative_media`
- **Signature:** `screen_customer_negative_media(tool_context: ToolContext) -> dict[str, Any]`
- **Session State Reads (Preconditions):**
  - Reads `alert_error`, `screen_entities`, and `unmapped_counterparties` from `tool_context.state`.
- **Step 1 — Short-Circuit Guard:**
  - If `alert_error` is truthy or `screen_entities` is empty/missing, return `{"skipped": True, "reason": alert_error or "No screen_entities found in session state."}`.
- **Step 2 — Bounded Read-Only Screening (`GR-02`):**
  - Capture `started_at = utc_now_iso()` and `t0 = time.perf_counter()`.
  - Call `query_negative_media(list(entity_names))`:
    - Deduplicates and trims `entity_names` (case-insensitive, preserving order).
    - Queries `negative_media` (`WHERE LOWER(entity_name) IN (...) ORDER BY published_at DESC, article_id ASC`).
    - Collects distinct non-`"NONE"` `typologies_detected` and `EvidenceRef(source_table="negative_media", record_id=article_id, timestamp=published_at)`.
- **Step 3 — Data Quality & Warning Derivation:**
  - `PARTIAL`: `unmapped_counterparties` is non-empty → append screening-completeness caveat warning naming those unmapped counterparties (raw payment instruction names only).
  - `COMPLETE`: `unmapped_counterparties` is empty (zero hits is still `COMPLETE`).
- **Step 4 — Validation, Audit & State Postconditions:**
  - Validate `NegativeMediaHit` items (accepting uppercase `URL` alias -> `url`) and `NegativeMediaOutput`.
  - Construct `AuditStep` (`agent_name="negative_media_agent"`, `status="SUCCESS"`, `duration_ms >= 0`).
  - Serialize via `payload = output.model_dump()`.
  - Write to `tool_context.state`:
    - `negative_media = payload`
    - `audit_negative_media = audit_step.model_dump()`
  - Return `payload`.
- **Invariants:**
  - Zero SQL writes (`GR-02`); must have **zero read/write overlap** with `transaction_profiler_agent` state keys so both parallel branches are race-free; writes disjoint `audit_negative_media`.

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

---

### 2.5 `summary_agent` (`sub_agents/summary_agent/agent.py`)
- **Role:** Runs strictly after `join_parallel_investigations` (`JoinNode`), validates all four investigative sub-agent outputs from session state, derives `AdvisorySignal` deterministically, builds `InvestigationDossier` with `disposition_authority = "HUMAN_REQUIRED"`, exports downloadable JSON + Markdown dossiers (ADK Artifacts and local `outputs/`), and synthesises a concise, evidence-cited L1/L2 investigator summary.
- **ADK `output_key`:** `"investigation_summary"`

#### Tool Contract: `build_investigation_dossier`
- **Signature:** `async def build_investigation_dossier(tool_context: ToolContext) -> dict[str, Any]`
- **Session State Reads (Preconditions):**
  - Reads `alert_error`, `auto_alert`, `customer_investigation`, `transaction_profile`, `negative_media`, and the four per-agent audit keys (`audit_auto_alert`, `audit_customer_investigation`, `audit_transaction_profiler`, `audit_negative_media`).
- **Step 1A — Missing Alert Path:**
  - If `alert_error` is truthy, return `{"status": "ALERT_NOT_FOUND", "error": alert_error}` without creating an `InvestigationDossier` or writing artifacts.
- **Step 1B — Incomplete State Guard:**
  - If any of `auto_alert`, `customer_investigation`, `transaction_profile`, or `negative_media` is missing from session state, return `{"status": "INCOMPLETE_STATE", "error": "One or more investigative sub-agents did not populate session state."}`.
- **Step 2 — Contract Re-Validation & Canonical Audit Assembly (`GR-01`, `GR-04`):**
  - Re-validate all four sub-agent dicts via `AutoAlertOutput.model_validate`, `CustomerInvestigationOutput.model_validate`, `TransactionProfileOutput.model_validate`, and `NegativeMediaOutput.model_validate`.
  - Assemble `audit_trail` in **canonical order** `["audit_auto_alert", "audit_customer_investigation", "audit_transaction_profiler", "audit_negative_media"]`, validating each entry via `AuditStep.model_validate`, and write `tool_context.state["audit_trail"] = [step.model_dump() for step in audit_trail]`.
- **Step 3 — Deterministic Signal, Warnings & Dossier Construction (`GR-01`, `GR-03`):**
  - Aggregate deduplicated `warnings = dedupe_preserve_order(auto_alert.warnings + customer_inv.warnings + txn_profile.warnings + neg_media.warnings)`.
  - Compute `advisory_signal = derive_advisory_signal(auto_alert, customer_inv, txn_profile, neg_media)`.
  - Build non-dispositional `executive_summary` citing alert amounts/ratios, holistic vs. alerted profile counts, prior SMRs, negative media hits, and warnings.
  - Construct `InvestigationDossier` with `dossier_id = f"DOS-{alert_id}-{uuid4[:8].upper()}"`, `generated_at = utc_now_iso()`, and hardcoded `disposition_authority = "HUMAN_REQUIRED"`.
- **Step 4 — Native ADK Artifact & Local Report Export:**
  - Render `json_text = dossier.model_dump_json(indent=2)` and `markdown_text = _render_markdown_report(dossier)`.
  - If `tool_context` exposes `save_artifact`, save `<dossier_id>.json` (`mime_type="application/json"`) and `<dossier_id>.md` (`mime_type="text/markdown"`) via `await tool_context.save_artifact(...)` (catching `ValueError` if no artifact service is active in minimal runner setups).
  - Write local copies `<dossier_id>.json` and `<dossier_id>.md` into `get_output_dir()` (`AML_TMS_OUTPUT_DIR`, defaulting to `<repo_root>/outputs/`, gitignored).
  - Serialize via `payload = dossier.model_dump()`, write to `tool_context.state`:
    - `investigation_dossier = payload`
    - `dossier_artifacts = saved_artifacts`
    - `dossier_output_paths = {"json": str(json_path), "markdown": str(md_path)}`
  - Return `payload`.
- **Invariants:**
  - Never accesses SQLite directly (operates solely on validated session state).
  - Canonical `audit_trail` order must be identical regardless of whether `transaction_profiler_agent` or `negative_media_agent` finishes first.
  - Must strictly enforce `disposition_authority == "HUMAN_REQUIRED"` and forbid extra/autonomous action fields (`GR-01`).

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
   - `summary_agent` *(after `JoinNode`)* → reads all four payloads + per-agent `audit_*` keys, assembles `audit_trail` in canonical order, saves `<dossier_id>.json` / `.md` ADK artifacts and local files, writes `investigation_dossier`, `dossier_artifacts`, and `dossier_output_paths`, and outputs `investigation_summary`.
3. **Deterministic `AdvisorySignal` Derivation (`derive_advisory_signal`):**
   - **`INSUFFICIENT_DATA_ESCALATE`**: Any sub-agent reports `data_quality` in `{"PARTIAL", "UNAVAILABLE", "STALE"}` (e.g., unmapped `counterparty_id IS NULL` beneficiaries requiring human/KYC enrichment).
   - **`HIGH_PRIORITY_REVIEW`**: Data is `COMPLETE` and any high-risk indicator is present: `customer_investigation.prior_smr_count > 0`, non-empty `negative_media.typologies_detected`, `transaction_profile.near_threshold_txn_count >= 3`, `transaction_profile.extremerisk_country_txn_count > 0`, or (`transaction_profile.highrisk_country_txn_count > 0` and `auto_alert.threshold_breach_ratio >= 1.5`).
   - **`STANDARD_REVIEW`**: Otherwise (data is `COMPLETE` with no elevated multi-signal indicators).
4. **Non-Disposition Enforcement (`GR-01`):** `InvestigationDossier.disposition_authority` is hardcoded to `"HUMAN_REQUIRED"` and undeclared fields are forbidden (`extra="forbid"`).
