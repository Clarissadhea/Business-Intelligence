"""Uji alat uji-skalabilitas: generator data, penjagaan keamanan, tahap Python, pembuat kueri (koneksi tiruan)."""
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from etl import perf, perf_gen
from etl import pipeline as PL
from etl.audit import InMemoryAuditSink
from etl.storage import LocalObjectStore

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "data" / "sample"


class Generator(unittest.TestCase):
    def test_rows_ids_and_columns(self):
        df = perf_gen.generate_listener(SAMPLE / perf_gen.LISTENER_FILE, 20000)
        real = pd.read_csv(SAMPLE / perf_gen.LISTENER_FILE, dtype=str)
        self.assertEqual(len(df), 20000)
        self.assertEqual(list(df.columns), list(real.columns))
        self.assertEqual(df.listener_id.nunique(), 20000)
        self.assertEqual((df.listener_id.astype(int) == range(1, 20001)).all(), True)

    def test_distribution_close_to_real_and_deterministic(self):
        real = pd.read_csv(SAMPLE / perf_gen.LISTENER_FILE, dtype=str)
        a = perf_gen.generate_listener(SAMPLE / perf_gen.LISTENER_FILE, 20000, seed=1)
        b = perf_gen.generate_listener(SAMPLE / perf_gen.LISTENER_FILE, 20000, seed=1)
        pd.testing.assert_frame_equal(a, b)
        diff = (a.country.value_counts(normalize=True) - real.country.value_counts(normalize=True)).abs().max()
        self.assertLess(diff, 0.02)
        self.assertLess(abs((a.subscription != "Free").mean() - (real.subscription != "Free").mean()), 0.02)

    def test_landing_real_scale_copies_file_and_marks_not_synthetic(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            info = perf_gen.write_landing(SAMPLE, tmp / "l4000", 4000)
            self.assertFalse(info["synthetic"])
            self.assertEqual((tmp / "l4000" / perf_gen.LISTENER_FILE).read_bytes(), (SAMPLE / perf_gen.LISTENER_FILE).read_bytes())
            info2 = perf_gen.write_landing(SAMPLE, tmp / "l9000", 9000)
            self.assertTrue(info2["synthetic"])
            for f in perf_gen.REF_FILES:
                self.assertTrue((tmp / "l9000" / f).exists())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_generated_data_passes_all_quality_gates_without_quarantine(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            perf_gen.write_landing(SAMPLE, tmp / "l", 12000)
            audit = InMemoryAuditSink()
            cfg = PL.RunConfig(run_id="g1", landing_dir=str(tmp / "l"), ingest_date="2026-11-01", silver_format="csv", retry_delay=0)
            out = PL.run_pipeline(cfg, LocalObjectStore(tmp / "lake"), audit)
            self.assertEqual(len(out["result"]["listener"]), 12000)
            self.assertEqual(len(audit.quarantine), 0)
            warn = {r["rule_id"]: r["rows_failed"] for r in audit.dq if r["action"] == "WARN"}
            self.assertAlmostEqual(warn["G2-06"] / 12000, 87 / 4000, delta=0.01)   # proporsi outlier ikut terbawa
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class Safety(unittest.TestCase):
    def test_refuses_non_perf_database(self):
        for bad in ("resonara", "airflow", "", None):
            with self.assertRaises(SystemExit):
                perf.check_db_name(bad)
        perf.check_db_name("resonara_perf")

    def test_memory_guard(self):
        self.assertTrue(perf.memory_guard(40000, 8.0))
        self.assertFalse(perf.memory_guard(10_000_000, 4.0))
        self.assertTrue(perf.memory_guard(10_000_000, 4.0, force=True))
        self.assertTrue(perf.memory_guard(10_000_000, None))

    def test_truncate_covers_every_ddl_table(self):
        ddl = "".join((ROOT / "sql" / f).read_text(encoding="utf-8") for f in ("02_etl_audit.sql", "03_staging.sql", "04_dw.sql"))
        tables = set(re.findall(r"CREATE TABLE IF NOT EXISTS ([a-z_]+\.[a-z_0-9]+)", ddl))
        self.assertGreater(len(tables), 15)
        missing = [t for t in tables if t not in perf.TRUNCATE_SQL]
        self.assertEqual(missing, [], f"tabel belum masuk TRUNCATE: {missing}")


class Stages(unittest.TestCase):
    def test_python_stages_end_to_end_and_json_serializable(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            a = type("A", (), {"out": str(tmp), "sample": str(SAMPLE), "seed": 42, "force": False})()
            r = perf.run_scale(8000, a)
            self.assertEqual(r["status"], "SUCCESS")
            self.assertTrue(r["synthetic"])
            for k in ("1_ingest_bronze", "2_gate1", "4_gate2_transform_silver"):
                self.assertIn(k, r["stages"])
                self.assertGreater(r["stages"][k]["rows_per_s"], 0)
            self.assertNotIn("3_load_staging", r["stages"])          # tanpa database
            json.dumps(r)
            df = perf.summarize([r])
            self.assertIn("4_gate2_transform_silver_rows_per_s", df.columns)
            self.assertEqual(int(df.loc[0, "rows"]), 8000)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_real_scale_is_marked_not_synthetic(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            a = type("A", (), {"out": str(tmp), "sample": str(SAMPLE), "seed": 42, "force": False})()
            self.assertFalse(perf.run_scale(4000, a)["synthetic"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class FakeCur:
    def __init__(self, c): self.c = c
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def execute(self, sql, params=None):
        self.c.log.append(" ".join(sql.split()))
        if self.c.fail_on and self.c.fail_on in sql and self.c.dropped:
            raise RuntimeError("kueri gagal simulasi")
    def fetchall(self): return [(1, 2.0)]


class FakeConn:
    def __init__(self, fail_on=None): self.log, self.fail_on = [], fail_on
    @property
    def dropped(self): return any(s.startswith("DROP INDEX") for s in self.log)
    def cursor(self): return FakeCur(self)
    def commit(self): self.log.append("COMMIT")
    def rollback(self): self.log.append("ROLLBACK")


class QueryRunner(unittest.TestCase):
    def test_indexes_dropped_between_runs_and_recreated_after(self):
        c = FakeConn()
        out = perf.run_queries(c)
        self.assertEqual(set(out), {"with_index", "without_index"})
        self.assertEqual(set(out["with_index"]), set(perf.QUERIES))
        i_drop = next(i for i, s in enumerate(c.log) if s.startswith("DROP INDEX"))
        i_create = max(i for i, s in enumerate(c.log) if s.startswith("CREATE INDEX"))
        first_q = next(i for i, s in enumerate(c.log) if s.startswith("SELECT"))
        self.assertLess(first_q, i_drop)                              # kueri 'dengan indeks' dulu
        self.assertGreater(i_create, i_drop)
        self.assertEqual(sum(1 for s in c.log if s.startswith("CREATE INDEX")), len(perf.INDEXES))

    def test_indexes_recreated_even_if_a_query_fails(self):
        c = FakeConn(fail_on="Q4-marker")
        perf.QUERIES["Q4_filter_selektif_negara"], keep = "SELECT 'Q4-marker'", perf.QUERIES["Q4_filter_selektif_negara"]
        try:
            with self.assertRaises(RuntimeError):
                perf.run_queries(c)
        finally:
            perf.QUERIES["Q4_filter_selektif_negara"] = keep
        self.assertEqual(sum(1 for s in c.log if s.startswith("CREATE INDEX")), len(perf.INDEXES))


if __name__ == "__main__":
    unittest.main()
