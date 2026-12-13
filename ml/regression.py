"""Regresi durasi mendengar: daily_listening_minutes ~ songs_per_day (dan fitur lain).

Alur: Baseline (rata-rata) -> model sederhana (1 fitur) -> model multi-fitur (Ridge) -> Gradient Boosting -> perbandingan.
Validasi: KFold 5 bersarang untuk penyetelan hyperparameter. Pemilihan model memakai aturan 'satu galat standar':
dari model yang RMSE-nya tidak lebih buruk dari (RMSE terbaik + 1 SE), dipilih yang PALING SEDERHANA.
Fitur turunan (minutes_per_song, is_heavy_listener, is_outlier_mps, age_group, is_minor, is_paid) tidak dipakai.
CATATAN INTERPRETASI: songs_per_day dan menit berhubungan hampir deterministik (menit ~ lagu x ~3,4 menit); hubungan ini
bersifat 'struktural', bukan temuan perilaku bisnis.
"""
import numpy as np
import pandas as pd
from scipy import stats
from sklearn.compose import ColumnTransformer
from sklearn.dummy import DummyRegressor
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import LinearRegression, Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import GridSearchCV, KFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

TARGET = "daily_listening_minutes"
NUM = ["age", "songs_per_day", "playlists_count", "skip_rate_pct"]
BOOL = ["discover_weekly_user", "uses_offline_mode", "podcasts_too"]
CAT = ["country_name", "platform_name", "subscription_type", "top_genre", "top_mood", "artist_name"]
FORBIDDEN = {"minutes_per_song", "is_heavy_listener", "is_outlier_mps", "age_group", "is_minor", "is_paid", TARGET}
BASELINE, SIMPLE, MULTI, GB = "Baseline (rata-rata menit)", "Linear sederhana (songs_per_day)", "Ridge multi-fitur", "Gradient Boosting multi-fitur"
COMPLEXITY = {BASELINE: 0, SIMPLE: 1, MULTI: 2, GB: 3}


def _xy(df, cols):
    X = df[cols].copy()
    for c in BOOL:
        if c in X:
            X[c] = X[c].astype(int)
    return X, df[TARGET].astype(float)


def _multi_prep():
    return ColumnTransformer([("n", StandardScaler(), NUM), ("b", "passthrough", BOOL),
                              ("c", OneHotEncoder(handle_unknown="ignore", sparse_output=False), CAT)])


def _specs(seed):
    simple_prep = ColumnTransformer([("n", StandardScaler(), ["songs_per_day"])])
    return {
        BASELINE: (["songs_per_day"], Pipeline([("m", DummyRegressor(strategy="mean"))]), None),
        SIMPLE: (["songs_per_day"], Pipeline([("p", simple_prep), ("m", LinearRegression())]), None),
        MULTI: (NUM + BOOL + CAT, Pipeline([("p", _multi_prep()), ("m", Ridge())]), {"m__alpha": [0.1, 1.0, 10.0]}),
        GB: (NUM + BOOL + CAT, Pipeline([("p", _multi_prep()), ("m", HistGradientBoostingRegressor(random_state=seed))]),
             {"m__max_depth": [2, 3], "m__learning_rate": [0.05, 0.1]}),
    }


def _metrics(y, p):
    return {"mae": mean_absolute_error(y, p), "rmse": float(np.sqrt(mean_squared_error(y, p))), "r2": r2_score(y, p),
            "mape_pct": float(np.mean(np.abs(y - p) / y) * 100)}


def run_regression(df, seed=42):
    assert not (FORBIDDEN - {TARGET}) & set(NUM + BOOL + CAT), "kebocoran: kolom turunan dipakai sebagai fitur"
    outer = KFold(5, shuffle=True, random_state=seed)
    res, folds, oof = [], {}, {}
    for name, (cols, pipe, grid) in _specs(seed).items():
        X, y = _xy(df, cols)
        fm, pred = [], np.zeros(len(y))
        for tr, te in outer.split(X):
            est = pipe if grid is None else GridSearchCV(pipe, grid, cv=KFold(3, shuffle=True, random_state=seed),
                                                         scoring="neg_root_mean_squared_error")
            est.fit(X.iloc[tr], y.iloc[tr])
            pred[te] = est.predict(X.iloc[te])
            fm.append(_metrics(y.iloc[te], pred[te]))
        fdf = pd.DataFrame(fm)
        folds[name], oof[name] = fdf, pred
        res.append({"model": name, "n_features": len(cols), **{f"{k}_mean": fdf[k].mean() for k in fdf},
                    **{f"{k}_std": fdf[k].std(ddof=1) for k in fdf}})
    table = pd.DataFrame(res)
    cand = table[table.model != BASELINE]
    b = cand.loc[cand.rmse_mean.idxmin()]
    se = b.rmse_std / np.sqrt(len(outer.split(df)) if False else 5)
    ok = cand[cand.rmse_mean <= b.rmse_mean + se]
    chosen = min(ok.model, key=lambda m: COMPLEXITY[m])
    table["selected"] = table.model == chosen
    d = folds[SIMPLE]["rmse"].values - folds[MULTI]["rmse"].values          # >0: sederhana lebih buruk
    diff = {"mean_rmse_simple_minus_multi": float(d.mean()),
            "ci95": [float(x) for x in stats.t.interval(0.95, 4, d.mean(), d.std(ddof=1) / np.sqrt(5))]}
    X, y = _xy(df, ["songs_per_day"])
    lr = LinearRegression().fit(X, y)
    resid = y - lr.predict(X)
    return {"table": table, "selected": chosen, "paired_simple_vs_multi": diff,
            "coef": {"slope_min_per_song": float(lr.coef_[0]), "intercept_min": float(lr.intercept_),
                     "residual_sd_min": float(resid.std())},
            "oof": oof, "decision": (f"Model terpilih (aturan satu galat standar, paling sederhana yang setara): {chosen}. "
                                     f"Menit ~ {lr.intercept_:.1f} + {lr.coef_[0]:.2f} x lagu per hari; simpangan baku residual {resid.std():.1f} menit.")}
