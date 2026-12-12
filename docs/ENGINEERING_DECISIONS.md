# Engineering Decisions & Architectural Trade-Offs

## 1. Native Google ADK 2.0 `Workflow` with Parallel Fan-Out & `JoinNode` Barrier
- **Decision:** Model the root orchestrator as a Google ADK 2.0 `Workflow` (`google.adk.workflow.Workflow`) connecting five independent sub-agents under `aml_tms_agent/sub_agents/`. After `auto_alert_agent` → `customer_investigation_agent`, `transaction_profiler_agent` and `negative_media_agent` fan out **in parallel** (they share no data dependencies) and synchronize at `join_parallel_investigations` (`JoinNode`) before invoking `summary_agent`.
- **Rationale:** Cuts end-to-end latency by overlapping transaction profiling and adverse media screening, uses ADK 2.0's `JoinNode` to guarantee `summary_agent` executes exactly once after both branches finish, and eliminates shared-list race conditions by writing per-agent audit keys (`audit_auto_alert`, `audit_customer_investigation`, `audit_transaction_profiler`, `audit_negative_media`) assembled in canonical order.

## 2. Session-State Handoff & Deterministic Tool-Side Contract Validation
- **Decision:** Each sub-agent's bounded read-only tool reads upstream identifiers (`alert_id`, `customer_id`, `screen_entities`) from `ToolContext.state`, performs deterministic SQLite queries and `Decimal` (`ROUND_HALF_UP`) math, validates its strict Pydantic v2 contract, and writes structured results + `AuditStep` entries back to session state. The LLM focuses strictly on invoking the tool and synthesising clear, objective narratives.
- **Rationale:** Prevents LLM arithmetic drift (`GR-03`) and eliminates nested JSON schema hallucinations (e.g., stray `null` keys on long `evidence_refs` arrays under Flash-Lite models), while preserving full Pydantic contract enforcement (`GR-01`, `GR-04`).

## 3. Decoupled `alert_transaction_mapping` & Holistic Profiling
- **Decision:** Keep `transactions` free of `alert_id` and link alerted transactions through `alert_transaction_mapping(alert_id, txn_id)`.
- **Rationale:** Mirrors real AML transaction warehouses where a holistic customer ledger supports both alert-scoped counterparty inspection (`alert_transaction_mapping JOIN transactions`) and full-window behavioural profiling (`txn_count = 5` holistic vs. `alerted_txn_count = 4` on `ALT-1001`).

## 4. Guardrails & Reliability by Construction
- **GR-01:** `InvestigationDossier.disposition_authority` is locked to `Literal["HUMAN_REQUIRED"]`, `AdvisorySignal` permits only non-dispositional triage signals, and `ConfigDict(extra="forbid")` rejects undeclared action fields.
- **GR-02:** All database reads open SQLite via `file:...?mode=ro` + `PRAGMA query_only = ON`.
- **Resilience:** All sub-agents wrap Gemini Flash in `google.adk.models.Gemini` with `HttpRetryOptions(attempts=6, initial_delay=5.0, max_delay=35.0, exp_base=2.0)` exponential backoff for transient `429`/`500`/`503`/`504` responses (clearing free-tier RPM cooldown windows), and `GEMINI_MODEL` is configurable via environment variable (default `gemini-3.5-flash-lite`).
- **Downloadable Audit Outputs:** `summary_agent` exports every validated dossier as both `<dossier_id>.json` and `<dossier_id>.md` via native ADK Artifacts (`tool_context.save_artifact`, one-click download in ADK Web's **Artifacts** tab) and locally under gitignored `outputs/` (`AML_TMS_OUTPUT_DIR`), with default paths anchored to `<repo_root>` so running from either `aml_tms_agent/` or the repository root behaves identically.
