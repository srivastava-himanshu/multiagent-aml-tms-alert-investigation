# Multi-Agent AML TMS Alert Investigation — Project Presentation & Walkthrough

> **Bounded, Human-in-the-Loop Financial Crime Triage built natively on Google ADK 2.0 (`Workflow`), Gemini Flash (`gemini-3.5-flash-lite`), SQLite, and Pydantic v2.**

---

## 1. Project Overview

### What This System Solves
When an Anti-Money Laundering (AML) Transaction Monitoring System (TMS) raises an alert, L1/L2 Financial Crime investigators typically pivot manually across multiple disconnected systems—alert rules, customer KYC records, historical Suspicious Matter Reports (SMRs), raw transaction ledgers, and adverse media feeds—before deciding whether to escalate or clear the alert.

This prototype automates the **evidence-gathering, deterministic profiling, and advisory synthesis** stages using five specialised, read-only AI agents orchestrated by a native **Google ADK 2.0 `Workflow`**, producing an auditable **`InvestigationDossier`** while strictly preserving **human disposition authority**.

### Built with Spec-Driven Development (SDD)
Every table, agent contract, guardrail, and test case in this repository is derived from versioned specifications in [`specs/`](../specs/)—treating specifications as the single source of truth before code is written or refactored:

| Specification | Responsibility | Verified By |
| :--- | :--- | :--- |
| [`specs/01_system_and_guardrails.md`](../specs/01_system_and_guardrails.md) | Scope, native ADK 2.0 architecture standards, and non-negotiable guardrails (`GR-01`–`GR-04`) | Code structure & guardrail unit tests |
| [`specs/02_data_model_and_seed.md`](../specs/02_data_model_and_seed.md) | 6-table relational SQLite schema (including decoupled `transactions` + `alert_transaction_mapping`) and 3 synthetic demo scenarios | `tests/test_database_and_contracts.py` |
| [`specs/03_agent_contracts.md`](../specs/03_agent_contracts.md) | Strict Pydantic v2 schemas, session-state handoff keys, and behavioral tool contracts for all 5 sub-agents | `tests/test_sub_agents_session_flow.py` |
| [`specs/04_acceptance_criteria.md`](../specs/04_acceptance_criteria.md) | End-to-end acceptance matrix (`AC-01`–`AC-08`) covering risk scenarios, guardrails, parallel safety, and artifact export | Full `pytest` suite (**16 passing tests**) |

### Native Google ADK 2.0 Workflow Architecture
A single root `Workflow` ([`aml_tms_agent/agent.py`](../aml_tms_agent/agent.py)) connects five independent, declaratively defined `Agent(...)` sub-agents under `aml_tms_agent/sub_agents/`. After resolving the alert and customer context, **transaction profiling** and **negative media screening** execute **concurrently in parallel** over disjoint session-state keys and synchronise at a native `JoinNode` barrier before assembling the final dossier:

```mermaid
flowchart TD
    U["Investigator Prompt (e.g. 'Investigate ALT-1001')"] --> S((START))
    S --> A["1. auto_alert_agent<br/>Alert metadata & breach ratio"]
    A --> C["2. customer_investigation_agent<br/>KYC baseline, prior SMRs & counterparties"]
    C --> P["3a. transaction_profiler_agent (Parallel)<br/>Holistic vs. alerted metrics & 8 property_* flags"]
    C --> M["3b. negative_media_agent (Parallel)<br/>Customer & counterparty adverse media screening"]
    P --> J{{"join_parallel_investigations<br/>(ADK 2.0 JoinNode Barrier)"}}
    M --> J
    J --> SUM["4. summary_agent<br/>Validate InvestigationDossier + Export JSON & MD Artifacts"]
    SUM --> OUT["Advisory Dossier (HUMAN_REQUIRED)<br/>Chat Summary + ADK Artifacts Tab + outputs/"]
```

### Non-Negotiable Financial Crime Guardrails
- **GR-01 — Human Disposition Authority:** Outputs are strictly advisory (`HIGH_PRIORITY_REVIEW`, `STANDARD_REVIEW`, `INSUFFICIENT_DATA_ESCALATE`) with `disposition_authority = "HUMAN_REQUIRED"`. Strict Pydantic `extra="forbid"` rejects autonomous action fields (`auto_closed`, `smr_filed`, `account_blocked`).
- **GR-02 — Engine-Enforced Read-Only Tools:** Every SQLite query opens the database via `file:...?mode=ro` URI + `PRAGMA query_only = ON`, preventing any write/update/delete at the database engine layer.
- **GR-03 — Deterministic Financial Math:** All totals, averages, structuring counts, and ratios (`Decimal` `ROUND_HALF_UP`) are computed in Python/SQL tools and validated into Pydantic contracts—never left to LLM arithmetic.
- **GR-04 — End-to-End Audit & Provenance:** Every sub-agent writes a race-free `AuditStep` (`duration_ms`, timestamps, warnings, and exact `evidence_refs` record IDs) assembled into `InvestigationDossier.audit_trail` and exported as downloadable `.json` and `.md` artifacts.

---

## 2. Local Project Setup & Execution

### Prerequisites
- **Python 3.11+** and **Git**
- A free **Google Gemini API key** from Google AI Studio (no credit card required on Free Tier)

### Step 1 — Clone the Repository & Install Dependencies
```powershell
git clone https://github.com/srivastava-himanshu/multiagent-aml-tms-alert-investigation.git
cd multiagent-aml-tms-alert-investigation
pip install -e ".[dev]"
```
*(The repository ships with a pre-seeded synthetic SQLite database at `data/aml_tms.db`—no external database setup is required.)*

### Step 2 — Get a Free Gemini API Key
1. Go to **[Google AI Studio](https://aistudio.google.com/)** and sign in with a Google account.
2. Click **Get API key** in the left navigation bar.
3. Click **Create API key** (select or create a free Google Cloud project when prompted) and copy the generated key.

### Step 3 — Configure `aml_tms_agent/.env`
Copy the committed template file to `.env` inside `aml_tms_agent/` (gitignored so your key is never committed):

```powershell
# PowerShell
Copy-Item aml_tms_agent\.env.example aml_tms_agent\.env
```
```bash
# Bash / macOS / Linux
cp aml_tms_agent/.env.example aml_tms_agent/.env
```

Open `aml_tms_agent/.env` and replace `your-gemini-api-key` with the key from Step 2:
```dotenv
GOOGLE_GENAI_USE_VERTEXAI=FALSE
GOOGLE_API_KEY=your-real-gemini-api-key
GEMINI_MODEL=gemini-3.5-flash-lite
```
*(Google ADK automatically loads `aml_tms_agent/.env` on startup. All sub-agents include exponential-backoff retries via `HttpRetryOptions` to recover smoothly from free-tier RPM spikes.)*

### Step 4 — Launch ADK Web UI from `aml_tms_agent/`
Navigate into the `aml_tms_agent` folder (which contains the root `agent.py`) and start `adk web`:

```powershell
cd aml_tms_agent
adk web --port 8000
```
*(Windows PATH tip: if `adk` is not on your `PATH`, run `python -m google.adk.cli web . --port 8000`.)*

Open **`http://127.0.0.1:8000`** in your browser, confirm **`aml_tms_agent`** is selected, and enter any sample prompt below.

### Step 5 — Sample Alerts to Test

| Prompt to Enter in ADK Web | Customer | Scenario Highlight | Expected Advisory Signal |
| :--- | :--- | :--- | :--- |
| `Investigate ALT-1001` | **Aiden Vance** (`CUST-001`) | 4× `$9,600` structured `NPP_FAST` transfers (mapped to alert) + 1× `$450` baseline card debit (unmapped), prior `SMR-001`, adverse media `ART-901` (`MULE_NETWORK`) | **`HIGH_PRIORITY_REVIEW`** |
| `Investigate ALT-1002` | **Bayside Imports Group** (`CUST-002`) | 2× international `WIRE_SWIFT` transfers (`PA`, `AE`) with `counterparty_id = NULL` (`Meridian Offshore Trading Ltd`, `Unknown Beneficiary 999`), zero SMRs/media | **`INSUFFICIENT_DATA_ESCALATE`** |
| `Investigate ALT-1003` | **Claire Novak** (`CUST-003`) | Single `$45,000` domestic wire to `Harbour Conveyancing Trust Account`, clean KYC/SMR/media history | **`STANDARD_REVIEW`** |
| `Investigate ALT-9999` | *(Unknown Alert)* | Missing-alert resilience check—downstream sub-agents short-circuit cleanly without crashing | **`ALERT_NOT_FOUND`** |

### Optional — Run the Automated Verification Suite (Zero API Keys Required)
From the repository root:
```powershell
pytest -v
```
All **16 automated tests** verify the 6-table schema, read-only SQLite enforcement, deterministic math, parallel completion safety, non-disposition guardrails, ADK 2.0 `Workflow` / `AgentLoader` wiring, and artifact export.

---

## 3. Sample Investigation Output Showcase (`ALT-1001`)

Every completed run in `adk web` produces:
1. A conversational **Investigator Summary** directly in the chat window,
2. One-click downloadable **JSON** (`<dossier_id>.json`) and **Markdown** (`<dossier_id>.md`) files in the **ADK Web `Artifacts` tab**, and
3. Local archive copies in the gitignored `outputs/` folder.

Below is an **authentic Investigation Dossier** generated directly by `summary_agent` for `ALT-1001`:

> ### AML TMS Investigation Dossier — `DOS-ALT-1001-42D0311B`
>
> | Field | Value |
> | :--- | :--- |
> | **Alert ID** | `ALT-1001` (`RULE-STRUCT-01` — Rapid Sub-Threshold Outbound Structuring) |
> | **Customer** | Aiden Vance (`CUST-001` \| RETAIL \| KYC: MEDIUM) |
> | **Generated At (UTC)** | `2026-12-12T23:26:02Z` |
> | **Advisory Signal** | **`HIGH_PRIORITY_REVIEW`** |
> | **Disposition Authority** | **`HUMAN_REQUIRED`** *(Advisory only — human decision required)* |
>
> **1. Executive Summary**
> Advisory Signal: `HIGH_PRIORITY_REVIEW` (Human review required). Alert `ALT-1001` (`RULE-STRUCT-01`: Rapid Sub-Threshold Outbound Structuring) triggered for Aiden Vance (`CUST-001`, RETAIL, MEDIUM KYC risk) with observed activity AUD 38,850.00 vs. threshold AUD 10,000.00 (`3.89x`). Holistic 7-day profile covers 5 transaction(s) (4 mapped to alert) totalling AUD 38,850.00 (`4.86x` expected monthly volume), including 4 structured, 0 wire, and 0 high-risk jurisdiction transaction(s). Customer history shows 1 prior SMR (`SMR-001`) and 1 adverse media hit (`MULE_NETWORK`).
>
> **2. Alert & Threshold Context (`auto_alert_agent`)**
> - **Data Quality:** `COMPLETE`
> - **Lookback Window:** 7 days ending `2026-11-30T14:20:00Z`
> - **Observed vs. Threshold:** AUD 38,850.00 / AUD 10,000.00 (`3.89x`)
>
> **3. Customer, Counterparties & Prior SMRs (`customer_investigation_agent`)**
> - **Data Quality:** `COMPLETE`
> - **Declared Baseline:** AUD 8,000.00/mo (12 txns/mo)
> - **Prior SMRs:** 1 (`SMR-001`)
> - **Mapped Counterparties:** Apex Remit Holdings Pty Ltd `[CP-501]`
> - **Unmapped Counterparties (`NULL` ID):** None
>
> **4. Deterministic Transaction Profile (`transaction_profiler_agent`)**
> - **Data Quality:** `COMPLETE`
> - **Holistic Activity:** 5 txn(s), AUD 38,850.00 (`4.86x` expected monthly volume)
> - **Alert-Mapped Activity:** 4 txn(s), AUD 38,400.00
> - **Risk Flags:** `structured=4`, `wire=0`, `international=0`, `highrisk_country=0`, `extremerisk_country=0`, `cash=0`
>
> **5. Negative Media Screening (`negative_media_agent`)**
> - **Data Quality:** `COMPLETE`
> - **Screened Entities:** Aiden Vance, Apex Remit Holdings Pty Ltd
> - **Matched Articles:** `ART-901`
> - **Typologies Detected:** `MULE_NETWORK`
>   - **`ART-901`** (Apex Remit Holdings Pty Ltd — `MULE_NETWORK`): *ASIC and law enforcement probe unlicensed remittance mule corridors* (`https://example.invalid/news/art-901`)
>
> **6. Warnings & Data Quality Caveats**
> - None
>
> **7. Audit Trail**
> | Sub-Agent | Status | Duration (ms) | Evidence Refs |
> | :--- | :---: | :---: | :---: |
> | `auto_alert_agent` | `SUCCESS` | 1 | 1 |
> | `customer_investigation_agent` | `SUCCESS` | 1 | 10 |
> | `transaction_profiler_agent` | `SUCCESS` | 0 | 9 |
> | `negative_media_agent` | `SUCCESS` | 0 | 1 |

---

### Visual Evidence (Optional Screenshots / Demo Recording)
When sharing this document on GitHub, Confluence, or in a slide deck, attach captures from a live `adk web` session (e.g., under `docs/assets/`):
- **Screenshot 1 — ADK Web Workflow Graph:** Shows the parallel fan-out (`transaction_profiler_agent` + `negative_media_agent`) and `join_parallel_investigations` `JoinNode`.
- **Screenshot 2 — Investigator Chat Output:** Shows `Investigate ALT-1001` (or `ALT-1002` highlighting `PARTIAL` unmapped-counterparty warnings and `INSUFFICIENT_DATA_ESCALATE`).
- **Screenshot 3 — ADK Web `Artifacts` & `State` Tabs:** Shows one-click downloadable `DOS-ALT-1001-*.json` and `.md` artifacts alongside the `audit_trail`.
- **Companion Video Link (90–120s):** Link to a short screen recording demonstrating `ALT-1001` end-to-end and downloading the JSON/Markdown dossier artifact.
