"""Abstraksi object storage: LocalObjectStore (uji/lokal) dan MinioObjectStore (Docker)."""
import io
import json
import shutil
from pathlib import Path


class LocalObjectStore:
    """Meniru bucket/key pada folder lokal. Metadata disimpan di berkas sampingan .meta.json."""

    def __init__(self, root):
        self.root = Path(root)

    def _p(self, bucket, key):
        return self.root / bucket / key

    def put_file(self, bucket, key, path, metadata=None):
        dst = self._p(bucket, key)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dst)
        self._write_meta(dst, metadata)

    def put_bytes(self, bucket, key, data, metadata=None):
        dst = self._p(bucket, key)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        self._write_meta(dst, metadata)

    @staticmethod
    def _write_meta(dst, metadata):
        if metadata:
            Path(str(dst) + ".meta.json").write_text(json.dumps(metadata), encoding="utf-8")

    def get_bytes(self, bucket, key):
        return self._p(bucket, key).read_bytes()

    def get_metadata(self, bucket, key):
        p = self._p(bucket, key)
        if not p.exists():
            return None
        m = Path(str(p) + ".meta.json")
        return json.loads(m.read_text(encoding="utf-8")) if m.exists() else {}

    def exists(self, bucket, key):
        return self._p(bucket, key).exists()


class MinioObjectStore:
    """Adapter MinIO/S3 (dipakai saat berjalan di Docker)."""

    def __init__(self, endpoint, access_key, secret_key, secure=False):
        from minio import Minio
        self.client = Minio(endpoint, access_key=access_key, secret_key=secret_key, secure=secure)

    def put_file(self, bucket, key, path, metadata=None):
        self.client.fput_object(bucket, key, str(path), metadata=metadata)

    def put_bytes(self, bucket, key, data, metadata=None):
        self.client.put_object(bucket, key, io.BytesIO(data), len(data), metadata=metadata)

    def get_bytes(self, bucket, key):
        resp = self.client.get_object(bucket, key)
        try:
            return resp.read()
        finally:
            resp.close()
            resp.release_conn()

    def get_metadata(self, bucket, key):
        from minio.error import S3Error
        try:
            st = self.client.stat_object(bucket, key)
        except S3Error as exc:
            if exc.code in ("NoSuchKey", "NoSuchObject"):
                return None
            raise
        # kunci metadata dapat berawalan x-amz-meta-; normalkan
        return {str(k).lower().replace("x-amz-meta-", ""): v for k, v in (st.metadata or {}).items()}

    def exists(self, bucket, key):
        return self.get_metadata(bucket, key) is not None
