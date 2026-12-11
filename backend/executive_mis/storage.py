"""
MinIO (S3-compatible on port 9000) object storage service for `executive_mis`,
with path-style S3 addressing and a local-filesystem adapter for offline dev/tests.
"""
from __future__ import annotations

import datetime as dt
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from django.conf import settings

EXCEL_CONTENT_TYPES = {
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xlsm": "application/vnd.ms-excel.sheet.macroEnabled.12",
    ".xls": "application/vnd.ms-excel",
    ".csv": "text/csv",
}


@dataclass(frozen=True)
class StoredObjectRef:
    backend: str
    bucket: str
    object_key: str
    size: int


def guess_excel_content_type(filename: str) -> str:
    ext = os.path.splitext(filename or "")[1].lower()
    return EXCEL_CONTENT_TYPES.get(ext, "application/octet-stream")


def build_object_key(file_slot: str, safe_filename: str, is_generated: bool = False) -> str:
    prefix = str(getattr(settings, "MIS_MINIO_OBJECT_PREFIX", "daily-md-report")).strip("/")
    if is_generated:
        return f"{prefix}/generated/{safe_filename}"
    ym = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m")
    short_uid = uuid.uuid4().hex[:10]
    return f"{prefix}/inputs/{file_slot}/{ym}/{short_uid}_{safe_filename}"


class MisObjectStorage:
    """
    Unified storage wrapper supporting:
    - `MIS_STORAGE_BACKEND = "minio"`: boto3 S3 client against MinIO port 9000
      with path-style addressing (`http://127.0.0.1:9000/<bucket>/<key>`).
    - `MIS_STORAGE_BACKEND = "local"`: local directory fallback for unit tests / offline dev.
    """

    def __init__(self) -> None:
        self.backend = str(getattr(settings, "MIS_STORAGE_BACKEND", "minio")).strip().lower()
        self.bucket = str(getattr(settings, "MIS_MINIO_BUCKET_NAME", "executive-mis")).strip()
        self.endpoint_url = str(
            getattr(settings, "MIS_MINIO_ENDPOINT_URL", "http://127.0.0.1:9000")
        ).strip()
        self.access_key = str(getattr(settings, "MIS_MINIO_ACCESS_KEY", "minioadmin"))
        self.secret_key = str(getattr(settings, "MIS_MINIO_SECRET_KEY", "minioadmin"))
        self.region = str(getattr(settings, "MIS_MINIO_REGION", "us-east-1"))
        self.use_ssl = bool(getattr(settings, "MIS_MINIO_SECURE", False))
        self.local_root = Path(
            getattr(settings, "MIS_LOCAL_STORAGE_DIR", Path(settings.BASE_DIR) / "local_minio_fallback")
        )
        self._s3_client = None
        self._bucket_verified = False

    def _get_s3_client(self):
        if self._s3_client is None:
            import boto3
            from botocore.config import Config

            self._s3_client = boto3.client(
                "s3",
                endpoint_url=self.endpoint_url,
                aws_access_key_id=self.access_key,
                aws_secret_access_key=self.secret_key,
                region_name=self.region,
                use_ssl=self.use_ssl,
                config=Config(
                    signature_version="s3v4",
                    s3={"addressing_style": "path"},
                    connect_timeout=5,
                    read_timeout=30,
                    retries={"max_attempts": 2},
                ),
            )
        return self._s3_client

    def _ensure_minio_bucket(self, target_bucket: str) -> None:
        if self._bucket_verified and target_bucket == self.bucket:
            return
        client = self._get_s3_client()
        from botocore.exceptions import ClientError

        try:
            client.head_bucket(Bucket=target_bucket)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in ("404", "NoSuchBucket", "NotFound"):
                client.create_bucket(Bucket=target_bucket)
            else:
                raise
        if target_bucket == self.bucket:
            self._bucket_verified = True

    def put_bytes(
        self,
        object_key: str,
        raw_bytes: bytes,
        content_type: str = "application/octet-stream",
        bucket: Optional[str] = None,
    ) -> StoredObjectRef:
        target_bucket = bucket or self.bucket
        if self.backend == "local":
            dest = (self.local_root / target_bucket / object_key).resolve()
            root_resolved = (self.local_root / target_bucket).resolve()
            if not str(dest).startswith(str(root_resolved)):
                raise ValueError("Invalid local storage object key")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw_bytes)
            return StoredObjectRef(
                backend="local",
                bucket=target_bucket,
                object_key=object_key,
                size=len(raw_bytes),
            )

        self._ensure_minio_bucket(target_bucket)
        client = self._get_s3_client()
        client.put_object(
            Bucket=target_bucket,
            Key=object_key,
            Body=raw_bytes,
            ContentType=content_type,
        )
        return StoredObjectRef(
            backend="minio",
            bucket=target_bucket,
            object_key=object_key,
            size=len(raw_bytes),
        )

    def get_bytes(
        self,
        object_key: str,
        bucket: Optional[str] = None,
        backend_override: Optional[str] = None,
    ) -> bytes:
        target_bucket = bucket or self.bucket
        eff_backend = (backend_override or self.backend).lower()
        if eff_backend == "local":
            target = (self.local_root / target_bucket / object_key).resolve()
            root_resolved = (self.local_root / target_bucket).resolve()
            if not str(target).startswith(str(root_resolved)) or not target.is_file():
                raise FileNotFoundError(f"Stored file not found: {object_key}")
            return target.read_bytes()

        client = self._get_s3_client()
        resp = client.get_object(Bucket=target_bucket, Key=object_key)
        return resp["Body"].read()


_storage_singleton: Optional[MisObjectStorage] = None


def get_mis_storage() -> MisObjectStorage:
    global _storage_singleton
    current_backend = str(getattr(settings, "MIS_STORAGE_BACKEND", "minio")).strip().lower()
    if _storage_singleton is None or _storage_singleton.backend != current_backend:
        _storage_singleton = MisObjectStorage()
    return _storage_singleton
