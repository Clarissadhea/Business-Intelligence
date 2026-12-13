"""Integrasi regresi + anomali: quality gate, transform, skema SQL, dan penulis hasil (koneksi tiruan)."""
import re
import shutil
import tempfile
import unittest
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

from etl import pipeline as PL
from etl.audit import InMemoryAuditSink
from etl.storage import LocalObjectStore
from ml import anomaly as A
from ml import regression as R
from ml.classification import BASELINE, LR, run_classification
from ml.clustering import run_clustering
from ml.features import from_silver
from ml.writer import RESIDUAL_DETECTOR, write_results
from tests.test_ml import FakeConn, make_df

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "data" / "sample"


class GateAndTransform(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        shutil.copytree(SAMPLE, cls.tmp / "landing")
        cls.audit = InMemoryAuditSink()
        c = PL.RunConfig(run_id="x1", landing_dir=str(cls.tmp / "landing"), ingest_date="2026-11-01", silver_format="csv", retry_delay=0)
        cls.out = PL.run_pipeline(c, LocalObjectStore(cls.tmp / "lake"), cls.audit)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_residual_rule_is_warn_and_does_not_block(self):
        warn = {r["rule_id"]: r["rows_failed"] for r in self.audit.dq if r["action"] == "WARN"}
        self.assertEqual(warn["G2-06b"], 9)
        self.assertEqual(warn["G2-06"], 87)
        self.assertEqual(self.audit.runs["x1"]["status"], "SUCCESS")

    def test_transform_columns_match_gate_and_are_disjoint_from_ratio_rule(self):
        lst = self.out["result"]["listener"]
        self.assertEqual(int(lst.is_anomaly_residual.sum()), 9)
        self.assertEqual(int((lst.is_anomaly_residual & lst.is_outlier_mps).sum()), 0)   # temuan: tidak beririsan
        self.assertTrue((lst.residual_z.abs().max() > 3))

    def test_ml_anomaly_module_flags_same_rows_as_gate(self):
        lst = self.out["result"]["listener"]
        df = from_silver(lst, self.out["result"]["fact_indicator"])
        z = A.run_anomaly(df)["z"]
        self.assertEqual(int((np.abs(z) > A.Z_CUT).sum()), int(lst.is_anomaly_residual.sum()))
        np.testing.assert_allclose(np.round(z, 3), lst.residual_z.to_numpy(), atol=1e-9)

    def test_regression_feature_columns_exist_in_silver_derived_frame(self):
        lst = self.out["result"]["listener"]
        df = from_silver(lst, self.out["result"]["fact_indicator"])
        self.assertTrue(set(R.NUM + R.BOOL + R.CAT + [R.TARGET]) <= set(df.columns))


class SqlSchema(unittest.TestCase):
    def test_new_columns_defined_for_fresh_install_and_migration(self):
        ddl = (ROOT / "sql" / "04_dw.sql").read_text(encoding="utf-8")
        mig = (ROOT / "sql" / "08_regresi_anomali.sql").read_text(encoding="utf-8")
        for col in ("residual_z", "is_anomaly_residual", "predicted_minutes"):
            self.assertIn(col, ddl, f"{col} belum ada di 04_dw.sql")
            self.assertIn(col, mig, f"{col} belum ada di 08_regresi_anomali.sql")
        self.assertEqual(len(re.findall(r"ADD COLUMN IF NOT EXISTS", mig)), 3)      # idempoten

    def test_view_filters_latest_snapshot_and_tasks_match_writer(self):
        mig = (ROOT / "sql" / "08_regresi_anomali.sql").read_text(encoding="utf-8")
        self.assertIn("MAX(snapshot_date)", mig)
        for task in ("clustering", "classification_is_paid", "regression_minutes", "anomaly_detection"):
            self.assertIn(f"'{task}'", mig)


class Writer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        warnings.simplefilter("ignore")
        cls.df = make_df(300, signal=1.0)
        cls.cls = run_classification(cls.df, n_perm=5, models=(BASELINE, LR))
        cls.clu = run_clustering(cls.df, k_range=range(2, 4), n_null=2, n_seeds=2)
        cls.reg = R.run_regression(cls.df)
        cls.ano = A.run_anomaly(cls.df, n_inject=20)

    def test_all_tasks_written_in_one_transaction(self):
        conn = FakeConn()
        write_results(conn, "r1", self.cls, self.clu, self.df, self.reg, self.ano)
        self.assertEqual((conn.commits, conn.rollbacks), (1, 0))
        tasks = [r[1] for r in conn.runs]
        self.assertEqual(tasks.count("regression_minutes"), 4 * 4)          # 4 model x 4 metrik
        self.assertEqual(tasks.count("anomaly_detection"), 3 * 6)           # 3 detektor x 6 metrik
        self.assertEqual(len(conn.copies), 4)                               # klasifikasi, klaster, regresi, anomali
        for sql, lines in conn.copies:
            self.assertEqual(len(lines), 300)

    def test_selected_flags(self):
        conn = FakeConn(); write_results(conn, "r1", self.cls, self.clu, self.df, self.reg, self.ano)
        reg_sel = {r[2] for r in conn.runs if r[1] == "regression_minutes" and r[-1] is True}
        ano_sel = {r[2] for r in conn.runs if r[1] == "anomaly_detection" and r[-1] is True}
        self.assertEqual(reg_sel, {self.reg["selected"]})
        self.assertEqual(ano_sel, {RESIDUAL_DETECTOR})

    def test_copy_columns_for_new_outputs(self):
        conn = FakeConn(); write_results(conn, "r1", self.cls, self.clu, self.df, self.reg, self.ano)
        sqls = [c[0] for c in conn.copies]
        self.assertTrue(any("predicted_minutes" in s for s in sqls))
        self.assertTrue(any("anomaly_score, is_anomaly" in s for s in sqls))

    def test_failure_in_new_part_rolls_back_everything(self):
        import ml.writer as W
        old = W._write_anomaly
        W._write_anomaly = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("gagal simulasi"))
        try:
            conn = FakeConn()
            with self.assertRaises(RuntimeError):
                write_results(conn, "r1", self.cls, self.clu, self.df, self.reg, self.ano)
            self.assertEqual((conn.commits, conn.rollbacks), (0, 1))
        finally:
            W._write_anomaly = old

    def test_backward_compatible_without_reg_and_ano(self):
        conn = FakeConn(); write_results(conn, "r1", self.cls, self.clu, self.df)
        self.assertEqual(len(conn.copies), 2)
        self.assertEqual(conn.commits, 1)


if __name__ == "__main__":
    unittest.main()
