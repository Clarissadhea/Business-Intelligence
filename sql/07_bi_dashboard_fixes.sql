-- Perbaikan view dashboard (aman dijalankan berulang). Kolom baru hanya ditambahkan di AKHIR daftar kolom.

-- 1. Monitoring: penanda run terakhir + urutan log, agar tabel tahapan hanya menampilkan run terakhir.
CREATE OR REPLACE VIEW bi.v_pipeline_monitoring AS
SELECT r.run_id, r.dag_id, r.started_at, r.finished_at, r.status,
       l.step, l.object_name, l.rows_in, l.rows_out, l.rows_rejected, l.status AS step_status, l.attempt,
       (r.run_id = (SELECT run_id FROM etl_audit.run_log ORDER BY started_at DESC LIMIT 1)) AS is_latest_run,
       l.log_id
FROM etl_audit.run_log r
LEFT JOIN etl_audit.load_log l ON l.run_id = r.run_id;

-- 2. Quarantine: bedakan run terakhir dari seluruh run (tanpa payload).
CREATE OR REPLACE VIEW bi.v_quarantine AS
SELECT run_id, source_name, rule_id, reason, created_at,
       (run_id = (SELECT run_id FROM etl_audit.run_log ORDER BY started_at DESC LIMIT 1)) AS is_latest_run
FROM etl_audit.quarantine;

-- 3. Perbandingan model: tambah metrik klaster (Silhouette data acak dan kestabilan) di akhir.
CREATE OR REPLACE VIEW bi.v_ml_model_comparison AS
SELECT task, model_name, feature_set, metric_name, metric_mean, metric_std, is_selected, created_at,
       (params->>'p_value')::numeric          AS perm_p_value,
       (params->>'n_permutations')::int       AS n_permutations,
       (params->'auc_ci95'->>0)::numeric      AS auc_ci_low,
       (params->'auc_ci95'->>1)::numeric      AS auc_ci_high,
       run_id,
       (params->>'null_silhouette_mean')::numeric AS null_silhouette_mean,
       (params->>'stability_ari')::numeric        AS stability_ari
FROM dw.ml_model_run;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'bi_reader') THEN
    GRANT USAGE ON SCHEMA bi TO bi_reader;
    GRANT SELECT ON ALL TABLES IN SCHEMA bi TO bi_reader;
  END IF;
END $$;
