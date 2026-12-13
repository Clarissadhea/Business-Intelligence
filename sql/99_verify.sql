-- Pemeriksaan hasil pipeline (jalankan setelah DAG sukses). Bukan bagian init database.
-- Fakta pendengar disimpan per snapshot_date; bagian 1-2 dihitung pada SNAPSHOT TERBARU (dim_listener dapat >4000 karena versi SCD2).
-- docker exec -it resonara_postgres psql -U resonara_admin -d resonara -f /sql/99_verify.sql
\echo '== 1. Jumlah baris tiap tabel (harapan: listener 4000, country 10, artist 14, indikator 2, daypart 5)'
SELECT 'dim_listener' t, COUNT(*) n FROM dw.dim_listener UNION ALL
SELECT 'dim_country', COUNT(*) FROM dw.dim_country UNION ALL
SELECT 'dim_platform (+key 0)', COUNT(*) FROM dw.dim_platform UNION ALL
SELECT 'dim_artist', COUNT(*) FROM dw.dim_artist UNION ALL
SELECT 'dim_indicator', COUNT(*) FROM dw.dim_indicator UNION ALL
SELECT 'dim_daypart', COUNT(*) FROM dw.dim_daypart UNION ALL
SELECT 'fact_listener_behavior (snapshot terbaru)', COUNT(*) FROM dw.fact_listener_behavior WHERE snapshot_date = (SELECT MAX(snapshot_date) FROM dw.fact_listener_behavior) UNION ALL
SELECT 'fact_country_indicator (harapan 20)', COUNT(*) FROM dw.fact_country_indicator UNION ALL
SELECT 'fact_time_of_day_benchmark (harapan 10)', COUNT(*) FROM dw.fact_time_of_day_benchmark;

\echo '== 2. Angka kunci (harapan: minor 539, paid 2180, heavy 1008, home 375, outlier 87)'
SELECT COUNT(*) FILTER (WHERE l.is_minor) AS minor, COUNT(*) FILTER (WHERE l.is_paid) AS paid,
       COUNT(*) FILTER (WHERE f.is_heavy_listener) AS heavy, COUNT(*) FILTER (WHERE f.is_home_artist) AS home,
       COUNT(*) FILTER (WHERE f.is_outlier_mps) AS outlier_mps
FROM dw.fact_listener_behavior f JOIN dw.dim_listener l USING (listener_key)
WHERE f.snapshot_date = (SELECT MAX(snapshot_date) FROM dw.fact_listener_behavior);

\echo '== 2b. Snapshot tersimpan (tiap snapshot = 4000 baris bila datanya sama)'
SELECT snapshot_date, COUNT(*) AS baris FROM dw.fact_listener_behavior GROUP BY 1 ORDER BY 1;

\echo '== 3. Integritas: baris fakta yatim (harapan semua 0)'
SELECT (SELECT COUNT(*) FROM dw.fact_listener_behavior f LEFT JOIN dw.dim_listener d USING (listener_key) WHERE d.listener_key IS NULL) AS orphan_listener,
       (SELECT COUNT(*) FROM dw.fact_listener_behavior f LEFT JOIN dw.dim_country d USING (country_key) WHERE d.country_key IS NULL) AS orphan_country,
       (SELECT COUNT(*) FROM dw.fact_listener_behavior f LEFT JOIN dw.dim_artist d USING (artist_key) WHERE d.artist_key IS NULL) AS orphan_artist,
       (SELECT COUNT(*) FROM dw.fact_listener_behavior f LEFT JOIN dw.dim_platform d USING (platform_key) WHERE d.platform_key IS NULL) AS orphan_platform;

\echo '== 4. Run terakhir dan status tiap tahap'
SELECT run_id, status, started_at, finished_at, note FROM etl_audit.run_log ORDER BY started_at DESC LIMIT 3;
SELECT step, object_name, rows_in, rows_out, rows_rejected, status, attempt
FROM etl_audit.load_log WHERE run_id = (SELECT run_id FROM etl_audit.run_log ORDER BY started_at DESC LIMIT 1) ORDER BY log_id;

\echo '== 5. Hasil quality gate pada run terakhir (WARN yang diharapkan: G2-06=87, G2-07=184, G2-11=1)'
SELECT gate, rule_id, action, rows_checked, rows_failed, passed FROM etl_audit.dq_result
WHERE run_id = (SELECT run_id FROM etl_audit.run_log ORDER BY started_at DESC LIMIT 1) ORDER BY dq_id;

\echo '== 6. Metadata ingestion (checksum, penanda sintetis)'
SELECT source_name, is_synthetic, row_count, size_bytes, left(sha256, 12) AS sha256_awal, bronze_key
FROM etl_audit.ingestion_log WHERE run_id = (SELECT run_id FROM etl_audit.run_log ORDER BY started_at DESC LIMIT 1);

\echo '== 7. Data mart untuk Power BI'
SELECT COUNT(*) AS baris_v_listener_behavior FROM bi.v_listener_behavior;
