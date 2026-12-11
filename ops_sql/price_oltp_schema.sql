-- ops_sql/price_oltp_schema.sql
-- OLTP layer, part 2: the normalized (3NF) source model for published negotiated rates.
-- Runs after ops_sql/schema.sql (which creates source_file, ingestion_job and the
-- provider-mapping tables in the public schema: the pipeline's state DB).
--
--   tic.plan 1-* source_file 1-* tic.provider_group 1-* tic.provider_group_member
--   source_file 1-* tic.negotiated_rate *-1 tic.provider_group
--                   tic.negotiated_rate *-1 tic.billing_code
--                   tic.negotiated_rate 1-* tic.negotiated_rate_pos       (POS list as rows, 1NF)
--                   tic.negotiated_rate 1-* tic.negotiated_rate_modifier  (modifier list as rows)
--
-- public.stg_rates / public.stg_provider_groups are all-text landing tables that
-- `gcloud sql import csv` fills straight from Cloud Storage (no laptop in the path).
-- Re-runnable: every statement is IF NOT EXISTS.

CREATE SCHEMA IF NOT EXISTS tic;

-- A plan is the employer- or product-level file family. Prices are set per network.
CREATE TABLE IF NOT EXISTS tic.plan (
    plan_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    payer         text NOT NULL CHECK (payer IN ('uhc', 'bcbsil')),
    plan_name     text NOT NULL,
    network_name  text NOT NULL,
    UNIQUE (payer, plan_name)
);

ALTER TABLE source_file ADD COLUMN IF NOT EXISTS plan_id    bigint REFERENCES tic.plan (plan_id);
ALTER TABLE source_file ADD COLUMN IF NOT EXISTS silver_uri text;

CREATE TABLE IF NOT EXISTS tic.billing_code (
    billing_code_type  text NOT NULL,
    billing_code       text NOT NULL,
    description        text,
    PRIMARY KEY (billing_code_type, billing_code)
);

-- provider_group_id is unique only inside one file, so the key includes the file.
CREATE TABLE IF NOT EXISTS tic.provider_group (
    source_file_id     bigint NOT NULL REFERENCES source_file (source_file_id),
    provider_group_id  text   NOT NULL,
    PRIMARY KEY (source_file_id, provider_group_id)
);

CREATE TABLE IF NOT EXISTS tic.provider_group_member (
    source_file_id     bigint NOT NULL,
    provider_group_id  text   NOT NULL,
    tin_type           text   NOT NULL,
    tin                text   NOT NULL,     -- digits only, leading zeros kept
    npi                text   NOT NULL,     -- '' when the group lists no NPI
    PRIMARY KEY (source_file_id, provider_group_id, tin_type, tin, npi),
    FOREIGN KEY (source_file_id, provider_group_id)
        REFERENCES tic.provider_group (source_file_id, provider_group_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS tic.negotiated_rate (
    rate_id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_file_id           bigint  NOT NULL,
    source_row               bigint  NOT NULL,   -- line in rates.csv (lineage)
    provider_group_id        text    NOT NULL,
    billing_code_type        text    NOT NULL,
    billing_code             text    NOT NULL,
    negotiation_arrangement  text    NOT NULL,   -- ffs / bundle / capitation
    negotiated_type          text    NOT NULL,   -- negotiated / fee schedule / derived / percentage
    negotiated_rate          numeric NOT NULL CHECK (negotiated_rate >= 0),
    billing_class            text    NOT NULL CHECK (billing_class IN ('professional', 'institutional')),
    expiration_date          date,
    UNIQUE (source_file_id, source_row),
    FOREIGN KEY (source_file_id, provider_group_id)
        REFERENCES tic.provider_group (source_file_id, provider_group_id) ON DELETE CASCADE,
    FOREIGN KEY (billing_code_type, billing_code)
        REFERENCES tic.billing_code (billing_code_type, billing_code)
);

CREATE TABLE IF NOT EXISTS tic.negotiated_rate_pos (
    rate_id   bigint NOT NULL REFERENCES tic.negotiated_rate (rate_id) ON DELETE CASCADE,
    pos_code  text   NOT NULL,                   -- CMS place of service, e.g. 11 = office
    PRIMARY KEY (rate_id, pos_code)
);

CREATE TABLE IF NOT EXISTS tic.negotiated_rate_modifier (
    rate_id   bigint NOT NULL REFERENCES tic.negotiated_rate (rate_id) ON DELETE CASCADE,
    modifier  text   NOT NULL,                   -- e.g. 26 = professional component
    PRIMARY KEY (rate_id, modifier)
);

CREATE INDEX IF NOT EXISTS ix_rate_code  ON tic.negotiated_rate (billing_code_type, billing_code);
CREATE INDEX IF NOT EXISTS ix_rate_group ON tic.negotiated_rate (source_file_id, provider_group_id);
CREATE INDEX IF NOT EXISTS ix_member_npi ON tic.provider_group_member (npi);

-- Landing tables for `gcloud sql import csv` (all text, header row filtered on load).
CREATE TABLE IF NOT EXISTS public.stg_rates (
    provider_group_id text, billing_code text, billing_code_type text,
    negotiation_arrangement text, negotiated_type text, negotiated_rate text,
    billing_class text, service_code text, billing_code_modifier text, expiration_date text,
    source_row bigserial
);
CREATE TABLE IF NOT EXISTS public.stg_provider_groups (
    provider_group_id text, tin_type text, tin text, npi text
);
GRANT ALL ON public.stg_rates, public.stg_provider_groups TO PUBLIC;
GRANT USAGE ON SEQUENCE public.stg_rates_source_row_seq TO PUBLIC;
