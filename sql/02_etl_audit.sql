-- Satu baris per eksekusi pipeline (DAG run)
CREATE TABLE IF NOT EXISTS etl_audit.run_log (
    run_id        TEXT PRIMARY KEY,
    dag_id        TEXT NOT NULL,
    started_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at   TIMESTAMPTZ,
    status        TEXT NOT NULL DEFAULT 'RUNNING' CHECK (status IN ('RUNNING','SUCCESS','FAILED')),
    note          TEXT
);

-- Satu baris per tahap/tabel dalam sebuah run (row count tiap tahap)
CREATE TABLE IF NOT EXISTS etl_audit.load_log (
    log_id         BIGSERIAL PRIMARY KEY,
    run_id         TEXT NOT NULL REFERENCES etl_audit.run_log(run_id),
    step           TEXT NOT NULL,        -- ingest | stage | transform | load | ml | export
    object_name    TEXT NOT NULL,        -- nama tabel / objek
    rows_in        BIGINT,
    rows_out       BIGINT,
    rows_rejected  BIGINT DEFAULT 0,
    status         TEXT NOT NULL CHECK (status IN ('SUCCESS','FAILED','SKIPPED')),
    attempt        INT NOT NULL DEFAULT 1,
    started_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at    TIMESTAMPTZ,
    error_message  TEXT
);

-- Metadata teknis + lineage tingkat sumber: apa yang masuk Bronze, kapan, dari mana
CREATE TABLE IF NOT EXISTS etl_audit.ingestion_log (
    ingestion_id   BIGSERIAL PRIMARY KEY,
    run_id         TEXT NOT NULL REFERENCES etl_audit.run_log(run_id),
    source_name    TEXT NOT NULL,
    source_url     TEXT,
    license        TEXT,
    is_synthetic   BOOLEAN NOT NULL DEFAULT FALSE,
    landing_file   TEXT NOT NULL,
    bronze_key     TEXT NOT NULL,        -- object key di MinIO
    sha256         TEXT NOT NULL,
    size_bytes     BIGINT NOT NULL,
    row_count      BIGINT,
    ingested_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Hasil quality gate per aturan
CREATE TABLE IF NOT EXISTS etl_audit.dq_result (
    dq_id        BIGSERIAL PRIMARY KEY,
    run_id       TEXT NOT NULL REFERENCES etl_audit.run_log(run_id),
    gate         TEXT NOT NULL,          -- G1_extract | G2_transform | G3_load
    rule_id      TEXT NOT NULL,
    rule_desc    TEXT NOT NULL,
    rows_checked BIGINT NOT NULL,
    rows_failed  BIGINT NOT NULL,
    threshold    NUMERIC,                -- batas maksimum persen gagal yang diizinkan
    action       TEXT NOT NULL CHECK (action IN ('HALT','QUARANTINE','WARN')),
    passed       BOOLEAN NOT NULL,
    checked_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Baris yang ditolak, beserta alasan (data tidak hilang, bisa diaudit)
CREATE TABLE IF NOT EXISTS etl_audit.quarantine (
    quarantine_id BIGSERIAL PRIMARY KEY,
    run_id        TEXT NOT NULL REFERENCES etl_audit.run_log(run_id),
    source_name   TEXT NOT NULL,
    row_ref       TEXT,                  -- mis. listener_id / nomor baris
    rule_id       TEXT NOT NULL,
    reason        TEXT NOT NULL,
    payload       JSONB NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Lineage antar layer: dari objek mana ke objek mana, lewat transformasi apa
CREATE TABLE IF NOT EXISTS etl_audit.lineage_edge (
    edge_id       BIGSERIAL PRIMARY KEY,
    run_id        TEXT NOT NULL REFERENCES etl_audit.run_log(run_id),
    from_layer    TEXT NOT NULL,         -- landing | bronze | staging | silver | dw | gold | bi
    from_object   TEXT NOT NULL,
    to_layer      TEXT NOT NULL,
    to_object     TEXT NOT NULL,
    transform     TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_load_log_run ON etl_audit.load_log(run_id);
CREATE INDEX IF NOT EXISTS ix_quarantine_run ON etl_audit.quarantine(run_id, rule_id);
CREATE INDEX IF NOT EXISTS ix_dq_run ON etl_audit.dq_result(run_id, gate);
