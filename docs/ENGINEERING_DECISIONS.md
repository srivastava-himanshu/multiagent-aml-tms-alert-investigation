# Engineering Decisions & Architectural Trade-Offs

## 1. Native Google ADK 2.0 `Workflow` with Explicit Sequential Edges
- **Decision:** Model the root orchestrator as a Google ADK 2.0 `Workflow` (`google.adk.workflow.Workflow`) connecting five independent sub-agents under `aml_tms_agent/sub_agents/` via explicit sequential `edges` (`START -> auto_alert_agent -> customer_investigation_agent -> transaction_profiler_agent -> negative_media_agent -> summary_agent`).
- **Rationale:** Replaces deprecated `SequentialAgent` and custom Python orchestrators with ADK 2.0's native graph runtime, giving first-class `adk web` / `adk run` support, visual graph inspection, and deterministic step ordering required for regulated Financial Crime triage.

## 2. Session-State Handoff & Deterministic Tool-Side Contract Validation
- **Decision:** Each sub-agent's bounded read-only tool reads upstream identifiers (`alert_id`, `customer_id`, `screen_entities`) from `ToolContext.state`, performs deterministic SQLite queries and `Decimal` (`ROUND_HALF_UP`) math, validates its strict Pydantic v2 contract, and writes structured results + `AuditStep` entries back to session state. The LLM focuses strictly on invoking the tool and synthesising clear, objective narratives.
- **Rationale:** Prevents LLM arithmetic drift (`GR-03`) and eliminates nested JSON schema hallucinations (e.g., stray `null` keys on long `evidence_refs` arrays under Flash-Lite models), while preserving full Pydantic contract enforcement (`GR-01`, `GR-04`).

## 3. Decoupled `alert_transaction_mapping` & Holistic Profiling
- **Decision:** Keep `transactions` free of `alert_id` and link alerted transactions through `alert_transaction_mapping(alert_id, txn_id)`.
- **Rationale:** Mirrors real AML transaction warehouses where a holistic customer ledger supports both alert-scoped counterparty inspection (`alert_transaction_mapping JOIN transactions`) and full-window behavioural profiling (`txn_count = 5` holistic vs. `alerted_txn_count = 4` on `ALT-1001`).

## 4. Guardrails & Reliability by Construction
- **GR-01:** `InvestigationDossier.disposition_authority` is locked to `Literal["HUMAN_REQUIRED"]`, `AdvisorySignal` permits only non-dispositional triage signals, and `ConfigDict(extra="forbid")` rejects undeclared action fields.
- **GR-02:** All database reads open SQLite via `file:...?mode=ro` + `PRAGMA query_only = ON`.
- **Resilience:** All sub-agents wrap Gemini Flash in `google.adk.models.Gemini` with `HttpRetryOptions` exponential backoff for transient `429`/`500`/`503`/`504` responses, and `GEMINI_MODEL` is configurable via environment variable (default `gemini-3.5-flash-lite`).
