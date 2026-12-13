"""Pencatatan audit: run_log, load_log, ingestion_log, dq_result, quarantine, lineage.

InMemoryAuditSink  : untuk uji dan eksekusi lokal (dapat diekspor ke JSON).
PostgresAuditSink  : menulis ke schema etl_audit (dipakai saat berjalan di Docker).
Kedua kelas memiliki antarmuka yang sama sehingga pipeline tidak bergantung pada database.
"""
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone


def now():
    return datetime.now(timezone.utc)


@dataclass
class RuleResult:
    gate: str
    rule_id: str
    desc: str
    rows_checked: int
    rows_failed: int
    action: str                 # HALT | QUARANTINE | WARN
    passed: bool
    threshold: float = None
    detail: str = ""


class InMemoryAuditSink:
    def __init__(self):
        self.runs, self.steps, self.ingestions = {}, [], []
        self.dq, self.quarantine, self.lineage = [], [], []

    def start_run(self, run_id, dag_id, note=None):
        self.runs[run_id] = {"run_id": run_id, "dag_id": dag_id, "started_at": now().isoformat(),
                             "finished_at": None, "status": "RUNNING", "note": note}

    def finish_run(self, run_id, status, note=None):
        self.runs[run_id].update(status=status, finished_at=now().isoformat(), note=note)

    def log_step(self, run_id, step, object_name, rows_in, rows_out, rows_rejected, status,
                 attempt, started_at, finished_at, error_message=None):
        self.steps.append(dict(run_id=run_id, step=step, object_name=object_name, rows_in=rows_in,
                               rows_out=rows_out, rows_rejected=rows_rejected, status=status,
                               attempt=attempt, started_at=started_at.isoformat(),
                               finished_at=finished_at.isoformat(), error_message=error_message))

    def log_ingestion(self, run_id, rec):
        self.ingestions.append({"run_id": run_id, **rec})

    def log_dq(self, run_id, r: RuleResult):
        self.dq.append({"run_id": run_id, **asdict(r)})

    def log_quarantine(self, run_id, source_name, rows):
        for r in rows:
            self.quarantine.append({"run_id": run_id, "source_name": source_name, **r})

    def log_lineage(self, run_id, from_layer, from_object, to_layer, to_object, transform=None):
        self.lineage.append(dict(run_id=run_id, from_layer=from_layer, from_object=from_object,
                                 to_layer=to_layer, to_object=to_object, transform=transform))

    def to_json(self):
        return json.dumps({"runs": list(self.runs.values()), "steps": self.steps,
                           "ingestions": self.ingestions, "dq": self.dq,
                           "quarantine_count": len(self.quarantine), "lineage": self.lineage},
                          indent=2, default=str, ensure_ascii=False)


class PostgresAuditSink:
    """Setiap pemanggilan di-commit sendiri agar catatan kegagalan tidak ikut ter-rollback
    bersama transaksi load data warehouse (gunakan koneksi terpisah dari koneksi load)."""

    def __init__(self, conn):
        self.conn = conn

    def _exec(self, sql, params):
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
        self.conn.commit()

    def start_run(self, run_id, dag_id, note=None):
        self._exec("INSERT INTO etl_audit.run_log (run_id, dag_id, note) VALUES (%s,%s,%s) "
                   "ON CONFLICT (run_id) DO NOTHING", (run_id, dag_id, note))

    def finish_run(self, run_id, status, note=None):
        self._exec("UPDATE etl_audit.run_log SET status=%s, finished_at=now(), note=%s "
                   "WHERE run_id=%s", (status, note, run_id))

    def log_step(self, run_id, step, object_name, rows_in, rows_out, rows_rejected, status,
                 attempt, started_at, finished_at, error_message=None):
        self._exec("INSERT INTO etl_audit.load_log (run_id, step, object_name, rows_in, rows_out, "
                   "rows_rejected, status, attempt, started_at, finished_at, error_message) "
                   "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                   (run_id, step, object_name, rows_in, rows_out, rows_rejected, status, attempt,
                    started_at, finished_at, error_message))

    def log_ingestion(self, run_id, rec):
        self._exec("INSERT INTO etl_audit.ingestion_log (run_id, source_name, source_url, license, "
                   "is_synthetic, landing_file, bronze_key, sha256, size_bytes, row_count) "
                   "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                   (run_id, rec["source_name"], rec.get("source_url"), rec.get("license"),
                    rec.get("is_synthetic", False), rec["landing_file"], rec["bronze_key"],
                    rec["sha256"], rec["size_bytes"], rec.get("row_count")))

    def log_dq(self, run_id, r: RuleResult):
        self._exec("INSERT INTO etl_audit.dq_result (run_id, gate, rule_id, rule_desc, rows_checked, "
                   "rows_failed, threshold, action, passed) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                   (run_id, r.gate, r.rule_id, r.desc, r.rows_checked, r.rows_failed, r.threshold,
                    r.action, r.passed))

    def log_quarantine(self, run_id, source_name, rows):
        from psycopg2.extras import Json
        for r in rows:
            self._exec("INSERT INTO etl_audit.quarantine (run_id, source_name, row_ref, rule_id, "
                       "reason, payload) VALUES (%s,%s,%s,%s,%s,%s)",
                       (run_id, source_name, r.get("row_ref"), r["rule_id"], r["reason"],
                        Json(r["payload"])))

    def log_lineage(self, run_id, from_layer, from_object, to_layer, to_object, transform=None):
        self._exec("INSERT INTO etl_audit.lineage_edge (run_id, from_layer, from_object, to_layer, "
                   "to_object, transform) VALUES (%s,%s,%s,%s,%s,%s)",
                   (run_id, from_layer, from_object, to_layer, to_object, transform))
