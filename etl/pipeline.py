"""Orkestrasi logika pipeline: ingest -> Bronze -> Gate 1 -> staging(df) -> Gate 2 -> transform -> Silver.

Pemuatan ke PostgreSQL (staging/dw) dan Gate 3 ditambahkan pada tahap berikutnya (membutuhkan database).
Fungsi-fungsi dipanggil sebagai task terpisah oleh DAG Airflow atau sekaligus oleh run_pipeline().
"""
import io
import json
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date

import pandas as pd

from . import config as C
from . import ingest as I
from . import quality as Q
from . import transform as T
from .audit import now
from .retry import call_with_retry

SILVER, QUAR = "silver", "quarantine"


@dataclass
class RunConfig:
    run_id: str
    landing_dir: str
    ingest_date: str = None
    snapshot_date: str = None
    silver_format: str = "parquet"     # "parquet" (Airflow) atau "csv" (uji lokal tanpa pyarrow)
    retry_attempts: int = 3
    retry_delay: float = 2.0
    dag_id: str = "resonara_pipeline"

    def __post_init__(self):
        self.ingest_date = self.ingest_date or date.today().isoformat()
        self.snapshot_date = self.snapshot_date or self.ingest_date


@contextmanager
def step(audit, run_id, step_name, obj, rows_in=None, attempt=1):
    """Catat tiap tahap ke load_log. Hasil (rows_out, rows_rejected) diisi lewat dict yang diberikan."""
    started, out = now(), {"rows_out": None, "rows_rejected": 0, "attempt": attempt}
    try:
        yield out
    except Exception as exc:
        audit.log_step(run_id, step_name, obj, rows_in, out["rows_out"], out["rows_rejected"], "FAILED",
                       out["attempt"], started, now(), f"{type(exc).__name__}: {exc}")
        raise
    audit.log_step(run_id, step_name, obj, rows_in, out["rows_out"], out["rows_rejected"], "SUCCESS",
                   out["attempt"], started, now(), None)


def _record_gate(audit, run_id, rep):
    for r in rep.results:
        audit.log_dq(run_id, r)


def _halt_if_needed(rep, gate):
    if rep.halted:
        first = next(r for r in rep.results if (not r.passed) and r.action == "HALT")
        raise C.PipelineHalt(gate, first.rule_id, "; ".join(rep.halt_reasons))


def run_ingestion(cfg, store, audit, sleep=None):
    """Ingest keempat sumber ke Bronze. Berkas hilang di-retry (berkas bisa datang terlambat)."""
    kw = {"sleep": sleep} if sleep else {}
    infos = {}
    for spec in C.SOURCES.values():
        with step(audit, cfg.run_id, "ingest", spec.name) as out:
            retries = {"n": 0}

            def attempt_fn(spec=spec):
                return I.ingest_file(spec, cfg.landing_dir, store, cfg.ingest_date)

            def on_retry(attempt, exc, delay):
                retries["n"] += 1
                out["attempt"] = retries["n"] + 1     # tercatat juga bila akhirnya gagal
            info, attempts = call_with_retry(attempt_fn, attempts=cfg.retry_attempts,
                                             base_delay=cfg.retry_delay, on_retry=on_retry,
                                             retry_on=(C.SourceMissingError, OSError, ConnectionError), **kw)
            out.update(rows_out=info["row_count"], attempt=attempts)
        audit.log_ingestion(cfg.run_id, info)
        audit.log_lineage(cfg.run_id, "landing", info["landing_file"], "bronze", info["bronze_key"], "salin apa adanya + SHA-256")
        infos[spec.name] = info
    return infos


def run_gate1(cfg, store, audit):
    frames = {}
    for spec in C.SOURCES.values():
        with step(audit, cfg.run_id, "gate1", spec.name) as out:
            df = I.read_bronze_text(spec, store, cfg.ingest_date)
            rep = Q.gate1(df, spec)
            _record_gate(audit, cfg.run_id, rep)
            out.update(rows_out=len(df))
            _halt_if_needed(rep, "G1_extract")
        frames[spec.name] = df
        audit.log_lineage(cfg.run_id, "bronze", I.bronze_key(spec, cfg.ingest_date), "staging",
                          f"staging.{spec.name}", "baca sebagai teks")
    return frames


def _to_bytes(df, fmt):
    buf = io.BytesIO()
    if fmt == "parquet":
        df.to_parquet(buf, index=False)
    else:
        df.to_csv(buf, index=False)
    return buf.getvalue()


def write_silver(cfg, store, audit, name, df):
    ext = "parquet" if cfg.silver_format == "parquet" else "csv"
    key = f"{name}/snapshot_date={cfg.snapshot_date}/{name}.{ext}"
    store.put_bytes(SILVER, key, _to_bytes(df, cfg.silver_format))
    audit.log_lineage(cfg.run_id, "staging", f"staging.{name}", "silver", key, "bersih, standar, turunan")
    return key


def run_transform(cfg, store, audit, frames):
    """Gate 2 + transform + tulis Silver. Return dict DataFrame hasil (siap dimuat ke DW)."""
    # referensi dahulu (menjadi domain bagi validasi panel)
    with step(audit, cfg.run_id, "gate2", "refs") as out:
        rep_ref = Q.gate2_refs(frames["country_ref"], frames["artist_ref"], frames["benchmark"])
        _record_gate(audit, cfg.run_id, rep_ref)
        out.update(rows_out=len(frames["country_ref"]) + len(frames["artist_ref"]) + len(frames["benchmark"]))
        _halt_if_needed(rep_ref, "G2_transform")

    with step(audit, cfg.run_id, "gate2", "listener_panel", rows_in=len(frames["listener_panel"])) as out:
        clean, rep = Q.gate2_listener(frames["listener_panel"], frames["country_ref"]["country"],
                                      frames["artist_ref"]["top_artist"])
        _record_gate(audit, cfg.run_id, rep)
        audit.log_quarantine(cfg.run_id, "listener_panel", rep.quarantine)
        if rep.quarantine:
            qdf = pd.DataFrame([{**q, "payload": json.dumps(q["payload"], ensure_ascii=False)} for q in rep.quarantine])
            store.put_bytes(QUAR, f"listener_panel/run_id={cfg.run_id}/quarantine.csv", qdf.to_csv(index=False).encode("utf-8"))
        out.update(rows_out=len(clean), rows_rejected=len(frames["listener_panel"]) - len(clean))
        _halt_if_needed(rep, "G2_transform")

    with step(audit, cfg.run_id, "transform", "all", rows_in=len(clean)) as out:
        artist_t = T.transform_artist(frames["artist_ref"])
        dim_country, fact_indicator = T.transform_country(frames["country_ref"])
        bench = T.transform_benchmark(frames["benchmark"])
        listener = T.transform_listener(clean, frames["country_ref"], artist_t, cfg.snapshot_date)
        if listener["iso3"].isna().any() or listener["artist_country"].isna().any():
            raise C.PipelineHalt("G2_transform", "G2-05", "join referensi menghasilkan nilai kosong")
        result = {"listener": listener, "artist": artist_t, "dim_country": dim_country,
                  "fact_indicator": fact_indicator, "dim_indicator": T.indicator_dim(),
                  "dim_daypart": T.daypart_dim(), "benchmark": bench}
        keys = {name: write_silver(cfg, store, audit, name, df) for name, df in result.items()}
        out.update(rows_out=len(listener))
    return result, keys


def run_pipeline(cfg, store, audit, sleep=None):
    """Jalankan seluruh logika end-to-end. Status akhir dicatat di run_log."""
    audit.start_run(cfg.run_id, cfg.dag_id)
    try:
        infos = run_ingestion(cfg, store, audit, sleep=sleep)
        frames = run_gate1(cfg, store, audit)
        result, keys = run_transform(cfg, store, audit, frames)
    except C.PipelineHalt as exc:
        audit.finish_run(cfg.run_id, "FAILED", f"HALT {exc}")
        raise
    except Exception as exc:
        audit.finish_run(cfg.run_id, "FAILED", f"{type(exc).__name__}: {exc}")
        raise
    audit.finish_run(cfg.run_id, "SUCCESS", f"{len(result['listener'])} baris pendengar")
    return {"ingestions": infos, "silver_keys": keys, "result": result}


def read_frames(cfg, store):
    """Baca ulang keempat sumber dari Bronze (dipakai task Airflow yang berjalan di proses terpisah)."""
    return {spec.name: I.read_bronze_text(spec, store, cfg.ingest_date) for spec in C.SOURCES.values()}


SILVER_TABLES = ("listener", "artist", "dim_country", "fact_indicator", "dim_indicator", "dim_daypart", "benchmark")


def read_silver(cfg, store):
    """Baca hasil transform dari Silver (parquet atau csv sesuai cfg.silver_format)."""
    ext = "parquet" if cfg.silver_format == "parquet" else "csv"
    out = {}
    for name in SILVER_TABLES:
        data = store.get_bytes(SILVER, f"{name}/snapshot_date={cfg.snapshot_date}/{name}.{ext}")
        out[name] = pd.read_parquet(io.BytesIO(data)) if ext == "parquet" else pd.read_csv(io.BytesIO(data))
    return out
