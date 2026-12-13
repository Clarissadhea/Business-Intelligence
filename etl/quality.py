"""Quality gate. Tindakan aturan: HALT (hentikan), QUARANTINE (pisahkan baris), WARN (catat saja).

Gate 1: kontrak berkas (kolom, tidak kosong, kunci unik)       -> dijalankan setelah ingestion
Gate 2: tipe, rentang, domain, integritas referensial, anomali -> dijalankan sebelum load ke DW
(Gate 3, rekonsiliasi saat load, ada pada tahap load data warehouse.)
"""
import numpy as np
import pandas as pd

from .audit import RuleResult
from . import config as C
from .robust import residual_z

BOOL_COLS = ("discover_weekly_user", "uses_offline_mode", "podcasts_too")
INT_COLS = ("listener_id", "age", "daily_listening_minutes", "songs_per_day", "playlists_count")
FLOAT_COLS = ("skip_rate_pct",)


class GateReport:
    def __init__(self):
        self.results, self.quarantine = [], []

    def add(self, r):
        self.results.append(r)

    @property
    def halted(self):
        return any((not r.passed) and r.action == "HALT" for r in self.results)

    @property
    def halt_reasons(self):
        return [f"{r.rule_id}: {r.desc} ({r.detail})" for r in self.results
                if (not r.passed) and r.action == "HALT"]


def _payload(row):
    return {k: (None if pd.isna(v) else v) for k, v in row.items()}


def _ok(gate, rule_id, desc, checked, failed, action, detail="", threshold=None):
    """Aturan HALT/WARN: lulus bila tidak ada baris gagal (WARN selalu lulus)."""
    passed = failed == 0 or action == "WARN"
    return RuleResult(gate, rule_id, desc, int(checked), int(failed), action, passed, threshold, detail)


# ---------------------------------------------------------------- Gate 1
def gate1(df, spec):
    rep = GateReport()
    missing = sorted(set(spec.columns) - set(df.columns))
    extra = sorted(set(df.columns) - set(spec.columns))
    rep.add(_ok("G1_extract", f"G1-02/{spec.name}", "Kolom sesuai kontrak data", len(spec.columns),
                len(missing) + len(extra), "HALT",
                f"hilang={missing} tambahan={extra}" if (missing or extra) else ""))
    rep.add(_ok("G1_extract", f"G1-03/{spec.name}", "Berkas tidak kosong", len(df),
                1 if len(df) == 0 else 0, "HALT"))
    if not missing:
        key = df[spec.key_col]
        nulls = int(key.isna().sum())
        dups = int(key.dropna().duplicated(keep=False).sum())
        rep.add(_ok("G1_extract", f"G1-04/{spec.name}", f"{spec.key_col} unik dan tidak kosong",
                    len(df), nulls + dups, "HALT", f"kosong={nulls} duplikat={dups}"))
    return rep


# ---------------------------------------------------------------- Gate 2: panel pendengar
def _int_valid(s):
    num = pd.to_numeric(s, errors="coerce")
    ok = num.notna() & np.isfinite(num) & (num == np.floor(num))
    return num, ok


def gate2_listener(df, country_names, artist_names):
    """Return (df_bersih_bertipe, GateReport). Baris yang gagal aturan QUARANTINE dikeluarkan."""
    rep = GateReport()
    n = len(df)
    cols = list(C.LISTENER_COLS)
    reasons = {}   # index -> {rule_id: [kolom...]}

    def flag(mask, rule_id, colname):
        for idx in mask[mask].index:
            reasons.setdefault(idx, {}).setdefault(rule_id, []).append(colname)

    # G2-01 kelengkapan
    nulls = df[cols].isna()
    for c in cols:
        flag(nulls[c], "G2-01", c)

    # G2-02 tipe data (hanya nilai yang tidak kosong)
    num = {}
    for c in INT_COLS:
        num[c], ok = _int_valid(df[c])
        flag(df[c].notna() & ~ok, "G2-02", c)
    for c in FLOAT_COLS:
        num[c] = pd.to_numeric(df[c], errors="coerce")
        flag(df[c].notna() & ~np.isfinite(num[c]), "G2-02", c)
    booleans = {}
    for c in BOOL_COLS:
        up = df[c].str.strip().str.upper()
        booleans[c] = up.map({"TRUE": True, "FALSE": False})
        flag(df[c].notna() & booleans[c].isna(), "G2-02", c)

    # G2-03 rentang (hanya baris yang lolos G2-01/02)
    typed_ok = ~pd.Series(df.index.isin(list(reasons)), index=df.index)
    def rng(c, lo, hi):
        flag(typed_ok & ((num[c] < lo) | (num[c] > hi)), "G2-03", c)
    rng("age", C.AGE_MIN, C.AGE_MAX)
    rng("daily_listening_minutes", 0, C.MINUTES_MAX)
    rng("songs_per_day", 0, np.inf)
    rng("playlists_count", 0, np.inf)
    rng("skip_rate_pct", 0, 100)

    descs = {"G2-01": "Kelengkapan (tidak ada nilai kosong)", "G2-02": "Konversi tipe data",
             "G2-03": "Validasi rentang nilai"}
    for rule_id, desc in descs.items():
        rows = [i for i, r in reasons.items() if rule_id in r]
        failed = len(rows)
        pct = failed / n * 100 if n else 0
        over = pct > C.QUARANTINE_MAX_PCT
        rep.add(RuleResult("G2_transform", rule_id, desc, n, failed,
                           "HALT" if over else "QUARANTINE", not over, C.QUARANTINE_MAX_PCT,
                           f"{pct:.2f}% baris" + (" melebihi ambang" if over else "")))
        for i in rows:
            rep.quarantine.append({"row_ref": str(df.at[i, "listener_id"]), "rule_id": rule_id,
                                   "reason": f"{desc}: kolom {sorted(set(reasons[i][rule_id]))}",
                                   "payload": _payload(df.loc[i])})

    bad = df.index.isin(list(reasons))
    clean = df.loc[~bad].copy()
    for c in INT_COLS:
        clean[c] = num[c].loc[clean.index].astype("int64")
    for c in FLOAT_COLS:
        clean[c] = num[c].loc[clean.index].astype(float)
    for c in BOOL_COLS:
        clean[c] = booleans[c].loc[clean.index].astype(bool)

    # G2-04 domain nilai dan G2-05 integritas referensial (HALT)
    checks = [("country", set(country_names), "G2-05", "Integritas referensial negara"),
              ("top_artist", set(artist_names), "G2-05", "Integritas referensial artis"),
              ("platform", C.PLATFORMS, "G2-04", "Domain platform"),
              ("subscription", C.SUBSCRIPTIONS, "G2-04", "Domain langganan"),
              ("top_genre", C.GENRES, "G2-04", "Domain genre"),
              ("top_mood", C.MOODS, "G2-04", "Domain mood")]
    for col, domain, rid, desc in checks:
        unknown = sorted(set(df[col].dropna().unique()) - domain)
        failed = int(df[col].isin(unknown).sum())
        rep.add(_ok("G2_transform", f"{rid}/{col}", desc, n, failed, "HALT",
                    f"nilai tidak dikenal: {unknown[:5]}" if unknown else ""))

    # WARN: anomali yang tidak dibuang
    m = len(clean)
    with np.errstate(divide="ignore", invalid="ignore"):
        mps = clean["daily_listening_minutes"] / clean["songs_per_day"].replace(0, np.nan)
    rep.add(_ok("G2_transform", "G2-06", f"Menit per lagu di atas {C.MPS_WARN_ABOVE:g} (diberi flag)",
                m, int((mps > C.MPS_WARN_ABOVE).sum()), "WARN"))
    stud = (clean["subscription"] == "Student") & ((clean["age"] < C.STUDENT_AGE_MIN) |
                                                    (clean["age"] > C.STUDENT_AGE_MAX))
    rep.add(_ok("G2_transform", "G2-07",
                f"Student berusia <{C.STUDENT_AGE_MIN} atau >{C.STUDENT_AGE_MAX} tahun", m,
                int(stud.sum()), "WARN"))
    z = residual_z(clean["songs_per_day"], clean["daily_listening_minutes"])
    rep.add(_ok("G2_transform", "G2-06b", f"Menit menyimpang dari regresi robust menit~lagu (|z| > {C.RESIDUAL_Z_CUT:g})", m,
                int((np.abs(z) > C.RESIDUAL_Z_CUT).sum()), "WARN",
                "aturan berbasis residual; lebih stabil daripada rasio pada jumlah lagu kecil"))
    return clean, rep


# ---------------------------------------------------------------- Gate 2: tabel referensi
def _daypart_for(hour):
    for name, lo, hi in C.DAYPARTS:
        if lo <= hour <= hi:
            return name
    return None


def gate2_refs(country_df, artist_df, bench_df):
    rep = GateReport()
    def add(rid, desc, checked, failed, action="HALT", detail=""):
        rep.add(_ok("G2_transform", rid, desc, checked, failed, action, detail))

    c = country_df
    bad = pd.Series(False, index=c.index)
    for col in ("gdp_per_capita_usd", "gdp_year", "internet_pct", "internet_year"):
        bad |= pd.to_numeric(c[col], errors="coerce").isna()
    bad |= ~c["iso3"].fillna("").str.fullmatch(r"[A-Z]{3}")
    ip = pd.to_numeric(c["internet_pct"], errors="coerce")
    bad |= (ip < 0) | (ip > 100)
    add("G2-10/country_ref", "Referensi negara: angka valid, iso3 3 huruf, internet 0-100",
        len(c), int(bad.sum()))

    a = artist_df
    yr = pd.to_numeric(a["artist_begin_year"], errors="coerce")
    dt = pd.to_datetime(a["accessed_date"], format="%d/%m/%Y", errors="coerce")
    badA = yr.isna() | (yr < 1800) | (yr > 2026) | dt.isna() | ~a["mb_url"].fillna("").str.startswith("http")
    add("G2-10/artist_ref", "Referensi artis: tahun, tanggal akses dd/mm/yyyy, URL", len(a), int(badA.sum()))

    b = bench_df
    hs = pd.to_numeric(b["hour_start"], errors="coerce")
    badB = hs.isna() | (hs < 0) | (hs > 23) | pd.to_datetime(b["accessed_date"], format="%d/%m/%Y", errors="coerce").isna()
    add("G2-10/benchmark", "Benchmark: hour_start 0-23, tanggal akses valid", len(b), int(badB.sum()))
    mismatch = [(r.row_id, r.daypart) for r, h in zip(b.itertuples(), hs)
                if pd.notna(h) and _daypart_for(int(h)) != str(r.daypart).strip().lower()]
    add("G2-11/benchmark", "Benchmark: daypart sesuai hour_start", len(b), len(mismatch), "WARN",
        f"{mismatch[:3]}" if mismatch else "")
    return rep
