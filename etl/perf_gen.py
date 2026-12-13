"""Generator DATA UJI PERFORMA (sintetis, berlabel). BUKAN data analitik dan BUKAN dasar klaim Volume.

Baris data nyata (panel 4.000 baris) diambil ulang secara acak (bootstrap seluruh baris, sehingga
hubungan antarkolom terjaga), lalu listener_id dibuat baru berurutan. Berkas referensi disalin apa adanya.
Data ini hanya untuk mengukur kinerja pipeline pada ukuran lebih besar dan ditulis ke database terpisah.
"""
import shutil
from pathlib import Path

import numpy as np
import pandas as pd

LISTENER_FILE = "music_streaming_habits_2026.csv"
REF_FILES = ("country_reference.csv", "artist_reference_clean.csv", "time_of_day_benchmark_clean_v2.csv")


def generate_listener(real_csv, n, seed=42):
    real = pd.read_csv(real_csv, dtype=str, keep_default_na=False)
    rng = np.random.default_rng(seed)
    df = real.iloc[rng.integers(0, len(real), n)].reset_index(drop=True)
    df["listener_id"] = np.arange(1, n + 1).astype(str)
    return df


def write_landing(sample_dir, out_dir, n, seed=42):
    """Siapkan folder landing berisi n baris panel sintetis + tiga berkas referensi. Return info ukuran."""
    sample_dir, out_dir = Path(sample_dir), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for f in REF_FILES:
        shutil.copyfile(sample_dir / f, out_dir / f)
    dst = out_dir / LISTENER_FILE
    real = sample_dir / LISTENER_FILE
    if n == len(pd.read_csv(real, usecols=[0])):
        shutil.copyfile(real, dst)                    # skenario data nyata: salin apa adanya
        synthetic = False
    else:
        generate_listener(real, n, seed).to_csv(dst, index=False, lineterminator="\n")
        synthetic = True
    return {"rows": n, "synthetic": synthetic, "listener_csv_mb": round(dst.stat().st_size / 1e6, 2),
            "landing_dir": str(out_dir)}
