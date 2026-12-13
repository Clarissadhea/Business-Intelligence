"""DAG utama Resonara: sensor landing -> ingest Bronze -> Gate 1 -> staging -> transform Silver
(Gate 2) -> load DW (Gate 3) -> ML -> finalize. Dijalankan di Airflow (Docker Compose).

Setiap task berjalan di proses terpisah, sehingga data antar-task dibaca ulang dari Bronze/Silver
(bukan lewat XCom). Kegagalan data (PipelineHalt) tidak di-retry; kegagalan transien di-retry.
"""
import os
import re
from datetime import timedelta

import pendulum
from airflow import DAG
from airflow.exceptions import AirflowFailException
from airflow.operators.python import PythonOperator
from airflow.sensors.python import PythonSensor
from airflow.utils.trigger_rule import TriggerRule

from etl import config as C
from etl import load as L
from etl import pipeline as PL
from etl.runtime import make_audit, make_store, pg_connect

DAG_ID = "resonara_pipeline"


def _cfg(context):
    run_id = re.sub(r"[^A-Za-z0-9_.-]", "_", context["run_id"])
    return PL.RunConfig(run_id=run_id, landing_dir=os.environ["LANDING_DIR"], ingest_date=context["ds"],
                        snapshot_date=context["ds"], silver_format="parquet", retry_attempts=3,
                        retry_delay=2.0, dag_id=DAG_ID)


def _guard(fn):
    """PipelineHalt = masalah data, bukan gangguan sementara: gagalkan task tanpa retry Airflow."""
    def wrapper(**context):
        try:
            return fn(**context)
        except C.PipelineHalt as exc:
            raise AirflowFailException(str(exc))
    wrapper.__name__ = fn.__name__
    return wrapper


def on_failure(context):
    """Callback: tandai run FAILED di etl_audit.run_log (tidak boleh melempar error)."""
    try:
        cfg = _cfg(context)
        ti = context["ti"]
        make_audit().finish_run(cfg.run_id, "FAILED", f"{ti.task_id}: {context.get('exception')}")
    except Exception as exc:                       # noqa: BLE001
        print(f"callback gagal mencatat: {exc}")


def landing_ready():
    d = os.environ["LANDING_DIR"]
    return all(os.path.exists(os.path.join(d, s.filename)) for s in C.SOURCES.values())


def start_run(**context):
    cfg = _cfg(context)
    make_audit().start_run(cfg.run_id, DAG_ID, note=f"ingest_date={cfg.ingest_date}")


@_guard
def ingest_bronze(**context):
    cfg = _cfg(context)
    PL.run_ingestion(cfg, make_store(), make_audit())


@_guard
def gate1(**context):
    cfg = _cfg(context)
    PL.run_gate1(cfg, make_store(), make_audit())


@_guard
def stage(**context):
    cfg = _cfg(context)
    frames = PL.read_frames(cfg, make_store())
    conn = pg_connect()
    try:
        L.load_staging(conn, cfg, make_audit(), frames)
    finally:
        conn.close()


@_guard
def transform_silver(**context):
    cfg = _cfg(context)
    store = make_store()
    PL.run_transform(cfg, store, make_audit(), PL.read_frames(cfg, store))


@_guard
def load_dw(**context):
    cfg = _cfg(context)
    silver = PL.read_silver(cfg, make_store())
    conn = pg_connect()
    try:
        L.load_dw(conn, cfg, make_audit(), silver)
    finally:
        conn.close()


@_guard
def run_ml(**context):
    """Klasifikasi is_paid + klasterisasi dari data DW; hasil ditulis kembali ke dw.ml_*."""
    from ml.classification import run_classification      # impor di sini: parsing DAG tetap ringan
    from ml.anomaly import run_anomaly
    from ml.clustering import run_clustering
    from ml.features import load_from_dw
    from ml.regression import run_regression
    from ml.writer import write_results
    cfg = _cfg(context)
    audit, conn = make_audit(), pg_connect()
    try:
        with PL.step(audit, cfg.run_id, "ml", "dw.ml_model_run/ml_listener_output") as out:
            df = load_from_dw(conn, cfg.snapshot_date)
            conn.rollback()                      # tutup transaksi baca sebelum menulis
            cls = run_classification(df, n_perm=100, n_perm_rf=50)
            clu = run_clustering(df)
            reg = run_regression(df)          # regresi durasi: baseline -> sederhana -> multi-fitur -> boosting
            ano = run_anomaly(df)             # anomali: aturan rasio vs residual robust vs Isolation Forest
            write_results(conn, cfg.run_id, cls, clu, df, reg, ano)
            out["rows_out"] = len(df)
            print(cls["decision"]); print(clu["note"]); print(reg["decision"])
    finally:
        conn.close()


def finalize(**context):
    cfg = _cfg(context)
    me = context["ti"].task_id
    bad = [t.task_id for t in context["dag_run"].get_task_instances()
           if t.task_id != me and t.state in ("failed", "upstream_failed")]
    audit = make_audit()
    if bad:
        audit.finish_run(cfg.run_id, "FAILED", f"task gagal: {bad}")
        raise AirflowFailException(f"Run gagal pada: {bad}")
    audit.finish_run(cfg.run_id, "SUCCESS", "pipeline selesai")


default_args = {"owner": "resonara", "retries": 2, "retry_delay": timedelta(minutes=2),
                "retry_exponential_backoff": True, "on_failure_callback": on_failure}

with DAG(
    dag_id=DAG_ID,
    description="Landing -> Bronze -> Staging -> Silver -> Data Warehouse (Resonara Analytics)",
    start_date=pendulum.datetime(2026, 10, 1, tz="Asia/Jakarta"),
    schedule="0 2 1 1,4,7,10 *",      # triwulanan, tgl 1 pukul 02.00 WIB; juga bisa dipicu manual
    catchup=False, max_active_runs=1, default_args=default_args, tags=["resonara", "uas"],
) as dag:
    t_start = PythonOperator(task_id="start_run", python_callable=start_run)
    t_sense = PythonSensor(task_id="sense_landing", python_callable=landing_ready, poke_interval=30,
                           timeout=60 * 60, mode="reschedule")
    t_ingest = PythonOperator(task_id="ingest_bronze", python_callable=ingest_bronze)
    t_g1 = PythonOperator(task_id="gate1_extract", python_callable=gate1)
    t_stage = PythonOperator(task_id="load_staging", python_callable=stage)
    t_tr = PythonOperator(task_id="transform_silver", python_callable=transform_silver)
    t_load = PythonOperator(task_id="load_dw", python_callable=load_dw)
    t_ml = PythonOperator(task_id="run_ml", python_callable=run_ml)
    t_fin = PythonOperator(task_id="finalize", python_callable=finalize, trigger_rule=TriggerRule.ALL_DONE)

    t_start >> t_sense >> t_ingest >> t_g1 >> t_stage >> t_tr >> t_load >> t_ml >> t_fin
