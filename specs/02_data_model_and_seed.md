# 02 — Data Model & Synthetic Seed Specification

## 1. Relational Table Definitions (SQLite)

### Table 1: `customers`
| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `customer_id` | `TEXT` | `PRIMARY KEY` | Surrogate customer identifier (pseudonymised) |
| `display_name` | `TEXT` | `NOT NULL` | Synthetic customer or entity name |
| `segment` | `TEXT` | `NOT NULL` | `RETAIL`, `SME`, or `PRIVATE` |
| `kyc_risk_rating` | `TEXT` | `NOT NULL` | `LOW`, `MEDIUM`, `HIGH` |
| `expected_monthly_volume` | `REAL` | `NOT NULL` | Declared baseline monthly transaction volume (AUD) |
| `expected_monthly_txns` | `INTEGER` | `NOT NULL` | Declared baseline monthly transaction count |

### Table 2: `alerts`
| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `alert_id` | `TEXT` | `PRIMARY KEY` | Unique TMS alert ID |
| `customer_id` | `TEXT` | `NOT NULL, FK -> customers` | Primary alerted customer |
| `rule_id` | `TEXT` | `NOT NULL` | Triggered TMS scenario code |
| `rule_name` | `TEXT` | `NOT NULL` | Human-readable rule name |
| `triggered_at` | `TEXT` | `NOT NULL` | ISO-8601 UTC alert generation timestamp |
| `lookback_days` | `INTEGER` | `NOT NULL` | Evaluation window in days |
| `threshold_amount` | `REAL` | `NOT NULL` | Rule monetary threshold (AUD) |
| `observed_amount` | `REAL` | `NOT NULL` | Observed activity amount in window (AUD) |
| `alert_status` | `TEXT` | `NOT NULL` | Always `OPEN_FOR_TRIAGE` in seed data |

### Table 3: `transactions`
| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `txn_id` | `TEXT` | `PRIMARY KEY` | Unique transaction ID |
| `customer_id` | `TEXT` | `NOT NULL, FK -> customers` | Primary customer ID |
| `counterparty_id` | `TEXT` | `NULLABLE` | Counterparty identifier on payment instruction (`NULL` if unmapped) |
| `counterparty_name` | `TEXT` | `NOT NULL` | Counterparty name on payment instruction |
| `direction` | `TEXT` | `NOT NULL` | `INBOUND` or `OUTBOUND` |
| `amount` | `REAL` | `NOT NULL` | Transaction amount (AUD) |
| `channel` | `TEXT` | `NOT NULL` | `NPP_FAST`, `WIRE_SWIFT`, `CASH_BRANCH`, `CARD` |
| `country_code` | `TEXT` | `NOT NULL` | ISO-3166 alpha-2 country code |
| `txn_timestamp` | `TEXT` | `NOT NULL` | ISO-8601 UTC transaction timestamp |
| `property_cash_txn` | `TEXT` | `NOT NULL` | Boolean flag (`"true"` / `"false"`) indicating a cash transaction |
| `property_highrisk_country_txn` | `TEXT` | `NOT NULL` | Boolean flag (`"true"` / `"false"`) indicating a high-risk jurisdiction transaction |
| `property_extremerisk_country_txn` | `TEXT` | `NOT NULL` | Boolean flag (`"true"` / `"false"`) indicating an extreme-risk jurisdiction transaction |
| `property_structured_txn` | `TEXT` | `NOT NULL` | Boolean flag (`"true"` / `"false"`) indicating potential structuring activity |
| `property_wire_txn` | `TEXT` | `NOT NULL` | Boolean flag (`"true"` / `"false"`) indicating a wire transfer |
| `property_international_txn` | `TEXT` | `NOT NULL` | Boolean flag (`"true"` / `"false"`) indicating an international transfer |
| `property_credit_txn` | `TEXT` | `NOT NULL` | Boolean flag (`"true"` / `"false"`) indicating a credit transaction |
| `property_debit_txn` | `TEXT` | `NOT NULL` | Boolean flag (`"true"` / `"false"`) indicating a debit transaction |

### Table 4: `alert_transaction_mapping`
| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `alert_id` | `TEXT` | `NOT NULL, FK -> alerts` | Associated TMS alert ID (`PRIMARY KEY (alert_id, txn_id)`) |
| `txn_id` | `TEXT` | `NOT NULL, FK -> transactions` | Transaction ID linked to the alert (`PRIMARY KEY (alert_id, txn_id)`) |

### Table 5: `smr`
| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `smr_id` | `TEXT` | `PRIMARY KEY` | Prior SMR ID filed involving the customer |
| `customer_id` | `TEXT` | `NOT NULL, FK -> customers` | ID of the customer on which the prior SMR was filed |
| `alert_id` | `TEXT` | `NULLABLE` | Historical alert ID that generated the prior SMR (if applicable) |
| `smr_date` | `TEXT` | `NOT NULL` | ISO-8601 UTC timestamp of the SMR filing |

### Table 6: `negative_media`
| Column | Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `article_id` | `TEXT` | `PRIMARY KEY` | Unique adverse media record ID |
| `entity_name` | `TEXT` | `NOT NULL` | Matched entity name |
| `entity_details` | `TEXT` | `NOT NULL` | Extracted entity attributes (geography, sector/occupation, registration/context) |
| `headline` | `TEXT` | `NOT NULL` | Article headline |
| `typology` | `TEXT` | `NOT NULL` | `MULE_NETWORK`, `FRAUD_SCAM`, `SANCTIONS_EVASION`, `NONE` |
| `source_name` | `TEXT` | `NOT NULL` | Publication or regulatory feed name |
| `published_at` | `TEXT` | `NOT NULL` | ISO-8601 UTC publication date |
| `ingested_at` | `TEXT` | `NOT NULL` | ISO-8601 UTC feed ingestion timestamp |
| `entity_risk_profile` | `TEXT` | `NOT NULL` | Risk profile summary of the entity extracted for investigation |
| `URL` | `TEXT` | `NOT NULL` | Source article URL |

## 2. Purpose-Built Synthetic Demo Scenarios

### Scenario A: `ALT-1001` — High-Risk Multi-Signal Alert (Structuring + Prior SMR + Adverse Media)
- **Customer (`CUST-001`):** `Aiden Vance`, `RETAIL`, `MEDIUM` KYC risk, `expected_monthly_volume = 8000.0`, `expected_monthly_txns = 12`.
- **Alert (`ALT-1001`):** `RULE-STRUCT-01` (*Rapid Sub-Threshold Outbound Structuring*), `triggered_at = 2026-11-30T14:20:00Z`, `lookback_days = 7`, `threshold_amount = 10000.0`, `observed_amount = 38850.0`, `alert_status = OPEN_FOR_TRIAGE`.
- **Transactions (5 holistic txns for `CUST-001`):**
  - `TXN-101` to `TXN-104`: Four outbound `NPP_FAST` transfers of `$9,600.00` each (`counterparty_id = "CP-501"`, `counterparty_name = "Apex Remit Holdings Pty Ltd"`, `country_code = "AU"`, timestamps `2026-11-26T09:15:00Z`, `2026-11-27T11:30:00Z`, `2026-11-28T16:45:00Z`, `2026-11-29T10:05:00Z`) with `property_structured_txn = "true"`, `property_debit_txn = "true"`, and all other `property_*` flags `"false"`.
  - `TXN-105`: One `$450.00` outbound `CARD` debit (`counterparty_id = "CP-502"`, `counterparty_name = "Metro Grocer Sydney"`, `country_code = "AU"`, `txn_timestamp = "2026-11-29T18:20:00Z"`, `property_debit_txn = "true"`, all other `property_*` flags `"false"`). Unalerted baseline customer activity (not mapped in `alert_transaction_mapping`) included to support holistic transaction profiling.
- **Alert–Transaction Mapping (`alert_transaction_mapping`):** `("ALT-1001", "TXN-101")`, `("ALT-1001", "TXN-102")`, `("ALT-1001", "TXN-103")`, `("ALT-1001", "TXN-104")`.
- **Prior SMR (`SMR-001`):** `customer_id = "CUST-001"`, `alert_id = "ALT-0912"`, `smr_date = "2026-09-14T10:00:00Z"`.
- **Negative Media (`ART-901`):** `entity_name = "Apex Remit Holdings Pty Ltd"`, `entity_details = "Jurisdiction: AU; Sector: Remittance / Money Service"`, `headline = "ASIC and law enforcement probe unlicensed remittance mule corridors"`, `typology = "MULE_NETWORK"`, `source_name = "Financial Crime Wire"`, `published_at = 2026-11-18T00:00:00Z`, `ingested_at = 2026-11-28T00:00:00Z`, `entity_risk_profile = "High risk of money mule facilitation and sub-threshold payment aggregation"`, `URL = "https://example.invalid/news/art-901"`.

### Scenario B: `ALT-1002` — Incomplete / Unmapped Counterparty Scenario
- **Customer (`CUST-002`):** `Bayside Imports Group`, `SME`, `HIGH` KYC risk, `expected_monthly_volume = 25000.0`, `expected_monthly_txns = 15`.
- **Alert (`ALT-1002`):** `RULE-CROSSBORDER-04` (*High-Risk Jurisdiction Wire Spike*), `triggered_at = 2026-11-30T18:00:00Z`, `lookback_days = 14`, `threshold_amount = 50000.0`, `observed_amount = 72000.0`, `alert_status = OPEN_FOR_TRIAGE`.
- **Transactions (2 txns):**
  - `TXN-201`: `$40,000.00` outbound `WIRE_SWIFT` (`counterparty_id = NULL`, `counterparty_name = "Meridian Offshore Trading Ltd"`, `country_code = "PA"`, `txn_timestamp = "2026-11-22T08:10:00Z"`) with `property_wire_txn = "true"`, `property_international_txn = "true"`, `property_highrisk_country_txn = "true"`, `property_debit_txn = "true"`, and remaining `property_*` flags `"false"`.
  - `TXN-202`: `$32,000.00` outbound `WIRE_SWIFT` (`counterparty_id = NULL`, `counterparty_name = "Unknown Beneficiary 999"`, `country_code = "AE"`, `txn_timestamp = "2026-11-28T13:40:00Z"`) with `property_wire_txn = "true"`, `property_international_txn = "true"`, `property_debit_txn = "true"`, and remaining `property_*` flags `"false"`.
- **Alert–Transaction Mapping (`alert_transaction_mapping`):** `("ALT-1002", "TXN-201")`, `("ALT-1002", "TXN-202")`.
- **Prior SMR & Negative Media:** Zero matching rows in `smr` or `negative_media` (`PARTIAL` / `UNAVAILABLE` warnings expected for missing/unmapped counterparty details).

### Scenario C: `ALT-1003` — Benign / False-Positive Anomaly Scenario
- **Customer (`CUST-003`):** `Claire Novak`, `PRIVATE`, `LOW` KYC risk, `expected_monthly_volume = 30000.0`, `expected_monthly_txns = 10`.
- **Alert (`ALT-1003`):** `RULE-VOL-02` (*Single-Window Volume Deviation*), `triggered_at = 2026-11-29T09:15:00Z`, `lookback_days = 7`, `threshold_amount = 40000.0`, `observed_amount = 45000.0`, `alert_status = OPEN_FOR_TRIAGE`.
- **Transactions (1 txn):** `TXN-301` (`$45,000.00` outbound `WIRE_SWIFT`, `counterparty_id = "CP-503"`, `counterparty_name = "Harbour Conveyancing Trust Account"`, `country_code = "AU"`, `txn_timestamp = "2026-11-28T15:00:00Z"`) with `property_wire_txn = "true"`, `property_debit_txn = "true"`, and remaining `property_*` flags `"false"`.
- **Alert–Transaction Mapping (`alert_transaction_mapping`):** `("ALT-1003", "TXN-301")`.
- **Prior SMR & Negative Media:** Zero matching rows in `smr` or `negative_media` (`COMPLETE` with zero hits).