"""Definisi fitur, pencegahan kebocoran target, dan pemuat data dari Data Warehouse.

Sumber data ML adalah DW (dw.fact_listener_behavior + dimensi), bukan berkas mentah.
"""
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

TARGET = "is_paid"
NUM = ["age", "daily_listening_minutes", "songs_per_day", "playlists_count", "skip_rate_pct",
       "minutes_per_song"]
BOOL = ["discover_weekly_user", "uses_offline_mode", "podcasts_too", "is_home_artist"]
CAT = ["country_name", "platform_name", "top_genre", "top_mood", "artist_name"]
EXT = ["gdp_per_capita", "internet_pct"]            # fitur eksternal tingkat negara (World Bank)
FORBIDDEN = {"subscription_type", "is_paid"}        # menentukan/membocorkan target
FEATURE_SETS = {"tanpa_eksternal": NUM + BOOL + CAT, "dengan_eksternal": NUM + BOOL + CAT + EXT}
CLUSTER_FEATURES = ["age", "daily_listening_minutes", "songs_per_day", "playlists_count", "skip_rate_pct"]

DW_SQL = """
SELECT f.listener_key, l.age, l.age_group, l.is_minor, l.subscription_type, l.is_paid,
       l.top_genre, l.top_mood, l.discover_weekly_user, l.uses_offline_mode, l.podcasts_too,
       c.country_name, p.platform_name, a.artist_name,
       f.daily_listening_minutes, f.songs_per_day, f.playlists_count, f.skip_rate_pct,
       f.minutes_per_song, f.is_home_artist, f.is_heavy_listener, f.is_outlier_mps,
       gdp.indicator_value AS gdp_per_capita, net.indicator_value AS internet_pct
FROM dw.fact_listener_behavior f
JOIN dw.dim_listener l ON l.listener_key = f.listener_key
JOIN dw.dim_country  c ON c.country_key  = f.country_key
JOIN dw.dim_platform p ON p.platform_key = f.platform_key
JOIN dw.dim_artist   a ON a.artist_key   = f.artist_key
LEFT JOIN dw.fact_country_indicator gdp ON gdp.country_key = f.country_key AND gdp.indicator_key =
     (SELECT indicator_key FROM dw.dim_indicator WHERE indicator_code = 'NY.GDP.PCAP.CD')
LEFT JOIN dw.fact_country_indicator net ON net.country_key = f.country_key AND net.indicator_key =
     (SELECT indicator_key FROM dw.dim_indicator WHERE indicator_code = 'IT.NET.USER.ZS')
WHERE f.snapshot_date = %(snap)s
ORDER BY l.listener_id, f.listener_key   -- urutan tetap = urutan Silver (hasil ML sama antar-lingkungan)
"""


def load_from_dw(conn, snapshot_date):
    """Ambil data analitik snapshot tertentu dari DW (dipakai task run_ml di Airflow)."""
    with conn.cursor() as cur:
        cur.execute(DW_SQL, {"snap": snapshot_date})
        cols = [d[0] for d in cur.description]
        rows = cur.fetchall()
    df = pd.DataFrame(rows, columns=cols)
    for c in ("gdp_per_capita", "internet_pct", "skip_rate_pct", "minutes_per_song"):
        df[c] = pd.to_numeric(df[c], errors="coerce")     # Decimal -> float
    return df


def from_silver(listener, fact_indicator):
    """Bentuk DataFrame yang sama dengan DW_SQL dari keluaran Silver (untuk uji/eksekusi lokal)."""
    d = listener.rename(columns={"listener_id": "listener_key", "country": "country_name",
                                 "platform": "platform_name", "top_artist": "artist_name",
                                 "subscription": "subscription_type"}).copy()
    piv = fact_indicator.pivot_table(index="country_name", columns="indicator_code",
                                     values="indicator_value").reset_index()
    piv = piv.rename(columns={"NY.GDP.PCAP.CD": "gdp_per_capita", "IT.NET.USER.ZS": "internet_pct"})
    return d.merge(piv[["country_name", "gdp_per_capita", "internet_pct"]], on="country_name", how="left")


def feature_columns(feature_set):
    cols = FEATURE_SETS[feature_set]
    leak = FORBIDDEN & set(cols)
    if leak:
        raise ValueError(f"Kebocoran target pada fitur: {sorted(leak)}")
    return cols


def build_xy(df, feature_set):
    cols = feature_columns(feature_set)
    X = df[cols].copy()
    for c in BOOL:
        if c in X:
            X[c] = X[c].astype(int)
    return X, df[TARGET].astype(int)


def make_preprocessor(feature_set):
    cols = feature_columns(feature_set)
    num = [c for c in cols if c in NUM + EXT]
    boo = [c for c in cols if c in BOOL]
    cat = [c for c in cols if c in CAT]
    return ColumnTransformer([
        ("num", Pipeline([("imp", SimpleImputer(strategy="median")), ("sc", StandardScaler())]), num),
        ("bool", "passthrough", boo),
        ("cat", OneHotEncoder(handle_unknown="ignore"), cat),
    ])
