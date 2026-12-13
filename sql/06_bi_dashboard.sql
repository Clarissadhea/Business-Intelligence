-- View tambahan untuk dashboard Power BI (jalankan sekali pada database yang sudah berjalan; juga ikut init DB baru).
-- Aman dijalankan berulang (CREATE OR REPLACE). Tidak mengekspos listener_id maupun payload quarantine.

-- 1. Satu baris per pendengar PADA SNAPSHOT TERBARU, sudah memuat hasil ML (klaster dan probabilitas).
--    (bi.v_listener_behavior tetap memuat semua snapshot untuk analisis tren.)
CREATE OR REPLACE VIEW bi.v_listener_ml AS
SELECT b.*, c.cluster_id, c.cluster_label, p.paid_proba
FROM bi.v_listener_behavior b
LEFT JOIN (SELECT o.listener_key, o.cluster_id, o.cluster_label
           FROM dw.ml_listener_output o JOIN dw.ml_model_run m ON m.model_run_id = o.model_run_id
           WHERE m.task = 'clustering') c ON c.listener_key = b.listener_key
LEFT JOIN (SELECT o.listener_key, o.paid_proba
           FROM dw.ml_listener_output o JOIN dw.ml_model_run m ON m.model_run_id = o.model_run_id
           WHERE m.task = 'classification_is_paid') p ON p.listener_key = b.listener_key
WHERE b.snapshot_date = (SELECT MAX(snapshot_date) FROM dw.fact_listener_behavior);   -- hanya snapshot terbaru (ML dihitung pada snapshot terbaru)

-- 2. Perbandingan model + p-value uji permutasi dan interval kepercayaan AUC (kolom baru di akhir).
CREATE OR REPLACE VIEW bi.v_ml_model_comparison AS
SELECT task, model_name, feature_set, metric_name, metric_mean, metric_std, is_selected, created_at,
       (params->>'p_value')::numeric          AS perm_p_value,
       (params->>'n_permutations')::int       AS n_permutations,
       (params->'auc_ci95'->>0)::numeric      AS auc_ci_low,
       (params->'auc_ci95'->>1)::numeric      AS auc_ci_high,
       run_id
FROM dw.ml_model_run;

-- 3. Kualitas data untuk halaman Monitoring.
CREATE OR REPLACE VIEW bi.v_dq_results AS
SELECT d.run_id, d.gate, d.rule_id, d.rule_desc, d.action, d.rows_checked, d.rows_failed, d.passed, d.checked_at,
       (d.run_id = (SELECT run_id FROM etl_audit.run_log ORDER BY started_at DESC LIMIT 1)) AS is_latest_run
FROM etl_audit.dq_result d;

CREATE OR REPLACE VIEW bi.v_quarantine AS
SELECT run_id, source_name, rule_id, reason, created_at FROM etl_audit.quarantine;   -- tanpa payload

-- 4. Hak akses (bi_reader dibuat oleh docker/postgres/init/90_bi_reader.sh; saat init awal role belum ada -> dilewati).
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'bi_reader') THEN
    GRANT USAGE ON SCHEMA bi TO bi_reader;
    GRANT SELECT ON ALL TABLES IN SCHEMA bi TO bi_reader;
  END IF;
END $$;
