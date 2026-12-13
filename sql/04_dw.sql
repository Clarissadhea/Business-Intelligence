-- Data Warehouse (Kimball Galaxy Schema): 3 tabel fakta, 6 dimensi
CREATE TABLE IF NOT EXISTS dw.dim_country (
    country_key  SERIAL PRIMARY KEY,
    country_name TEXT NOT NULL UNIQUE,
    iso3         CHAR(3) NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS dw.dim_platform (
    platform_key  INT PRIMARY KEY,                 -- 0 = tidak spesifik
    platform_name TEXT NOT NULL UNIQUE
);
INSERT INTO dw.dim_platform (platform_key, platform_name)
VALUES (0, 'Tidak spesifik') ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS dw.dim_artist (
    artist_key        SERIAL PRIMARY KEY,
    artist_name       TEXT NOT NULL UNIQUE,
    mb_name           TEXT,
    artist_country    TEXT,
    artist_type       TEXT,
    artist_begin_year INT,
    main_genre        TEXT,                        -- NULL bila tidak punya padanan di 12 genre panel
    mb_url            TEXT,
    accessed_date     DATE
);
CREATE TABLE IF NOT EXISTS dw.dim_indicator (
    indicator_key  SERIAL PRIMARY KEY,
    indicator_code TEXT NOT NULL UNIQUE,
    indicator_name TEXT NOT NULL,
    unit           TEXT,
    source_name    TEXT
);
CREATE TABLE IF NOT EXISTS dw.dim_daypart (
    daypart_key  SERIAL PRIMARY KEY,
    daypart_name TEXT NOT NULL UNIQUE,
    start_hour   INT NOT NULL CHECK (start_hour BETWEEN 0 AND 23),
    end_hour     INT NOT NULL CHECK (end_hour BETWEEN 0 AND 23)
);
-- SCD Tipe 2
CREATE TABLE IF NOT EXISTS dw.dim_listener (
    listener_key         BIGSERIAL PRIMARY KEY,
    listener_id          INT NOT NULL,
    age                  SMALLINT NOT NULL CHECK (age BETWEEN 5 AND 100),
    age_group            TEXT NOT NULL,
    is_minor             BOOLEAN NOT NULL,
    subscription_type    TEXT NOT NULL CHECK (subscription_type IN ('Free','Premium','Family','Student')),
    is_paid              BOOLEAN NOT NULL,
    top_genre            TEXT NOT NULL,
    top_mood             TEXT NOT NULL,
    discover_weekly_user BOOLEAN NOT NULL,
    uses_offline_mode    BOOLEAN NOT NULL,
    podcasts_too         BOOLEAN NOT NULL,
    valid_from           DATE NOT NULL,
    valid_to             DATE,
    is_current           BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_dim_listener_current
    ON dw.dim_listener(listener_id) WHERE is_current;

-- Fakta 1. Grain: satu pendengar pada satu snapshot
CREATE TABLE IF NOT EXISTS dw.fact_listener_behavior (
    listener_behavior_key   BIGSERIAL PRIMARY KEY,
    listener_key            BIGINT NOT NULL REFERENCES dw.dim_listener(listener_key),
    country_key             INT    NOT NULL REFERENCES dw.dim_country(country_key),
    platform_key            INT    NOT NULL REFERENCES dw.dim_platform(platform_key),
    artist_key              INT    NOT NULL REFERENCES dw.dim_artist(artist_key),
    snapshot_date           DATE   NOT NULL,
    daily_listening_minutes INT    NOT NULL CHECK (daily_listening_minutes >= 0),
    songs_per_day           INT    NOT NULL CHECK (songs_per_day >= 0),
    playlists_count         INT    NOT NULL CHECK (playlists_count >= 0),
    skip_rate_pct           NUMERIC(5,1) NOT NULL CHECK (skip_rate_pct BETWEEN 0 AND 100),
    minutes_per_song        NUMERIC(8,2),            -- rasio non-aditif; agregasi = SUM(menit)/SUM(lagu)
    is_heavy_listener       BOOLEAN NOT NULL,
    is_home_artist          BOOLEAN NOT NULL,
    is_outlier_mps          BOOLEAN NOT NULL DEFAULT FALSE,  -- flag, bukan dibuang (lihat aturan DQ)
    residual_z              NUMERIC(8,3),                    -- z-robust residual regresi menit~lagu
    is_anomaly_residual     BOOLEAN NOT NULL DEFAULT FALSE,  -- |z| > 3 (aturan G2-06b), flag bukan dibuang
    run_id                  TEXT NOT NULL REFERENCES etl_audit.run_log(run_id),
    UNIQUE (listener_key, snapshot_date)
);
-- Fakta 2. Grain: satu negara per indikator per tahun referensi
CREATE TABLE IF NOT EXISTS dw.fact_country_indicator (
    country_key     INT NOT NULL REFERENCES dw.dim_country(country_key),
    indicator_key   INT NOT NULL REFERENCES dw.dim_indicator(indicator_key),
    reference_year  INT NOT NULL,
    indicator_value NUMERIC NOT NULL,
    run_id          TEXT NOT NULL REFERENCES etl_audit.run_log(run_id),
    PRIMARY KEY (country_key, indicator_key, reference_year)
);
-- Fakta 3. Grain: satu temuan per sumber per blok waktu
CREATE TABLE IF NOT EXISTS dw.fact_time_of_day_benchmark (
    benchmark_key  BIGSERIAL PRIMARY KEY,
    daypart_key    INT NOT NULL REFERENCES dw.dim_daypart(daypart_key),
    platform_key   INT NOT NULL REFERENCES dw.dim_platform(platform_key),
    source_id      TEXT NOT NULL,
    source_name    TEXT NOT NULL,
    source_year    TEXT,
    url            TEXT,
    metric_type    TEXT,
    source_time_label TEXT,
    hour_start     INT,
    finding        TEXT,
    accessed_date  DATE,
    run_id         TEXT NOT NULL REFERENCES etl_audit.run_log(run_id)
);

-- Hasil ML ditulis kembali ke DW agar dashboard cukup membaca dari DW/data mart
CREATE TABLE IF NOT EXISTS dw.ml_model_run (
    model_run_id  BIGSERIAL PRIMARY KEY,
    run_id        TEXT NOT NULL REFERENCES etl_audit.run_log(run_id),
    task          TEXT NOT NULL,       -- classification_is_paid | clustering | anomaly
    model_name    TEXT NOT NULL,
    feature_set   TEXT NOT NULL,       -- mis. tanpa_eksternal | dengan_eksternal
    params        JSONB,
    metric_name   TEXT NOT NULL,
    metric_mean   NUMERIC,
    metric_std    NUMERIC,
    is_selected   BOOLEAN NOT NULL DEFAULT FALSE,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS dw.ml_listener_output (
    listener_key  BIGINT NOT NULL REFERENCES dw.dim_listener(listener_key),
    model_run_id  BIGINT NOT NULL REFERENCES dw.ml_model_run(model_run_id),
    cluster_id    INT,
    cluster_label TEXT,
    paid_proba    NUMERIC(6,5),
    anomaly_score NUMERIC,
    is_anomaly    BOOLEAN,
    predicted_minutes NUMERIC(10,2),
    PRIMARY KEY (listener_key, model_run_id)
);

CREATE INDEX IF NOT EXISTS ix_fact_lb_country  ON dw.fact_listener_behavior(country_key);
CREATE INDEX IF NOT EXISTS ix_fact_lb_platform ON dw.fact_listener_behavior(platform_key);
CREATE INDEX IF NOT EXISTS ix_fact_lb_artist   ON dw.fact_listener_behavior(artist_key);
CREATE INDEX IF NOT EXISTS ix_fact_lb_snapshot ON dw.fact_listener_behavior(snapshot_date);
