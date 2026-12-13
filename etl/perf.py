"""Uji skalabilitas dan performa pipeline (Bab 3.11 dan 4.8).

  python -m etl.perf --scales 4000 40000 400000 --db resonara_perf --out data/perf        # dengan PostgreSQL
  python -m etl.perf --scales 4000 40000 --no-db --out /tmp/perf                           # hanya tahap Python

KEAMANAN: mode database hanya boleh ke database yang namanya memuat 'perf' (tabel dikosongkan tiap skala).
Yang diukur: waktu tiap tahap, throughput (baris/detik), memori (RSS), ukuran berkas/database, latensi kueri
dengan dan tanpa indeks. Machine learning TIDAK diukur di sini. Object storage memakai folder lokal
(latensi MinIO tidak ikut terukur).
"""
import argparse
import gc
import importlib.util
import json
import statistics
import sys
import time
import uuid
from datetime import date
from pathlib import Path

import pandas as pd

from . import load as L
from . import pipeline as PL
from .audit import InMemoryAuditSink
from .perf_gen import write_landing
from .storage import LocalObjectStore

QUERIES = {
    "Q1_agregasi_negara_platform": "SELECT c.country_name, p.platform_name, COUNT(*), AVG(f.daily_listening_minutes) "
        "FROM dw.fact_listener_behavior f JOIN dw.dim_country c USING (country_key) "
        "JOIN dw.dim_platform p USING (platform_key) GROUP BY 1, 2",
    "Q2_filter_segmen_join_listener": "SELECT COUNT(*), AVG(f.skip_rate_pct) FROM dw.fact_listener_behavior f "
        "JOIN dw.dim_listener l USING (listener_key) WHERE l.age_group = '25-34' AND l.is_paid AND f.is_heavy_listener",
    "Q3_topn_artis": "SELECT a.artist_name, COUNT(*) AS n FROM dw.fact_listener_behavior f "
        "JOIN dw.dim_artist a USING (artist_key) GROUP BY 1 ORDER BY n DESC LIMIT 5",
    "Q4_filter_selektif_negara": "SELECT COUNT(*), AVG(daily_listening_minutes) FROM dw.fact_listener_behavior "
        "WHERE country_key = (SELECT country_key FROM dw.dim_country WHERE country_name = 'Japan') "
        "AND snapshot_date = (SELECT MAX(snapshot_date) FROM dw.fact_listener_behavior)",
    "Q5_view_bi_powerbi": "SELECT COUNT(*), AVG(daily_listening_minutes) FROM bi.v_listener_ml",
}
INDEXES = {"ix_fact_lb_country": "country_key", "ix_fact_lb_platform": "platform_key",
           "ix_fact_lb_artist": "artist_key", "ix_fact_lb_snapshot": "snapshot_date"}
TRUNCATE_SQL = ("TRUNCATE staging.stg_listener, staging.stg_country_ref, staging.stg_artist_ref, staging.stg_benchmark, "
                "dw.ml_listener_output, dw.ml_model_run, dw.fact_listener_behavior, dw.fact_country_indicator, "
                "dw.fact_time_of_day_benchmark, dw.dim_listener, dw.dim_country, dw.dim_platform, dw.dim_artist, "
                "dw.dim_indicator, dw.dim_daypart, etl_audit.load_log, etl_audit.ingestion_log, etl_audit.dq_result, "
                "etl_audit.quarantine, etl_audit.lineage_edge, etl_audit.run_log RESTART IDENTITY CASCADE")
# Perkiraan kasar memori puncak Python per baris (byte); dikalibrasi pada uji (lihat hasil), dipakai untuk penjagaan awal.
EST_BYTES_PER_ROW = 1500   # terukur ~700 byte/baris (tahap Python) di sandbox; faktor ~2 sebagai pengaman + beban tahap database


def rss_mb():
    try:
        for line in open("/proc/self/status"):
            if line.startswith("VmRSS"):
                return round(int(line.split()[1]) / 1024, 1)
    except OSError:
        return None


def peak_mb():
    try:
        import resource
        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)   # Linux: KB
    except (ImportError, ValueError):
        return None


def mem_available_gb():
    try:
        for line in open("/proc/meminfo"):
            if line.startswith("MemAvailable"):
                return int(line.split()[1]) / 1024 / 1024
    except OSError:
        return None


def check_db_name(name):
    if "perf" not in (name or ""):
        raise SystemExit(f"Ditolak: database '{name}' tidak memuat 'perf'. Uji ini mengosongkan semua tabel; "
                         "gunakan database terpisah (mis. resonara_perf).")


def memory_guard(n_rows, available_gb, force=False):
    """True bila skala diperkirakan muat di memori. Perkiraan kasar; --force untuk tetap menjalankan."""
    if force or available_gb is None:
        return True
    return n_rows * EST_BYTES_PER_ROW / 1e9 <= available_gb * 0.8


def _stage(res, name, rows, fn):
    gc.collect()
    t = time.perf_counter()
    out = fn()
    dt = time.perf_counter() - t
    res["stages"][name] = {"seconds": round(dt, 2), "rows_per_s": round(rows / dt) if dt > 0 else None,
                           "rss_mb": rss_mb(), "peak_rss_mb": peak_mb()}
    return out


def _median_ms(conn, sql, runs=3):
    times, nrows = [], None
    for _ in range(runs):
        t = time.perf_counter()
        with conn.cursor() as cur:
            cur.execute(sql)
            nrows = len(cur.fetchall())
        times.append((time.perf_counter() - t) * 1000)
    conn.rollback()
    return {"median_ms": round(statistics.median(times), 1), "result_rows": nrows}


def run_queries(conn):
    """Latensi kueri dengan indeks, lalu tanpa indeks (indeks dibuat ulang sesudahnya)."""
    out = {"with_index": {k: _median_ms(conn, q) for k, q in QUERIES.items()}}
    with conn.cursor() as cur:
        for ix in INDEXES:
            cur.execute(f"DROP INDEX IF EXISTS dw.{ix}")
    conn.commit()
    try:
        out["without_index"] = {k: _median_ms(conn, q) for k, q in QUERIES.items()}
    finally:
        with conn.cursor() as cur:
            for ix, col in INDEXES.items():
                cur.execute(f"CREATE INDEX IF NOT EXISTS {ix} ON dw.fact_listener_behavior({col})")
        conn.commit()
    return out


def run_scale(n, a, conn_audit=None, conn_load=None):
    res = {"rows": n, "stages": {}, "started": time.strftime("%Y-%m-%d %H:%M:%S")}
    out = Path(a.out)
    avail = mem_available_gb()
    res["mem_available_gb_before"] = round(avail, 2) if avail else None
    if not memory_guard(n, avail, a.force):
        res["skipped"] = f"diperkirakan melebihi memori tersedia ({avail:.1f} GB); gunakan --force untuk memaksa"
        return res
    res.update(write_landing(a.sample, out / f"landing_{n}", n, a.seed))
    use_parquet = importlib.util.find_spec("pyarrow") is not None
    ing = date.today().isoformat()
    cfg = PL.RunConfig(run_id=f"perf-{n}-{uuid.uuid4().hex[:6]}", landing_dir=str(out / f"landing_{n}"),
                       ingest_date=ing, snapshot_date=ing, silver_format="parquet" if use_parquet else "csv",
                       retry_delay=0.0, dag_id="perf_test")
    res["silver_format"] = cfg.silver_format
    store = LocalObjectStore(out / f"lake_{n}")
    audit = None
    try:
        if conn_load is not None:
            from .audit import PostgresAuditSink
            with conn_load.cursor() as cur:
                cur.execute(TRUNCATE_SQL)
                cur.execute("INSERT INTO dw.dim_platform (platform_key, platform_name) VALUES (0, 'Tidak spesifik')")
            conn_load.commit()
            audit = PostgresAuditSink(conn_audit)
        else:
            audit = InMemoryAuditSink()
        audit.start_run(cfg.run_id, cfg.dag_id)
        _stage(res, "1_ingest_bronze", n, lambda: PL.run_ingestion(cfg, store, audit))
        _stage(res, "2_gate1", n, lambda: PL.run_gate1(cfg, store, audit))
        if conn_load is not None:
            _stage(res, "3_load_staging", n, lambda: L.load_staging(conn_load, cfg, audit, PL.read_frames(cfg, store)))
        _stage(res, "4_gate2_transform_silver", n, lambda: PL.run_transform(cfg, store, audit, PL.read_frames(cfg, store)))
        if conn_load is not None:
            _stage(res, "5_load_dw_gate3", n, lambda: L.load_dw(conn_load, cfg, audit, PL.read_silver(cfg, store)))
        audit.finish_run(cfg.run_id, "SUCCESS", f"perf {n}")
        res["status"] = "SUCCESS"
    except MemoryError:
        res["status"] = "GAGAL: MemoryError"
    except Exception as exc:                       # noqa: BLE001 - hasil kegagalan juga data uji
        res["status"] = f"GAGAL: {type(exc).__name__}: {str(exc)[:200]}"
        if audit:
            try:
                audit.finish_run(cfg.run_id, "FAILED", res["status"])
            except Exception:                      # noqa: BLE001
                pass
    res["total_seconds"] = round(sum(s["seconds"] for s in res["stages"].values()), 2)
    res["silver_mb"] = round(sum(f.stat().st_size for f in (out / f"lake_{n}" / "silver").rglob("*") if f.is_file()) / 1e6, 2) \
        if (out / f"lake_{n}" / "silver").exists() else None
    if conn_load is not None and res.get("status") == "SUCCESS":
        with conn_load.cursor() as cur:
            cur.execute("ANALYZE")
            cur.execute("SELECT pg_database_size(current_database())")
            res["db_size_mb"] = round(cur.fetchone()[0] / 1e6, 1)
            cur.execute("SELECT pg_total_relation_size('dw.fact_listener_behavior'), pg_total_relation_size('staging.stg_listener')")
            f, s = cur.fetchone()
            res["fact_table_mb"], res["staging_table_mb"] = round(f / 1e6, 1), round(s / 1e6, 1)
        conn_load.commit()
        res["queries"] = run_queries(conn_load)
    return res


def summarize(results):
    """Tabel ringkas untuk laporan (Tabel Ringkasan Performa Big Data)."""
    rows = []
    for r in results:
        base = {"rows": r["rows"], "status": r.get("status", r.get("skipped", "?")), "total_seconds": r.get("total_seconds"),
                "csv_mb": r.get("listener_csv_mb"), "silver_mb": r.get("silver_mb"), "db_mb": r.get("db_size_mb")}
        for name, s in r.get("stages", {}).items():
            base[f"{name}_s"], base[f"{name}_rows_per_s"], base[f"{name}_peak_rss_mb"] = s["seconds"], s["rows_per_s"], s["peak_rss_mb"]
        for mode, qs in r.get("queries", {}).items():
            for q, v in qs.items():
                base[f"{q}_{mode}_ms"] = v["median_ms"]
        rows.append(base)
    return pd.DataFrame(rows)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--scales", type=int, nargs="+", default=[4000, 40000, 400000])
    ap.add_argument("--db", default="resonara_perf")
    ap.add_argument("--no-db", action="store_true")
    ap.add_argument("--out", default="data/perf")
    ap.add_argument("--sample", default="data/sample")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    conn_load = conn_audit = None
    if not a.no_db:
        check_db_name(a.db)
        from .runtime import pg_connect
        conn_load, conn_audit = pg_connect(a.db), pg_connect(a.db)
    Path(a.out).mkdir(parents=True, exist_ok=True)
    results = []
    for n in sorted(a.scales):
        print(f"== skala {n:,} baris ...", flush=True)
        r = run_scale(n, a, conn_audit, conn_load)
        results.append(r)
        (Path(a.out) / f"result_{n}.json").write_text(json.dumps(r, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"   {r.get('status', r.get('skipped'))} | total {r.get('total_seconds')} dtk | puncak RSS {peak_mb()} MB", flush=True)
        if r.get("status", "").startswith("GAGAL"):
            break          # skala lebih besar tidak akan lebih berhasil; kegagalan dicatat sebagai temuan
    df = summarize(results)
    df.to_csv(Path(a.out) / "perf_summary.csv", index=False)
    print(df.T.to_string())
    return 0


if __name__ == "__main__":
    sys.exit(main())
