"""Uji regresi robust numpy dan skor residual."""
import unittest

import numpy as np

from etl.robust import huber_line, residual_z


class Robust(unittest.TestCase):
    def test_recovers_line_despite_gross_outliers_where_ols_does_not(self):
        r = np.random.default_rng(0)
        x = r.uniform(1, 100, 2000)
        y = 5 + 3 * x + r.normal(0, 5, 2000)
        y[:60] += 600                                   # 3% outlier besar
        a, b = huber_line(x, y)
        ols_slope, ols_icpt = np.polyfit(x, y, 1)
        self.assertAlmostEqual(b, 3.0, delta=0.1)
        self.assertAlmostEqual(a, 5.0, delta=2.0)
        # kontrol: outlier +600 pada x acak menggeser INTERSEP OLS (~+18), bukan kemiringannya
        self.assertGreater(abs(ols_icpt - 5.0), 10.0)
        self.assertLess(abs(ols_slope - 3.0), 0.1)

    def test_false_alarm_rate_under_normal_noise_is_near_theory(self):
        r = np.random.default_rng(1)
        x = r.uniform(1, 100, 20000)
        y = 6 + 3.4 * x + r.normal(0, 17, 20000)
        rate = (np.abs(residual_z(x, y)) > 3).mean()
        self.assertTrue(0.001 < rate < 0.006, rate)      # teori normal: 0,27%

    def test_gross_outliers_are_flagged(self):
        r = np.random.default_rng(2)
        x = r.uniform(5, 100, 1000)
        y = 6 + 3.4 * x + r.normal(0, 17, 1000)
        y[:20] *= 4
        self.assertGreater((np.abs(residual_z(x, y))[:20] > 3).mean(), 0.9)

    def test_too_few_rows_or_zero_mad_returns_zeros(self):
        self.assertTrue((residual_z(np.arange(10), np.arange(10) * 3.0) == 0).all())
        x = np.arange(100.0)
        self.assertTrue((residual_z(x, np.full(100, 7.0)) == 0).all())


if __name__ == "__main__":
    unittest.main()
