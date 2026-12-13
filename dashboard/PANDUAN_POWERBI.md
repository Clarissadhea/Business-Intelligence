# Panduan Dashboard Power BI (Bab 3.10 dan 4.9)

> Berkas .pbix hanya bisa dibuat di Power BI Desktop (Windows), jadi panduan ini berisi langkahnya.
> Dashboard membaca HANYA dari schema `bi` (data mart) lewat role baca-saja `bi_reader`, bukan dari file mentah.

## 0. Terapkan view tambahan, lalu uji hak akses
    docker exec resonara_postgres psql -P pager=off -U resonara_admin -d resonara -f /sql/06_bi_dashboard.sql
    docker exec resonara_postgres psql -P pager=off -U bi_reader -d resonara -c "SELECT COUNT(*) FROM bi.v_listener_ml;"      -> 4000
    docker exec resonara_postgres psql -P pager=off -U bi_reader -d resonara -c "SELECT COUNT(*) FROM dw.dim_listener;"        -> HARUS error "permission denied"
Dua perintah terakhir adalah bukti hak akses minimum (Bab 3.6). Screenshot keduanya.

## 1. Hubungkan Power BI
Home > Get data > PostgreSQL database. Server `localhost:5432` (sesuaikan bila port di docker-compose berbeda),
Database `resonara`, mode **Import**. Kredensial tab Database: user `bi_reader`, kata sandi = `BI_READER_PASSWORD` di `.env`.
Jika muncul error driver, pasang provider Npgsql (versi Power BI terbaru biasanya sudah menyertakannya).
Pilih view: `v_listener_ml`, `v_country_indicator`, `v_time_benchmark`, `v_ml_model_comparison`, `v_dq_results`,
`v_quarantine`, `v_pipeline_monitoring`. Klik Load.

## 2. Model data dan measure
- Buat tabel perantara: Modeling > New table: `Negara = VALUES('v_country_indicator'[country_name])`.
  Relasi: `Negara[country_name]` (1) ke `v_listener_ml[country_name]` (banyak), dan ke `v_country_indicator[country_name]` (banyak).
- Tempel semua measure dan kolom terhitung dari `dashboard/measures.dax`.
- Tambah measure untuk halaman negara:
  PDB per Kapita = CALCULATE(MAX('v_country_indicator'[indicator_value]), 'v_country_indicator'[indicator_code] = "NY.GDP.PCAP.CD")
  Pengguna Internet (%) = CALCULATE(MAX('v_country_indicator'[indicator_value]), 'v_country_indicator'[indicator_code] = "IT.NET.USER.ZS")

## 3. Halaman (maksimal 6-7 visual per halaman; judul visual berupa kalimat temuan)
Pasang banner kecil di setiap halaman: "Data panel = sintetis (Kaggle, CC0); dipakai untuk mendemokan pipeline."
| Halaman | Isi | Filter/slicer |
|---|---|---|
| 1. Ringkasan Audiens | Kartu: Total Pendengar, % Berbayar, Rata-rata Menit per Hari, % Heavy Listener, % Pendengar di Bawah 18. Bar pendengar per negara; kolom per kelompok usia; donut jenis langganan | Slicer: country_name, age_group, platform_name, subscription_type (disinkronkan ke semua halaman) |
| 2. Perilaku dan Segmen | Scatter daily_listening_minutes (X) vs songs_per_day (Y), legend cluster_label; bar % Berbayar per cluster_label; tabel jumlah pendengar dan rata-rata menit per klaster; kotak teks interpretasi | sama |
| 3. Langganan, Platform, Negara | 100% stacked bar subscription_type per negara; bar % Berbayar per platform (tampilkan jumlah pendengar, Tidal hanya ~221); scatter X=PDB per Kapita, Y=% Berbayar, Details=Negara[country_name]; kotak teks "n = 10 negara, tahun data berbeda (PDB 2025, internet 2024), korelasi bukan sebab-akibat" | sama |
| 4. Hasil Machine Learning | Bar ROC-AUC per model dan feature_set (filter metric_name = roc_auc) + garis konstan 0,5 (Analytics pane); tabel model, fitur, metric_mean, metric_std, auc_ci_low/high, perm_p_value, is_selected; kolom "Actual vs Prediction": X=Bin Probabilitas, Y=jumlah, Legend=Langganan Aktual; kartu AUC Baseline vs AUC Model Terbaik; teks keputusan model | filter task = classification_is_paid |
| 5. Monitoring dan Kualitas Data | Kartu: Aturan Gagal (run terakhir), Baris WARN, Baris Quarantine; tabel v_pipeline_monitoring (step, object_name, rows_in/out/rejected, status) dengan filter Top 1 run_id berdasarkan started_at terbaru; tabel v_dq_results (filter is_latest_run = TRUE) | - |
| 6. Insight dan Rekomendasi | Lima kotak teks (di bawah) | - |
| 7. Benchmark Waktu (opsional) | Tabel v_time_benchmark per daypart; teks "benchmark eksternal, bukan aktivitas pendengar" | - |

## 4. Insight (pola Data > Temuan > Interpretasi > Impact > Rekomendasi)
Angka di bawah berasal dari data sampel; COCOKKAN dengan dashboard-mu sebelum dipakai.
1. **Jenis langganan tidak dapat diprediksi dari profil pendengar.** Data: ROC-AUC model terbaik 0,50-0,51 vs baseline 0,50; tidak ada p < 0,05.
   Interpretasi: usia, negara, platform, genre, mood, dan kebiasaan mendengar tidak membedakan pelanggan berbayar dan gratis pada panel ini.
   Impact: kampanye upgrade yang disasar dengan profil demografi tidak akan lebih efektif dari acak. Rekomendasi: jangan menyasar pengguna dengan skor paid_proba; kumpulkan data perilaku bertimestamp (riwayat sesi, pemakaian fitur) lalu uji ulang.
2. **Selisih porsi berbayar antar negara dan platform masih dalam batas kebetulan.** Data: porsi berbayar 50,0% (India) sampai 58,6% (USA), selisih 8,6 poin; uji chi-square p = 0,33. Dengan ±400 pendengar per negara galat standarnya ±2,5 poin (95%: ±4,9 poin).
   Impact: memprioritaskan pasar berdasarkan selisih ini berisiko keliru. Rekomendasi: perbesar panel per negara sebelum membuat keputusan per pasar.
3. **Satu-satunya segmentasi bermakna adalah intensitas mendengar, dan tidak terkait langganan.** Data (run sandbox): 1.204 pendengar (30%) rata-rata 244 menit dan 70 lagu per hari vs 2.796 (70%) 93 menit dan 26 lagu; usia, playlist, dan skip rate sama; porsi berbayar 52% vs 55%.
   Rekomendasi: gunakan segmen ini untuk perencanaan konten/kapasitas, bukan untuk penawaran paket berbayar.
4. **Kondisi ekonomi dan akses internet negara belum terbukti terkait langganan.** Data: korelasi Spearman PDB 0,47 (p = 0,17) dan internet 0,43 (p = 0,21), n = 10 negara.
   Impact: tidak ada dasar menyimpulkan negara lebih kaya = lebih banyak pelanggan. Rekomendasi: tambah jumlah negara pada panel.
5. **Panel mengandung anomali yang tertangkap quality gate.** Data: 87 baris (2,2%) dengan menit per lagu di atas 10 (maks 57) dan 184 pendengar Student di luar usia 16-30.
   Impact: tanpa flag, rata-rata menit per lagu bias. Rekomendasi: Tim Panel memverifikasi sumber; pertahankan flag is_outlier_mps pada dasbor.

## 5. Bukti dan berkas
Simpan `dashboard/Resonara.pbix`, ekspor PDF (File > Export > PDF), dan screenshot tiap halaman untuk Bab 3.10 dan 4.9.
.pbix tidak dapat dijalankan ulang dari repositori; yang dapat direproduksi adalah view `bi`, measure DAX, dan panduan ini.
