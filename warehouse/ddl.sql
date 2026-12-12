-- =============================================================================
-- Chicago Health Price Benchmarking: Snowflake star schema
-- =============================================================================
-- Fact grain: one published negotiated price for
--   payer x plan x release x service x provider group (TIN + sorted NPI set)
--   x negotiated_type x billing_class x place of service x modifier set.
--
-- Model decisions (slide 2):
--   1. bridge_provider_group is keyed on (provider_group_sk, npi) and joins to
--      dim_provider on npi AND is_current. It never stores the SCD2 provider_sk,
--      so a new provider version cannot drop rates.
--   2. rate_nk = SHA2 of the grain columns. No file key in it: the same price
--      published in several employer files is one fact row. first_seen_file_sk
--      keeps lineage (= Cloud SQL source_file.source_file_id).
--   3. provider_group_sk = SHA2(tin_type:tin | sorted NPIs). The file's
--      provider_group_id is file-local and is used only inside a load.
--   4. service_code (place of service) is a list per price in the source; it is
--      exploded to one fact row per POS code.
--
-- Snowflake records PRIMARY KEY / UNIQUE / FOREIGN KEY but does not enforce
-- them. Loads MERGE on natural keys, so re-running a load inserts 0 rows.
-- Plan benefit data (deductibles, copays) is out of scope for this warehouse.
-- =============================================================================

CREATE WAREHOUSE IF NOT EXISTS HP_XS
  WAREHOUSE_SIZE = 'XSMALL' AUTO_SUSPEND = 60 AUTO_RESUME = TRUE INITIALLY_SUSPENDED = TRUE;
USE WAREHOUSE HP_XS;

CREATE DATABASE IF NOT EXISTS HEALTH_PRICE;
CREATE SCHEMA IF NOT EXISTS HEALTH_PRICE.STAGING;
CREATE SCHEMA IF NOT EXISTS HEALTH_PRICE.MART;

-- -----------------------------------------------------------------------------
-- Staging: column order matches the parser CSVs exactly (upload as-is).
-- Truncated before each file load; provider_group_id is file-local.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS HEALTH_PRICE.STAGING.STG_RATES (
  provider_group_id       VARCHAR,   -- VARCHAR: parser writes 'inline-N' for inline groups
  billing_code            VARCHAR,
  billing_code_type       VARCHAR,
  negotiation_arrangement VARCHAR,
  negotiated_type         VARCHAR,
  negotiated_rate         NUMBER(14,4),
  billing_class           VARCHAR,
  service_code            VARCHAR,   -- POS code(s); exploded on load
  billing_code_modifier   VARCHAR,
  expiration_date         VARCHAR    -- '9999-12-31' = no expiration published
);

CREATE TABLE IF NOT EXISTS HEALTH_PRICE.STAGING.STG_PROVIDER_GROUPS (
  provider_group_id VARCHAR,         -- VARCHAR: parser writes 'inline-N' for inline groups
  tin_type          VARCHAR,
  tin               VARCHAR,         -- VARCHAR: EINs keep leading zeros
  npi               VARCHAR(10)
);

-- Provider attributes for SCD2 (NPPES lookup + Cloud SQL provider_mapping export)
CREATE TABLE IF NOT EXISTS HEALTH_PRICE.STAGING.STG_PROVIDER_ATTRS (
  npi              VARCHAR(10),
  provider_name    VARCHAR,
  entity_type      VARCHAR,
  primary_taxonomy VARCHAR,
  practice_city    VARCHAR,
  practice_state   VARCHAR,
  practice_zip     VARCHAR(5),
  is_chicago       BOOLEAN,
  mapping_status   VARCHAR,
  mapping_version  INTEGER
);

USE SCHEMA HEALTH_PRICE.MART;

-- -----------------------------------------------------------------------------
-- Dimensions
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS DIM_PAYER (
  payer_sk   INTEGER IDENTITY(1,1) PRIMARY KEY,
  payer_code VARCHAR NOT NULL UNIQUE,      -- 'uhc', 'bcbsil'
  payer_name VARCHAR
);

CREATE TABLE IF NOT EXISTS DIM_PLAN (
  plan_sk       INTEGER IDENTITY(1,1) PRIMARY KEY,
  payer_sk      INTEGER NOT NULL REFERENCES DIM_PAYER (payer_sk),
  plan_name     VARCHAR NOT NULL,          -- e.g. 'Choice-Plus_8'
  network_name  VARCHAR,                   -- e.g. 'Choice Plus'
  administrator VARCHAR,                   -- e.g. 'UMR' (TPA for self-funded plans)
  UNIQUE (payer_sk, plan_name)
);

CREATE TABLE IF NOT EXISTS DIM_RELEASE (
  release_sk      INTEGER IDENTITY(1,1) PRIMARY KEY,
  payer_sk        INTEGER NOT NULL REFERENCES DIM_PAYER (payer_sk),
  filename_date   DATE NOT NULL,           -- date in the published file name
  last_updated_on DATE,                    -- date inside the file header
  date_mismatch   BOOLEAN,                 -- both kept, mismatch flagged
  UNIQUE (payer_sk, filename_date, last_updated_on)
);

CREATE TABLE IF NOT EXISTS DIM_SERVICE (
  service_sk        INTEGER IDENTITY(1,1) PRIMARY KEY,
  billing_code_type VARCHAR NOT NULL,      -- 'CPT', 'HCPCS', ...
  billing_code      VARCHAR NOT NULL,
  service_label     VARCHAR,
  UNIQUE (billing_code_type, billing_code)
);

CREATE TABLE IF NOT EXISTS DIM_PLACE_OF_SERVICE (
  pos_code  VARCHAR PRIMARY KEY,           -- CMS POS code, or payer custom code
  pos_name  VARCHAR,
  is_custom BOOLEAN NOT NULL DEFAULT FALSE -- e.g. UHC 'CSTM-00'
);

-- SCD2: one row per NPI per attribute version
CREATE TABLE IF NOT EXISTS DIM_PROVIDER (
  provider_sk      INTEGER IDENTITY(1,1) PRIMARY KEY,
  npi              VARCHAR(10) NOT NULL,
  provider_name    VARCHAR,
  entity_type      VARCHAR,                -- individual / organization
  primary_taxonomy VARCHAR,
  practice_city    VARCHAR,
  practice_state   VARCHAR,
  practice_zip     VARCHAR(5),
  is_chicago       BOOLEAN,                -- NULL until NPPES attributes arrive
  mapping_status   VARCHAR,                -- Cloud SQL provider_mapping.mapping_status
  mapping_version  INTEGER,                -- Cloud SQL provider_mapping.version
  valid_from       TIMESTAMP_NTZ NOT NULL,
  valid_to         TIMESTAMP_NTZ,          -- NULL for the current version
  is_current       BOOLEAN NOT NULL,
  UNIQUE (npi, valid_from)
);

CREATE TABLE IF NOT EXISTS DIM_PROVIDER_GROUP (
  provider_group_sk VARCHAR(64) PRIMARY KEY,  -- SHA2(tin_type:tin | sorted NPIs)
  tin_type          VARCHAR NOT NULL,
  tin               VARCHAR NOT NULL,
  npi_count         INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS BRIDGE_PROVIDER_GROUP (
  provider_group_sk VARCHAR(64) NOT NULL REFERENCES DIM_PROVIDER_GROUP (provider_group_sk),
  npi               VARCHAR(10) NOT NULL,     -- joins DIM_PROVIDER on npi AND is_current
  PRIMARY KEY (provider_group_sk, npi)
);

-- Lineage: mirrors Cloud SQL source_file (file_sk = source_file.source_file_id)
CREATE TABLE IF NOT EXISTS DIM_SOURCE_FILE (
  file_sk         INTEGER PRIMARY KEY,
  payer_sk        INTEGER REFERENCES DIM_PAYER (payer_sk),
  plan_sk         INTEGER REFERENCES DIM_PLAN (plan_sk),
  release_sk      INTEGER REFERENCES DIM_RELEASE (release_sk),
  file_name       VARCHAR NOT NULL,
  sha256          VARCHAR(64) NOT NULL
);

-- -----------------------------------------------------------------------------
-- Fact
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS FACT_NEGOTIATED_RATE (
  rate_nk                 VARCHAR(64) PRIMARY KEY,  -- SHA2 of grain columns, no file key
  payer_sk                INTEGER NOT NULL REFERENCES DIM_PAYER (payer_sk),
  plan_sk                 INTEGER NOT NULL REFERENCES DIM_PLAN (plan_sk),
  release_sk              INTEGER NOT NULL REFERENCES DIM_RELEASE (release_sk),
  service_sk              INTEGER NOT NULL REFERENCES DIM_SERVICE (service_sk),
  provider_group_sk       VARCHAR(64) NOT NULL REFERENCES DIM_PROVIDER_GROUP (provider_group_sk),
  pos_code                VARCHAR NOT NULL REFERENCES DIM_PLACE_OF_SERVICE (pos_code),
  negotiated_type         VARCHAR NOT NULL,         -- negotiated / fee schedule / percentage / ...
  billing_class           VARCHAR NOT NULL,         -- professional / institutional
  modifier_set            VARCHAR NOT NULL DEFAULT '',  -- sorted, '|'-joined; '' = none
  negotiation_arrangement VARCHAR,                  -- ffs / bundle / capitation
  negotiated_rate         NUMBER(14,4) NOT NULL,    -- lowest value if the source conflicts
  is_comparable           BOOLEAN NOT NULL,         -- dollar-valued type (negotiated, fee schedule, derived)
  has_rate_conflict       BOOLEAN NOT NULL,         -- same grain published with different rates
  source_row_count        INTEGER NOT NULL,         -- source rows collapsed into this fact row
  expiration_date         DATE,                     -- 9999-12-31 = none published
  first_seen_file_sk      INTEGER REFERENCES DIM_SOURCE_FILE (file_sk),  -- lineage only
  load_run_id             VARCHAR NOT NULL,
  loaded_at               TIMESTAMP_NTZ NOT NULL DEFAULT CURRENT_TIMESTAMP()
);

-- -----------------------------------------------------------------------------
-- Reference seeds (re-runnable)
-- -----------------------------------------------------------------------------
MERGE INTO DIM_SERVICE t
USING (SELECT column1 AS billing_code_type, column2 AS billing_code, column3 AS service_label
       FROM VALUES
         ('CPT', '45378', 'Colonoscopy, diagnostic'),
         ('CPT', '70553', 'MRI brain without then with contrast'),
         ('CPT', '73721', 'MRI lower-extremity joint (e.g. knee) without contrast'),
         ('CPT', '80053', 'Comprehensive metabolic panel'),
         ('CPT', '99213', 'Office visit, established patient, low complexity')) s
ON t.billing_code_type = s.billing_code_type AND t.billing_code = s.billing_code
WHEN NOT MATCHED THEN INSERT (billing_code_type, billing_code, service_label)
  VALUES (s.billing_code_type, s.billing_code, s.service_label);

MERGE INTO DIM_PLACE_OF_SERVICE t
USING (SELECT column1 AS pos_code, column2 AS pos_name, column3 AS is_custom
       FROM VALUES
         ('02', 'Telehealth (not in patient home)', FALSE),
         ('10', 'Telehealth in patient home', FALSE),
         ('11', 'Office', FALSE),
         ('12', 'Home', FALSE),
         ('19', 'Off-campus outpatient hospital', FALSE),
         ('20', 'Urgent care facility', FALSE),
         ('21', 'Inpatient hospital', FALSE),
         ('22', 'On-campus outpatient hospital', FALSE),
         ('23', 'Emergency room, hospital', FALSE),
         ('24', 'Ambulatory surgical center', FALSE),
         ('49', 'Independent clinic', FALSE),
         ('81', 'Independent laboratory', FALSE),
         ('CSTM-00', 'UHC custom code (meaning not documented in file)', TRUE),
         ('UNSPECIFIED', 'No place of service published', TRUE)) s
ON t.pos_code = s.pos_code
WHEN NOT MATCHED THEN INSERT (pos_code, pos_name, is_custom)
  VALUES (s.pos_code, s.pos_name, s.is_custom);

SHOW TABLES IN SCHEMA HEALTH_PRICE.MART;
