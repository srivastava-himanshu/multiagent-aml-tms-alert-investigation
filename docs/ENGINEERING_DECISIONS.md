# Engineering Decisions & Architectural Trade-Offs

This document records the core engineering choices behind the `multiagent-aml-tms-alert-investigation` prototype.

## 1. Deterministic Coordinator Over Autonomous Agent Swarms
- **Decision:** Use a deterministic Python coordinator (`InvestigationCoordinator`) to sequence four narrowly scoped Google ADK 2.0 `LlmAgent` workers (`disallow_transfer_to_parent=True`, `disallow_transfer_to_peers=True`), rather than allowing open-ended LLM-driven delegation.
- **Rationale:** Regulated Financial Crime triage requires reproducible execution order, predictable latency/cost bounds, and guaranteed coverage of all four investigative dimensions (alert context, customer/SMR/counterparties, transaction profiling, and adverse media) on every alert.

## 2. Decoupled `alert_transaction_mapping` & Holistic Profiling
- **Decision:** Remove `alert_id` from `transactions` and introduce a composite-key join table `alert_transaction_mapping(alert_id, txn_id)`.
- **Rationale:** Real AML transaction monitoring stores maintain a single customer ledger containing both alerted and unalerted activity. Decoupling allows:
  - `get_alert_counterparties` to focus strictly on alert-linked counterparties (`alert_transaction_mapping JOIN transactions`).
  - `compute_transaction_profile` to evaluate **holistic** customer behaviour across the lookback window (`txn_count = 5`, `total_amount = $38,850` on `ALT-1001`) while explicitly distinguishing alert-mapped activity (`alerted_txn_count = 4`, `alerted_amount = $38,400`).

## 3. Guardrail Enforcement by Construction (GR-01 – GR-04)
- **GR-01 (Non-Disposition):** `InvestigationDossier.disposition_authority` is typed as `Literal["HUMAN_REQUIRED"]`, `advisory_signal` is restricted to three non-dispositional enum values, and every Pydantic v2 contract uses `ConfigDict(extra="forbid")` so autonomous action fields (`auto_closed`, `smr_filed`, `account_blocked`) fail validation immediately.
- **GR-02 (Read-Only Database Access):** Rather than relying only on prompt instructions, `open_readonly_connection` opens SQLite using URI `mode=ro` plus `PRAGMA query_only = ON`, making any write/update/delete impossible at the storage engine layer.
- **GR-03 (Deterministic Financial Math):** All ratios and totals are computed inside `ReadOnlyToolbox` using Python's `Decimal` with `ROUND_HALF_UP` (avoiding IEEE-754 floating-point drift such as `3.885` rounding to `3.88` instead of `3.89`).
- **GR-04 (End-to-End Provenance):** Every tool attaches structured `EvidenceRef` records (`source_table`, `record_id`, `timestamp`), which are propagated into each sub-agent output and `InvestigationDossier.audit_trail`.

## 4. Dual Execution Mode Parity (`offline` vs `adk-gemini`)
- **Decision:** Both `offline` and `adk-gemini` modes share the exact same `ReadOnlyToolbox`, Pydantic v2 contracts, deterministic `derive_advisory_signal` rules, and `AuditStep` recorder.
- **Rationale:** Reviewers and CI pipelines can verify every scenario, guardrail, and ADK agent definition deterministically with zero API credentials, while live deployments simply supply `GOOGLE_API_KEY` (defaulting to `gemini-3.8-flash`, overridable via `GEMINI_MODEL`).

## 5. Production Hardening Roadmap (Out of Scope for Prototype)
- Replace SQLite with read-only views/replicas on the enterprise warehouse (e.g., BigQuery / Snowflake / PostgreSQL) with row-level access controls.
- Add fuzzy/phonetic entity resolution and name-matching scores (e.g., Jaro-Winkler / vector retrieval) for adverse media screening alongside exact matches.
- Run independent sub-agents (`customer_investigation_agent`, `transaction_profiler_agent`) concurrently via `asyncio.gather` / ADK `ParallelAgent` once `auto_alert_agent` resolves `customer_id`.
- Persist dossiers and audit trails to an immutable append-only case-management store integrated with L1/L2 investigator sign-off workflows.
