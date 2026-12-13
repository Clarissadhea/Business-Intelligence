"""Uji modul ML dengan data sintetis yang sinyalnya DIKETAHUI:
- ada sinyal  -> pipeline harus mendeteksi dan memilih model;
- tanpa sinyal -> pipeline harus memilih baseline (tidak mengklaim temuan palsu);
- klaster nyata vs acak; kebocoran target; penulisan ke DW (koneksi tiruan)."""
import unittest

import numpy as np
import pandas as pd

from etl.load import copy_df  # noqa: F401  (memastikan impor writer sah)
from ml import features as F
from ml.classification import BASELINE, LR, RF, run_classification
from ml.clustering import run_clustering
from ml.writer import write_results


def make_df(n=600, seed=0, signal=0.0):
    r = np.random.default_rng(seed)
    minutes = r.integers(10, 400, n)
    songs = (minutes / r.uniform(3, 4, n)).astype(int).clip(1)
    df = pd.DataFrame({
        "listener_key": np.arange(1, n + 1), "age": r.integers(13, 58, n), "daily_listening_minutes": minutes,
        "songs_per_day": songs, "playlists_count": r.integers(1, 20, n), "skip_rate_pct": r.uniform(0, 60, n).round(1),
        "discover_weekly_user": r.random(n) < .5, "uses_offline_mode": r.random(n) < .5, "podcasts_too": r.random(n) < .5,
        "is_home_artist": r.random(n) < .1,
        "country_name": r.choice(["USA", "UK", "India", "Japan"], n), "platform_name": r.choice(["Spotify", "Tidal"], n),
        "top_genre": r.choice(["Pop", "Rock", "Jazz"], n), "top_mood": r.choice(["Chill", "Happy"], n),
        "artist_name": r.choice(["A", "B", "C", "D"], n)})
    df["minutes_per_song"] = (df.daily_listening_minutes / df.songs_per_day).round(2)
    df["gdp_per_capita"] = df.country_name.map({"USA": 60000, "UK": 45000, "India": 2500, "Japan": 35000})
    df["internet_pct"] = df.country_name.map({"USA": 92, "UK": 95, "India": 50, "Japan": 93})
    z = signal * (minutes - minutes.mean()) / minutes.std() + r.normal(0, 1, n)
    df["is_paid"] = z > 0 if signal else r.random(n) < .55
    df["subscription_type"] = np.where(df.is_paid, "Premium", "Free")
    return df


class Leakage(unittest.TestCase):
    def test_features_never_include_target_or_subscription(self):
        for fs in F.FEATURE_SETS:
            self.assertFalse({"is_paid", "subscription_type"} & set(F.feature_columns(fs)))

    def test_leak_is_rejected(self):
        old = F.FEATURE_SETS["tanpa_eksternal"]
        F.FEATURE_SETS["tanpa_eksternal"] = old + ["subscription_type"]
        try:
            with self.assertRaises(ValueError):
                F.feature_columns("tanpa_eksternal")
        finally:
            F.FEATURE_SETS["tanpa_eksternal"] = old


class Classification(unittest.TestCase):
    def test_real_signal_is_detected_and_model_selected(self):
        res = run_classification(make_df(700, signal=1.5), n_perm=40, models=(BASELINE, LR))
        self.assertTrue(res["significant"])
        self.assertEqual(res["selected"]["model"], LR)
        self.assertGreater(res["selected"]["metrics"]["roc_auc"][0], 0.7)
        self.assertLess(res["selected"]["p_value"], 0.05)
        self.assertIn("Model terpilih", res["decision"])

    def test_pure_noise_keeps_baseline_and_claims_nothing(self):
        res = run_classification(make_df(700, signal=0.0), n_perm=15, models=(BASELINE, LR))
        self.assertFalse(res["significant"])
        self.assertEqual(res["selected"]["model"], BASELINE)
        self.assertIn("baseline tetap menjadi model terpilih", res["decision"])
        self.assertEqual(res["table"].selected.sum(), 1)

    def test_random_forest_path_and_outputs(self):
        res = run_classification(make_df(300, signal=1.0), n_perm=5, n_perm_rf=5, models=(BASELINE, RF))
        t = res["table"]
        self.assertEqual(set(t.feature_set), {"n/a", "tanpa_eksternal", "dengan_eksternal"})
        rf = [e for e in res["evals"] if e["model"] == RF][0]
        self.assertEqual(rf["n_permutations"], 5)
        self.assertEqual(np.array(rf["confusion"]).sum(), 300)          # confusion dari prediksi out-of-fold
        self.assertEqual(len(rf["oof"]), 300)

    def test_too_few_permutations_is_warned_not_silent(self):
        with self.assertWarns(UserWarning):
            res = run_classification(make_df(300, signal=1.5), n_perm=5, models=(BASELINE, LR))
        self.assertTrue((res["table"]["perm_p_min"].dropna() > 0.05).all())

    def test_deterministic_with_same_seed(self):
        d = make_df(400, signal=1.0)
        a = run_classification(d, n_perm=5, models=(BASELINE, LR))["table"]
        b = run_classification(d, n_perm=5, models=(BASELINE, LR))["table"]
        pd.testing.assert_frame_equal(a, b)

    def test_baseline_auc_is_exactly_half(self):
        res = run_classification(make_df(400), n_perm=5, models=(BASELINE, LR))
        base = [e for e in res["evals"] if e["model"] == BASELINE][0]
        self.assertAlmostEqual(base["metrics"]["roc_auc"][0], 0.5)


class Clustering(unittest.TestCase):
    def blobs(self, k=3, n=300, sep=8, seed=1):
        r = np.random.default_rng(seed)
        cols = F.CLUSTER_FEATURES
        parts = [pd.DataFrame(r.normal(i * sep, 1, (n, len(cols))), columns=cols) for i in range(k)]
        return pd.concat(parts, ignore_index=True)

    def test_recovers_true_number_of_clusters(self):
        res = run_clustering(self.blobs(3), k_range=range(2, 6), n_null=3, n_seeds=3)
        self.assertEqual(res["selected_k"], 3)
        m = res["metrics"].set_index("k")
        self.assertGreater(m.loc[3, "silhouette"], 0.7)
        self.assertGreater(m.loc[3, "silhouette_gain_vs_null"], 0.3)
        self.assertGreater(m.loc[3, "stability_ari"], 0.95)

    def test_structureless_data_shows_no_gain_over_null(self):
        r = np.random.default_rng(2)
        d = pd.DataFrame(r.uniform(0, 1, (600, 5)), columns=F.CLUSTER_FEATURES)
        res = run_clustering(d, k_range=range(2, 5), n_null=5, n_seeds=3)
        self.assertLess(res["metrics"]["silhouette_gain_vs_null"].max(), 0.03)

    def test_profile_and_labels_cover_all_rows(self):
        d = self.blobs(2, 150)
        res = run_clustering(d, k_range=range(2, 4), n_null=2, n_seeds=2)
        self.assertEqual(len(res["labels"]), 300)
        self.assertEqual(len(res["label_names"]), 300)
        self.assertEqual(int(res["profile"]["n"].sum()), 300)


class FromSilver(unittest.TestCase):
    def test_from_silver_provides_all_feature_columns(self):
        lst = pd.DataFrame({"listener_id": [1, 2], "age": [20, 30], "country": ["USA", "UK"], "platform": ["Spotify", "Tidal"],
                            "subscription": ["Free", "Premium"], "top_genre": ["Pop", "Rock"], "top_artist": ["A", "B"],
                            "daily_listening_minutes": [100, 200], "songs_per_day": [30, 60], "playlists_count": [1, 2],
                            "skip_rate_pct": [10.0, 20.0], "discover_weekly_user": [True, False], "top_mood": ["Chill", "Happy"],
                            "uses_offline_mode": [False, True], "podcasts_too": [True, True], "is_paid": [False, True],
                            "minutes_per_song": [3.33, 3.33], "is_home_artist": [False, True]})
        ind = pd.DataFrame({"country_name": ["USA", "USA", "UK", "UK"], "indicator_code": ["NY.GDP.PCAP.CD", "IT.NET.USER.ZS"] * 2,
                            "indicator_value": [60000, 92, 45000, 95]})
        df = F.from_silver(lst, ind)
        for fs in F.FEATURE_SETS:
            X, y = F.build_xy(df, fs)
            self.assertEqual(list(X.columns), F.FEATURE_SETS[fs])
        self.assertEqual(df.loc[df.country_name == "UK", "gdp_per_capita"].iloc[0], 45000)


class FakeCur:
    def __init__(self, conn): self.c = conn
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def execute(self, sql, params=None):
        sql = " ".join(sql.split()); self.c.sql.append(sql)
        if self.c.fail_on and self.c.fail_on in sql: raise RuntimeError("gagal simulasi")
        if "INSERT INTO dw.ml_model_run" in sql:
            self.c.n += 1; self.c.runs.append(params); self.c.last_id = self.c.n
    def fetchone(self): return (self.c.last_id,)
    def copy_expert(self, sql, buf): self.c.copies.append((sql, buf.getvalue().splitlines()))


class FakeConn:
    def __init__(self, fail_on=None): self.sql, self.copies, self.runs, self.n, self.last_id, self.commits, self.rollbacks, self.fail_on = [], [], [], 0, 0, 0, 0, fail_on
    def cursor(self): return FakeCur(self)
    def commit(self): self.commits += 1
    def rollback(self): self.rollbacks += 1


class Writer(unittest.TestCase):
    @classmethod
    def setUpClass(cls_):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            cls_.df = make_df(300, signal=1.0)
            cls_.cls = run_classification(cls_.df, n_perm=5, n_perm_rf=5, models=(BASELINE, LR))
            cls_.clu = run_clustering(cls_.df, k_range=range(2, 4), n_null=2, n_seeds=2)

    def test_writes_all_rows_and_outputs_in_one_transaction(self):
        conn = FakeConn()
        write_results(conn, "run-1", self.cls, self.clu, self.df)
        self.assertEqual(conn.commits, 1); self.assertEqual(conn.rollbacks, 0)
        n_cls = sum(len(e["metrics"]) for e in self.cls["evals"])
        self.assertEqual(len(conn.runs), n_cls + 3 * len(self.clu["metrics"]))
        self.assertEqual(sum(1 for r in conn.runs if r[-1] is True and r[1] == "classification_is_paid"), 5)  # 5 metrik baris terpilih
        self.assertEqual(len(conn.copies), 2)                                   # keluaran klasifikasi dan klaster
        self.assertTrue(all(len(lines) == 300 for _, lines in conn.copies))

    def test_delete_order_respects_foreign_key(self):
        conn = FakeConn(); write_results(conn, "r", self.cls, self.clu, self.df)
        i_out = conn.sql.index("DELETE FROM dw.ml_listener_output"); i_run = conn.sql.index("DELETE FROM dw.ml_model_run")
        self.assertLess(i_out, i_run)

    def test_failure_rolls_back_and_never_commits(self):
        conn = FakeConn(fail_on="INSERT INTO dw.ml_model_run")
        with self.assertRaises(RuntimeError):
            write_results(conn, "r", self.cls, self.clu, self.df)
        self.assertEqual(conn.commits, 0); self.assertGreaterEqual(conn.rollbacks, 1)

    def test_baseline_selected_when_no_signal_and_outputs_still_written(self):
        d = make_df(300, signal=0.0)
        cls = run_classification(d, n_perm=5, models=(BASELINE, LR))
        conn = FakeConn(); write_results(conn, "r", cls, run_clustering(d, k_range=range(2, 4), n_null=2, n_seeds=2), d)
        sel = [r for r in conn.runs if r[1] == "classification_is_paid" and r[-1] is True]
        self.assertTrue(all(r[2] == BASELINE for r in sel))


if __name__ == "__main__":
    unittest.main()
