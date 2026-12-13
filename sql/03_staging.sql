-- Staging: semua kolom TEXT + metadata baris. Validasi tipe dilakukan di tahap transform,
-- sehingga baris korup bisa dikarantina (bukan menggagalkan seluruh load).
CREATE TABLE IF NOT EXISTS staging.stg_listener (
    run_id TEXT NOT NULL, src_row INT NOT NULL, ingested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    listener_id TEXT, age TEXT, country TEXT, platform TEXT, subscription TEXT,
    top_genre TEXT, top_artist TEXT, daily_listening_minutes TEXT, songs_per_day TEXT,
    playlists_count TEXT, skip_rate_pct TEXT, discover_weekly_user TEXT, top_mood TEXT,
    uses_offline_mode TEXT, podcasts_too TEXT
);
CREATE TABLE IF NOT EXISTS staging.stg_country_ref (
    run_id TEXT NOT NULL, src_row INT NOT NULL, ingested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    country TEXT, iso3 TEXT, gdp_per_capita_usd TEXT, gdp_year TEXT,
    internet_pct TEXT, internet_year TEXT, source TEXT
);
CREATE TABLE IF NOT EXISTS staging.stg_artist_ref (
    run_id TEXT NOT NULL, src_row INT NOT NULL, ingested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    top_artist TEXT, mb_name TEXT, artist_country TEXT, artist_country_raw TEXT,
    artist_type TEXT, artist_begin_year TEXT, main_genre TEXT, main_genre_raw TEXT,
    mb_url TEXT, accessed_date TEXT
);
CREATE TABLE IF NOT EXISTS staging.stg_benchmark (
    run_id TEXT NOT NULL, src_row INT NOT NULL, ingested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    row_id TEXT, source_id TEXT, source_name TEXT, source_year TEXT, url TEXT,
    accessed_date TEXT, platform_scope TEXT, metric_type TEXT, source_time_label TEXT,
    hour_start TEXT, daypart TEXT, finding TEXT
);
