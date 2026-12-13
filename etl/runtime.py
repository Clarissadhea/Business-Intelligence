"""Pembuat objek runtime dari variabel lingkungan (dipakai DAG Airflow di dalam Docker).
Membutuhkan PostgreSQL dan MinIO yang berjalan."""
import os

from .audit import PostgresAuditSink
from .storage import MinioObjectStore


def pg_connect(dbname=None):
    import psycopg2
    return psycopg2.connect(host=os.environ["DW_HOST"], port=int(os.environ.get("DW_PORT", "5432")),
                            dbname=dbname or os.environ["DW_DB"], user=os.environ["DW_USER"],
                            password=os.environ["DW_PASSWORD"])


def make_store():
    return MinioObjectStore(os.environ["MINIO_ENDPOINT"], os.environ["MINIO_ACCESS_KEY"],
                            os.environ["MINIO_SECRET_KEY"], secure=False)


def make_audit():
    """Koneksi khusus audit agar catatan kegagalan tidak ikut ter-rollback bersama load DW."""
    return PostgresAuditSink(pg_connect())
