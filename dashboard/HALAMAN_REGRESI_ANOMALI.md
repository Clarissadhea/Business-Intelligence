# Halaman 8: Regresi Durasi dan Anomali (Power BI)

Prasyarat: jalankan `sql/08_regresi_anomali.sql`, trigger DAG sekali, Refresh di Power BI (Home > Refresh), lalu buat measure
tambahan dari `dashboard/measures.dax` (bagian "Regresi durasi dan anomali"). Banner "Data panel = sintetis" dipasang seperti halaman lain.

| Visual | Pengaturan | Judul yang disarankan |
|---|---|---|
| Kartu x4 | `R2 Regresi Terpilih`, `MAE Regresi Terpilih (menit)`, `Baris Anomali Residual`, `Baris Ditandai Aturan Rasio` | - |
| Matrix perbandingan model | Rows `model_name`; Columns `metric_name`; Values `metric_mean` (3 desimal). Filter visual: `task` = regression_minutes | "Model sederhana (1 fitur) setara atau lebih baik daripada model 13 fitur" |
| Scatter Actual vs Prediction | X `predicted_minutes`, Y `daily_listening_minutes` (keduanya Don't summarize), Legend `is_anomaly` | "Menit aktual vs prediksi: titik mengikuti diagonal (R^2 0,96); titik anomali menjauh" |
| Matrix detektor anomali | Rows `model_name`; Columns `metric_name`; Values `metric_mean`. Filter: `task` = anomaly_detection | "Residual regresi menangkap anomali suntikan tipe A dan B; aturan rasio tidak menangkap tipe B" |
| Tabel pendengar paling janggal | `listener_key`, `daily_listening_minutes`, `predicted_minutes`, `songs_per_day`, `anomaly_score`; filter `is_anomaly` = True; urut `anomaly_score` | "Pendengar yang menitnya menyimpang paling jauh dari perkiraan" |
| Kotak teks | Lihat di bawah | - |

Kotak teks interpretasi:
> Aturan rasio (menit per lagu > 10) menandai 87 baris, 91% di antaranya hanya berlagu 1-3 per hari: rasio tidak stabil pada penyebut kecil. Regresi robust menandai 9 baris dan tidak ada yang beririsan. Hubungan menit-lagu bersifat struktural (menit ~ 6,6 + 3,38 x lagu), bukan temuan perilaku.

## Insight 5 (ganti yang lama)
**5. Aturan kualitas berbasis rasio menghasilkan alarm yang menyesatkan; deteksi berbasis residual lebih tepat.**
Data: aturan rasio menandai 87 baris (2,2%), 91% berlagu <= 3; regresi robust menandai 9 baris (0,2%) dan tidak ada irisan. Pada uji anomali suntikan, residual menangkap tipe A dan B (recall 1,00; alarm palsu 0,1%), aturan rasio menangkap tipe A (0,96) tetapi tidak tipe B (0,00).
Interpretasi: rasio menit per lagu membesar secara alami pada jumlah lagu kecil karena ada intersep (~6,6 menit), sehingga bukan bukti data salah.
Impact: memeriksa 87 baris yang sebenarnya wajar membuang waktu, sedangkan anomali sungguhan tipe B lolos.
Rekomendasi: pakai aturan residual (G2-06b) sebagai penanda utama; pertahankan aturan rasio hanya sebagai informasi; Tim Panel memverifikasi 9 baris yang ditandai.
(Anomali suntikan adalah uji buatan dan tidak mewakili semua jenis anomali nyata.)

## Penyesuaian halaman lain
- Halaman Monitoring: kartu "Baris Terdeteksi WARN" kini 281 (87 + 184 + 1 + 9), dan tabel aturan memuat G2-06b.
- Halaman Benchmark dan lainnya tidak berubah.
