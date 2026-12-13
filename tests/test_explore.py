"""Pengaman pemindaian target: target tidak boleh menjadi fitur, kolom turunan/pembocor tidak ikut."""
import unittest

import numpy as np
import pandas as pd

from ml import explore_targets as E


def toy(n=200):
    r = np.random.default_rng(0)
    df = pd.DataFrame({c: r.integers(1, 50, n) for c in E.NUM})
    for c in E.BOOL:
        df[c] = r.random(n) < .5
    for c in E.CAT:
        df[c] = r.choice(["a", "b", "c"], n)
    df["is_paid"] = df["subscription"] != "a"
    for c in E.DERIVED - {"is_paid"}:
        df[c] = r.random(n)
    return df


class Leakage(unittest.TestCase):
    def test_target_and_derived_never_in_features(self):
        df = toy()
        for name, (kind, excl) in E.TARGETS.items():
            X, y, cols = E.build_xy(df, name, excl)
            self.assertNotIn(E._target_col(name), X.columns, name)
            self.assertFalse(E.DERIVED & set(X.columns), name)
            self.assertEqual(len(X), len(y))

    def test_paid_target_excludes_subscription_feature(self):
        X, _, _ = E.build_xy(toy(), "is_paid (berbayar/gratis)", ["subscription"])
        self.assertNotIn("subscription", X.columns)

    def test_subscription_target_not_in_its_own_features(self):
        X, _, _ = E.build_xy(toy(), "subscription (4 kelas)", [])
        self.assertNotIn("subscription", X.columns)

    def test_minutes_without_songs_variant_excludes_songs(self):
        name = "daily_listening_minutes (tanpa songs_per_day)"
        X, _, _ = E.build_xy(toy(), name, E.TARGETS[name][1])
        self.assertNotIn("songs_per_day", X.columns)
        name2 = "daily_listening_minutes (DENGAN songs_per_day = kontrol positif)"
        X2, _, _ = E.build_xy(toy(), name2, E.TARGETS[name2][1])
        self.assertIn("songs_per_day", X2.columns)

    def test_positive_control_is_detected_and_noise_is_not(self):
        r = np.random.default_rng(1); n = 600
        df = toy(n)
        df["songs_per_day"] = r.integers(5, 100, n)
        df["daily_listening_minutes"] = (df.songs_per_day * 3.5 + r.normal(0, 5, n)).round()
        res = E.scan(df)
        self.assertGreater(res[res.target.str.contains("kontrol positif")].gain_vs_chance.max(), 0.8)
        self.assertLess(res[res.target.str.startswith("skip_rate_pct")].gain_vs_chance.max(), 0.05)


if __name__ == "__main__":
    unittest.main()
