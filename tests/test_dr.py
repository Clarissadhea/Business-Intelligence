"""Uji logika skrip backup/restore dengan pemanggilan Docker TIRUAN.
Yang diuji: urutan perintah, manifest/checksum, verifikasi, retensi, penolakan tanpa konfirmasi.
Yang TIDAK diuji: perintah Docker/pg_dump/pg_restore/mc sungguhan (uji lewat demo DR di Docker)."""
import argparse
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from scripts import dr

PG = dr.PG_CONTAINER


class Fake:
    def __init__(self, backup_dir):
        self.calls, self.backup_dir = [], backup_dir
        self.counts, self.toc = "4002,4000,20,10", "1; 0 0 TABLE dw dim_listener\n2; 0 0 TABLE dw fact_listener_behavior"
        self.fail = set()            # kunci: "pg_dump", "minio", "pg_restore"
        self.counts_after = None     # bila diisi, jumlah baris setelah restore berbeda

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        ok = lambda out="": subprocess.CompletedProcess(cmd, 0, out, "")
        bad = lambda: subprocess.CompletedProcess(cmd, 1, "", "error simulasi")
        if "pg_dump" in cmd:
            if "pg_dump" in self.fail:
                return bad()
            (self.backup_dir / cmd[-1].split("/")[-1]).write_bytes(b"DUMP-ISI")
            return ok()
        if "pg_restore" in cmd and "-l" in cmd:
            return ok(self.toc)
        if "pg_restore" in cmd:
            if self.counts_after:
                self.counts = self.counts_after
            return bad() if "pg_restore" in self.fail else ok()
        if "psql" in cmd:
            return ok(self.counts + "\n")
        if "minio-init" in cmd:
            return bad() if "minio" in self.fail else ok()
        return ok()

    def labels(self):
        out = []
        for c in self.calls:
            if "pg_dump" in c: out.append("pg_dump")
            elif "pg_restore" in c and "-l" in c: out.append("toc")
            elif "pg_restore" in c: out.append("pg_restore")
            elif "minio-init" in c: out.append("minio")
            elif "stop" in c: out.append("stop")
            elif "start" in c: out.append("start")
            elif "psql" in c: out.append("count")
        return out


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "backup").mkdir()
        (self.tmp / ".env").write_text("POSTGRES_USER=u1\nPOSTGRES_DB=d1\n# komentar\n", encoding="utf-8")
        self.old_root, self.old_run = dr.ROOT, dr.run
        dr.ROOT = self.tmp
        self.fake = Fake(self.tmp / "backup")
        dr.run = self.fake

    def tearDown(self):
        dr.ROOT, dr.run = self.old_root, self.old_run
        shutil.rmtree(self.tmp, ignore_errors=True)

    def bargs(self, **kw):
        return argparse.Namespace(**{"retention_days": 30, "no_minio": False, **kw})

    def rargs(self, **kw):
        return argparse.Namespace(**{"latest": True, "stamp": None, "yes": True, "no_minio": False, **kw})


class BackupTests(Base):
    def test_backup_success_writes_manifest_with_checksum_and_counts(self):
        self.assertEqual(dr.cmd_backup(self.bargs()), 0)
        self.assertEqual(self.fake.labels(), ["pg_dump", "toc", "minio", "count"])
        m = json.loads(next((self.tmp / "backup").glob("manifest_*.json")).read_text())
        self.assertEqual(m["sha256"], dr.sha256(self.tmp / "backup" / m["dump"]))
        self.assertEqual(m["counts"]["fact_listener_behavior"], 4000)
        self.assertTrue(m["minio_copied"])
        self.assertIn("BACKUP OK", (self.tmp / "backup" / "backup_log.txt").read_text())

    def test_pg_dump_uses_env_user_and_custom_format(self):
        dr.cmd_backup(self.bargs())
        cmd = next(c for c in self.fake.calls if "pg_dump" in c)
        self.assertIn("u1", cmd); self.assertIn("d1", cmd); self.assertIn("-Fc", cmd)

    def test_pg_dump_failure_stops_before_minio_and_writes_no_manifest(self):
        self.fake.fail.add("pg_dump")
        self.assertEqual(dr.cmd_backup(self.bargs()), 1)
        self.assertNotIn("minio", self.fake.labels())
        self.assertFalse(list((self.tmp / "backup").glob("manifest_*.json")))
        self.assertIn("BACKUP GAGAL", (self.tmp / "backup" / "backup_log.txt").read_text())

    def test_empty_dump_toc_is_rejected(self):
        self.fake.toc = "; hanya komentar"
        self.assertEqual(dr.cmd_backup(self.bargs()), 1)
        self.assertFalse(list((self.tmp / "backup").glob("manifest_*.json")))

    def test_minio_failure_is_reported_but_database_backup_kept(self):
        self.fake.fail.add("minio")
        self.assertEqual(dr.cmd_backup(self.bargs()), 3)
        m = json.loads(next((self.tmp / "backup").glob("manifest_*.json")).read_text())
        self.assertFalse(m["minio_copied"])

    def test_retention_removes_only_old_files(self):
        b = self.tmp / "backup"
        old, new = b / "resonara_20260101_000000.dump", b / "resonara_20261114_000000.dump"
        old_m = b / "manifest_20260101_000000.json"
        old.write_bytes(b"x"); new.write_bytes(b"x"); old_m.write_text("{}")
        (b / "minio" / "20260101_000000" / "bronze").mkdir(parents=True)
        t = (datetime.now() - timedelta(days=40)).timestamp()
        for p in (old, old_m, b / "minio" / "20260101_000000"):
            os.utime(p, (t, t))
        removed = dr.apply_retention(b, 30)
        self.assertEqual(sorted(removed), sorted([old.name, old_m.name, "20260101_000000"]))
        self.assertTrue(new.exists()); self.assertFalse(old.exists())


class RestoreTests(Base):
    def make_backup(self):
        dr.cmd_backup(self.bargs())
        self.fake.calls.clear()

    def test_restore_refuses_without_confirmation(self):
        self.make_backup()
        self.assertEqual(dr.cmd_restore(self.rargs(yes=False), ask=lambda _: "tidak"), 2)
        self.assertEqual(self.fake.calls, [])        # tidak ada perintah yang dijalankan

    def test_restore_order_stops_airflow_before_and_starts_after(self):
        self.make_backup()
        self.assertEqual(dr.cmd_restore(self.rargs()), 0)
        l = self.fake.labels()
        self.assertEqual(l, ["stop", "pg_restore", "minio", "start", "count"])
        self.assertIn("RESTORE OK", (self.tmp / "backup" / "backup_log.txt").read_text())
        cmd = next(c for c in self.fake.calls if "pg_restore" in c and "-l" not in c)
        self.assertIn("--clean", cmd); self.assertIn("--if-exists", cmd)

    def test_restore_count_mismatch_is_reported_as_failure(self):
        self.make_backup()
        self.fake.counts_after = "4002,3999,20,10"
        self.assertEqual(dr.cmd_restore(self.rargs()), 1)
        self.assertIn("RESTORE GAGAL verifikasi", (self.tmp / "backup" / "backup_log.txt").read_text())

    def test_corrupted_dump_detected_by_checksum_before_any_change(self):
        self.make_backup()
        (next((self.tmp / "backup").glob("resonara_*.dump"))).write_bytes(b"RUSAK")
        self.assertEqual(dr.cmd_restore(self.rargs()), 1)
        self.assertEqual(self.fake.calls, [])

    def test_latest_picks_newest_manifest(self):
        b = self.tmp / "backup"
        for s in ("20261101_010000", "20261115_010000", "20261108_010000"):
            (b / f"manifest_{s}.json").write_text("{}")
        self.assertEqual(dr.find_manifest(b).name, "manifest_20261115_010000.json")
        self.assertIsNone(dr.find_manifest(b, "19990101_000000"))

    def test_restore_without_any_backup_fails_cleanly(self):
        self.assertEqual(dr.cmd_restore(self.rargs()), 1)

    def test_env_parsing_ignores_comments(self):
        self.assertEqual(dr.load_env(self.tmp / ".env"), {"POSTGRES_USER": "u1", "POSTGRES_DB": "d1"})


if __name__ == "__main__":
    unittest.main()
