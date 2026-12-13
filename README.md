# Resonara Analytics - Big Data Pipeline (UAS Kecerdasan Bisnis)

Pipeline Big Data end-to-end untuk analitik perilaku pendengar musik: sumber data, ingestion, data lake,
ETL dengan quality gate, data warehouse, data mart, machine learning, dan dashboard Power BI, diorkestrasi Apache Airflow.

> STATUS: seluruh sistem sudah dijalankan dengan Docker Compose. DAG `resonara_pipeline` berjalan sukses,
> 101 uji otomatis lulus, uji disaster recovery dan uji skalabilitas sampai 2 juta baris sudah dilakukan.
> Hasil lengkap ada di laporan UAS (Bab III dan Bab IV).

## Dataset
| Berkas (`data/sample/`) | Sumber | Catatan |
|---|---|---|
| `music_streaming_habits_2026.csv` | Kaggle, uditjain13 (CC0) | **Data SINTETIS** (tertulis di deskripsi Kaggle). 4.000 baris x 15 kolom. |
| `country_reference.csv` | World Bank WDI (NY.GDP.PCAP.CD, IT.NET.USER.ZS) | Data nyata, 10 negara |
| `artist_reference_clean.csv` | MusicBrainz, dicatat manual | Data nyata, 14 artis |
| `time_of_day_benchmark_clean_v2.csv` | Ringkasan publikasi (Heggli dkk. 2021, Edison Research 2024, Fruhlinger 2018) | Benchmark, bukan per pendengar |

## Alur
Landing -> Bronze (MinIO) -> Staging (PostgreSQL) -> Silver (MinIO) -> DW (schema `dw`) -> Data Mart (schema `bi`) -> ML -> Power BI

Tiga quality gate: Gate 1 (kontrak berkas), Gate 2 (isi data), Gate 3 (hasil muat DW). Tindakan aturan: HALT, QUARANTINE, atau WARN.

## Struktur repositori
| Folder | Isi |
|---|---|
| `dags/` | DAG Airflow `resonara_pipeline` (9 task, jadwal triwulanan `0 2 1 1,4,7,10 *`, retry 2x dengan backoff) |
| `etl/` | Ingestion, transformasi, quality gate, pemuatan DW, uji performa |
| `ml/` | Klasifikasi, klasterisasi, regresi, deteksi anomali |
| `sql/` | DDL schema `staging`, `dw`, `bi`, `etl_audit`, view data mart, dan `99_verify.sql` |
| `scripts/` | Backup dan restore (`dr.py`) serta tugas terjadwal Windows (`backup_task.bat`) |
| `docker/` | Skrip inisialisasi PostgreSQL dan image Airflow |
| `dashboard/` | `Resonara_v6.pbix`, `measures.dax`, dan panduan Power BI |
| `docs/` | Kamus data dan definisi metrik (`kamus_data.md`) serta hasil eksperimen sandbox |
| `tests/` | 101 uji otomatis (unittest) |
| `data/` | Data sampel dan hasil uji performa |

## Layanan (Docker Compose)
| Layanan | Alamat |
|---|---|
| PostgreSQL 16 (`staging`, `dw`, `bi`, `etl_audit`) | `localhost:5432`, database `resonara` |
| MinIO (bucket `bronze`, `silver`, `gold`, `quarantine`) | console `http://localhost:9001` |
| Airflow (LocalExecutor) | `http://localhost:8080` |

## Menjalankan
1. Salin `.env.example` menjadi `.env`, lalu isi semua nilai. Jangan commit `.env`.
   Isi `AIRFLOW_FERNET_KEY` dengan hasil perintah yang tertulis di komentar `.env.example`.
2. `docker compose up -d --build`
   Saat database pertama kali dibuat, semua `sql/0*.sql` dan role `bi_reader` dibuat otomatis.
3. Salin keempat berkas dari `data/sample/` ke folder `landing/`.
4. Buka Airflow, aktifkan DAG `resonara_pipeline`, lalu klik Trigger (atau tunggu jadwal triwulanan).
5. Periksa hasil: `docker exec -it resonara_postgres psql -U <POSTGRES_USER> -d resonara -f /sql/99_verify.sql`
6. Buka `dashboard/Resonara_v6.pbix` di Power BI Desktop, sambungkan ke `localhost:5432` database `resonara`
   dengan user `bi_reader`, lalu klik Refresh.

### Tanpa Docker (uji lokal)
Instal library Python terlebih dahulu:
```
pip install -r docker/airflow/requirements.txt
python -m etl.run_local --landing data/sample --lake local_lake
python -m ml.run_local --lake local_lake
python -m ml.run_extra --lake local_lake
```

### Pengujian
```
python -m unittest discover tests
```

### Uji skalabilitas
```
python -m etl.perf --scales 4000 40000 400000 1000000 2000000 --db resonara_perf --out data/perf
```
Mode database hanya boleh ke database yang namanya memuat `perf`. Ukuran 4 juta baris tidak dijalankan karena
diperkirakan melebihi memori yang tersedia (lihat `data/perf/result_4000000.json`).

### Backup dan disaster recovery
```
python scripts/dr.py backup
python scripts/dr.py status
python scripts/dr.py restore --latest
```
`scripts/backup_task.bat` dipakai untuk menjadwalkan backup harian lewat Windows Task Scheduler.

## Keamanan dan tata kelola
- Kata sandi hanya ada di `.env` (tidak masuk repositori); `.env.example` sebagai contoh.
- Power BI memakai role `bi_reader` yang hanya punya hak SELECT pada schema `bi`.
- `listener_id` tidak diekspos ke Power BI (view memakai `listener_key`).
- Metadata teknis, hasil quality gate, karantina, dan lineage dicatat di schema `etl_audit`.
- Kamus data dan definisi metrik: `docs/kamus_data.md`.

## Keputusan desain
- Staging semua kolom TEXT agar baris korup masuk quarantine, bukan menggagalkan seluruh load.
- `minutes_per_song` adalah rasio non-aditif: agregasi = SUM(menit)/SUM(lagu).
- Baris dengan menit per lagu di atas 10 diberi flag `is_outlier_mps` (tidak dibuang).
- Anomali utama ditandai dengan residual regresi robust (`is_anomaly_residual`, |z| > 3).
- Data mart hanya membaca snapshot terbaru agar dashboard tidak menghitung ganda.

## Catatan
- Data panel pendengar bersifat sintetis; hasil analitik hanya berlaku untuk data ini.
- Image MinIO memakai `pgsty/minio` karena image resmi tidak lagi tersedia.
- Berkas `.pbix` adalah biner; definisi measure disimpan sebagai teks di `dashboard/measures.dax`.
