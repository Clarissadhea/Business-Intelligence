"""Backup dan restore (Disaster Recovery) untuk Resonara Analytics.

  python scripts/dr.py backup [--retention-days 30] [--no-minio]
  python scripts/dr.py restore --latest|--stamp YYYYMMDD_HHMMSS [--yes] [--no-minio]
  python scripts/dr.py status

Yang dicadangkan : database PostgreSQL `resonara` (pg_dump -Fc) dan bucket MinIO bronze + silver.
Lokasi           : folder backup/ (dump di backup/, MinIO di backup/minio/<stamp>/).
Retensi          : 30 hari (default). Manifest memuat checksum dan jumlah baris untuk verifikasi restore.
Semua perintah memakai daftar argumen (tanpa shell) sehingga aman dari masalah tanda kutip.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PG_CONTAINER = os.environ.get("PG_CONTAINER", "resonara_postgres")
COUNT_SQL = ("SELECT (SELECT COUNT(*) FROM dw.dim_listener), (SELECT COUNT(*) FROM dw.fact_listener_behavior), "
             "(SELECT COUNT(*) FROM dw.fact_country_indicator), (SELECT COUNT(*) FROM dw.fact_time_of_day_benchmark)")
COUNT_KEYS = ("dim_listener", "fact_listener_behavior", "fact_country_indicator", "fact_time_of_day_benchmark")


def run(cmd, **kw):
    """Satu-satunya titik pemanggilan proses (mudah diganti pada uji)."""
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(ROOT), **kw)


def load_env(path=None):
    env = {}
    p = Path(path or ROOT / ".env")
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def log(backup_dir, msg):
    backup_dir.mkdir(parents=True, exist_ok=True)
    line = f"{datetime.now().isoformat(timespec='seconds')} {msg}"
    with open(backup_dir / "backup_log.txt", "a", encoding="utf-8") as f:
        f.write(line + "\n")
    print(line)


def row_counts(user, db):
    """Jumlah baris tabel DW; None bila schema/tabel tidak dapat dibaca."""
    r = run(["docker", "exec", PG_CONTAINER, "psql", "-At", "-F", ",", "-U", user, "-d", db, "-c", COUNT_SQL])
    if r.returncode != 0:
        return None
    try:
        return dict(zip(COUNT_KEYS, (int(x) for x in r.stdout.strip().split(","))))
    except ValueError:
        return None


def sha256(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(chunk), b""):
            h.update(b)
    return h.hexdigest()


def minio_cmd(backup_dir, shell_cmd):
    """Jalankan mc di dalam image layanan minio-init (env kredensial dan jaringan ikut terpakai)."""
    return ["docker", "compose", "run", "--rm", "--no-deps", "-v", f"{Path(backup_dir).resolve()}:/backup",
            "--entrypoint", "/bin/sh", "minio-init", "-c", shell_cmd]


MC_ALIAS = "mc alias set local http://minio:9000 $MINIO_ROOT_USER $MINIO_ROOT_PASSWORD > /dev/null"


def apply_retention(backup_dir, days, now=None):
    """Hapus dump, manifest, dan salinan MinIO yang lebih tua dari `days` hari. Return daftar yang dihapus."""
    cutoff = (now or datetime.now()) - timedelta(days=days)
    removed = []
    targets = list(backup_dir.glob("resonara_*.dump")) + list(backup_dir.glob("manifest_*.json"))
    mdir = backup_dir / "minio"
    if mdir.exists():
        targets += [d for d in mdir.iterdir() if d.is_dir()]
    for t in targets:
        if datetime.fromtimestamp(t.stat().st_mtime) < cutoff:
            shutil.rmtree(t) if t.is_dir() else t.unlink()
            removed.append(t.name)
    return removed


def cmd_backup(a):
    env, bdir = load_env(), ROOT / "backup"
    user, db = env.get("POSTGRES_USER", "resonara_admin"), env.get("POSTGRES_DB", "resonara")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dump = f"resonara_{stamp}.dump"
    t0 = time.time()

    r = run(["docker", "exec", PG_CONTAINER, "pg_dump", "-U", user, "-d", db, "-Fc", "-f", f"/backup/{dump}"])
    if r.returncode != 0:
        log(bdir, f"BACKUP GAGAL pg_dump: {r.stderr.strip()[-300:]}")
        return 1
    chk = run(["docker", "exec", PG_CONTAINER, "pg_restore", "-l", f"/backup/{dump}"])
    entries = [l for l in chk.stdout.splitlines() if l and not l.startswith(";")]
    path = bdir / dump
    if chk.returncode != 0 or not entries or not path.exists() or path.stat().st_size == 0:
        log(bdir, f"BACKUP GAGAL verifikasi dump {dump} (entri={len(entries)})")
        return 1

    minio_ok = None
    if not a.no_minio:
        cmd = (f"{MC_ALIAS} && mc mirror --overwrite local/bronze /backup/minio/{stamp}/bronze && "
               f"mc mirror --overwrite local/silver /backup/minio/{stamp}/silver")
        m = run(minio_cmd(bdir, cmd))
        minio_ok = m.returncode == 0
        if not minio_ok:
            log(bdir, f"PERINGATAN salinan MinIO gagal: {m.stderr.strip()[-300:]}")

    manifest = {"stamp": stamp, "dump": dump, "size_bytes": path.stat().st_size, "sha256": sha256(path),
                "toc_entries": len(entries), "counts": row_counts(user, db), "minio_copied": minio_ok,
                "created_at": datetime.now().isoformat(timespec="seconds")}
    (bdir / f"manifest_{stamp}.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    removed = apply_retention(bdir, a.retention_days)
    log(bdir, f"BACKUP OK {dump} ({manifest['size_bytes']} byte, {manifest['toc_entries']} entri, "
              f"minio={minio_ok}, {time.time() - t0:.1f} dtk, retensi menghapus {len(removed)} berkas)")
    return 0 if minio_ok in (True, None) else 3


def find_manifest(bdir, stamp=None):
    if stamp:
        p = bdir / f"manifest_{stamp}.json"
        return p if p.exists() else None
    ms = sorted(bdir.glob("manifest_*.json"))
    return ms[-1] if ms else None


def cmd_restore(a, ask=input):
    env, bdir = load_env(), ROOT / "backup"
    user, db = env.get("POSTGRES_USER", "resonara_admin"), env.get("POSTGRES_DB", "resonara")
    mp = find_manifest(bdir, None if a.latest else a.stamp)
    if not mp:
        log(bdir, "RESTORE GAGAL: manifest backup tidak ditemukan")
        return 1
    mf = json.loads(mp.read_text(encoding="utf-8"))
    dump = bdir / mf["dump"]
    if not dump.exists() or sha256(dump) != mf["sha256"]:
        log(bdir, f"RESTORE GAGAL: dump {mf['dump']} hilang atau checksum tidak cocok (rusak)")
        return 1
    if not a.yes:
        print(f"Restore akan MENGGANTI isi database '{db}' dengan backup {mf['stamp']}.")
        if ask("Ketik YA untuk melanjutkan: ").strip() != "YA":
            print("Dibatalkan.")
            return 2
    t0 = time.time()
    run(["docker", "compose", "stop", "airflow-scheduler", "airflow-webserver"])   # cegah penulisan saat restore
    r = run(["docker", "exec", PG_CONTAINER, "pg_restore", "-U", user, "-d", db, "--clean", "--if-exists",
             "--no-owner", f"/backup/{mf['dump']}"])
    if r.returncode != 0:
        print("pg_restore melaporkan peringatan/kesalahan (diperiksa lewat verifikasi jumlah baris):")
        print(r.stderr.strip()[-600:])
    if not a.no_minio and mf.get("minio_copied"):
        cmd = (f"{MC_ALIAS} && mc mb --ignore-existing local/bronze local/silver && "
               f"mc mirror --overwrite /backup/minio/{mf['stamp']}/bronze local/bronze && "
               f"mc mirror --overwrite /backup/minio/{mf['stamp']}/silver local/silver")
        m = run(minio_cmd(bdir, cmd))
        if m.returncode != 0:
            log(bdir, f"PERINGATAN restore MinIO gagal: {m.stderr.strip()[-300:]}")
    run(["docker", "compose", "start", "airflow-scheduler", "airflow-webserver"])

    now_counts, want = row_counts(user, db), mf.get("counts")
    elapsed = time.time() - t0
    if now_counts is None or (want and now_counts != want):
        log(bdir, f"RESTORE GAGAL verifikasi: sekarang={now_counts} backup={want} ({elapsed:.1f} dtk)")
        return 1
    log(bdir, f"RESTORE OK dari {mf['stamp']} - jumlah baris cocok {now_counts} - waktu pemulihan (RTO terukur) {elapsed:.1f} dtk")
    return 0


def cmd_status(a):
    bdir = ROOT / "backup"
    ms = sorted(bdir.glob("manifest_*.json"))
    if not ms:
        print("Belum ada backup.")
        return 0
    for p in ms:
        m = json.loads(p.read_text(encoding="utf-8"))
        print(f"{m['stamp']}  {m['size_bytes']:>9} byte  minio={m['minio_copied']}  counts={m['counts']}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backup"); b.add_argument("--retention-days", type=int, default=30); b.add_argument("--no-minio", action="store_true")
    r = sub.add_parser("restore"); g = r.add_mutually_exclusive_group(required=True)
    g.add_argument("--latest", action="store_true"); g.add_argument("--stamp")
    r.add_argument("--yes", action="store_true"); r.add_argument("--no-minio", action="store_true")
    sub.add_parser("status")
    a = ap.parse_args(argv)
    return {"backup": cmd_backup, "restore": cmd_restore, "status": cmd_status}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
