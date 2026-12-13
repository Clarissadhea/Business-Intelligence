-- Layer penyimpanan di PostgreSQL
-- staging   : data hasil ingestion dari Bronze (semua kolom TEXT agar baris rusak tidak gagal load)
-- dw        : Data Warehouse (Kimball Galaxy Schema)
-- bi        : Data Mart / curated views untuk Power BI (read-only)
-- etl_audit : log proses, quality gate, quarantine, lineage
CREATE SCHEMA IF NOT EXISTS staging;
CREATE SCHEMA IF NOT EXISTS dw;
CREATE SCHEMA IF NOT EXISTS bi;
CREATE SCHEMA IF NOT EXISTS etl_audit;
