"""Pemindaian SEMUA kemungkinan tujuan prediksi pada panel: adakah variabel yang dapat diprediksi dari variabel lain?

Untuk setiap kolom sebagai target, dilatih dua keluarga model (linear dan gradient boosting) dengan validasi silang 5-lipatan.
Metrik: R^2 (target numerik; 0 = sama dengan menebak rata-rata), ROC-AUC (biner; 0,5 = tebakan), balanced accuracy
(multikelas; 1/k = tebakan). Kontrol positif: menit mendengar diprediksi dari jumlah lagu (harus terdeteksi bila alat bekerja).
Kolom turunan (is_minor, age_group, minutes_per_song, is_heavy_listener, dst.) tidak dipakai sebagai fitur.
  python -m ml.explore_targets --lake local_lake
"""
import argparse
import sys
import warnings
from pathlib import Path

import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.model_selection import KFold, StratifiedKFold, cross_val_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

NUM = ["age", "daily_listening_minutes", "songs_per_day", "playlists_count", "skip_rate_pct"]
BOOL = ["discover_weekly_user", "uses_offline_mode", "podcasts_too"]
CAT = ["country", "platform", "subscription", "top_genre", "top_artist", "top_mood"]
DERIVED = {"minutes_per_song", "is_heavy_listener", "is_outlier_mps", "is_minor", "age_group", "is_paid", "is_home_artist"}
TARGETS = {  # target -> (jenis, kolom yang dikecualikan dari fitur selain target itu sendiri)
    "is_paid (berbayar/gratis)": ("bin", ["subscription"]), "subscription (4 kelas)": ("multi", []),
    "skip_rate_pct": ("reg", []), "playlists_count": ("reg", []), "age": ("reg", []),
    "daily_listening_minutes (tanpa songs_per_day)": ("reg", ["songs_per_day"]),
    "daily_listening_minutes (DENGAN songs_per_day = kontrol positif)": ("reg", []),
    "top_genre": ("multi", []), "top_mood": ("multi", []), "platform": ("multi", []), "country": ("multi", []),
    "top_artist": ("multi", []),
    "discover_weekly_user": ("bin", []), "uses_offline_mode": ("bin", []), "podcasts_too": ("bin", []),
}


def _target_col(name):
    return name.split(" (")[0]


def build_xy(df, target_name, excluded):
    t = _target_col(target_name)
    base = [c for c in NUM + BOOL + CAT if c != t and c not in excluded]
    if t == "is_paid":
        y = df["is_paid"].astype(int)
    elif t == "subscription":
        y = df["subscription"]
    else:
        y = df[t]
    X = df[base].copy()
    for c in BOOL:
        if c in X:
            X[c] = X[c].astype(int)
    return X, y, base


def _prep(cols):
    num = [c for c in cols if c in NUM + BOOL]
    cat = [c for c in cols if c in CAT]
    return ColumnTransformer([("n", StandardScaler(), num), ("c", OneHotEncoder(handle_unknown="ignore", sparse_output=False), cat)])


def scan(df, seed=42):
    rows = []
    for name, (kind, excl) in TARGETS.items():
        X, y, cols = build_xy(df, name, excl)
        if kind == "reg":
            cv, scoring, metric, chance = KFold(5, shuffle=True, random_state=seed), "r2", "R^2", 0.0
            models = {"Ridge": Ridge(alpha=1.0), "HistGradientBoosting": HistGradientBoostingRegressor(max_iter=150, random_state=seed)}
        else:
            cv = StratifiedKFold(5, shuffle=True, random_state=seed)
            k = y.nunique()
            scoring, metric, chance = ("roc_auc", "ROC-AUC", 0.5) if kind == "bin" else ("balanced_accuracy", "balanced acc", 1 / k)
            models = {"LogisticRegression": LogisticRegression(max_iter=2000),
                      "HistGradientBoosting": HistGradientBoostingClassifier(max_iter=100, random_state=seed)}
        for mname, m in models.items():
            s = cross_val_score(Pipeline([("p", _prep(cols)), ("m", m)]), X, y, cv=cv, scoring=scoring)
            rows.append({"target": name, "model": mname, "metric": metric, "score": s.mean(), "std": s.std(ddof=1),
                         "chance": chance, "gain_vs_chance": s.mean() - chance})
    return pd.DataFrame(rows)


def main(argv=None):
    ap = argparse.ArgumentParser(); ap.add_argument("--lake", default="local_lake")
    a = ap.parse_args(argv)
    f = sorted(Path(a.lake, "silver", "listener").glob("snapshot_date=*/listener.csv"))[-1]
    df = pd.read_csv(f)
    warnings.filterwarnings("ignore")
    res = scan(df)
    out = Path(a.lake, "ml"); out.mkdir(parents=True, exist_ok=True)
    res.to_csv(out / "target_scan.csv", index=False)
    best = res.loc[res.groupby("target")["gain_vs_chance"].idxmax()].sort_values("gain_vs_chance", ascending=False)
    pd.set_option("display.width", 200); pd.set_option("display.max_colwidth", 70)
    print(best[["target", "model", "metric", "score", "std", "chance", "gain_vs_chance"]].round(3).to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
