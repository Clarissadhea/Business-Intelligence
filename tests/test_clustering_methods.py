"""Uji pembanding metode klaster dengan data yang bentuk klasternya DIKETAHUI.
Menunjukkan juga kapan K-Means TIDAK cocok (klaster tidak bulat), agar klaim tentang metode tidak sekadar anggapan."""
import unittest

import numpy as np
import pandas as pd
from sklearn.cluster import DBSCAN, KMeans
from sklearn.datasets import make_moons
from sklearn.metrics import adjusted_rand_score
from sklearn.preprocessing import StandardScaler

from ml import clustering_methods as M


def blobs(k=3, n=250, sep=8, seed=1):
    r = np.random.default_rng(seed)
    cols = M.FEATURES_FULL
    return pd.concat([pd.DataFrame(r.normal(i * sep, 1, (n, len(cols))), columns=cols) for i in range(k)], ignore_index=True)


class Methods(unittest.TestCase):
    def test_all_methods_recover_true_k_on_blobs(self):
        res = M.compare(blobs(3), M.FEATURES_FULL, ks=range(2, 5), n_null=2, n_rep=2)
        for m in M.METHODS:
            r = res[res.method == m]
            self.assertEqual(int(r.loc[r.silhouette.idxmax(), "k"]), 3, m)
            self.assertGreater(r.silhouette.max(), 0.7, m)
            self.assertGreater(r.stability_ari.max(), 0.95, m)

    def test_structureless_data_has_no_gain_over_null_for_any_method(self):
        r = np.random.default_rng(3)
        d = pd.DataFrame(r.uniform(0, 1, (500, 5)), columns=M.FEATURES_FULL)
        res = M.compare(d, M.FEATURES_FULL, ks=range(2, 4), n_null=3, n_rep=2)
        self.assertLess(res.gain_vs_null.max(), 0.04)

    def test_kmeans_fails_on_moons_but_dbscan_succeeds(self):
        X, y = make_moons(600, noise=0.06, random_state=0)
        Z = StandardScaler().fit_transform(X)
        ari_km = adjusted_rand_score(y, KMeans(2, n_init=10, random_state=0).fit_predict(Z))
        ari_db = adjusted_rand_score(y, DBSCAN(eps=0.3, min_samples=5).fit_predict(Z))
        self.assertLess(ari_km, 0.6)       # asumsi 'klaster bulat' dilanggar
        self.assertGreater(ari_db, 0.95)

    def test_hopkins_separates_clustered_from_random(self):
        Z = StandardScaler().fit_transform(blobs(3)[M.FEATURES_FULL])
        rnd = np.random.default_rng(0).uniform(0, 1, Z.shape)
        self.assertGreater(M.hopkins(Z), 0.8)
        self.assertLess(abs(M.hopkins(rnd) - 0.5), 0.12)

    def test_dbscan_summary_reports_clusters_and_noise(self):
        s = M.dbscan_summary(blobs(2, 200), M.FEATURES_FULL)
        self.assertTrue((s.n_clusters >= 2).any())
        self.assertTrue(((s.noise_pct >= 0) & (s.noise_pct <= 100)).all())


if __name__ == "__main__":
    unittest.main()
