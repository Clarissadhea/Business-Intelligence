"""Uji logika pipeline dengan data sampel dan skenario kegagalan. Jalankan dari root repo:
    python -m unittest discover -s tests -v
(menggunakan unittest bawaan Python; kompatibel dengan pytest)."""
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from etl import config as C
from etl import ingest as I
from etl import quality as Q
from etl import transform as T
from etl.audit import InMemoryAuditSink
from etl.pipeline import RunConfig, run_pipeline
from etl.retry import call_with_retry
from etl.storage import LocalObjectStore

SAMPLE = Path(__file__).resolve().parent.parent / "data" / "sample"
LISTENER = "music_streaming_habits_2026.csv"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.landing = self.tmp / "landing"
        shutil.copytree(SAMPLE, self.landing)
        self.store = LocalObjectStore(self.tmp / "lake")
        self.audit = InMemoryAuditSink()
        self.sleeps = []

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def cfg(self, run_id="t1", **kw):
        return RunConfig(run_id=run_id, landing_dir=str(self.landing), ingest_date="2026-11-01",
                         silver_format="csv", retry_delay=0.0, **kw)

    def run_(self, **kw):
        return run_pipeline(self.cfg(**kw), self.store, self.audit, sleep=self.sleeps.append)

    def edit_listener(self, fn):
        p = self.landing / LISTENER
        df = pd.read_csv(p, dtype=str, keep_default_na=False)
        fn(df)
        df.to_csv(p, index=False)


class HappyPath(Base):
    def test_sample_end_to_end_matches_uts_numbers(self):
        out = self.run_()
        lst = out["result"]["listener"]
        self.assertEqual(len(lst), 4000)
        self.assertEqual(int(lst.is_minor.sum()), 539)
        self.assertEqual(int(lst.is_paid.sum()), 2180)
        self.assertEqual(int(lst.is_heavy_listener.sum()), 1008)
        self.assertEqual(lst.attrs["heavy_listener_threshold"], 185)
        self.assertEqual(int(lst.is_home_artist.sum()), 375)
        self.assertEqual(int(lst.is_outlier_mps.sum()), 87)
        self.assertAlmostEqual(float(lst.minutes_per_song.median()), 3.55)
        self.assertEqual(len(out["result"]["fact_indicator"]), 20)
        self.assertEqual(len(out["result"]["benchmark"]), 10)
        self.assertEqual(self.audit.runs["t1"]["status"], "SUCCESS")
        self.assertEqual(len(self.audit.quarantine), 0)

    def test_warnings_are_recorded_not_blocking(self):
        self.run_()
        warns = {r["rule_id"]: r["rows_failed"] for r in self.audit.dq if r["action"] == "WARN"}
        self.assertEqual(warns["G2-06"], 87)
        self.assertEqual(warns["G2-07"], 184)
        self.assertEqual(warns["G2-11/benchmark"], 1)   # baris 9: jam 10 berlabel 'siang'

    def test_bronze_is_byte_identical_and_lineage_recorded(self):
        self.run_()
        key = I.bronze_key(C.SOURCES["listener_panel"], "2026-11-01")
        self.assertEqual(self.store.get_bytes("bronze", key), (self.landing / LISTENER).read_bytes())
        self.assertEqual(self.store.get_metadata("bronze", key)["sha256"],
                         I.sha256_file(self.landing / LISTENER))
        self.assertTrue(any(e["to_layer"] == "silver" for e in self.audit.lineage))
        self.assertTrue(all(i["is_synthetic"] for i in self.audit.ingestions if i["source_name"] == "listener_panel"))

    def test_benchmark_file_with_bom_has_clean_column_names(self):
        # Penjaga regresi: berkas benchmark memakai UTF-8 BOM; nama kolom pertama harus tetap 'row_id'.
        # (pandas sudah menoleransi BOM, jadi ini bukan bukti bahwa utf-8-sig wajib.)
        raw = (self.landing / "time_of_day_benchmark_clean_v2.csv").read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        self.run_()
        df = I.read_bronze_text(C.SOURCES["benchmark"], self.store, "2026-11-01")
        self.assertEqual(df.columns[0], "row_id")


class FailureScenarios(Base):
    def test_missing_file_retries_then_fails_and_is_logged(self):
        (self.landing / LISTENER).unlink()
        with self.assertRaises(C.SourceMissingError):
            self.run_()
        self.assertEqual(self.sleeps, [0.0, 0.0])             # 3 percobaan = 2 jeda
        self.assertEqual(self.audit.runs["t1"]["status"], "FAILED")
        failed = [s for s in self.audit.steps if s["status"] == "FAILED"][0]
        self.assertEqual((failed["step"], failed["attempt"]), ("ingest", 3))
        self.assertIn("SourceMissingError", failed["error_message"])

    def test_late_file_succeeds_on_retry(self):
        src = self.landing / LISTENER
        backup = self.tmp / "late.csv"
        shutil.move(src, backup)
        def arrive(_delay):                                   # berkas tiba saat jeda retry
            shutil.copy(backup, src)
        out = run_pipeline(self.cfg(), self.store, self.audit, sleep=arrive)
        self.assertEqual(len(out["result"]["listener"]), 4000)
        ing = [s for s in self.audit.steps if s["step"] == "ingest" and s["object_name"] == "listener_panel"][0]
        self.assertEqual(ing["attempt"], 2)

    def test_changed_columns_halt_at_gate1(self):
        self.edit_listener(lambda d: d.rename(columns={"skip_rate_pct": "skip_pct"}, inplace=True))
        with self.assertRaises(C.PipelineHalt) as cm:
            self.run_()
        self.assertEqual(cm.exception.gate, "G1_extract")
        self.assertEqual(self.audit.runs["t1"]["status"], "FAILED")
        self.assertFalse(any(e["to_layer"] == "silver" for e in self.audit.lineage))  # tidak ada Silver

    def test_duplicate_listener_id_halts(self):
        self.edit_listener(lambda d: d.__setitem__("listener_id", d["listener_id"].replace("2", "1", regex=False)))
        with self.assertRaises(C.PipelineHalt) as cm:
            self.run_()
        self.assertTrue(cm.exception.rule_id.startswith("G1-04"))

    def test_header_only_file_halts(self):
        self.edit_listener(lambda d: d.drop(d.index, inplace=True))
        with self.assertRaises(C.PipelineHalt) as cm:
            self.run_()
        self.assertTrue(cm.exception.rule_id.startswith("G1-03"))

    def test_few_corrupt_rows_are_quarantined_and_pipeline_continues(self):
        def corrupt(d):
            d.loc[[0, 1, 2], "age"] = "abc"            # G2-02
            d.loc[[10, 11, 12], "skip_rate_pct"] = "150"   # G2-03
            d.loc[[20, 21], "platform"] = ""           # G2-01
        self.edit_listener(corrupt)
        out = self.run_()
        self.assertEqual(len(out["result"]["listener"]), 4000 - 8)
        self.assertEqual(self.audit.runs["t1"]["status"], "SUCCESS")
        rules = sorted({q["rule_id"] for q in self.audit.quarantine})
        self.assertEqual(rules, ["G2-01", "G2-02", "G2-03"])
        self.assertEqual(len(self.audit.quarantine), 8)
        self.assertTrue(self.store.exists("quarantine", "listener_panel/run_id=t1/quarantine.csv"))
        # data asli tidak hilang: payload berisi baris sumber
        self.assertTrue(all("listener_id" in q["payload"] for q in self.audit.quarantine))

    def test_corrupt_rows_over_threshold_escalate_to_halt(self):
        self.edit_listener(lambda d: d.__setitem__("age", d["age"].where(d.index > 300, "x")))  # 301 baris (7,5%)
        with self.assertRaises(C.PipelineHalt) as cm:
            self.run_()
        self.assertEqual(cm.exception.gate, "G2_transform")
        self.assertEqual(cm.exception.rule_id, "G2-02")

    def test_unknown_country_halts_for_reference_update(self):
        self.edit_listener(lambda d: d.__setitem__("country", d["country"].where(d.index != 5, "Atlantis")))
        with self.assertRaises(C.PipelineHalt) as cm:
            self.run_()
        self.assertEqual(cm.exception.rule_id, "G2-05/country")
        self.assertIn("Atlantis", str(cm.exception))


class Idempotency(Base):
    def test_same_file_same_date_is_not_rewritten(self):
        spec = C.SOURCES["country_ref"]
        a = I.ingest_file(spec, self.landing, self.store, "2026-11-01")
        b = I.ingest_file(spec, self.landing, self.store, "2026-11-01")
        self.assertFalse(a["skipped_duplicate"])
        self.assertTrue(b["skipped_duplicate"])
        self.assertEqual(a["sha256"], b["sha256"])

    def test_changed_file_same_date_is_detected_by_checksum(self):
        spec = C.SOURCES["country_ref"]
        a = I.ingest_file(spec, self.landing, self.store, "2026-11-01")
        p = self.landing / spec.filename
        p.write_text(p.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        b = I.ingest_file(spec, self.landing, self.store, "2026-11-01")
        self.assertFalse(b["skipped_duplicate"])
        self.assertNotEqual(a["sha256"], b["sha256"])

    def test_rerun_produces_same_output(self):
        a = self.run_(run_id="r1")["result"]["listener"]
        b = self.run_(run_id="r2")["result"]["listener"]
        pd.testing.assert_frame_equal(a, b)


class UnitTests(unittest.TestCase):
    def test_age_group_boundaries(self):
        ages = pd.Series([12, 13, 17, 18, 24, 25, 34, 35, 44, 45, 57])
        self.assertEqual(list(T.age_group(ages)),
                         ["<13", "13-17", "13-17", "18-24", "18-24", "25-34", "25-34", "35-44", "35-44", "45+", "45+"])

    def test_zero_songs_gives_null_mps_not_outlier(self):
        clean = pd.DataFrame({"listener_id": [1], "age": [20], "country": ["USA"], "platform": ["Spotify"],
                              "subscription": ["Free"], "top_genre": ["Pop"], "top_artist": ["SZA"],
                              "daily_listening_minutes": [60], "songs_per_day": [0], "playlists_count": [1],
                              "skip_rate_pct": [1.0], "discover_weekly_user": [True], "top_mood": ["Chill"],
                              "uses_offline_mode": [False], "podcasts_too": [False]})
        country = pd.DataFrame({"country": ["USA"], "iso3": ["USA"]})
        artist = pd.DataFrame({"top_artist": ["SZA"], "artist_country": ["USA"], "artist_type": ["Person"],
                               "artist_begin_year": [1989]})
        out = T.transform_listener(clean, country, artist, "2026-11-01")
        self.assertTrue(np.isnan(out.loc[0, "minutes_per_song"]))
        self.assertFalse(out.loc[0, "is_outlier_mps"])
        self.assertTrue(out.loc[0, "is_home_artist"])

    def test_genre_mapping(self):
        self.assertEqual(T.map_genre("contemporart R&B"), "R&B")
        self.assertEqual(T.map_genre("dance-pop"), "Pop")
        self.assertEqual(T.map_genre("Kpop"), "K-Pop")
        self.assertIsNone(T.map_genre("reggaeton", ""))
        self.assertIsNone(T.map_genre("reggaeton", None))

    def test_daypart_mapping(self):
        self.assertEqual([T.daypart_for(h) for h in (0, 4, 5, 10, 11, 14, 15, 18, 19, 23)],
                         ["dini hari", "dini hari", "pagi", "pagi", "siang", "siang", "sore", "sore", "malam", "malam"])

    def test_retry_backoff_and_exhaustion(self):
        calls, sleeps = {"n": 0}, []
        def flaky():
            calls["n"] += 1
            if calls["n"] < 3:
                raise ConnectionError("putus")
            return "ok"
        res, attempts = call_with_retry(flaky, attempts=3, base_delay=2, retry_on=(ConnectionError,), sleep=sleeps.append)
        self.assertEqual((res, attempts, sleeps), ("ok", 3, [2, 4]))       # exponential backoff
        with self.assertRaises(ConnectionError):
            call_with_retry(lambda: (_ for _ in ()).throw(ConnectionError("x")), attempts=2, base_delay=1,
                            retry_on=(ConnectionError,), sleep=lambda d: None)

    def test_halt_is_not_retried(self):
        n = {"c": 0}
        def boom():
            n["c"] += 1
            raise C.PipelineHalt("G1", "x", "y")
        with self.assertRaises(C.PipelineHalt):
            call_with_retry(boom, attempts=3, retry_on=(OSError,), sleep=lambda d: None)
        self.assertEqual(n["c"], 1)


if __name__ == "__main__":
    unittest.main()
