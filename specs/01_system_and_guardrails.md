# 01 — System Specification, Scope & Guardrails

## 1. Objective & Domain Context
Build a bounded, human-in-the-loop multi-agent investigation prototype for **AML Transaction Monitoring (TMS) Alerts** using **Google ADK 2.0 (`google-adk`)** and **Gemini Flash**. Given an `alert_id`, the system coordinates four specialised sub-agents to gather evidence, compute deterministic behavioural profiles, screen counterparties and adverse media, and assemble an auditable `InvestigationDossier` for an authorised L1/L2 Financial Crime investigator.

## 2. Scope & Non-Goals (3-Hour Timebox)
### In Scope
- Deterministic coordinator orchestrating four specialised sub-agents:
  1. `auto_alert_agent` (Alert & Rule Context Investigation)
  2. `customer_investigation_agent` (Customer, Counterparty & Prior SMR Investigation)
  3. `transaction_profiler_agent` (Deterministic Behavioural & Anomaly Profiling)
  4. `negative_media_agent` (Adverse Media & Typology Screening)
- Local SQLite (or DuckDB) relational data store seeded with deterministic synthetic banking data.
- Pydantic v2 contracts enforcing input/output schemas, data-quality statuses, and non-disposition rules.
- Dual execution modes:
  - `adk-gemini`: Live multi-agent execution via Google ADK 2.0 + Gemini Flash (default `gemini-3.8-flash`, configurable via `GEMINI_MODEL`).
  - `offline`: Zero-credential deterministic fallback executing the exact same tools, schemas, and dossier builder so reviewers can run and test locally without API keys.
- CLI entry point producing both structured JSON and a human-readable investigator summary.

### Explicit Non-Goals
- No web frontend/UI or external paid API integrations.
- No live customer PII or restricted banking datasets.
- No autonomous case disposition, alert closure, customer offboarding, or AUSTRAC SMR submission.

## 3. Non-Negotiable Financial Crime Guardrails

| Guardrail ID | Rule | Enforcement Mechanism |
| :--- | :--- | :--- |
| **GR-01: Human Disposition Authority** | Agents produce **advisory signals and cited evidence only**. No agent or dossier may emit a final disposition (`CLOSE_ALERT`, `FILE_SMR`, `BLOCK_ACCOUNT`, `EXIT_CUSTOMER`). | Pydantic `Literal["HUMAN_REQUIRED"]` on `disposition_authority` and restricted `AdvisorySignal` enum (`HIGH_PRIORITY_REVIEW`, `STANDARD_REVIEW`, `INSUFFICIENT_DATA_ESCALATE`). |
| **GR-02: Bounded Read-Only Tools** | Sub-agents may only invoke approved, read-only query/profiling functions scoped to the target `alert_id` / `customer_id` / entity list. | No write/update/delete SQL permissions or mutation tools registered with ADK agents. |
| **GR-03: Deterministic Math Over LLM Arithmetic** | All transaction aggregations, velocity ratios, threshold comparisons, and structuring counts must be computed in Python/SQL tools, not by the LLM. | `transaction_profiler_agent` receives pre-computed numeric metrics from `compute_transaction_profile` and only synthesises the narrative. |
| **GR-04: End-to-End Audit & Provenance** | Every dossier must record which agents ran, execution mode, timestamps, latency, and exact record IDs (`evidence_refs`) supporting each finding. | `AuditStep` log list attached to `InvestigationDossier` and validated in tests. |