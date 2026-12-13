"""Jalankan logika pipeline tanpa Docker/Airflow (untuk uji lokal dan bukti Bab III).

  python -m etl.run_local --landing data/sample --lake local_lake
Hasil: local_lake/{bronze,silver,quarantine}/..., local_lake/audit_report.json
"""
import argparse
import sys
import uuid
from pathlib import Path

from .audit import InMemoryAuditSink
from .config import PipelineHalt
from .pipeline import RunConfig, run_pipeline
from .storage import LocalObjectStore


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--landing", default="data/sample")
    ap.add_argument("--lake", default="local_lake")
    ap.add_argument("--silver-format", choices=["csv", "parquet"], default="csv")
    ap.add_argument("--run-id", default=None)
    a = ap.parse_args(argv)
    run_id = a.run_id or f"local-{uuid.uuid4().hex[:8]}"
    store, audit = LocalObjectStore(a.lake), InMemoryAuditSink()
    cfg = RunConfig(run_id=run_id, landing_dir=a.landing, silver_format=a.silver_format, retry_delay=0.5)
    code = 0
    try:
        out = run_pipeline(cfg, store, audit)
        lst = out["result"]["listener"]
        print(f"[{run_id}] SUCCESS: {len(lst)} baris pendengar, ambang heavy listener = {lst.attrs['heavy_listener_threshold']:.0f}")
    except PipelineHalt as exc:
        print(f"[{run_id}] HALT: {exc}", file=sys.stderr)
        code = 2
    except Exception as exc:
        print(f"[{run_id}] FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        code = 1
    Path(a.lake).mkdir(parents=True, exist_ok=True)
    (Path(a.lake) / "audit_report.json").write_text(audit.to_json(), encoding="utf-8")
    print(f"Audit: {Path(a.lake) / 'audit_report.json'}")
    return code


if __name__ == "__main__":
    sys.exit(main())
