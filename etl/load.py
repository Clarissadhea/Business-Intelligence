"""Load ke PostgreSQL: staging (TEXT) dan data warehouse (dimensi, SCD tipe 2, fakta) + Gate 3.

Seluruh pemuatan DW berjalan dalam SATU transaksi: bila Gate 3 gagal atau terjadi error,
dilakukan rollback sehingga data lama tetap utuh. Pemuatan idempoten (snapshot yang sama dihapus
lalu dimuat ulang dalam transaksi yang sama).

Gunakan sql/99_verify.sql untuk memeriksa hasilnya di Docker.
"""
import io

import pandas as pd

from . import config as C
from .audit import RuleResult
from .pipeline import step

STAGING_TABLE = {"listener_panel": "staging.stg_listener", "country_ref": "staging.stg_country_ref",
                 "artist_ref": "staging.stg_artist_ref", "benchmark": "staging.stg_benchmark"}


def copy_df(cur, table, df, columns=None):
    """Muat DataFrame dengan COPY (cepat; dipakai juga pada uji skalabilitas)."""
    cols = list(columns or df.columns)
    buf = io.StringIO()
    df[cols].to_csv(buf, index=False, header=False, na_rep="")
    buf.seek(0)
    cur.copy_expert(f"COPY {table} ({', '.join(cols)}) FROM STDIN WITH (FORMAT csv, NULL '')", buf)


def load_staging(conn, cfg, audit, frames):
    """Kosongkan dan isi ulang schema staging dari data Bronze (semua kolom TEXT)."""
    for name, df in frames.items():
        table = STAGING_TABLE[name]
        with step(audit, cfg.run_id, "stage", table, rows_in=len(df)) as out:
            try:
                with conn.cursor() as cur:
                    cur.execute(f"TRUNCATE {table}")
                    d = df.copy()
                    d.insert(0, "src_row", range(1, len(d) + 1))
                    d.insert(0, "run_id", cfg.run_id)
                    copy_df(cur, table, d)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            out["rows_out"] = len(df)
        audit.log_lineage(cfg.run_id, "bronze", name, "staging", table, "COPY teks apa adanya")


def _tmp(cur, name, ddl, df, columns=None):
    cur.execute(f"CREATE TEMP TABLE {name} ({ddl}) ON COMMIT DROP")
    copy_df(cur, name, df, columns)


def _scalar(cur, sql, params=None):
    cur.execute(sql, params or {})
    return cur.fetchone()[0]


def load_dw(conn, cfg, audit, silver):
    """Muat dimensi lalu tiga fakta dalam satu transaksi, jalankan Gate 3, commit atau rollback."""
    lst, snap = silver["listener"], cfg.snapshot_date
    P = {"snap": snap, "run": cfg.run_id}
    counts = {}
    with step(audit, cfg.run_id, "load", "dw", rows_in=len(lst)) as out:
        try:
            with conn.cursor() as cur:
                # ---- dimensi tipe 1 (tambah / timpa)
                _tmp(cur, "tmp_country", "country_name text, iso3 text", silver["dim_country"])
                cur.execute("""INSERT INTO dw.dim_country (country_name, iso3)
                               SELECT country_name, iso3 FROM tmp_country
                               ON CONFLICT (country_name) DO UPDATE SET iso3 = EXCLUDED.iso3""")

                plats = pd.DataFrame({"platform_name": sorted(set(lst["platform"]) | {"Spotify"})})
                _tmp(cur, "tmp_platform", "platform_name text", plats)
                cur.execute("""INSERT INTO dw.dim_platform (platform_key, platform_name)
                               SELECT (SELECT COALESCE(MAX(platform_key), 0) FROM dw.dim_platform)
                                      + ROW_NUMBER() OVER (ORDER BY t.platform_name), t.platform_name
                               FROM tmp_platform t
                               WHERE t.platform_name NOT IN (SELECT platform_name FROM dw.dim_platform)""")

                art = silver["artist"].rename(columns={"top_artist": "artist_name"})
                _tmp(cur, "tmp_artist",
                     "artist_name text, mb_name text, artist_country text, artist_type text, "
                     "artist_begin_year int, main_genre text, mb_url text, accessed_date date", art)
                cur.execute("""INSERT INTO dw.dim_artist (artist_name, mb_name, artist_country, artist_type,
                                      artist_begin_year, main_genre, mb_url, accessed_date)
                               SELECT artist_name, mb_name, artist_country, artist_type, artist_begin_year,
                                      main_genre, mb_url, accessed_date FROM tmp_artist
                               ON CONFLICT (artist_name) DO UPDATE SET
                                   mb_name = EXCLUDED.mb_name, artist_country = EXCLUDED.artist_country,
                                   artist_type = EXCLUDED.artist_type, artist_begin_year = EXCLUDED.artist_begin_year,
                                   main_genre = EXCLUDED.main_genre, mb_url = EXCLUDED.mb_url,
                                   accessed_date = EXCLUDED.accessed_date""")

                _tmp(cur, "tmp_indicator", "indicator_code text, indicator_name text, unit text, source_name text",
                     silver["dim_indicator"])
                cur.execute("""INSERT INTO dw.dim_indicator (indicator_code, indicator_name, unit, source_name)
                               SELECT indicator_code, indicator_name, unit, source_name FROM tmp_indicator
                               ON CONFLICT (indicator_code) DO UPDATE SET indicator_name = EXCLUDED.indicator_name,
                                   unit = EXCLUDED.unit, source_name = EXCLUDED.source_name""")

                _tmp(cur, "tmp_daypart", "daypart_name text, start_hour int, end_hour int", silver["dim_daypart"])
                cur.execute("""INSERT INTO dw.dim_daypart (daypart_name, start_hour, end_hour)
                               SELECT daypart_name, start_hour, end_hour FROM tmp_daypart
                               ON CONFLICT (daypart_name) DO UPDATE SET start_hour = EXCLUDED.start_hour,
                                   end_hour = EXCLUDED.end_hour""")

                # ---- dim_listener: SCD tipe 2 (versi baru bila usia atau langganan berubah)
                dl = lst.rename(columns={"subscription": "subscription_type"})[
                    ["listener_id", "age", "age_group", "is_minor", "subscription_type", "is_paid", "top_genre",
                     "top_mood", "discover_weekly_user", "uses_offline_mode", "podcasts_too"]]
                _tmp(cur, "tmp_listener",
                     "listener_id int, age smallint, age_group text, is_minor boolean, subscription_type text, "
                     "is_paid boolean, top_genre text, top_mood text, discover_weekly_user boolean, "
                     "uses_offline_mode boolean, podcasts_too boolean", dl)
                cur.execute("""UPDATE dw.dim_listener d SET valid_to = %(snap)s, is_current = FALSE
                               FROM tmp_listener t
                               WHERE d.listener_id = t.listener_id AND d.is_current
                                 AND (d.age <> t.age OR d.subscription_type <> t.subscription_type)""", P)
                counts["scd2_expired"] = cur.rowcount
                cur.execute("""INSERT INTO dw.dim_listener (listener_id, age, age_group, is_minor, subscription_type,
                                      is_paid, top_genre, top_mood, discover_weekly_user, uses_offline_mode,
                                      podcasts_too, valid_from, valid_to, is_current)
                               SELECT t.listener_id, t.age, t.age_group, t.is_minor, t.subscription_type, t.is_paid,
                                      t.top_genre, t.top_mood, t.discover_weekly_user, t.uses_offline_mode,
                                      t.podcasts_too, %(snap)s, NULL, TRUE
                               FROM tmp_listener t
                               WHERE NOT EXISTS (SELECT 1 FROM dw.dim_listener d
                                                 WHERE d.listener_id = t.listener_id AND d.is_current)""", P)
                counts["dim_listener_inserted"] = cur.rowcount
                cur.execute("""UPDATE dw.dim_listener d SET top_genre = t.top_genre, top_mood = t.top_mood,
                                      discover_weekly_user = t.discover_weekly_user,
                                      uses_offline_mode = t.uses_offline_mode, podcasts_too = t.podcasts_too
                               FROM tmp_listener t
                               WHERE d.listener_id = t.listener_id AND d.is_current
                                 AND (d.top_genre IS DISTINCT FROM t.top_genre
                                      OR d.top_mood IS DISTINCT FROM t.top_mood
                                      OR d.discover_weekly_user IS DISTINCT FROM t.discover_weekly_user
                                      OR d.uses_offline_mode IS DISTINCT FROM t.uses_offline_mode
                                      OR d.podcasts_too IS DISTINCT FROM t.podcasts_too)""", P)

                # ---- fakta 1: pendengar (idempoten per snapshot)
                ft = lst[["listener_id", "country", "platform", "top_artist", "snapshot_date",
                          "daily_listening_minutes", "songs_per_day", "playlists_count", "skip_rate_pct",
                          "minutes_per_song", "is_heavy_listener", "is_home_artist", "is_outlier_mps", "residual_z",
                          "is_anomaly_residual"]]
                _tmp(cur, "tmp_fact",
                     "listener_id int, country text, platform text, top_artist text, snapshot_date date, "
                     "daily_listening_minutes int, songs_per_day int, playlists_count int, "
                     "skip_rate_pct numeric(5,1), minutes_per_song numeric(8,2), is_heavy_listener boolean, "
                     "is_home_artist boolean, is_outlier_mps boolean, residual_z numeric(8,3), "
                     "is_anomaly_residual boolean", ft)
                cur.execute("DELETE FROM dw.fact_listener_behavior WHERE snapshot_date = %(snap)s", P)
                cur.execute("""INSERT INTO dw.fact_listener_behavior (listener_key, country_key, platform_key,
                                      artist_key, snapshot_date, daily_listening_minutes, songs_per_day,
                                      playlists_count, skip_rate_pct, minutes_per_song, is_heavy_listener,
                                      is_home_artist, is_outlier_mps, residual_z, is_anomaly_residual, run_id)
                               SELECT l.listener_key, c.country_key, p.platform_key, a.artist_key, t.snapshot_date,
                                      t.daily_listening_minutes, t.songs_per_day, t.playlists_count,
                                      t.skip_rate_pct, t.minutes_per_song, t.is_heavy_listener,
                                      t.is_home_artist, t.is_outlier_mps, t.residual_z, t.is_anomaly_residual, %(run)s
                               FROM tmp_fact t
                               JOIN dw.dim_listener l ON l.listener_id = t.listener_id AND l.is_current
                               JOIN dw.dim_country  c ON c.country_name = t.country
                               JOIN dw.dim_platform p ON p.platform_name = t.platform
                               JOIN dw.dim_artist   a ON a.artist_name = t.top_artist""", P)

                # ---- fakta 2: indikator negara (muat ulang penuh; tabel kecil)
                _tmp(cur, "tmp_ind", "country_name text, indicator_code text, reference_year int, "
                     "indicator_value numeric", silver["fact_indicator"],
                     ["country_name", "indicator_code", "reference_year", "indicator_value"])
                cur.execute("DELETE FROM dw.fact_country_indicator")
                cur.execute("""INSERT INTO dw.fact_country_indicator (country_key, indicator_key, reference_year,
                                      indicator_value, run_id)
                               SELECT c.country_key, i.indicator_key, t.reference_year, t.indicator_value, %(run)s
                               FROM tmp_ind t JOIN dw.dim_country c ON c.country_name = t.country_name
                                              JOIN dw.dim_indicator i ON i.indicator_code = t.indicator_code""", P)

                # ---- fakta 3: benchmark waktu (muat ulang penuh; tabel kecil)
                b = silver["benchmark"]
                _tmp(cur, "tmp_bench",
                     "row_id text, source_id text, source_name text, source_year text, url text, "
                     "metric_type text, source_time_label text, hour_start int, daypart_name text, "
                     "platform_name text, finding text, accessed_date date", b)
                cur.execute("DELETE FROM dw.fact_time_of_day_benchmark")
                cur.execute("""INSERT INTO dw.fact_time_of_day_benchmark (daypart_key, platform_key, source_id,
                                      source_name, source_year, url, metric_type, source_time_label, hour_start,
                                      finding, accessed_date, run_id)
                               SELECT d.daypart_key, COALESCE(p.platform_key, 0), t.source_id, t.source_name,
                                      t.source_year, t.url, t.metric_type, t.source_time_label, t.hour_start,
                                      t.finding, t.accessed_date, %(run)s
                               FROM tmp_bench t JOIN dw.dim_daypart d ON d.daypart_name = t.daypart_name
                                    LEFT JOIN dw.dim_platform p ON p.platform_name = t.platform_name""", P)

                # ---- Gate 3: rekonsiliasi sebelum commit
                got = {
                    "listener": _scalar(cur, "SELECT COUNT(*) FROM dw.fact_listener_behavior WHERE snapshot_date=%(snap)s", P),
                    "minutes": _scalar(cur, "SELECT COALESCE(SUM(daily_listening_minutes),0) FROM dw.fact_listener_behavior WHERE snapshot_date=%(snap)s", P),
                    "indicator": _scalar(cur, "SELECT COUNT(*) FROM dw.fact_country_indicator"),
                    "benchmark": _scalar(cur, "SELECT COUNT(*) FROM dw.fact_time_of_day_benchmark"),
                    "dup_current": _scalar(cur, "SELECT COUNT(*) FROM (SELECT listener_id FROM dw.dim_listener "
                                               "WHERE is_current GROUP BY listener_id HAVING COUNT(*) > 1) x"),
                }
            want = {"listener": len(lst), "minutes": int(lst["daily_listening_minutes"].sum()),
                    "indicator": len(silver["fact_indicator"]), "benchmark": len(silver["benchmark"]),
                    "dup_current": 0}
            gate3 = [   # (id, deskripsi, diperoleh, diharapkan, jumlah_baris_yang_diperiksa)
                ("G3-01/fact_listener", "Baris fakta pendengar = baris Silver", got["listener"], want["listener"], len(lst)),
                ("G3-02/measure", "Total menit mendengar fakta = total Silver", got["minutes"], want["minutes"], len(lst)),
                ("G3-03/fact_indicator", "Baris fakta indikator = baris Silver", got["indicator"], want["indicator"], want["indicator"]),
                ("G3-04/fact_benchmark", "Baris fakta benchmark = baris Silver", got["benchmark"], want["benchmark"], want["benchmark"]),
                ("G3-05/scd2", "Tidak ada pendengar dengan >1 versi aktif", got["dup_current"], want["dup_current"], len(lst)),
            ]
            failed = []
            for rid, desc, g, w, checked in gate3:
                ok = int(g) == int(w)
                detail = f"diperoleh {g}, diharapkan {w}"
                audit.log_dq(cfg.run_id, RuleResult("G3_load", rid, desc, int(checked), 0 if ok else 1, "HALT", ok, None, detail))
                if not ok:
                    failed.append(f"{rid}: {detail}")
            if failed:
                raise C.PipelineHalt("G3_load", "G3", "; ".join(failed))
            conn.commit()
            counts.update(got)
            out["rows_out"] = got["listener"]
        except Exception:
            conn.rollback()      # data lama tetap utuh
            raise
    for tbl in ("dim_listener", "fact_listener_behavior", "fact_country_indicator", "fact_time_of_day_benchmark"):
        audit.log_lineage(cfg.run_id, "silver", "silver/*", "dw", f"dw.{tbl}", "load dimensional (Gate 3)")
    return counts
