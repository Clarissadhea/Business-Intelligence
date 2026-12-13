"""Deteksi anomali durasi: aturan rasio (G2-06) vs residual regresi robust vs Isolation Forest.

Data tidak punya label anomali, sehingga: (1) pada data nyata dilaporkan jumlah, irisan, dan kewajaran baris yang ditandai;
(2) evaluasi berlabel memakai KONTROL POSITIF: anomali disuntikkan ke salinan data (tipe A: durasi x4; tipe B: jumlah lagu x4)
lalu diukur recall dan laju alarm palsu. Hasil evaluasi tipe suntikan TIDAK mewakili anomali nyata yang tidak diketahui.
"""
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler

from etl.robust import residual_z
from etl import config as C

RULE_RATIO = 10.0
Z_CUT = C.RESIDUAL_Z_CUT


def flag_rule(df):
    return (df["daily_listening_minutes"] / df["songs_per_day"].replace(0, np.nan) > RULE_RATIO).fillna(False).to_numpy()


def residual_scores(df):
    """Skor z-robust residual regresi Huber menit ~ lagu (tanpa label); fungsi yang sama dengan quality gate."""
    return residual_z(df["songs_per_day"].to_numpy(float), df["daily_listening_minutes"].to_numpy(float))


def flag_residual(df, z=Z_CUT):
    return np.abs(residual_scores(df)) > z


def flag_iforest(df, contamination=0.02, seed=42):
    Z = StandardScaler().fit_transform(df[["daily_listening_minutes", "songs_per_day"]])
    return IsolationForest(n_estimators=200, contamination=contamination, random_state=seed).fit_predict(Z) == -1


DETECTORS = {"Aturan rasio (G2-06)": flag_rule, "Residual regresi robust (|z|>3)": flag_residual, "Isolation Forest (2%)": flag_iforest}


def inject(df, n=100, seed=42):
    """Salinan data + label anomali suntikan. Tipe A: menit x4; tipe B: lagu x4 (baris dengan lagu >= 10)."""
    rng = np.random.default_rng(seed)
    d = df.copy()
    pool = np.flatnonzero(d["songs_per_day"].to_numpy() >= 10)
    pick = rng.choice(pool, 2 * n, replace=False)
    a, b = pick[:n], pick[n:]
    d.loc[d.index[a], "daily_listening_minutes"] = (d["daily_listening_minutes"].iloc[a] * 4).clip(upper=1440).to_numpy()
    d.loc[d.index[b], "songs_per_day"] = (d["songs_per_day"].iloc[b] * 4).to_numpy()
    lab_a, lab_b = np.zeros(len(d), bool), np.zeros(len(d), bool)
    lab_a[a], lab_b[b] = True, True
    return d, lab_a, lab_b


def run_anomaly(df, n_inject=100, seed=42):
    natural = {name: fn(df) for name, fn in DETECTORS.items()}
    rule = natural["Aturan rasio (G2-06)"]
    z = residual_scores(df)
    aug, la, lb = inject(df, n_inject, seed)
    rows = []
    for name, fn in DETECTORS.items():
        f_nat, f_aug = natural[name], fn(aug)
        clean = ~(la | lb)
        rows.append({
            "detector": name, "flagged_natural": int(f_nat.sum()), "flagged_natural_pct": float(f_nat.mean() * 100),
            "overlap_with_rule": int((f_nat & rule).sum()),
            "recall_inject_A_duration_x4": float(f_aug[la].mean()), "recall_inject_B_songs_x4": float(f_aug[lb].mean()),
            "false_alarm_rate_pct": float(f_aug[clean].mean() * 100)})
    table = pd.DataFrame(rows)
    rule_rows = np.flatnonzero(rule)
    summary = {"rule_flagged": int(rule.sum()), "rule_rows_with_songs_le_3_pct": float((df["songs_per_day"].to_numpy()[rule_rows] <= 3).mean() * 100) if len(rule_rows) else None,
               "rule_rows_consistent_with_regression_pct": float((np.abs(z[rule_rows]) <= Z_CUT).mean() * 100) if len(rule_rows) else None,
               "residual_flagged": int((np.abs(z) > Z_CUT).sum())}
    return {"table": table, "summary": summary, "z": z, "z_cut": Z_CUT, "flags": natural}
