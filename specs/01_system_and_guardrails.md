# 01 — System Specification, ADK 2.0 Architecture & Guardrails

## 1. Objective & Domain Context
Build a bounded, human-in-the-loop multi-agent investigation prototype for **AML Transaction Monitoring (TMS) Alerts** natively in **Google ADK 2.0 (`google-adk`)** and **Gemini Flash**. Given an `alert_id`, a root ADK 2.0 **`Workflow`** orchestrates five independent sub-agents over shared ADK **session state** to collate alert context, investigate the customer/SMRs/counterparties, compute deterministic behavioural profiles, screen adverse media, and present an auditable, advisory-only `InvestigationDossier` for an authorised L1/L2 Financial Crime investigator.

## 2. Scope & Non-Goals

### In Scope
- **Native Google ADK 2.0 Root `Workflow`** (`aml_tms_agent/agent.py`, exporting `root_agent = Workflow(...)`) wiring five independent sub-agents with sequential + parallel **`edges`** and a **`JoinNode`** barrier (`transaction_profiler_agent` and `negative_media_agent` execute concurrently after `customer_investigation_agent`):
  1. `auto_alert_agent` — Alert & Rule Context Investigation (writes `alert_id`, `customer_id`, `auto_alert` to session state)
  2. `customer_investigation_agent` — Customer KYC, Counterparty & Prior SMR Investigation (reads `customer_id` / `alert_id` from session state; writes `customer_investigation` & `screen_entities`)
  3. `transaction_profiler_agent` — Deterministic Behavioural & Anomaly Profiling (reads `alert_id` from session state; writes `transaction_profile`)
  4. `negative_media_agent` — Adverse Media & Typology Screening (reads `screen_entities` from session state; writes `negative_media`)
  5. `summary_agent` — Investigation Dossier Assembly, Artifact Export & L1/L2 Summary (validates all 4 session-state contracts, derives `AdvisorySignal`, enforces `HUMAN_REQUIRED`, exports `<dossier_id>.json` and `<dossier_id>.md` via ADK Artifacts + `outputs/`, and summarises findings)
- **Native ADK Execution Only:** Executed directly via `adk web` / `adk run` from either inside `aml_tms_agent/` (`cd aml_tms_agent && adk web`) or the repository root (`adk web aml_tms_agent`) — no custom CLI wrapper or separate `offline` coordinator runtime.
- **Local SQLite Data Store:** 6-table relational store (`customers`, `alerts`, `transactions`, `alert_transaction_mapping`, `smr`, `negative_media`) shipped pre-seeded in `data/aml_tms.db` (and auto-recreated deterministically if missing).
- **Pydantic v2 Contracts:** Strict input/output models enforcing data-quality statuses, provenance (`evidence_refs`), and non-disposition rules (`GR-01`–`GR-04`).
- **Automated Verification (`pytest`):** Unit and session-state integration tests validating SQLite read-only enforcement, deterministic math, guardrails, session isolation, and ADK 2.0 `Workflow` / `AgentLoader` wiring without requiring live API calls.

### Explicit Non-Goals
- No custom web frontend, custom Python orchestrator loop, custom CLI wrapper, or offline fallback runtime outside native ADK (`adk web` / `adk run`).
- No live customer PII or restricted banking datasets.
- No autonomous case disposition, alert closure, customer offboarding, or AUSTRAC SMR submission.

---

## 3. Non-Negotiable Financial Crime Guardrails

| Guardrail ID | Rule | Enforcement Mechanism |
| :--- | :--- | :--- |
| **GR-01: Human Disposition Authority** | Agents produce **advisory signals and cited evidence only**. No agent or dossier may emit a final disposition (`CLOSE_ALERT`, `FILE_SMR`, `BLOCK_ACCOUNT`, `EXIT_CUSTOMER`). | Pydantic `Literal["HUMAN_REQUIRED"]` on `disposition_authority`, restricted `AdvisorySignal` enum (`HIGH_PRIORITY_REVIEW`, `STANDARD_REVIEW`, `INSUFFICIENT_DATA_ESCALATE`), and `ConfigDict(extra="forbid")`. |
| **GR-02: Bounded Read-Only Tools** | Sub-agents may only invoke approved, read-only query/profiling functions scoped to the target `alert_id` / `customer_id` / entity list. | Engine-level read-only SQLite connections (`file:...?mode=ro` URI + `PRAGMA query_only = ON`) and zero mutation tools registered on any `Agent`. |
| **GR-03: Deterministic Math Over LLM Arithmetic** | All transaction aggregations, velocity ratios, threshold comparisons, and structuring counts must be computed in Python/SQL tools, not by the LLM. | Deterministic `Decimal` (`ROUND_HALF_UP`) calculations inside read-only tools; validated Pydantic outputs are written directly to `ToolContext.state` so LLMs only synthesise narratives. |
| **GR-04: End-to-End Audit & Provenance** | Every dossier must record which agents ran, timestamps, latency (`duration_ms`), warnings, and exact record IDs (`evidence_refs`) supporting each finding. | Each sub-agent tool writes its own race-free `AuditStep` key (`audit_<agent>`) to `ToolContext.state`, assembled in canonical order into `InvestigationDossier.audit_trail` by `summary_agent` and verified by `pytest`. |

---

## 4. Native Google ADK 2.0 Design & Refactoring Standards

All future development and refactors **must** adhere to these ADK-native conventions (codified from refactoring an initial `src/` Python-library layout to native ADK 2.0):

1. **Top-Level ADK Agent Package (`aml_tms_agent/`):**
   - Place the agent package directly at repository root (`aml_tms_agent/agent.py` + `aml_tms_agent/sub_agents/<name>/agent.py`) rather than nested under `src/` with custom runner/CLI entry points.
   - Launch in **single-agent mode** either from inside `aml_tms_agent/` (`cd aml_tms_agent && adk web --port 8000` / `adk run . "Investigate ALT-1001"`) or from the repository root (`adk web aml_tms_agent --port 8000` / `adk run aml_tms_agent "Investigate ALT-1001"`) so `AgentLoader` exposes only `aml_tms_agent` without listing non-agent repository folders (`specs/`, `tests/`, `docs/`) or requiring `PYTHONPATH` overrides.
   - Anchor default paths (`DEFAULT_DB_PATH`, `DEFAULT_OUTPUT_DIR`) to `<repo_root>` via `Path(__file__).resolve().parent.parent` so launching from either working directory resolves the exact same `data/aml_tms.db` and `outputs/` folder.
2. **ADK 2.0 `Workflow` with Parallel Fan-Out & `JoinNode` Barrier (No Deprecated `SequentialAgent`):**
   - Define `root_agent = Workflow(name=..., edges=[(START, ...), ...])` using `google.adk.workflow.Workflow`, `START`, and `JoinNode`.
   - Independent investigative branches (`transaction_profiler_agent` and `negative_media_agent`) fan out in parallel from `customer_investigation_agent` and synchronize at `join_parallel_investigations` (`JoinNode`) before `summary_agent` runs (never direct fan-in without `JoinNode`, which would trigger `summary_agent` twice).
   - Parallel branches must write to disjoint session-state keys (including per-agent `audit_<agent>` keys) to avoid lost-update races.
   - `Workflow` inherits `BaseNode` and is discovered natively by `AgentLoader` when exported as `root_agent`. Do **not** use deprecated `SequentialAgent` or hand-rolled coordinator loops.
3. **Declarative Module-Level `Agent` Definitions (No Factory Functions):**
   - Each independent sub-agent lives in its own folder under `aml_tms_agent/sub_agents/<sub_agent_name>/agent.py` and defines its agent declaratively at module top level:
     ```python
     from google.adk.agents import Agent

     auto_alert_agent = Agent(name="auto_alert_agent", ...)
     ```
   - Avoid wrapper factory functions (`build_*_agent()`, `build_investigation_workflow()`) around ADK agent declarations.
   - Set `disallow_transfer_to_parent=True` and `disallow_transfer_to_peers=True` on every sub-agent so graph edges strictly control execution order.
4. **Session-State Handoff & Tool-Side Contract Validation (`ToolContext`):**
   - Sub-agent tools accept `tool_context: ToolContext` (automatically injected by ADK and omitted from the Gemini tool schema) to read upstream identifiers (`alert_id`, `customer_id`, `screen_entities`) and write validated Pydantic dicts directly to `tool_context.state`.
   - Do **not** force lightweight Gemini Flash models to manually copy large nested `evidence_refs` arrays into `output_schema` JSON; validating inside the tool eliminates LLM JSON hallucinations (e.g., stray `null` extra keys like `source_table_override: null`) while guaranteeing exact `GR-03` math and `GR-04` provenance.
   - `auto_alert_agent`'s tool must reset prior investigation state keys at the start of each run so investigating multiple alerts in the same `adk web` session never leaks stale data.
   - If an unknown `alert_id` is requested, record `alert_error` in session state so downstream sub-agents short-circuit cleanly (`{"skipped": True}`) and `summary_agent` reports the missing alert gracefully.
5. **Gemini Model Configuration & Resilience:**
   - Wrap the model in `google.adk.models.Gemini(model=..., retry_options=types.HttpRetryOptions(attempts=6, initial_delay=5.0, max_delay=35.0, exp_base=2.0, http_status_codes=[429, 500, 503, 504]))` so transient capacity spikes (`503 UNAVAILABLE`) and free-tier RPM cooldown windows (`429 RESOURCE_EXHAUSTED`) retry automatically.
   - Keep the model ID configurable via `GEMINI_MODEL` environment variable (default configured in `aml_tms_agent/config.py`, e.g., `gemini-3.5-flash-lite` for higher free-tier RPM or `gemini-3.8-flash` for flagship reasoning).
6. **Repository Hygiene, Artifacts & Secrets:**
   - Ship the pre-seeded synthetic demo database `data/aml_tms.db` in git (auto-recreated via `ensure_database_ready()` if missing) and provide `aml_tms_agent/.env.example` as a safe configuration template.
   - Keep `.adk/`, `outputs/`, and `aml_tms_agent/.env` in `.gitignore` (`summary_agent` exports downloadable `.json`/`.md` dossiers via ADK `save_artifact` and local `outputs/`, overridable via `AML_TMS_OUTPUT_DIR`).
   - Never hardcode or commit `GOOGLE_API_KEY` in code, specs, or `README.md`.
