-- Operational store (Cloud SQL for PostgreSQL 16).
-- Holds pipeline metadata and reviewed provider mappings, never rates.
-- Safe to re-run: every statement is IF NOT EXISTS.
-- Keep statements free of semicolons inside comments or strings: ops_sql/db.py splits on them.

-- One row per distinct landed file. A file counts once even if many employer indexes
-- point to it (UNIQUE on payer + file_key + sha256).
CREATE TABLE IF NOT EXISTS source_file (
    source_file_id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    payer                    text        NOT NULL CHECK (payer IN ('uhc', 'bcbsil')),
    file_key                 text        NOT NULL,
    file_name                text        NOT NULL,
    object_uri               text        NOT NULL,
    filename_date            text        NOT NULL DEFAULT ''
                             CHECK (filename_date = '' OR filename_date ~ '^\d{4}-\d{2}(-\d{2})?$'),
    internal_last_updated_on text
                             CHECK (internal_last_updated_on IS NULL OR internal_last_updated_on ~ '^\d{4}-\d{2}-\d{2}$'),
    date_mismatch            boolean GENERATED ALWAYS AS (
                                 filename_date <> ''
                                 AND internal_last_updated_on IS NOT NULL
                                 AND left(internal_last_updated_on, length(filename_date)) <> filename_date
                             ) STORED,
    reported_bytes           bigint,
    bytes                    bigint      NOT NULL CHECK (bytes >= 0),
    sha256                   char(64)    NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    first_run_id             text        NOT NULL,
    landed_at                timestamptz NOT NULL,
    created_at               timestamptz NOT NULL DEFAULT now(),
    UNIQUE (payer, file_key, sha256)
);

-- One row per file per pipeline run per stage. Failed downloads have no source_file.
CREATE TABLE IF NOT EXISTS ingestion_job (
    job_id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id          text        NOT NULL,
    stage           text        NOT NULL DEFAULT 'download' CHECK (stage IN ('download', 'parse')),
    payer           text        NOT NULL,
    file_key        text        NOT NULL,
    file_name       text        NOT NULL,
    source_file_id  bigint      REFERENCES source_file (source_file_id),
    status          text        NOT NULL,
    http_status     integer,
    reported_bytes  bigint,
    content_length  bigint,
    bytes_written   bigint      NOT NULL DEFAULT 0,
    mb_per_s        numeric(10, 2),
    error           text        NOT NULL DEFAULT '',
    started_at      timestamptz,
    finished_at     timestamptz,
    seconds         numeric(12, 2),
    loaded_at       timestamptz NOT NULL DEFAULT now(),
    UNIQUE (run_id, stage, payer, file_key),
    CHECK (stage <> 'download'
           OR status IN ('ok', 'skipped_exists', 'size_mismatch', 'not_gzip', 'http_error', 'error'))
);
CREATE INDEX IF NOT EXISTS ingestion_job_source_file_idx ON ingestion_job (source_file_id);

-- Reviewed identity and location for each NPI. NPPES attributes are filled by the
-- resolution stage. Every change here commits with a mapping_audit_event row.
CREATE TABLE IF NOT EXISTS provider_mapping (
    npi             char(10)    PRIMARY KEY CHECK (npi ~ '^\d{10}$'),
    entity_type     smallint    CHECK (entity_type IN (1, 2)),
    provider_name   text,
    taxonomy_code   text,
    practice_city   text,
    practice_state  char(2),
    practice_zip    text,
    is_chicago      boolean,
    mapping_status  text        NOT NULL DEFAULT 'unreviewed'
                    CHECK (mapping_status IN ('unreviewed', 'confirmed', 'corrected', 'excluded')),
    version         integer     NOT NULL DEFAULT 1 CHECK (version >= 1),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    updated_by      text        NOT NULL
);

CREATE TABLE IF NOT EXISTS mapping_audit_event (
    event_id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    npi              char(10)    NOT NULL REFERENCES provider_mapping (npi),
    action           text        NOT NULL CHECK (action IN ('create', 'confirm', 'correct', 'exclude')),
    old_values       jsonb,
    new_values       jsonb       NOT NULL,
    reason           text        NOT NULL CHECK (length(btrim(reason)) > 0),
    actor            text        NOT NULL,
    mapping_version  integer     NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS mapping_audit_event_npi_idx ON mapping_audit_event (npi);

-- Comparisons saved from the dashboard. May stay empty until the app exists.
CREATE TABLE IF NOT EXISTS saved_comparison (
    comparison_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name           text        NOT NULL,
    billing_code   text        NOT NULL,
    filters        jsonb       NOT NULL DEFAULT '{}'::jsonb,
    created_by     text        NOT NULL,
    created_at     timestamptz NOT NULL DEFAULT now()
);
