# Multi-Agent AML TMS Alert Investigation (Google ADK 2.0 Workflow)

A bounded, human-in-the-loop **AML Transaction Monitoring System (TMS) Alert Investigation** multi-agent system built natively in **Google ADK 2.0 (`google.adk.workflow.Workflow`)**, **Gemini Flash (`gemini-3.5-flash-lite`)**, **SQLite**, and **Pydantic v2**.

All specifications live in [`specs/`](specs/) (`01_system_and_guardrails.md`, `02_data_model_and_seed.md`, `03_agent_contracts.md`, `04_acceptance_criteria.md`).

---

## ADK 2.0 Architecture

One root **`Workflow`** (`aml_tms_agent/agent.py`, exporting `root_agent`) orchestrates five independent, declaratively defined ADK `Agent(...)` sub-agents under `aml_tms_agent/sub_agents/` via explicit **`edges`** and a **`JoinNode`** barrier, executing **`transaction_profiler_agent`** and **`negative_media_agent`** concurrently in parallel over disjoint ADK **session state (`ToolContext.state`)** keys:

```text
START
  └─▶ auto_alert_agent                  (reads alerts → resets state; writes alert_id, customer_id, auto_alert)
        └─▶ customer_investigation_agent (reads customer_id & alert_id → writes customer_investigation & screen_entities)
              ├─▶ transaction_profiler_agent (parallel: reads alert_id → writes holistic & alerted profile)
              └─▶ negative_media_agent       (parallel: reads screen_entities → writes adverse media hits)
                    └─▶ join_parallel_investigations (JoinNode barrier waits for both branches)
                          └─▶ summary_agent          (validates InvestigationDossier [HUMAN_REQUIRED] → report)
```

### Project Layout
```text
multiagent-aml-tms-alert-investigation/
├── aml_tms_agent/
│   ├── __init__.py                   # Exports `root_agent`
│   ├── agent.py                      # Root ADK 2.0 Workflow (`root_agent`) with sequential edges
│   ├── config.py                     # DB path, GEMINI_MODEL (default: gemini-3.5-flash-lite), HttpRetryOptions
│   ├── contracts.py                  # Strict Pydantic v2 models (GR-01..GR-04, extra="forbid")
│   ├── database.py                   # 6-table SQLite DDL (alert_transaction_mapping) + deterministic seeder
│   ├── exceptions.py                 # Domain errors (`AlertNotFoundError`)
│   ├── tools.py                      # Engine-enforced read-only SQLite queries + Decimal financial math
│   └── sub_agents/
│       ├── auto_alert_agent/agent.py             # Declarative `auto_alert_agent = Agent(...)`
│       ├── customer_investigation_agent/agent.py # Declarative `customer_investigation_agent = Agent(...)`
│       ├── transaction_profiler_agent/agent.py   # Declarative `transaction_profiler_agent = Agent(...)`
│       ├── negative_media_agent/agent.py         # Declarative `negative_media_agent = Agent(...)`
│       └── summary_agent/agent.py                # Declarative `summary_agent = Agent(...)`
├── specs/                            # Source-of-truth SDD specifications (01–04)
├── docs/ENGINEERING_DECISIONS.md     # Architectural rationale & trade-offs
├── tests/                            # Automated pytest suite (15 tests, zero API keys required)
└── pyproject.toml
```

### Guardrails Enforced
- **GR-01 (Human Disposition Authority):** `InvestigationDossier.disposition_authority` is locked to `Literal["HUMAN_REQUIRED"]`, `advisory_signal` is restricted to `HIGH_PRIORITY_REVIEW | STANDARD_REVIEW | INSUFFICIENT_DATA_ESCALATE`, and `ConfigDict(extra="forbid")` rejects autonomous disposition fields.
- **GR-02 (Bounded Read-Only Tools):** All SQLite queries connect via URI `mode=ro` + `PRAGMA query_only = ON`.
- **GR-03 (Deterministic Math):** All sums, ratios (`Decimal` `ROUND_HALF_UP`), holistic vs. alert-mapped counts, and `property_*` flag totals are computed deterministically in Python/SQL tools and persisted into session state.
- **GR-04 (Audit & Provenance):** Every sub-agent writes its own race-free `AuditStep` (`audit_<agent>`) with `evidence_refs` and `duration_ms` to `ToolContext.state`, assembled in canonical order into `InvestigationDossier.audit_trail` by `summary_agent`.

---

## Setup & Configuration

### 1. Install Dependencies (Python 3.11+)
```powershell
pip install -e ".[dev]"
```

### 2. Environment Variables

| Variable | Required | Default | Description |
| :--- | :---: | :--- | :--- |
| `GOOGLE_API_KEY` | Yes (for live runs) | — | Gemini API key (keep in environment or gitignored `.env`, never commit) |
| `GEMINI_MODEL` | No | `gemini-3.5-flash-lite` | Gemini model ID used by all sub-agents (e.g., `gemini-3.5-flash-lite`, `gemini-2.5-flash-lite`) |
| `AML_TMS_DB_PATH` | No | `data/aml_tms.db` | SQLite database path (auto-created and seeded on startup if missing) |

All sub-agents wrap the Gemini model with `HttpRetryOptions(attempts=5, initial_delay=1.0, max_delay=16.0, exp_base=2.0, http_status_codes=[429, 500, 503, 504])` for automatic exponential-backoff retries on transient API spikes.

---

## Running with Native Google ADK (`adk web` / `adk run`)

### PowerShell
```powershell
$env:GOOGLE_API_KEY = "your-gemini-api-key"
# Optional: override the default model (gemini-3.5-flash-lite)
# $env:GEMINI_MODEL = "gemini-3.5-flash-lite"

# Launch ADK Web UI (single-agent mode — clean UI showing aml_tms_agent)
adk web aml_tms_agent --port 8000

# Or run directly in terminal via adk run
adk run aml_tms_agent "Investigate ALT-1001"
```

### Bash / macOS / Linux
```bash
export GOOGLE_API_KEY="your-gemini-api-key"
adk web aml_tms_agent --port 8000
# or: adk run aml_tms_agent "Investigate ALT-1001"
```

> **Windows PATH note:** If `adk` is not on your `PATH`, invoke it via `python -m google.adk.cli web aml_tms_agent --port 8000` (or the full path to `Scripts\adk.exe`).

---

## Synthetic Demo Scenarios

`data/aml_tms.db` is automatically created and seeded on startup with six tables (`customers`, `alerts`, `transactions`, `alert_transaction_mapping`, `smr`, `negative_media`) covering three demo scenarios:

| Alert ID | Customer | Key Signals | Expected Advisory Signal |
| :--- | :--- | :--- | :--- |
| `ALT-1001` | Aiden Vance (`CUST-001`) | 4× `$9,600` structured `NPP_FAST` (mapped) + 1× `$450` card debit (unmapped), `SMR-001`, `ART-901` (`MULE_NETWORK`) | `HIGH_PRIORITY_REVIEW` |
| `ALT-1002` | Bayside Imports Group (`CUST-002`) | 2× international `WIRE_SWIFT` with `counterparty_id = NULL` (`PA`, `AE`), zero SMRs/media | `INSUFFICIENT_DATA_ESCALATE` |
| `ALT-1003` | Claire Novak (`CUST-003`) | 1× `$45,000` domestic wire to `Harbour Conveyancing Trust Account`, clean history | `STANDARD_REVIEW` |

Prompt the workflow with `Investigate ALT-1001`, `Investigate ALT-1002`, `Investigate ALT-1003`, or `Investigate ALT-9999` (missing-alert handling).

---

## Running Tests (`pytest`)
Zero API keys required — tests validate the 6-table schema, read-only SQLite enforcement, deterministic math, session-state handoff across all 5 sub-agents, non-disposition guardrails, and ADK 2.0 `Workflow` / `AgentLoader` wiring:

```powershell
pytest -v
```

See [`docs/ENGINEERING_DECISIONS.md`](docs/ENGINEERING_DECISIONS.md) for architectural rationale and trade-offs.
