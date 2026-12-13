"""Ingestion: landing -> Bronze (berkas asli tidak diubah), lengkap dengan checksum dan metadata."""
import csv
import hashlib
import io
from pathlib import Path

import pandas as pd

from .config import SourceMissingError

BRONZE = "bronze"


def sha256_file(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def count_rows(path, encoding="utf-8-sig"):
    """Jumlah baris data (tanpa header), aman terhadap koma/baris baru dalam tanda kutip."""
    with open(path, newline="", encoding=encoding) as f:
        return max(sum(1 for _ in csv.reader(f)) - 1, 0)


def bronze_key(spec, ingest_date):
    return f"{spec.name}/ingest_date={ingest_date}/{spec.filename}"


def ingest_file(spec, landing_dir, store, ingest_date):
    """Salin satu berkas ke Bronze. Return dict metadata ingestion.

    - Berkas hilang  -> SourceMissingError (dapat di-retry; berkas bisa datang terlambat)
    - Berkas sama (checksum identik) sudah ada di key yang sama -> tidak ditulis ulang (idempoten)
    """
    path = Path(landing_dir) / spec.filename
    if not path.exists():
        raise SourceMissingError(f"Berkas sumber tidak ditemukan: {path}")
    digest = sha256_file(path)
    key = bronze_key(spec, ingest_date)
    existing = store.get_metadata(BRONZE, key)
    skipped = existing is not None and existing.get("sha256") == digest
    if not skipped:
        store.put_file(BRONZE, key, path, metadata={"sha256": digest, "source": spec.name})
    return {
        "source_name": spec.name, "source_url": spec.url, "license": spec.license,
        "is_synthetic": spec.is_synthetic, "landing_file": str(path), "bronze_key": key,
        "sha256": digest, "size_bytes": path.stat().st_size,
        "row_count": count_rows(path, spec.encoding), "skipped_duplicate": skipped,
    }


def read_bronze_text(spec, store, ingest_date):
    """Baca dari Bronze sebagai teks murni (semua kolom string, kosong -> NaN), setara staging."""
    data = store.get_bytes(BRONZE, bronze_key(spec, ingest_date))
    return pd.read_csv(io.BytesIO(data), dtype=str, keep_default_na=False, na_values=[""],
                       encoding=spec.encoding)
