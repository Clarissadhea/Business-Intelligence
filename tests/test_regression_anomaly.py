"""Uji regresi durasi dan deteksi anomali dengan data yang strukturnya DIKETAHUI."""
import unittest

import numpy as np
import pandas as pd

from ml import anomaly as A
from ml import regression as R


def make_df(n=800, seed=0, platform_effect=0.0):
    r = np.random.default_rng(seed)
    songs = np.clip((r.gamma(2.0, 20, n)).astype(int), 1, 200)
    plat = r.choice(["Spotify", "Tidal"], n)
    minutes = np.clip(6.6 + 3.38 * songs + r.normal(0, 17, n) + platform_effect * (plat == "Tidal"), 5, 1440).round()
    return pd.DataFrame({
        "age": r.integers(13, 58, n), "songs_per_day": songs, "playlists_count": r.integers(1, 20, n),
        "skip_rate_pct": r.uniform(0, 60, n).round(1), "daily_listening_minutes": minutes,
        "discover_weekly_user": r.random(n) < .5, "uses_offline_mode": r.random(n) < .5, "podcasts_too": r.random(n) < .5,
        "country_name": r.choice(["USA", "UK", "India"], n), "platform_name": plat, "subscription_type": r.choice(["Free", "Premium"], n),
        "top_genre": r.choice(["Pop", "Rock"], n), "top_mood": r.choice(["Chill", "Happy"], n), "artist_name": r.choice(["A", "B", "C"], n)})


class Regression(unittest.TestCase):
    def test_simple_model_selected_when_extra_features_are_noise(self):
        res = R.run_regression(make_df())
        t = res["table"].set_index("model")
        self.assertGreater(t.loc[R.SIMPLE, "r2_mean"], 0.9)
        self.assertLess(t.loc[R.SIMPLE, "rmse_mean"], 0.5 * t.loc[R.BASELINE, "rmse_mean"])
        self.assertEqual(res["selected"], R.SIMPLE)
        self.assertEqual(int(res["table"].selected.sum()), 1)
        self.assertAlmostEqual(res["coef"]["slope_min_per_song"], 3.38, delta=0.2)

    def test_richer_model_selected_when_extra_feature_truly_matters(self):
        res = R.run_regression(make_df(platform_effect=60.0))
        self.assertNotEqual(res["selected"], R.SIMPLE)
        t = res["table"].set_index("model")
        self.assertGreater(t.loc[res["selected"], "r2_mean"], t.loc[R.SIMPLE, "r2_mean"] + 0.01)

    def test_leakage_guard(self):
        old = list(R.NUM)
        R.NUM.append("is_paid")
        try:
            with self.assertRaises(AssertionError):
                R.run_regression(make_df(100))
        finally:
            R.NUM[:] = old

    def test_deterministic(self):
        d = make_df(400)
        pd.testing.assert_frame_equal(R.run_regression(d)["table"], R.run_regression(d)["table"])


class Anomaly(unittest.TestCase):
    def test_rule_flags_low_song_rows_that_regression_considers_normal(self):
        d = make_df(3000, seed=2)
        out = A.run_anomaly(d)
        s = out["summary"]
        self.assertGreater(s["rule_flagged"], 5)
        overall_low = (d["songs_per_day"] <= 3).mean() * 100
        self.assertGreater(s["rule_rows_with_songs_le_3_pct"], 50)           # mayoritas tanda aturan = baris berlagu <= 3
        self.assertGreater(s["rule_rows_with_songs_le_3_pct"], 20 * overall_low)   # jauh melebihi proporsinya di seluruh data
        self.assertGreater(s["rule_rows_consistent_with_regression_pct"], 90)
        self.assertLess(s["residual_flagged"], 0.01 * len(d))

    def test_injected_anomalies_residual_detects_rule_misses_type_b(self):
        t = A.run_anomaly(make_df(3000, seed=3))["table"].set_index("detector")
        res, rule = t.loc["Residual regresi robust (|z|>3)"], t.loc["Aturan rasio (G2-06)"]
        self.assertGreater(res.recall_inject_A_duration_x4, 0.9)
        self.assertGreater(res.recall_inject_B_songs_x4, 0.9)
        self.assertLess(rule.recall_inject_B_songs_x4, 0.1)
        self.assertLess(res.false_alarm_rate_pct, 1.0)

    def test_injection_labels_are_disjoint_and_sized(self):
        d = make_df(1000, seed=4)
        aug, la, lb = A.inject(d, n=50)
        self.assertEqual((la.sum(), lb.sum(), (la & lb).sum()), (50, 50, 0))
        self.assertTrue((aug.loc[la, "daily_listening_minutes"].to_numpy() >= d.loc[la, "daily_listening_minutes"].to_numpy()).all())

    def test_deterministic(self):
        d = make_df(800, seed=5)
        pd.testing.assert_frame_equal(A.run_anomaly(d)["table"], A.run_anomaly(d)["table"])


if __name__ == "__main__":
    unittest.main()
