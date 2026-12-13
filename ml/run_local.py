"""Jalankan eksperimen ML dari keluaran Silver lokal (tanpa Docker/PostgreSQL).

  python -m ml.run_local --lake local_lake [--perm 100]
Hasil: <lake>/ml/classification_results.csv, clustering_metrics.csv, cluster_profile.csv, ml_report.json
"""
import argparse
import json
import sys
import time
from pathlib import Path

import pandas as pd

from .classification import run_classification
from .clustering import run_clustering
from .features import from_silver


def _latest(lake, name):
    files = sorted(Path(lake, "silver", name).glob(f"snapshot_date=*/{name}.csv"))
    if not files:
        raise FileNotFoundError(f"Silver '{name}' tidak ditemukan di {lake}; jalankan etl.run_local dulu")
    return pd.read_csv(files[-1])


def summarize(cls, clu):
    t = cls["table"]
    lines = ["== KLASIFIKASI is_paid (n=%d, proporsi berbayar=%.3f)" % (cls["n"], cls["prevalence"])]
    for _, r in t.iterrows():
        p = "-" if pd.isna(r.perm_p_value) else f"{r.perm_p_value:.3f}"
        lines.append(f"{r.model:28s} {r.feature_set:17s} AUC {r.roc_auc_mean:.3f}±{r.roc_auc_std:.3f} "
                     f"[{r.auc_ci_low:.3f},{r.auc_ci_high:.3f}] acc {r.accuracy_mean:.3f} F1 {r.f1_mean:.3f} p={p}"
                     + ("  <== TERPILIH" if r.selected else ""))
    lines += [cls["decision"], "", "== KLASTER", clu["note"]]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--lake", default="local_lake")
    ap.add_argument("--perm", type=int, default=100)
    ap.add_argument("--perm-rf", type=int, default=50)
    a = ap.parse_args(argv)
    df = from_silver(_latest(a.lake, "listener"), _latest(a.lake, "fact_indicator"))
    t0 = time.time()
    cls, clu = run_classification(df, n_perm=a.perm, n_perm_rf=a.perm_rf), run_clustering(df)
    out = Path(a.lake, "ml"); out.mkdir(parents=True, exist_ok=True)
    cls["table"].to_csv(out / "classification_results.csv", index=False)
    clu["metrics"].to_csv(out / "clustering_metrics.csv", index=False)
    clu["profile"].to_csv(out / "cluster_profile.csv")
    conf = {f"{e['model']}|{e['feature_set']}": e["confusion"] for e in cls["evals"]}
    (out / "ml_report.json").write_text(json.dumps({"decision": cls["decision"], "cluster_note": clu["note"],
        "confusion_matrices_[[tn,fp],[fn,tp]]": conf, "n": cls["n"]}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(summarize(cls, clu))
    print(f"\nSelesai dalam {time.time() - t0:.0f} dtk. Hasil di {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
