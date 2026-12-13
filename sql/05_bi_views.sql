-- Data mart untuk Power BI. Tidak memuat listener_id (pseudonim: pakai listener_key).
-- Pendengar di bawah 18 tahun tetap ada tetapi hanya berupa flag/agregat; atribut identifikasi tidak diekspos.
CREATE OR REPLACE VIEW bi.v_listener_behavior AS
SELECT f.listener_behavior_key, f.listener_key, f.snapshot_date,
       l.age_group, l.is_minor, l.subscription_type, l.is_paid,
       l.top_genre, l.top_mood, l.discover_weekly_user, l.uses_offline_mode, l.podcasts_too,
       c.country_name, c.iso3, p.platform_name,
       a.artist_name, a.artist_country, a.artist_type,
       f.daily_listening_minutes, f.songs_per_day, f.playlists_count, f.skip_rate_pct,
       f.minutes_per_song, f.is_heavy_listener, f.is_home_artist, f.is_outlier_mps
FROM dw.fact_listener_behavior f
JOIN dw.dim_listener l ON l.listener_key = f.listener_key
JOIN dw.dim_country  c ON c.country_key  = f.country_key
JOIN dw.dim_platform p ON p.platform_key = f.platform_key
JOIN dw.dim_artist   a ON a.artist_key   = f.artist_key;

CREATE OR REPLACE VIEW bi.v_country_indicator AS
SELECT c.country_name, c.iso3, i.indicator_code, i.indicator_name, i.unit,
       f.reference_year, f.indicator_value
FROM dw.fact_country_indicator f
JOIN dw.dim_country c ON c.country_key = f.country_key
JOIN dw.dim_indicator i ON i.indicator_key = f.indicator_key;

CREATE OR REPLACE VIEW bi.v_time_benchmark AS
SELECT d.daypart_name, d.start_hour, d.end_hour, p.platform_name,
       b.source_name, b.source_year, b.metric_type, b.source_time_label, b.finding, b.url
FROM dw.fact_time_of_day_benchmark b
JOIN dw.dim_daypart d ON d.daypart_key = b.daypart_key
JOIN dw.dim_platform p ON p.platform_key = b.platform_key;

CREATE OR REPLACE VIEW bi.v_ml_model_comparison AS
SELECT task, model_name, feature_set, metric_name, metric_mean, metric_std, is_selected, created_at
FROM dw.ml_model_run;

CREATE OR REPLACE VIEW bi.v_listener_ml_output AS
SELECT o.listener_key, m.task, m.model_name, o.cluster_id, o.cluster_label,
       o.paid_proba, o.anomaly_score, o.is_anomaly
FROM dw.ml_listener_output o
JOIN dw.ml_model_run m ON m.model_run_id = o.model_run_id;

-- Pemantauan pipeline untuk halaman monitoring di dashboard
CREATE OR REPLACE VIEW bi.v_pipeline_monitoring AS
SELECT r.run_id, r.dag_id, r.started_at, r.finished_at, r.status,
       l.step, l.object_name, l.rows_in, l.rows_out, l.rows_rejected, l.status AS step_status, l.attempt
FROM etl_audit.run_log r
LEFT JOIN etl_audit.load_log l ON l.run_id = r.run_id;
