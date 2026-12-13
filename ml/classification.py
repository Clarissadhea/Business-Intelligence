"""Klasifikasi is_paid: baseline -> Logistic Regression -> Random Forest, dengan dan tanpa fitur eksternal.

Validasi: stratified 5-fold bersarang (penyetelan hyperparameter di dalam fold, 3-fold, skor ROC-AUC).
Uji permutasi menguji apakah ROC-AUC lebih tinggi dari yang diperoleh secara kebetulan.
Aturan memilih model: model dipilih HANYA bila signifikan (p < alpha) dan mengungguli baseline
minimal `min_gain` ROC-AUC; bila tidak ada, baseline tetap menjadi 'model terpilih'.
"""
import warnings
from collections import Counter

import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (accuracy_score, confusion_matrix, f1_score, precision_score,
                             recall_score, roc_auc_score)
from sklearn.model_selection import GridSearchCV, StratifiedKFold, permutation_test_score
from sklearn.pipeline import Pipeline

from .features import FEATURE_SETS, build_xy, make_preprocessor

BASELINE = "Baseline (kelas mayoritas)"
LR, RF = "Logistic Regression", "Random Forest"


def _model_specs(seed):
    return {
        BASELINE: (DummyClassifier(strategy="prior"), None),
        LR: (LogisticRegression(max_iter=2000), {"model__C": [0.01, 0.1, 1.0]}),
        RF: (RandomForestClassifier(n_estimators=200, min_samples_leaf=10, random_state=seed, n_jobs=1),
             {"model__max_depth": [3, 6]}),
    }


def _bootstrap_auc_ci(y, p, seed, n_boot=1000):
    rng, y, p = np.random.default_rng(seed), np.asarray(y), np.asarray(p)
    aucs = []
    for _ in range(n_boot):
        i = rng.integers(0, len(y), len(y))
        if y[i].min() != y[i].max():
            aucs.append(roc_auc_score(y[i], p[i]))
    return float(np.percentile(aucs, 2.5)), float(np.percentile(aucs, 97.5))


def evaluate(df, model_name, feature_set, seed=42, n_perm=100, n_perm_rf=50):
    X, y = build_xy(df, feature_set)
    base, grid = _model_specs(seed)[model_name]
    pipe = Pipeline([("prep", make_preprocessor(feature_set)), ("model", clone(base))])
    outer = StratifiedKFold(5, shuffle=True, random_state=seed)
    oof, folds, chosen = np.zeros(len(y)), [], []
    for tr, te in outer.split(X, y):
        est = pipe
        if grid:
            est = GridSearchCV(pipe, grid, cv=StratifiedKFold(3, shuffle=True, random_state=seed),
                               scoring="roc_auc", n_jobs=1)
        est.fit(X.iloc[tr], y.iloc[tr])
        if grid:
            chosen.append(tuple(sorted(est.best_params_.items())))
        proba = est.predict_proba(X.iloc[te])[:, 1]
        pred = (proba >= 0.5).astype(int)
        yt = y.iloc[te]
        oof[te] = proba
        folds.append({"roc_auc": roc_auc_score(yt, proba), "accuracy": accuracy_score(yt, pred),
                      "precision": precision_score(yt, pred, zero_division=0),
                      "recall": recall_score(yt, pred, zero_division=0),
                      "f1": f1_score(yt, pred, zero_division=0)})
    fdf = pd.DataFrame(folds)
    best = dict(Counter(chosen).most_common(1)[0][0]) if chosen else {}
    p_value, n_perm_used = None, 0
    if grid:        # uji permutasi memakai hyperparameter modus; RF dipangkas ke 100 pohon agar cepat
        perm_pipe = clone(pipe).set_params(**best)
        n_perm_used = n_perm
        if model_name == RF:        # RF mahal: 50 pohon dan jumlah permutasi lebih sedikit (p minimum = 1/(n+1))
            perm_pipe.set_params(model__n_estimators=50)
            n_perm_used = n_perm_rf
        _, _, p_value = permutation_test_score(perm_pipe, X, y, scoring="roc_auc", n_permutations=n_perm_used,
                                               cv=StratifiedKFold(5, shuffle=True, random_state=seed),
                                               random_state=seed, n_jobs=1)
    lo, hi = _bootstrap_auc_ci(y, oof, seed)
    return {
        "model": model_name, "feature_set": feature_set if grid else "n/a",
        "metrics": {m: (float(fdf[m].mean()), float(fdf[m].std(ddof=1))) for m in fdf.columns},
        "oof_auc": float(roc_auc_score(y, oof)), "auc_ci95": (lo, hi), "p_value": p_value,
        "n_permutations": n_perm_used,
        "best_params": {k.replace("model__", ""): v for k, v in best.items()},
        "confusion": confusion_matrix(y, (oof >= 0.5).astype(int)).tolist(), "oof": oof,
        "fold_auc": fdf["roc_auc"].tolist(),
    }


def run_classification(df, seed=42, n_perm=100, n_perm_rf=50, alpha=0.05, min_gain=0.02, models=(BASELINE, LR, RF)):
    evals = [evaluate(df, BASELINE, "tanpa_eksternal", seed, n_perm, n_perm_rf)] if BASELINE in models else []
    for name in models:
        if name == BASELINE:
            continue
        for fs in FEATURE_SETS:
            evals.append(evaluate(df, name, fs, seed, n_perm, n_perm_rf))
    for e in evals:
        if e["n_permutations"] and 1.0 / (e["n_permutations"] + 1) >= alpha:
            warnings.warn(f"{e['model']}: {e['n_permutations']} permutasi -> p-value terkecil "
                          f"{1.0 / (e['n_permutations'] + 1):.3f} >= alpha {alpha}; signifikansi mustahil tercapai.")
    base_auc = next((e["metrics"]["roc_auc"][0] for e in evals if e["model"] == BASELINE), 0.5)
    cands = [e for e in evals if e["model"] != BASELINE and e["p_value"] is not None
             and e["p_value"] < alpha and e["metrics"]["roc_auc"][0] >= base_auc + min_gain]
    non_base = [e for e in evals if e["model"] != BASELINE]
    best_non_base = max(non_base, key=lambda e: e["metrics"]["roc_auc"][0]) if non_base else None
    chosen = max(cands, key=lambda e: e["metrics"]["roc_auc"][0]) if cands else \
        next(e for e in evals if e["model"] == BASELINE)
    if cands:
        decision = (f"Model terpilih: {chosen['model']} ({chosen['feature_set']}), ROC-AUC "
                    f"{chosen['metrics']['roc_auc'][0]:.3f}, p={chosen['p_value']:.3f}.")
    else:
        decision = ("Tidak ada model yang signifikan (p < %.2f) dan mengungguli baseline minimal %.2f ROC-AUC; "
                    "baseline tetap menjadi model terpilih. Atribut pendengar tidak dapat memprediksi "
                    "jenis langganan secara andal pada data ini." % (alpha, min_gain))
    rows = []
    for e in evals:
        rows.append({"model": e["model"], "feature_set": e["feature_set"],
                     **{f"{m}_mean": v[0] for m, v in e["metrics"].items()},
                     **{f"{m}_std": v[1] for m, v in e["metrics"].items()},
                     "oof_auc": e["oof_auc"], "auc_ci_low": e["auc_ci95"][0], "auc_ci_high": e["auc_ci95"][1],
                     "perm_p_value": e["p_value"], "n_permutations": e["n_permutations"],
                     "perm_p_min": (1.0 / (e["n_permutations"] + 1)) if e["n_permutations"] else None, "best_params": str(e["best_params"]),
                     "selected": e is chosen})
    return {"evals": evals, "table": pd.DataFrame(rows), "selected": chosen, "best_non_baseline": best_non_base,
            "decision": decision, "n": len(df), "prevalence": float(df["is_paid"].mean()),
            "significant": bool(cands)}
