"""Klasterisasi K-Means (K=2..7) dengan pembanding data acak (null) dan uji kestabilan antar-seed.

Silhouette dibandingkan dengan Silhouette pada data yang kolomnya diacak independen (struktur dihapus):
bila selisihnya kecil, klaster belum tentu mencerminkan segmen nyata.
"""
import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import adjusted_rand_score, davies_bouldin_score, silhouette_score
from sklearn.preprocessing import StandardScaler

from .features import CLUSTER_FEATURES


def _km(Z, k, seed):
    return KMeans(n_clusters=k, n_init=10, random_state=seed).fit(Z)


def run_clustering(df, k_range=range(2, 8), seed=42, n_null=10, n_seeds=5, features=CLUSTER_FEATURES):
    Z = StandardScaler().fit_transform(df[features])
    rng = np.random.default_rng(seed)
    rows, fits = [], {}
    for k in k_range:
        km = _km(Z, k, seed)
        fits[k] = km
        sil, dbi = silhouette_score(Z, km.labels_), davies_bouldin_score(Z, km.labels_)
        nulls = []
        for _ in range(n_null):
            Zp = np.column_stack([rng.permutation(Z[:, j]) for j in range(Z.shape[1])])
            nulls.append(silhouette_score(Zp, _km(Zp, k, seed).labels_))
        aris = [adjusted_rand_score(km.labels_, _km(Z, k, seed + s).labels_) for s in range(1, n_seeds)]
        rows.append({"k": k, "silhouette": sil, "davies_bouldin": dbi, "inertia": km.inertia_,
                     "null_silhouette_mean": float(np.mean(nulls)), "null_silhouette_std": float(np.std(nulls)),
                     "silhouette_gain_vs_null": sil - float(np.mean(nulls)),
                     "stability_ari": float(np.mean(aris)), "selected": False})
    metrics = pd.DataFrame(rows)
    sel_k = int(metrics.loc[metrics["silhouette"].idxmax(), "k"])
    metrics.loc[metrics["k"] == sel_k, "selected"] = True
    labels = fits[sel_k].labels_
    prof = df[features].assign(cluster=labels).groupby("cluster").mean()
    prof["n"] = pd.Series(labels).value_counts().sort_index()
    if "is_paid" in df:
        prof["paid_share"] = df.assign(cluster=labels).groupby("cluster")["is_paid"].mean()
    order = prof["daily_listening_minutes"].rank(method="first").astype(int)       # 1 = intensitas terendah
    name = {c: f"Segmen {order[c]} (menit/hari rata-rata {prof.loc[c, 'daily_listening_minutes']:.0f})" for c in prof.index}
    row = metrics[metrics["selected"]].iloc[0]
    strength = "lemah" if row["silhouette"] <= 0.5 else "cukup"
    if row["silhouette"] <= 0.25:
        strength = "tidak substansial"
    note = (f"K terpilih = {sel_k}; Silhouette {row['silhouette']:.3f} (data acak: {row['null_silhouette_mean']:.3f}), "
            f"kestabilan ARI {row['stability_ari']:.2f}; struktur klaster {strength}.")
    return {"metrics": metrics, "selected_k": sel_k, "labels": labels,
            "label_names": [name[c] for c in labels], "profile": prof.assign(segment=pd.Series(name)),
            "note": note, "features": list(features)}
