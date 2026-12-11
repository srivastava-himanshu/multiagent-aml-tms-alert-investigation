# Multi-Agent AML TMS Alert Investigation (Google ADK 2.0 Workflow)

A bounded, human-in-the-loop **AML Transaction Monitoring System (TMS) Alert Investigation** multi-agent system built natively in **Google ADK 2.0 (`google.adk.workflow.Workflow`)**, **Gemini Flash (`gemini-3.8-flash`)**, **SQLite**, and **Pydantic v2**.

Specifications live in [`specs/`](specs/) (`01_system_and_guardrails.md`, `02_data_model_and_seed.md`, `03_agent_contracts.md`, `04_acceptance_criteria.md`).

---

## ADK 2.0 Architecture

One root **`Workflow`** (`aml_tms_agent/agent.py`) orchestrates five independent sub-agents under `aml_tms_agent/sub_agents/` via explicit sequential **`edges`**, passing structured evidence through ADK **session state**:

```text
START
  └─▶ auto_alert_agent              (reads alerts → writes alert_id, customer_id, auto_alert to state)
        └─▶ customer_investigation_agent  (reads customer_id & alert_id → writes customer_investigation & screen_entities)
              └─▶ transaction_profiler_agent (reads alert_id → writes deterministic holistic & alerted profile)
                    └─▶ negative_media_agent    (reads screen_entities → writes adverse media hits & typologies)
                          └─▶ summary_agent         (validates InvestigationDossier [HUMAN_REQUIRED] → investigator report)
```

### Project Layout
```text
aml_tms_agent/
├── agent.py                          # Root ADK 2.0 Workflow (`root_agent`) with sequential edges
├── config.py                         # DB path, GEMINI_MODEL (default: gemini-3.8-flash), HttpRetryOptions
├── contracts.py                      # Strict Pydantic v2 models (GR-01..GR-04, extra="forbid")
├── database.py                       # 6-table SQLite DDL (alert_transaction_mapping) + deterministic seeder
├── exceptions.py                     # Domain errors (AlertNotFoundError)
├── tools.py                          # Engine-enforced read-only SQLite queries + Decimal financial math
└── sub_agents/
    ├── auto_alert_agent/agent.py
    ├── customer_investigation_agent/agent.py
    ├── transaction_profiler_agent/agent.py
    ├── negative_media_agent/agent.py
    └── summary_agent/agent.py
```

### Guardrails Enforced
- **GR-01 (Human Disposition Authority):** `InvestigationDossier.disposition_authority` is locked to `Literal["HUMAN_REQUIRED"]`, `advisory_signal` is restricted to `HIGH_PRIORITY_REVIEW | STANDARD_REVIEW | INSUFFICIENT_DATA_ESCALATE`, and `ConfigDict(extra="forbid")` rejects autonomous disposition fields.
- **GR-02 (Bounded Read-Only Tools):** All SQLite tools connect via URI `mode=ro` + `PRAGMA query_only = ON`.
- **GR-03 (Deterministic Math):** All sums, ratios (`Decimal` `ROUND_HALF_UP`), holistic vs. alert-mapped counts, and `property_*` flag totals are computed deterministically in Python/SQL tools and stored in session state.
- **GR-04 (Audit & Provenance):** Every sub-agent appends an `AuditStep` with `evidence_refs` (`source_table`, `record_id`, `timestamp`) and `duration_ms` to `session.state["audit_trail"]`.

---

## Running with Native Google ADK (`adk web` / `adk run`)

Set your Gemini API key (and optionally override `GEMINI_MODEL`, defaulting to `gemini-3.8-flash`):

### PowerShell
```powershell
$env:GOOGLE_API_KEY = "your-gemini-api-key"
# Optional: override model if free-tier RPM is tight
# $env:GEMINI_MODEL = "gemini-2.5-flash-lite"

# Launch ADK Web UI (single-agent mode — clean UI showing aml_tms_agent)
adk web aml_tms_agent --port 8000

# Or run directly in terminal via adk run
adk run aml_tms_agent "Investigate ALT-1001"
```

*(If `adk` is not on your Windows `PATH`, invoke it via `python -m google.adk.cli web aml_tms_agent --port 8000` or `C:\Users\User\AppData\Local\Python\pythoncore-3.14-64\Scripts\adk.exe`.)*

The SQLite database (`data/aml_tms.db`) is automatically created and seeded on startup with three demo scenarios:

| Alert ID | Customer | Key Signals | Expected Advisory Signal |
| :--- | :--- | :--- | :--- |
| `ALT-1001` | Aiden Vance (`CUST-001`) | 4× `$9,600` structured `NPP_FAST` (mapped) + 1× `$450` card debit (unmapped), `SMR-001`, `ART-901` (`MULE_NETWORK`) | `HIGH_PRIORITY_REVIEW` |
| `ALT-1002` | Bayside Imports Group (`CUST-002`) | 2× international `WIRE_SWIFT` with `counterparty_id = NULL` (`PA`, `AE`), zero SMRs/media | `INSUFFICIENT_DATA_ESCALATE` |
| `ALT-1003` | Claire Novak (`CUST-003`) | 1× `$45,000` domestic wire to `Harbour Conveyancing Trust Account`, clean history | `STANDARD_REVIEW` |

---

## Running Tests (`pytest`)
```powershell
pytest -v
```

See [`docs/ENGINEERING_DECISIONS.md`](docs/ENGINEERING_DECISIONS.md) for architectural rationale.
