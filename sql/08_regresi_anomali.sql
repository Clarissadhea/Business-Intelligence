-- Regresi durasi dan deteksi anomali: kolom baru + view dashboard (aman dijalankan berulang pada database yang sudah berjalan).
ALTER TABLE dw.fact_listener_behavior ADD COLUMN IF NOT EXISTS residual_z NUMERIC(8,3);
ALTER TABLE dw.fact_listener_behavior ADD COLUMN IF NOT EXISTS is_anomaly_residual BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE dw.ml_listener_output ADD COLUMN IF NOT EXISTS predicted_minutes NUMERIC(10,2);

-- v_listener_behavior: tambah kolom baru DI AKHIR (aman untuk CREATE OR REPLACE)
CREATE OR REPLACE VIEW bi.v_listener_behavior AS
SELECT f.listener_behavior_key, f.listener_key, f.snapshot_date,
       l.age_group, l.is_minor, l.subscription_type, l.is_paid,
       l.top_genre, l.top_mood, l.discover_weekly_user, l.uses_offline_mode, l.podcasts_too,
       c.country_name, c.iso3, p.platform_name,
       a.artist_name, a.artist_country, a.artist_type,
       f.daily_listening_minutes, f.songs_per_day, f.playlists_count, f.skip_rate_pct,
       f.minutes_per_song, f.is_heavy_listener, f.is_home_artist, f.is_outlier_mps,
       f.residual_z, f.is_anomaly_residual
FROM dw.fact_listener_behavior f
JOIN dw.dim_listener l ON l.listener_key = f.listener_key
JOIN dw.dim_country  c ON c.country_key  = f.country_key
JOIN dw.dim_platform p ON p.platform_key = f.platform_key
JOIN dw.dim_artist   a ON a.artist_key   = f.artist_key;

-- v_listener_ml: dibuat ulang (kolom b.* kini bertambah); satu baris per pendengar pada snapshot terbaru
DROP VIEW IF EXISTS bi.v_listener_ml;
CREATE VIEW bi.v_listener_ml AS
SELECT b.*, c.cluster_id, c.cluster_label, p.paid_proba, r.predicted_minutes, a.anomaly_score, a.is_anomaly
FROM bi.v_listener_behavior b
LEFT JOIN (SELECT o.listener_key, o.cluster_id, o.cluster_label
           FROM dw.ml_listener_output o JOIN dw.ml_model_run m ON m.model_run_id = o.model_run_id
           WHERE m.task = 'clustering') c ON c.listener_key = b.listener_key
LEFT JOIN (SELECT o.listener_key, o.paid_proba
           FROM dw.ml_listener_output o JOIN dw.ml_model_run m ON m.model_run_id = o.model_run_id
           WHERE m.task = 'classification_is_paid') p ON p.listener_key = b.listener_key
LEFT JOIN (SELECT o.listener_key, o.predicted_minutes
           FROM dw.ml_listener_output o JOIN dw.ml_model_run m ON m.model_run_id = o.model_run_id
           WHERE m.task = 'regression_minutes') r ON r.listener_key = b.listener_key
LEFT JOIN (SELECT o.listener_key, o.anomaly_score, o.is_anomaly
           FROM dw.ml_listener_output o JOIN dw.ml_model_run m ON m.model_run_id = o.model_run_id
           WHERE m.task = 'anomaly_detection') a ON a.listener_key = b.listener_key
WHERE b.snapshot_date = (SELECT MAX(snapshot_date) FROM dw.fact_listener_behavior);

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'bi_reader') THEN
    GRANT USAGE ON SCHEMA bi TO bi_reader;
    GRANT SELECT ON ALL TABLES IN SCHEMA bi TO bi_reader;
  END IF;
END $$;
