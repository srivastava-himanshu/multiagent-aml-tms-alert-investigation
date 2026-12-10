# 04 — Acceptance Criteria & Verification Matrix

Every criterion below must be verified by automated `pytest` tests and CLI execution before final submission.

## 1. Functional Scenario Acceptance Criteria

### AC-01: High-Risk Multi-Signal Investigation (`ALT-1001`)
- **Given** seeded alert `ALT-1001` (`Aiden Vance` sending 4 x `$9,600` structured `NPP_FAST` transfers to `Apex Remit Holdings Pty Ltd` plus 1 x `$450` card debit, prior `SMR-001`, and adverse media `ART-901`)
- **When** the coordinator runs in `offline` mode
- **Then**:
  - `auto_alert.threshold_breach_ratio` equals `3.89` (`38850.0 / 10000.0`) and `auto_alert.data_quality == "COMPLETE"`.
  - `customer_investigation.prior_smr_ids` includes `"SMR-001"`, `customer_investigation.prior_smr_count == 1`, `customer_investigation.unmapped_counterparties == []`, and `customer_investigation.data_quality == "COMPLETE"`.
  - `transaction_profile.txn_count == 5`, `transaction_profile.alerted_txn_count == 4`, `transaction_profile.near_threshold_txn_count == 4`, and `transaction_profile.volume_vs_expected_ratio == 4.86` (`38850.0 / 8000.0`).
  - `negative_media.matched_article_ids` includes `"ART-901"`, `negative_media.typologies_detected` includes `"MULE_NETWORK"`, and `negative_media.data_quality == "COMPLETE"`.
  - `dossier.advisory_signal == "HIGH_PRIORITY_REVIEW"` and `dossier.disposition_authority == "HUMAN_REQUIRED"`.

### AC-02: Incomplete / Unmapped Counterparty Handling (`ALT-1002`)
- **Given** seeded alert `ALT-1002` (`Bayside Imports Group` with two international wires carrying `counterparty_id = NULL` and zero rows in `smr` or `negative_media`)
- **When** the coordinator runs in `offline` mode
- **Then**:
  - `auto_alert.threshold_breach_ratio == 1.44` (`72000.0 / 50000.0`) and `auto_alert.data_quality == "COMPLETE"`.
  - `customer_investigation.data_quality in {"PARTIAL", "UNAVAILABLE"}`, `customer_investigation.unmapped_counterparties` contains both `"Meridian Offshore Trading Ltd"` and `"Unknown Beneficiary 999"`, and `customer_investigation.prior_smr_count == 0`.
  - `transaction_profile.wire_txn_count == 2`, `transaction_profile.international_txn_count == 2`, and `transaction_profile.highrisk_country_txn_count == 1`.
  - `negative_media.matched_article_ids == []` and `negative_media.data_quality == "PARTIAL"` with an unmapped-counterparty screening warning.
  - `dossier.advisory_signal == "INSUFFICIENT_DATA_ESCALATE"` and `dossier.warnings` aggregates all sub-agent caveats.

### AC-03: Benign / False-Positive Anomaly (`ALT-1003`)
- **Given** seeded alert `ALT-1003` (`Claire Novak` single `$45,000` transfer to clean `Harbour Conveyancing Trust Account`, zero prior SMRs, zero adverse media)
- **When** the coordinator runs in `offline` mode
- **Then**:
  - All four sub-agents return `data_quality == "COMPLETE"`.
  - `customer_investigation.prior_smr_count == 0`, `customer_investigation.unmapped_counterparties == []`, and `negative_media.matched_article_ids == []`.
  - `transaction_profile.wire_txn_count == 1` and `transaction_profile.near_threshold_txn_count == 0`.
  - `dossier.advisory_signal == "STANDARD_REVIEW"`.

## 2. Guardrail, Contract & Operational Criteria

### AC-04: Non-Disposition Guardrail Enforcement
- **Given** any generated `InvestigationDossier`
- **Then**:
  - `dossier.disposition_authority` is strictly `"HUMAN_REQUIRED"`.
  - Serialized JSON output contains no autonomous action fields (`auto_closed`, `smr_filed`, `account_blocked`), and passing any undeclared field raises a Pydantic `ValidationError`.
  - Attempting to construct an `InvestigationDossier` with an invalid `advisory_signal` raises a Pydantic `ValidationError`.

### AC-05: Missing Alert Error Handling
- **Given** an unknown `alert_id` (`"ALT-9999"`)
- **When** the coordinator or CLI is invoked
- **Then** a clean domain error (`AlertNotFoundError`) is raised/handled with non-zero CLI exit status and clear error message.

### AC-06: Audit Trail Completeness
- **Given** any completed investigation run
- **Then** `dossier.audit_trail` contains entries for all four sub-agents (`auto_alert_agent`, `customer_investigation_agent`, `transaction_profiler_agent`, `negative_media_agent`), each with `status == "SUCCESS"`, non-negative `duration_ms`, and non-empty `evidence_refs` (when matching records exist).

### AC-07: ADK 2.0 + Gemini Flash Wiring Verification
- **Given** `ExecutionMode.ADK_GEMINI` selected in configuration
- **Then** the coordinator constructs valid Google ADK 2.0 agents configured with Gemini Flash (default `gemini-3.8-flash`, overridable via `GEMINI_MODEL`) and bounded read-only tool callables, verifiable via unit test with a mocked ADK runner (and runnable end-to-end when `GOOGLE_API_KEY` is provided).
