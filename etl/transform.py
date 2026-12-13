"""Transformasi: standardisasi, pengayaan (join), atribut turunan, bentuk panjang indikator."""
import numpy as np
import pandas as pd

from . import config as C
from .robust import residual_z

GENRE_MAP = {
    "contemporary r&b": "R&B", "r&b": "R&B", "dance-pop": "Pop", "pop": "Pop", "electropop": "Pop",
    "hip hop": "Hip-Hop", "hip-hop": "Hip-Hop", "afrobeats": "Afrobeats", "kpop": "K-Pop",
    "k-pop": "K-Pop",
}


def daypart_for(hour):
    for name, lo, hi in C.DAYPARTS:
        if lo <= hour <= hi:
            return name
    return None


def map_genre(raw, supplied=None):
    """Petakan teks bebas ke 12 genre panel. Salah ketik 'contemporart' diperbaiki.
    Tanpa padanan (mis. reggaeton) -> nilai yang sudah disediakan bila ada, selain itu None."""
    if isinstance(raw, str):
        key = raw.strip().lower().replace("contemporart", "contemporary")
        if key in GENRE_MAP:
            return GENRE_MAP[key]
    return supplied if isinstance(supplied, str) and supplied.strip() else None


def transform_artist(artist_df):
    a = artist_df.copy()
    a["artist_country"] = a["artist_country"].str.strip().replace(C.COUNTRY_NAME_MAP)
    a["main_genre"] = [map_genre(r, s) for r, s in zip(a["main_genre_raw"], a["main_genre"])]
    a["artist_begin_year"] = pd.to_numeric(a["artist_begin_year"]).astype("int64")
    a["accessed_date"] = pd.to_datetime(a["accessed_date"], format="%d/%m/%Y").dt.date
    return a[["top_artist", "mb_name", "artist_country", "artist_type", "artist_begin_year",
              "main_genre", "mb_url", "accessed_date"]]


def transform_country(country_df):
    """Return (dim_country, fact_country_indicator_long). Format lebar -> panjang."""
    c = country_df.copy()
    for col in ("gdp_per_capita_usd", "internet_pct"):
        c[col] = pd.to_numeric(c[col])
    for col in ("gdp_year", "internet_year"):
        c[col] = pd.to_numeric(c[col]).astype("int64")
    dim = c[["country", "iso3"]].rename(columns={"country": "country_name"})
    long = pd.concat([
        pd.DataFrame({"country_name": c["country"], "iso3": c["iso3"], "indicator_code": "NY.GDP.PCAP.CD",
                      "reference_year": c["gdp_year"], "indicator_value": c["gdp_per_capita_usd"]}),
        pd.DataFrame({"country_name": c["country"], "iso3": c["iso3"], "indicator_code": "IT.NET.USER.ZS",
                      "reference_year": c["internet_year"], "indicator_value": c["internet_pct"]}),
    ], ignore_index=True)
    return dim, long


def indicator_dim():
    return pd.DataFrame(C.INDICATORS, columns=["indicator_code", "indicator_name", "unit", "source_name"])


def daypart_dim():
    return pd.DataFrame(C.DAYPARTS, columns=["daypart_name", "start_hour", "end_hour"])


def transform_benchmark(bench_df):
    """Daypart diturunkan dari hour_start (konsisten dengan dim_daypart); label sumber tetap disimpan."""
    b = bench_df.copy()
    b["hour_start"] = pd.to_numeric(b["hour_start"]).astype("int64")
    b["daypart_name"] = b["hour_start"].map(daypart_for)
    b["platform_name"] = np.where(b["platform_scope"].str.strip().str.lower() == "spotify", "Spotify", None)
    b["accessed_date"] = pd.to_datetime(b["accessed_date"], format="%d/%m/%Y").dt.date
    return b[["row_id", "source_id", "source_name", "source_year", "url", "metric_type",
              "source_time_label", "hour_start", "daypart_name", "platform_name", "finding",
              "accessed_date"]]


def age_group(age):
    return pd.cut(age, bins=[0, 12, 17, 24, 34, 44, 200],
                  labels=["<13", "13-17", "18-24", "25-34", "35-44", "45+"]).astype(str)


def transform_listener(clean, country_df, artist_t, snapshot_date):
    """Gabungkan panel bersih dengan referensi negara dan artis, lalu turunkan atribut."""
    df = clean.copy()
    df = df.merge(country_df[["country", "iso3"]], on="country", how="left", validate="m:1")
    df = df.merge(artist_t[["top_artist", "artist_country", "artist_type", "artist_begin_year"]],
                  on="top_artist", how="left", validate="m:1")
    df["age_group"] = age_group(df["age"])
    df["is_minor"] = df["age"] < 18
    df["is_paid"] = df["subscription"] != "Free"
    with np.errstate(divide="ignore", invalid="ignore"):
        mps = df["daily_listening_minutes"] / df["songs_per_day"].replace(0, np.nan)
    df["minutes_per_song"] = mps.round(2)
    df["is_outlier_mps"] = (mps > C.MPS_WARN_ABOVE).fillna(False)
    threshold = df["daily_listening_minutes"].quantile(C.HEAVY_LISTENER_QUANTILE)
    df["is_heavy_listener"] = df["daily_listening_minutes"] >= threshold
    df["is_home_artist"] = df["artist_country"] == df["country"]
    z = residual_z(df["songs_per_day"], df["daily_listening_minutes"])
    df["residual_z"] = np.round(z, 3)
    df["is_anomaly_residual"] = np.abs(z) > C.RESIDUAL_Z_CUT
    df["snapshot_date"] = pd.to_datetime(snapshot_date).date()
    df.attrs["heavy_listener_threshold"] = float(threshold)
    return df
