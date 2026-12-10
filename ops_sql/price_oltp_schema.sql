-- ops_sql/price_oltp_schema.sql
-- Normalized (3NF) source model for published negotiated rates, in Cloud SQL (OLTP).
-- One representative release is loaded here (see load_price_oltp.sql); the Snowflake
-- star schema (one row per price fact) is built from it.
--
--   source_file 1─* provider_group 1─* provider_group_member   (TIN + NPI per file-local group)
--   source_file 1─* negotiated_rate *─1 provider_group
--                   negotiated_rate *─1 billing_code
--                   negotiated_rate 1─* negotiated_rate_pos       (place-of-service list → rows, 1NF)
--                   negotiated_rate 1─* negotiated_rate_modifier  (modifier list → rows, 1NF)
--
-- Re-runnable: CREATE ... IF NOT EXISTS. Run as the owner of source_file (ops_app or postgres).

BEGIN;

CREATE TABLE IF NOT EXISTS billing_code (
    billing_code_type  text NOT NULL,                 -- CPT, HCPCS, ...
    billing_code       text NOT NULL,
    description        text,
    PRIMARY KEY (billing_code_type, billing_code)
);

-- A TiC provider_group_id is only unique inside one file, so the key includes the file.
CREATE TABLE IF NOT EXISTS provider_group (
    source_file_id     bigint NOT NULL REFERENCES source_file (source_file_id),
    provider_group_id  text   NOT NULL,
    PRIMARY KEY (source_file_id, provider_group_id)
);

CREATE TABLE IF NOT EXISTS provider_group_member (
    source_file_id     bigint NOT NULL,
    provider_group_id  text   NOT NULL,
    tin_type           text   NOT NULL,               -- ein / npi
    tin                text   NOT NULL,               -- text: keeps leading zeros
    npi                text   NOT NULL,               -- '' when the group lists no NPI
    PRIMARY KEY (source_file_id, provider_group_id, tin_type, tin, npi),
    FOREIGN KEY (source_file_id, provider_group_id)
        REFERENCES provider_group (source_file_id, provider_group_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS negotiated_rate (
    rate_id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_file_id           bigint  NOT NULL,
    source_row               integer NOT NULL,        -- line in the parsed rates.csv (lineage)
    provider_group_id        text    NOT NULL,
    billing_code_type        text    NOT NULL,
    billing_code             text    NOT NULL,
    negotiation_arrangement  text    NOT NULL,        -- ffs, bundle, capitation
    negotiated_type          text    NOT NULL,        -- negotiated, fee schedule, derived, percentage, ...
    negotiated_rate          numeric NOT NULL,
    billing_class            text    NOT NULL,        -- professional / institutional
    expiration_date          date,
    UNIQUE (source_file_id, source_row),
    FOREIGN KEY (source_file_id, provider_group_id)
        REFERENCES provider_group (source_file_id, provider_group_id) ON DELETE CASCADE,
    FOREIGN KEY (billing_code_type, billing_code)
        REFERENCES billing_code (billing_code_type, billing_code)
);

CREATE TABLE IF NOT EXISTS negotiated_rate_pos (
    rate_id   bigint NOT NULL REFERENCES negotiated_rate (rate_id) ON DELETE CASCADE,
    pos_code  text   NOT NULL,                        -- CMS place-of-service code, e.g. 11 = office
    PRIMARY KEY (rate_id, pos_code)
);

CREATE TABLE IF NOT EXISTS negotiated_rate_modifier (
    rate_id   bigint NOT NULL REFERENCES negotiated_rate (rate_id) ON DELETE CASCADE,
    modifier  text   NOT NULL,                        -- e.g. 26 = professional component
    PRIMARY KEY (rate_id, modifier)
);

CREATE INDEX IF NOT EXISTS ix_negotiated_rate_code  ON negotiated_rate (billing_code_type, billing_code);
CREATE INDEX IF NOT EXISTS ix_negotiated_rate_group ON negotiated_rate (source_file_id, provider_group_id);
CREATE INDEX IF NOT EXISTS ix_group_member_npi      ON provider_group_member (npi);

COMMIT;
