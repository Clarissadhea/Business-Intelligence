"""Uji logika Python modul load dengan koneksi TIRUAN (bukan PostgreSQL).
Yang diuji: nama/jumlah kolom pada COPY sesuai tabel sementara, urutan langkah, Gate 3 + rollback.
Yang TIDAK diuji: kebenaran sintaks/semantik SQL pada PostgreSQL (uji lewat Docker dan sql/99_verify.sql)."""
import csv
import io
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from etl import config as C
from etl import load as L
from etl import pipeline as PL
from etl.audit import InMemoryAuditSink
from etl.storage import LocalObjectStore

SAMPLE = Path(__file__).resolve().parent.parent / "data" / "sample"


class FakeCursor:
    def __init__(self, conn):
        self.conn, self.rowcount, self._last = conn, 0, None
        self._ddl_cols = {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.conn.statements.append(" ".join(sql.split()))
        m = re.match(r"CREATE TEMP TABLE (\w+) \((.*)\) ON COMMIT DROP", " ".join(sql.split()), re.S)
        if m:
            self.conn.temp_cols[m.group(1)] = re.findall(r"(\w+) (?:text|int|smallint|boolean|date|numeric(?:\(\d+,\d+\))?)(?:,|$)", m.group(2))
        self._last = " ".join(sql.split())

    def copy_expert(self, sql, buf):
        m = re.match(r"COPY (\S+) \((.*?)\) FROM STDIN", sql)
        table, cols = m.group(1), [c.strip() for c in m.group(2).split(",")]
        rows = list(csv.reader(io.StringIO(buf.getvalue())))
        self.conn.copies.append((table, cols, rows))

    def fetchone(self):
        q, g = self._last, self.conn.answers
        if "FROM dw.fact_listener_behavior WHERE snapshot_date" in q and "COUNT(*)" in q:
            return (g["listener"],)
        if "SUM(daily_listening_minutes)" in q:
            return (g["minutes"],)
        if "FROM dw.fact_country_indicator" in q:
            return (g["indicator"],)
        if "FROM dw.fact_time_of_day_benchmark" in q:
            return (g["benchmark"],)
        if "HAVING COUNT(*) > 1" in q:
            return (g["dup_current"],)
        raise AssertionError("query skalar tak dikenal: " + q)


class FakeConn:
    def __init__(self, answers=None):
        self.statements, self.copies, self.temp_cols = [], [], {}
        self.answers, self.commits, self.rollbacks = answers or {}, 0, 0

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class LoadLogic(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        shutil.copytree(SAMPLE, self.tmp / "landing")
        self.store, self.audit = LocalObjectStore(self.tmp / "lake"), InMemoryAuditSink()
        self.cfg = PL.RunConfig(run_id="m1", landing_dir=str(self.tmp / "landing"), ingest_date="2026-11-01",
                                silver_format="csv", retry_delay=0)
        PL.run_pipeline(self.cfg, self.store, self.audit)
        self.silver = PL.read_silver(self.cfg, self.store)
        lst = self.silver["listener"]
        self.good = {"listener": len(lst), "minutes": int(lst.daily_listening_minutes.sum()),
                     "indicator": 20, "benchmark": 10, "dup_current": 0}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_copy_columns_match_temp_tables_and_row_counts(self):
        conn = FakeConn(self.good)
        counts = L.load_dw(conn, self.cfg, self.audit, self.silver)
        self.assertEqual(conn.commits, 1)
        self.assertEqual(conn.rollbacks, 0)
        sizes = {}
        for table, cols, rows in conn.copies:
            self.assertEqual(sorted(cols), sorted(conn.temp_cols[table]), f"kolom {table} tidak cocok DDL")
            self.assertTrue(all(len(r) == len(cols) for r in rows), f"jumlah field {table} tidak konsisten")
            sizes[table] = len(rows)
        self.assertEqual(sizes["tmp_listener"], 4000)
        self.assertEqual(sizes["tmp_fact"], 4000)
        self.assertEqual(sizes["tmp_ind"], 20)
        self.assertEqual(sizes["tmp_bench"], 10)
        self.assertEqual(sizes["tmp_artist"], 14)
        self.assertEqual(counts["listener"], 4000)

    def test_every_staged_fact_column_is_inserted_into_fact_table(self):
        """Tiap kolom tmp_fact (selain kunci join) harus muncul sebagai t.<kolom> pada INSERT fakta DAN pada daftar kolomnya."""
        conn = FakeConn(self.good)
        L.load_dw(conn, self.cfg, self.audit, self.silver)
        cols = next(c for t, c, _ in conn.copies if t == "tmp_fact")
        ins = next(x for x in conn.statements if x.startswith("INSERT INTO dw.fact_listener_behavior"))
        target_list = ins.split(")", 1)[0]
        for col in set(cols) - {"listener_id", "country", "platform", "top_artist"}:
            self.assertIn(f"t.{col}", ins, f"{col} tidak dimuat ke fakta")
            self.assertIn(col, target_list, f"{col} tidak ada di daftar kolom INSERT")
        self.assertIn("residual_z", cols)
        self.assertIn("is_anomaly_residual", cols)

    def test_order_dimensions_before_facts_and_idempotent_delete(self):
        conn = FakeConn(self.good)
        L.load_dw(conn, self.cfg, self.audit, self.silver)
        s = conn.statements
        idx = lambda frag: next(i for i, x in enumerate(s) if frag in x)
        self.assertLess(idx("INSERT INTO dw.dim_country"), idx("INSERT INTO dw.fact_listener_behavior"))
        self.assertLess(idx("INSERT INTO dw.dim_listener"), idx("INSERT INTO dw.fact_listener_behavior"))
        self.assertLess(idx("DELETE FROM dw.fact_listener_behavior"), idx("INSERT INTO dw.fact_listener_behavior"))
        self.assertLess(idx("UPDATE dw.dim_listener d SET valid_to"), idx("INSERT INTO dw.dim_listener"))  # SCD2: tutup versi lama dulu

    def test_gate3_pass_is_logged(self):
        L.load_dw(FakeConn(self.good), self.cfg, self.audit, self.silver)
        g3 = [r for r in self.audit.dq if r["gate"] == "G3_load"]
        self.assertEqual(len(g3), 5)
        self.assertTrue(all(r["passed"] for r in g3))

    def test_gate3_mismatch_halts_and_rolls_back(self):
        bad = dict(self.good, listener=self.good["listener"] - 1)
        conn = FakeConn(bad)
        with self.assertRaises(C.PipelineHalt) as cm:
            L.load_dw(conn, self.cfg, self.audit, self.silver)
        self.assertEqual(cm.exception.gate, "G3_load")
        self.assertEqual(conn.commits, 0)
        self.assertGreaterEqual(conn.rollbacks, 1)
        self.assertTrue(any(s["step"] == "load" and s["status"] == "FAILED" for s in self.audit.steps))
        self.assertTrue(any(r["rule_id"] == "G3-01/fact_listener" and not r["passed"] for r in self.audit.dq))

    def test_measure_checksum_mismatch_halts(self):
        conn = FakeConn(dict(self.good, minutes=self.good["minutes"] + 1))
        with self.assertRaises(C.PipelineHalt):
            L.load_dw(conn, self.cfg, self.audit, self.silver)
        self.assertEqual(conn.commits, 0)

    def test_staging_truncates_then_copies_text_with_run_metadata(self):
        frames = PL.read_frames(self.cfg, self.store)
        conn = FakeConn()
        L.load_staging(conn, self.cfg, self.audit, frames)
        self.assertEqual(conn.commits, 4)
        self.assertTrue(any(s == "TRUNCATE staging.stg_listener" for s in conn.statements))
        table, cols, rows = next(c for c in conn.copies if c[0] == "staging.stg_listener")
        self.assertEqual(cols[:2], ["run_id", "src_row"])
        self.assertEqual(len(rows), 4000)
        self.assertEqual(rows[0][0], "m1")
        self.assertEqual(rows[-1][1], "4000")


if __name__ == "__main__":
    unittest.main()
