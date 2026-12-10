# Multi-Agent AML TMS Alert Investigation Prototype

A bounded, human-in-the-loop **AML Transaction Monitoring System (TMS) Alert Investigation** multi-agent prototype built with **Google ADK 2.0 (`google-adk`)**, **Gemini Flash (`gemini-3.8-flash`)**, **SQLite**, and **Pydantic v2** using Spec-Driven Development (SDD).

All specifications live in [`specs/`](specs/) and serve as the source of truth:
- [`specs/01_system_and_guardrails.md`](specs/01_system_and_guardrails.md) — Scope & non-negotiable guardrails (`GR-01`–`GR-04`)
- [`specs/02_data_model_and_seed.md`](specs/02_data_model_and_seed.md) — 6-table SQLite schema & synthetic scenarios
- [`specs/03_agent_contracts.md`](specs/03_agent_contracts.md) — Pydantic v2 schemas, tools & orchestration rules
- [`specs/04_acceptance_criteria.md`](specs/04_acceptance_criteria.md) — Verification matrix (`AC-01`–`AC-07`)

---

## Architecture Overview

A deterministic coordinator (`InvestigationCoordinator`) validates the alert and orchestrates four specialised sub-agents over engine-enforced read-only SQLite tools, assembling an auditable `InvestigationDossier`:

1. **`auto_alert_agent`** — Retrieves TMS alert metadata and deterministic `threshold_breach_ratio` from `alerts`.
2. **`customer_investigation_agent`** — Investigates the customer KYC profile (`customers`), prior Suspicious Matter Reports (`smr`), and alert-linked payment counterparties (`alert_transaction_mapping` JOIN `transactions`), flagging unmapped (`counterparty_id IS NULL`) beneficiaries as `PARTIAL`.
3. **`transaction_profiler_agent`** — Consumes deterministic metrics computed in Python/SQL (`compute_transaction_profile`) across **holistic** customer `transactions` in the alert's lookback window (distinguishing alerted vs. unalerted baseline activity and counting all 8 `property_*` boolean flags).
4. **`negative_media_agent`** — Screens the customer and distinct payment counterparty names against `negative_media`, returning matched articles, typologies, risk profiles, and source URLs.

### Non-Negotiable Guardrails
- **GR-01 (Human Disposition Authority):** Outputs are strictly advisory (`HIGH_PRIORITY_REVIEW`, `STANDARD_REVIEW`, `INSUFFICIENT_DATA_ESCALATE`) with `disposition_authority = "HUMAN_REQUIRED"`. All Pydantic contracts use `extra="forbid"` to block undeclared or autonomous action fields.
- **GR-02 (Bounded Read-Only Tools):** All SQLite tools connect using `mode=ro` URI + `PRAGMA query_only = ON`.
- **GR-03 (Deterministic Math):** All aggregations, ratios (`Decimal` `ROUND_HALF_UP`), and structuring counts are calculated in Python/SQL tools, never by the LLM.
- **GR-04 (Audit & Provenance):** Every `InvestigationDossier` captures an `audit_trail` of all four sub-agents with status, timestamps, `duration_ms`, and `evidence_refs`.

---

## Quickstart

### 1. Install dependencies
```bash
pip install -e ".[dev]"
```

### 2. Run in `offline` mode (zero API keys required)
The CLI automatically initializes and seeds `data/aml_tms.db` with the three synthetic scenarios (`ALT-1001`, `ALT-1002`, `ALT-1003`):

```bash
# Scenario A: High-risk multi-signal alert -> HIGH_PRIORITY_REVIEW
python -m aml_tms.cli --alert-id ALT-1001 --mode offline

# Scenario B: Unmapped counterparties (NULL counterparty_id) -> INSUFFICIENT_DATA_ESCALATE
python -m aml_tms.cli --alert-id ALT-1002 --mode offline --format summary

# Scenario C: Benign single-window volume anomaly -> STANDARD_REVIEW
python -m aml_tms.cli --alert-id ALT-1003 --mode offline --format json
```

### 3. Run in live `adk-gemini` mode (Google ADK 2.0 + Gemini Flash)
Set `GOOGLE_API_KEY` (and optionally override `GEMINI_MODEL`, defaulting to `gemini-3.8-flash`):

```bash
export GOOGLE_API_KEY="your-gemini-api-key"
python -m aml_tms.cli --alert-id ALT-1001 --mode adk-gemini
```

### 4. Run via Google ADK Web UI (`adk web`)
`src/aml_tms/agent.py` exports `root_agent` for `adk web` discovery:

```bash
# Live ADK 2.0 + Gemini Flash pipeline in ADK Web UI
export PYTHONPATH=src
export GOOGLE_API_KEY="your-gemini-api-key"
python -m google.adk.cli web src

# Zero-credential offline mode in ADK Web UI
export PYTHONPATH=src
export AML_TMS_EXECUTION_MODE=offline
python -m google.adk.cli web src
```
Select **`aml_tms`** in the ADK Web dropdown and send a message such as `Investigate ALT-1001`, `Investigate ALT-1002`, or `Investigate ALT-1003`.

### 5. Run automated verification suite (`pytest`)
```bash
pytest -v
```

---

## Synthetic Demo Scenarios

| Alert ID | Customer | Key Signals | Expected Advisory Signal |
| :--- | :--- | :--- | :--- |
| `ALT-1001` | Aiden Vance (`CUST-001`) | 4× `$9,600` structured `NPP_FAST` transfers (mapped) + 1× `$450` baseline card debit (unmapped), prior `SMR-001`, adverse media `ART-901` (`MULE_NETWORK`) | `HIGH_PRIORITY_REVIEW` |
| `ALT-1002` | Bayside Imports Group (`CUST-002`) | 2× international `WIRE_SWIFT` transfers with `counterparty_id = NULL` (`PA`, `AE`), zero SMRs/media | `INSUFFICIENT_DATA_ESCALATE` |
| `ALT-1003` | Claire Novak (`CUST-003`) | 1× `$45,000` domestic wire to `Harbour Conveyancing Trust Account`, clean history | `STANDARD_REVIEW` |

See [`docs/ENGINEERING_DECISIONS.md`](docs/ENGINEERING_DECISIONS.md) for architectural rationale and trade-offs.
