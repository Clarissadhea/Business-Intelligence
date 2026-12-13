"""Perbandingan metode klaster: K-Means vs Gaussian Mixture vs Agglomerative (Ward), plus DBSCAN dan uji kecenderungan klaster.

Pertanyaan yang dijawab: apakah rendahnya kualitas klaster disebabkan metode (asumsi K-Means) atau datanya?
Setiap metode dibandingkan dengan data acak (kolom diacak independen), diuji kestabilannya pada subsampel 80%,
dan dinilai dengan Silhouette / Davies-Bouldin / Calinski-Harabasz. Hopkins menguji apakah data punya kecenderungan
mengelompok dibanding versi acaknya.
  python -m ml.clustering_methods --lake local_lake
"""
import argparse
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.cluster import DBSCAN, AgglomerativeClustering, KMeans
from sklearn.metrics import adjusted_rand_score, calinski_harabasz_score, davies_bouldin_score, silhouette_score
from sklearn.mixture import GaussianMixture
from sklearn.neighbors import NearestNeighbors
from sklearn.preprocessing import StandardScaler

FEATURES_FULL = ["age", "daily_listening_minutes", "songs_per_day", "playlists_count", "skip_rate_pct"]
FEATURES_REDUCED = ["age", "daily_listening_minutes", "playlists_count", "skip_rate_pct"]   # tanpa songs_per_day (redundan, r=0,98)
METHODS = ("K-Means", "Gaussian Mixture", "Agglomerative (Ward)")


def fit_labels(method, Z, k, seed=42):
    if method == "K-Means":
        return KMeans(k, n_init=10, random_state=seed).fit_predict(Z)
    if method == "Gaussian Mixture":
        return GaussianMixture(k, covariance_type="full", n_init=2, random_state=seed).fit(Z).predict(Z)
    if method == "Agglomerative (Ward)":
        return AgglomerativeClustering(n_clusters=k, linkage="ward").fit_predict(Z)
    raise ValueError(method)


def shuffled(Z, rng):
    return np.column_stack([rng.permutation(Z[:, j]) for j in range(Z.shape[1])])


def hopkins(Z, m=None, seed=42):
    """Statistik Hopkins (versi umum): ~0,5 = acak, mendekati 1 = cenderung berkelompok."""
    rng = np.random.default_rng(seed)
    n = len(Z)
    m = m or max(10, int(0.1 * n))
    nn = NearestNeighbors(n_neighbors=2).fit(Z)
    sample = Z[rng.choice(n, m, replace=False)]
    w = nn.kneighbors(sample, n_neighbors=2)[0][:, 1]
    U = rng.uniform(Z.min(0), Z.max(0), size=(m, Z.shape[1]))
    u = nn.kneighbors(U, n_neighbors=1)[0][:, 0]
    return float(u.sum() / (u.sum() + w.sum()))


def compare(df, features, ks=range(2, 6), methods=METHODS, n_null=3, n_rep=3, seed=42):
    Z = StandardScaler().fit_transform(df[features])
    rng = np.random.default_rng(seed)
    rows = []
    for method in methods:
        for k in ks:
            lab = fit_labels(method, Z, k, seed)
            sil, dbi, ch = silhouette_score(Z, lab), davies_bouldin_score(Z, lab), calinski_harabasz_score(Z, lab)
            nulls = [silhouette_score(Zp, fit_labels(method, Zp, k, seed)) for Zp in (shuffled(Z, rng) for _ in range(n_null))]
            aris = []
            for r in range(n_rep):
                idx = np.sort(rng.choice(len(Z), int(0.8 * len(Z)), replace=False))
                aris.append(adjusted_rand_score(lab[idx], fit_labels(method, Z[idx], k, seed + r + 1)))
            row = {"method": method, "k": k, "silhouette": sil, "davies_bouldin": dbi, "calinski_harabasz": ch,
                   "null_silhouette": float(np.mean(nulls)), "gain_vs_null": sil - float(np.mean(nulls)),
                   "stability_ari": float(np.mean(aris)), "smallest_cluster_pct": float(np.bincount(lab).min() / len(lab) * 100)}
            if method == "Gaussian Mixture":
                row["bic"] = GaussianMixture(k, covariance_type="full", n_init=2, random_state=seed).fit(Z).bic(Z)
            rows.append(row)
    return pd.DataFrame(rows)


def dbscan_summary(df, features, percentiles=(85, 90, 95), min_samples=10):
    Z = StandardScaler().fit_transform(df[features])
    kd = NearestNeighbors(n_neighbors=min_samples).fit(Z).kneighbors(Z)[0][:, -1]
    rows = []
    for p in percentiles:
        eps = float(np.percentile(kd, p))
        lab = DBSCAN(eps=eps, min_samples=min_samples).fit_predict(Z)
        core = lab != -1
        ncl = len(set(lab[core]))
        sil = silhouette_score(Z[core], lab[core]) if ncl >= 2 else None
        rows.append({"eps_percentile": p, "eps": eps, "n_clusters": ncl, "noise_pct": float((~core).mean() * 100),
                     "largest_cluster_pct": float(np.bincount(lab[core]).max() / len(lab) * 100) if ncl else 0.0,
                     "silhouette_non_noise": sil})
    return pd.DataFrame(rows)


def main(argv=None):
    ap = argparse.ArgumentParser(); ap.add_argument("--lake", default="local_lake")
    a = ap.parse_args(argv)
    warnings.filterwarnings("ignore")
    df = pd.read_csv(sorted(Path(a.lake, "silver", "listener").glob("snapshot_date=*/listener.csv"))[-1])
    out = Path(a.lake, "ml"); out.mkdir(parents=True, exist_ok=True)
    pd.set_option("display.width", 220)
    for name, feats in (("5 fitur (seperti pipeline)", FEATURES_FULL), ("4 fitur tanpa songs_per_day", FEATURES_REDUCED)):
        Z = StandardScaler().fit_transform(df[feats]); rng = np.random.default_rng(0)
        h, hn = hopkins(Z), float(np.mean([hopkins(shuffled(Z, rng), seed=s) for s in range(5)]))
        print(f"\n=== {name}\nHopkins data asli {h:.3f} | data acak (kolom diacak) {hn:.3f}", flush=True)
        res = compare(df, feats); res.insert(0, "features", name)
        res.to_csv(out / f"method_comparison_{'full' if feats is FEATURES_FULL else 'reduced'}.csv", index=False)
        best = res.loc[res.groupby("method")["silhouette"].idxmax()]
        print(best[["method", "k", "silhouette", "null_silhouette", "gain_vs_null", "stability_ari", "davies_bouldin", "smallest_cluster_pct"]].round(3).to_string(index=False), flush=True)
        print("DBSCAN:\n" + dbscan_summary(df, feats).round(3).to_string(index=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
