"""Tulis hasil ML ke Data Warehouse (dw.ml_model_run, dw.ml_listener_output) dalam satu transaksi.

Tabel ML berisi HANYA hasil run terbaru (muat ulang penuh); riwayat run tersimpan di etl_audit.
"""
import json
import math

import numpy as np

import pandas as pd

from etl.load import copy_df

INSERT_RUN = ("INSERT INTO dw.ml_model_run (run_id, task, model_name, feature_set, params, metric_name, "
              "metric_mean, metric_std, is_selected) VALUES (%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s) "
              "RETURNING model_run_id")


def _num(x):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else float(x)


def _json(d):
    def conv(v):
        if isinstance(v, float) and math.isnan(v):
            return None
        return v
    return json.dumps({k: conv(v) for k, v in d.items()}, default=float, ensure_ascii=False)


def write_results(conn, run_id, cls, clu, df, reg=None, ano=None):
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM dw.ml_listener_output")
            cur.execute("DELETE FROM dw.ml_model_run")
            auc_run_id = {}
            for e in cls["evals"]:
                params = {"best_params": e["best_params"], "p_value": e["p_value"],
                          "n_permutations": e["n_permutations"], "auc_ci95": list(e["auc_ci95"]),
                          "oof_auc": e["oof_auc"], "confusion_[[tn,fp],[fn,tp]]": e["confusion"],
                          "n": cls["n"], "validation": "stratified 5-fold bersarang"}
                for metric, (mean, std) in e["metrics"].items():
                    cur.execute(INSERT_RUN, (run_id, "classification_is_paid", e["model"], e["feature_set"],
                                             _json(params), metric, _num(mean), _num(std), e is cls["selected"]))
                    mid = cur.fetchone()[0]
                    if metric == "roc_auc":
                        auc_run_id[id(e)] = mid
            sil_run_id = None
            for _, r in clu["metrics"].iterrows():
                params = {"k": int(r["k"]), "null_silhouette_mean": r["null_silhouette_mean"],
                          "silhouette_gain_vs_null": r["silhouette_gain_vs_null"],
                          "stability_ari": r["stability_ari"], "features": clu["features"]}
                for metric in ("silhouette", "davies_bouldin", "inertia"):
                    cur.execute(INSERT_RUN, (run_id, "clustering", "K-Means", f"K={int(r['k'])}", _json(params),
                                             metric, _num(r[metric]), None, bool(r["selected"])))
                    mid = cur.fetchone()[0]
                    if metric == "silhouette" and bool(r["selected"]):
                        sil_run_id = mid
            best = cls["best_non_baseline"]
            if best is not None:
                out = pd.DataFrame({"listener_key": df["listener_key"].values,
                                    "model_run_id": auc_run_id[id(best)], "paid_proba": best["oof"]})
                copy_df(cur, "dw.ml_listener_output", out, ["listener_key", "model_run_id", "paid_proba"])
            if sil_run_id is not None:
                out = pd.DataFrame({"listener_key": df["listener_key"].values, "model_run_id": sil_run_id,
                                    "cluster_id": clu["labels"], "cluster_label": clu["label_names"]})
                copy_df(cur, "dw.ml_listener_output", out, ["listener_key", "model_run_id", "cluster_id", "cluster_label"])
            if reg is not None:
                _write_regression(cur, run_id, reg, df)
            if ano is not None:
                _write_anomaly(cur, run_id, ano, df)
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _write_regression(cur, run_id, reg, df):
    """task 'regression_minutes': metrik per model; prediksi out-of-fold model terpilih per pendengar."""
    selected_run_id = None
    for _, r in reg["table"].iterrows():
        params = {"n_features": int(r["n_features"]), "validation": "KFold 5 bersarang",
                  "selection_rule": "satu galat standar, model paling sederhana", "decision": reg["decision"],
                  "coef": reg["coef"], "paired_simple_vs_multi": reg["paired_simple_vs_multi"]}
        for metric in ("mae", "rmse", "r2", "mape_pct"):
            cur.execute(INSERT_RUN, (run_id, "regression_minutes", r["model"], f"{int(r['n_features'])} fitur", _json(params),
                                     metric, _num(r[f"{metric}_mean"]), _num(r[f"{metric}_std"]), bool(r["selected"])))
            mid = cur.fetchone()[0]
            if metric == "r2" and bool(r["selected"]):
                selected_run_id = mid
    if selected_run_id is not None:
        out = pd.DataFrame({"listener_key": df["listener_key"].values, "model_run_id": selected_run_id,
                            "predicted_minutes": reg["oof"][reg["selected"]].round(2)})
        copy_df(cur, "dw.ml_listener_output", out, ["listener_key", "model_run_id", "predicted_minutes"])


RESIDUAL_DETECTOR = "Residual regresi robust (|z|>3)"


def _write_anomaly(cur, run_id, ano, df):
    """task 'anomaly_detection': evaluasi tiap detektor (anomali suntikan); skor dan flag residual per pendengar."""
    z, flagged_run_id = ano["z"], None
    for _, r in ano["table"].iterrows():
        selected = r["detector"] == RESIDUAL_DETECTOR
        params = {"evaluation": "anomali suntikan (tipe A: menit x4; tipe B: lagu x4) + data nyata tanpa label",
                  "summary": ano["summary"]}
        metrics = {"flagged_natural": r["flagged_natural"], "flagged_natural_pct": r["flagged_natural_pct"],
                   "overlap_with_rule": r["overlap_with_rule"], "recall_inject_A_duration_x4": r["recall_inject_A_duration_x4"],
                   "recall_inject_B_songs_x4": r["recall_inject_B_songs_x4"], "false_alarm_rate_pct": r["false_alarm_rate_pct"]}
        for metric, value in metrics.items():
            cur.execute(INSERT_RUN, (run_id, "anomaly_detection", r["detector"], "menit+lagu", _json(params), metric,
                                     _num(value), None, selected))
            mid = cur.fetchone()[0]
            if metric == "flagged_natural" and selected:
                flagged_run_id = mid
    if flagged_run_id is not None:
        out = pd.DataFrame({"listener_key": df["listener_key"].values, "model_run_id": flagged_run_id,
                            "anomaly_score": np.round(z, 3), "is_anomaly": (np.abs(z) > ano["z_cut"]).astype(bool)})
        copy_df(cur, "dw.ml_listener_output", out, ["listener_key", "model_run_id", "anomaly_score", "is_anomaly"])
