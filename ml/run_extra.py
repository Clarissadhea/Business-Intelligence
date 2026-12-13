"""Jalankan regresi durasi dan deteksi anomali dari keluaran Silver lokal.
  python -m ml.run_extra --lake local_lake
"""
import argparse
import sys
import warnings
from pathlib import Path

import pandas as pd

from .anomaly import run_anomaly
from .features import from_silver
from .regression import run_regression
from .run_local import _latest


def main(argv=None):
    ap = argparse.ArgumentParser(); ap.add_argument("--lake", default="local_lake")
    a = ap.parse_args(argv)
    warnings.filterwarnings("ignore")
    df = from_silver(_latest(a.lake, "listener"), _latest(a.lake, "fact_indicator"))
    out = Path(a.lake, "ml"); out.mkdir(parents=True, exist_ok=True)
    pd.set_option("display.width", 220); pd.set_option("display.max_colwidth", 60)
    reg = run_regression(df)
    reg["table"].to_csv(out / "regression_results.csv", index=False)
    print("== REGRESI menit ~ lagu (5-fold bersarang)")
    print(reg["table"][["model", "n_features", "mae_mean", "rmse_mean", "rmse_std", "r2_mean", "mape_pct_mean", "selected"]].round(3).to_string(index=False))
    print(reg["decision"], "\nSelisih RMSE sederhana-multi (>0 = sederhana lebih buruk), CI95:", {k: (round(v, 3) if not isinstance(v, list) else [round(x, 3) for x in v]) for k, v in reg["paired_simple_vs_multi"].items()})
    an = run_anomaly(df)
    an["table"].to_csv(out / "anomaly_results.csv", index=False)
    print("\n== ANOMALI (data nyata + anomali suntikan)")
    print(an["table"].round(3).to_string(index=False))
    print(an["summary"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
