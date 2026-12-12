# 04 — Acceptance Criteria & Verification Matrix

Every criterion below must be verified by automated `pytest` tests and native ADK execution (`adk web aml_tms_agent` / `adk run aml_tms_agent`) before final submission.

## 1. Functional Scenario Acceptance Criteria

### AC-01: High-Risk Multi-Signal Investigation (`ALT-1001`)
- **Given** seeded alert `ALT-1001` (`Aiden Vance` sending 4 × `$9,600` structured `NPP_FAST` transfers mapped to `ALT-1001` plus 1 × `$450` unalerted card debit, prior `SMR-001`, and adverse media `ART-901`)
- **When** the five-stage session-state pipeline executes (`auto_alert_agent` → `customer_investigation_agent` → `transaction_profiler_agent` → `negative_media_agent` → `summary_agent`)
- **Then**:
  - `session.state["alert_id"] == "ALT-1001"` and `session.state["customer_id"] == "CUST-001"`.
  - `auto_alert.threshold_breach_ratio == 3.89` (`38850.0 / 10000.0`, `Decimal` `ROUND_HALF_UP`) and `auto_alert.data_quality == "COMPLETE"`.
  - `customer_investigation.prior_smr_ids` includes `"SMR-001"`, `customer_investigation.prior_smr_count == 1`, `customer_investigation.unmapped_counterparties == []`, and `customer_investigation.data_quality == "COMPLETE"`.
  - `transaction_profile.txn_count == 5`, `transaction_profile.alerted_txn_count == 4`, `transaction_profile.near_threshold_txn_count == 4`, and `transaction_profile.volume_vs_expected_ratio == 4.86` (`38850.0 / 8000.0`).
  - `negative_media.matched_article_ids` includes `"ART-901"`, `negative_media.typologies_detected` includes `"MULE_NETWORK"`, and `negative_media.data_quality == "COMPLETE"`.
  - `dossier.advisory_signal == "HIGH_PRIORITY_REVIEW"` and `dossier.disposition_authority == "HUMAN_REQUIRED"`.

### AC-02: Incomplete / Unmapped Counterparty Handling (`ALT-1002`)
- **Given** seeded alert `ALT-1002` (`Bayside Imports Group` with two international wires carrying `counterparty_id = NULL` and zero rows in `smr` or `negative_media`)
- **When** the five-stage session-state pipeline executes
- **Then**:
  - `auto_alert.threshold_breach_ratio == 1.44` (`72000.0 / 50000.0`) and `auto_alert.data_quality == "COMPLETE"`.
  - `customer_investigation.data_quality == "PARTIAL"`, `customer_investigation.unmapped_counterparties` contains both `"Meridian Offshore Trading Ltd"` and `"Unknown Beneficiary 999"`, and `customer_investigation.prior_smr_count == 0`.
  - `transaction_profile.wire_txn_count == 2`, `transaction_profile.international_txn_count == 2`, and `transaction_profile.highrisk_country_txn_count == 1`.
  - `negative_media.matched_article_ids == []` and `negative_media.data_quality == "PARTIAL"` with an unmapped-counterparty screening warning.
  - `dossier.advisory_signal == "INSUFFICIENT_DATA_ESCALATE"` and `dossier.warnings` aggregates all sub-agent caveats.

### AC-03: Benign / False-Positive Anomaly (`ALT-1003`)
- **Given** seeded alert `ALT-1003` (`Claire Novak` single `$45,000` transfer to clean `Harbour Conveyancing Trust Account`, zero prior SMRs, zero adverse media)
- **When** the five-stage session-state pipeline executes
- **Then**:
  - All four investigative sub-agents return `data_quality == "COMPLETE"`.
  - `customer_investigation.prior_smr_count == 0`, `customer_investigation.unmapped_counterparties == []`, and `negative_media.matched_article_ids == []`.
  - `transaction_profile.wire_txn_count == 1` and `transaction_profile.near_threshold_txn_count == 0`.
  - `dossier.advisory_signal == "STANDARD_REVIEW"`.

---

## 2. Guardrail, Session Isolation & Native ADK 2.0 Criteria

### AC-04: Non-Disposition & Read-Only Guardrail Enforcement (`GR-01`, `GR-02`)
- **Given** any generated `InvestigationDossier` and any read-only SQLite connection
- **Then**:
  - `dossier.disposition_authority` is strictly `"HUMAN_REQUIRED"`.
  - Serialized JSON output contains no autonomous action fields (`auto_closed`, `smr_filed`, `account_blocked`), and passing any undeclared field or invalid `advisory_signal` raises a Pydantic `ValidationError`.
  - `NestedRecordModel` strips `None`-valued LLM noise keys while still rejecting non-`None` extra keys and forbidden autonomous action keys even if `None`.
  - Any SQL `INSERT`/`UPDATE`/`DELETE` attempted through `open_readonly_connection` raises `sqlite3.OperationalError`.

### AC-05: Missing Alert Handling & Multi-Turn Session Isolation
- **Given** an unknown `alert_id` (`"ALT-9999"`) or consecutive investigations (`ALT-1001` followed by `ALT-1003`) within the same ADK session
- **Then**:
  - For `"ALT-9999"`, `collect_alert_details` returns `found=False` and sets `alert_error` in session state; downstream investigative tools return `skipped=True` cleanly without crashing, and `build_investigation_dossier` returns `status == "ALERT_NOT_FOUND"`.
  - Investigating `ALT-1003` after `ALT-1001` in the same session resets prior state keys so zero prior SMR or adverse media data leaks across alerts.

### AC-06: Audit Trail Completeness (`GR-04`)
- **Given** any completed investigation run
- **Then** `dossier.audit_trail` contains entries for all four investigative sub-agents (`auto_alert_agent`, `customer_investigation_agent`, `transaction_profiler_agent`, `negative_media_agent`), each with `status == "SUCCESS"`, `duration_ms >= 0`, and non-empty `evidence_refs` (when matching records exist).

### AC-07: Native Google ADK 2.0 `Workflow`, Parallel Fan-Out / `JoinNode`, Declarative `Agent` & `AgentLoader` Verification
- **Given** the `aml_tms_agent` package
- **Then**:
  - `aml_tms_agent.agent.root_agent` is a `google.adk.workflow.Workflow` with seven exact DAG `edges` executing `transaction_profiler_agent` and `negative_media_agent` in parallel and synchronizing at `join_parallel_investigations` (`JoinNode`) before `summary_agent`:
    `(START, auto_alert_agent)` → `(auto_alert_agent, customer_investigation_agent)` → parallel `(customer_investigation_agent, transaction_profiler_agent)` & `(customer_investigation_agent, negative_media_agent)` → `join_parallel_investigations` → `summary_agent`.
  - Parallel completion in either order produces an identical `InvestigationDossier` and canonical 4-step `audit_trail` with zero lost updates.
  - Each sub-agent is defined declaratively as `Agent(...)` in its own independent module under `aml_tms_agent/sub_agents/<name>/agent.py`, configured with `google.adk.models.Gemini` + `HttpRetryOptions` covering `429`/`503`, `disallow_transfer_to_parent=True`, `disallow_transfer_to_peers=True`, and `GEMINI_MODEL` environment override support.
  - `AgentLoader("aml_tms_agent").load_agent("aml_tms_agent")` discovers and loads `root_agent` cleanly, and `adk web aml_tms_agent` serves `GET /list-apps` (`["aml_tms_agent"]`) and `GET /dev-ui/` (`200`).

### AC-08: Native ADK Artifact & Local Report Export
- **Given** a completed investigation run (e.g. `ALT-1001`)
- **When** `build_investigation_dossier` finishes
- **Then**:
  - Both `<dossier_id>.json` (`application/json`) and `<dossier_id>.md` (`text/markdown`) are saved as ADK Artifacts via `tool_context.save_artifact(...)` and recorded in `session.state["dossier_artifacts"]`.
  - Matching local files are written under `get_output_dir()` (`AML_TMS_OUTPUT_DIR`, defaulting to `<repo_root>/outputs/`), recorded in `session.state["dossier_output_paths"]`, and contain the validated `alert_id`, `advisory_signal`, and `HUMAN_REQUIRED` disposition authority.
