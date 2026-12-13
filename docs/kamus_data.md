# Kamus Data dan Definisi Metrik - Resonara Analytics

Dokumen ini adalah metadata bisnis untuk data warehouse (schema `dw`), data mart (schema `bi`), dan tabel audit
(schema `etl_audit`). Sumber kebenaran struktur tabel ada di `sql/02_etl_audit.sql`, `sql/04_dw.sql`, dan
`sql/05` sampai `sql/08`. Definisi measure Power BI ada di `dashboard/measures.dax`.

Data panel pendengar bersifat **sintetis** (Kaggle, CC0) dan ditandai `is_synthetic = TRUE` pada `etl_audit.ingestion_log`.

## 1. Dimensi (schema `dw`)

### dim_listener (SCD Tipe 2)
Satu baris per versi atribut pendengar. Perubahan atribut menutup baris lama dan membuat baris baru.

| Kolom | Tipe | Arti |
|---|---|---|
| listener_key | BIGSERIAL (PK) | Kunci pengganti (surrogate key); satu nilai per versi pendengar |
| listener_id | INT | ID pendengar dari sumber; **tidak diekspos ke dashboard** |
| age | SMALLINT | Usia pendengar (5 sampai 100) |
| age_group | TEXT | Kelompok usia: `<13`, `13-17`, `18-24`, `25-34`, `35-44`, `45+` |
| is_minor | BOOLEAN | TRUE bila usia di bawah 18 tahun |
| subscription_type | TEXT | Jenis langganan: Free, Premium, Family, Student |
| is_paid | BOOLEAN | TRUE bila jenis langganan bukan Free |
| top_genre | TEXT | Genre yang paling sering didengar |
| top_mood | TEXT | Mood musik yang paling sering dipilih |
| discover_weekly_user | BOOLEAN | Memakai fitur Discover Weekly |
| uses_offline_mode | BOOLEAN | Memakai mode offline |
| podcasts_too | BOOLEAN | Juga mendengarkan podcast |
| valid_from | DATE | Tanggal versi mulai berlaku |
| valid_to | DATE | Tanggal versi berakhir (NULL untuk versi aktif) |
| is_current | BOOLEAN | TRUE untuk versi yang berlaku sekarang (unik per listener_id) |

### dim_country
| Kolom | Tipe | Arti |
|---|---|---|
| country_key | SERIAL (PK) | Kunci pengganti negara |
| country_name | TEXT | Nama negara |
| iso3 | CHAR(3) | Kode negara ISO 3 huruf |

### dim_platform
| Kolom | Tipe | Arti |
|---|---|---|
| platform_key | INT (PK) | Kunci platform; 0 = tidak spesifik (dipakai benchmark) |
| platform_name | TEXT | Nama platform streaming |

### dim_artist
| Kolom | Tipe | Arti |
|---|---|---|
| artist_key | SERIAL (PK) | Kunci pengganti artis |
| artist_name | TEXT | Nama artis pada panel |
| mb_name | TEXT | Nama artis menurut MusicBrainz |
| artist_country | TEXT | Negara asal artis |
| artist_type | TEXT | Jenis artis menurut MusicBrainz (Person atau Group) |
| artist_begin_year | INT | Tahun mulai berkarier |
| main_genre | TEXT | Genre utama; NULL bila tidak punya padanan di 12 genre panel |
| mb_url | TEXT | Tautan halaman MusicBrainz |
| accessed_date | DATE | Tanggal data MusicBrainz diakses |

### dim_indicator
| Kolom | Tipe | Arti |
|---|---|---|
| indicator_key | SERIAL (PK) | Kunci pengganti indikator |
| indicator_code | TEXT | Kode World Bank (`NY.GDP.PCAP.CD`, `IT.NET.USER.ZS`) |
| indicator_name | TEXT | Nama indikator |
| unit | TEXT | Satuan (USD, persen) |
| source_name | TEXT | Sumber data |

### dim_daypart
| Kolom | Tipe | Arti |
|---|---|---|
| daypart_key | SERIAL (PK) | Kunci pengganti bagian hari |
| daypart_name | TEXT | Nama bagian hari (dini hari, pagi, siang, sore, malam) |
| start_hour, end_hour | INT | Jam mulai dan jam akhir (0 sampai 23) |

## 2. Fakta (schema `dw`)

### fact_listener_behavior
**Grain:** satu pendengar pada satu snapshot. Kunci unik: (listener_key, snapshot_date).

| Kolom | Tipe | Arti |
|---|---|---|
| listener_key, country_key, platform_key, artist_key | FK | Kunci ke dimensi |
| snapshot_date | DATE | Tanggal snapshot data dimuat |
| daily_listening_minutes | INT | Menit mendengarkan per hari |
| songs_per_day | INT | Jumlah lagu per hari |
| playlists_count | INT | Jumlah playlist |
| skip_rate_pct | NUMERIC(5,1) | Persentase lagu yang dilewati (0 sampai 100) |
| minutes_per_song | NUMERIC(8,2) | Menit dibagi lagu per baris; **rasio non-aditif** |
| is_heavy_listener | BOOLEAN | TRUE bila menit per hari di atas atau sama dengan kuartil atas (persentil 75) pada snapshot tersebut |
| is_home_artist | BOOLEAN | TRUE bila negara asal artis sama dengan negara pendengar |
| is_outlier_mps | BOOLEAN | TRUE bila menit per lagu di atas 10 (aturan G2-06, hanya ditandai, tidak dibuang) |
| residual_z | NUMERIC(8,3) | Skor z-robust residual regresi Huber menit terhadap lagu |
| is_anomaly_residual | BOOLEAN | TRUE bila nilai mutlak residual_z di atas 3 (aturan G2-06b) |
| run_id | TEXT (FK) | Eksekusi pipeline yang memuat baris ini (lineage tingkat baris) |

### fact_country_indicator
**Grain:** satu negara per indikator per tahun referensi.

| Kolom | Tipe | Arti |
|---|---|---|
| country_key, indicator_key | FK | Kunci ke dimensi |
| reference_year | INT | Tahun data indikator |
| indicator_value | NUMERIC | Nilai indikator |
| run_id | TEXT (FK) | Eksekusi pipeline yang memuat baris ini |

### fact_time_of_day_benchmark
**Grain:** satu temuan per sumber publikasi per blok waktu.

| Kolom | Tipe | Arti |
|---|---|---|
| daypart_key, platform_key | FK | Kunci ke dimensi |
| source_id, source_name, source_year, url | TEXT | Identitas publikasi sumber |
| metric_type | TEXT | Jenis ukuran yang dilaporkan publikasi |
| source_time_label | TEXT | Label waktu menurut sumber |
| hour_start | INT | Jam mulai blok waktu |
| finding | TEXT | Ringkasan temuan |
| accessed_date | DATE | Tanggal sumber diakses |
| run_id | TEXT (FK) | Eksekusi pipeline yang memuat baris ini |

### ml_model_run dan ml_listener_output (hasil machine learning)
| Tabel | Isi |
|---|---|
| ml_model_run | Satu baris per model, kelompok fitur, dan metrik: task (`classification_is_paid`, `clustering`, `regression_minutes`, `anomaly_detection`), model_name, feature_set, params (JSON), metric_name, metric_mean, metric_std, is_selected |
| ml_listener_output | Hasil per pendengar per run model: cluster_id, cluster_label, paid_proba (probabilitas berbayar), predicted_minutes, anomaly_score, is_anomaly |

## 3. Data mart (schema `bi`, dibaca Power BI lewat role `bi_reader`)

| View | Isi |
|---|---|
| v_listener_behavior | Fakta pendengar digabung dengan dimensi; memakai listener_key, tanpa listener_id |
| v_listener_ml | v_listener_behavior pada **snapshot terbaru saja** ditambah hasil ML per pendengar |
| v_country_indicator | Indikator negara (PDB per kapita, pengguna internet) |
| v_time_benchmark | Benchmark pola jam mendengarkan |
| v_ml_model_comparison | Perbandingan metrik model dari ml_model_run |
| v_listener_ml_output | Hasil ML per pendengar |
| v_dq_results | Hasil aturan quality gate, dengan penanda is_latest_run |
| v_quarantine | Baris karantina tanpa payload, dengan penanda is_latest_run |
| v_pipeline_monitoring | Status eksekusi pipeline dari run_log |

## 4. Tabel audit dan metadata teknis (schema `etl_audit`)

| Tabel | Isi |
|---|---|
| run_log | Satu baris per eksekusi pipeline: run_id, dag_id, waktu mulai dan selesai, status (RUNNING, SUCCESS, FAILED), catatan |
| load_log | Jumlah baris masuk, keluar, dan ditolak per tahap dan objek, beserta percobaan ke berapa dan pesan error |
| ingestion_log | Metadata berkas yang masuk Bronze: sumber, URL, lisensi, is_synthetic, kunci objek, SHA-256, ukuran, jumlah baris |
| dq_result | Hasil setiap aturan quality gate: gate, rule_id, baris diperiksa, baris gagal, ambang, tindakan (HALT, QUARANTINE, WARN), lulus atau tidak |
| quarantine | Baris yang ditolak beserta aturan, alasan, dan isi baris (payload JSON) |
| lineage_edge | Lineage antarlapisan: from_layer/from_object ke to_layer/to_object beserta transformasi yang dilalui |

## 5. Definisi metrik baku

| Metrik | Definisi | Catatan |
|---|---|---|
| Total Pendengar | Jumlah baris pada v_listener_ml | Snapshot terbaru saja, sehingga tidak dihitung ganda |
| Pendengar Berbayar | Jumlah pendengar dengan is_paid = TRUE | Premium, Family, dan Student |
| % Berbayar | Pendengar Berbayar dibagi Total Pendengar | |
| Rata-rata Menit per Hari | Rata-rata daily_listening_minutes | |
| Rata-rata Lagu per Hari | Rata-rata songs_per_day | |
| Menit per Lagu (agregat) | SUM(menit) dibagi SUM(lagu) | Jangan merata-ratakan kolom minutes_per_song karena rasio non-aditif |
| Rata-rata Skip Rate | Rata-rata skip_rate_pct | Dalam persen |
| Heavy Listener | Pendengar dengan is_heavy_listener = TRUE | Ambang kuartil atas menit per hari |
| Pendengar di bawah 18 tahun | Pendengar dengan is_minor = TRUE | |
| Baris Outlier Menit per Lagu | Jumlah baris dengan is_outlier_mps = TRUE | Aturan rasio G2-06 |
| Baris Anomali Residual | Jumlah baris dengan is_anomaly = TRUE | Deteksi residual regresi robust |
| Aturan Gagal (run terakhir) | Jumlah aturan di v_dq_results dengan passed = FALSE pada run terakhir | |
| Baris Terdeteksi WARN (run terakhir) | Jumlah rows_failed untuk aturan bertindakan WARN pada run terakhir | |
| Baris Quarantine | Jumlah baris di v_quarantine (run terakhir atau seluruh run) | |
| AUC Baseline dan AUC Model Terbaik | ROC-AUC dari v_ml_model_comparison | Model dianggap layak bila p < 0,05 dan unggul minimal 0,02 dari baseline |
