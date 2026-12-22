"""Optional S3-compatible storage for trusted local lab backup artifacts."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from .engine import parse_manifest, sha256_file
from .postgres import LabError

MAX_MANIFEST_BYTES = 1024 * 1024
MAX_ARCHIVE_BYTES = 512 * 1024 * 1024
BACKUP_ID = re.compile(r"[0-9a-f]{32}")
BUCKET = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]")
PREFIX_SEGMENT = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,62}")


def _backup_id(value: str) -> str:
    if not isinstance(value, str) or not BACKUP_ID.fullmatch(value):
        raise LabError("Backup ID must contain exactly 32 lowercase hexadecimal characters.")
    return value


def _error_code(exc: Exception) -> str:
    response = getattr(exc, "response", {})
    if isinstance(response, dict):
        code = response.get("Error", {}).get("Code")
        if isinstance(code, str):
            return code
    return type(exc).__name__


def _is_loopback_endpoint(endpoint: str, *, allow_lab_http: bool = False) -> bool:
    try:
        url = urlsplit(endpoint)
        if (url.scheme not in ("http", "https") or not url.hostname or
                url.username or url.password or url.query or url.fragment or
                url.path not in ("", "/")):
            raise ValueError
        # Validate a supplied port rather than accepting a malformed authority.
        _ = url.port
    except ValueError as exc:
        raise LabError("S3 endpoint must be an HTTP(S) origin without credentials or a path.") from exc
    local = url.hostname in ("localhost", "127.0.0.1", "::1")
    if not local and url.scheme != "https":
        # Only the explicitly enabled, disposable in-cluster S3 lab may use
        # plaintext networking. Remote endpoints otherwise require HTTPS.
        if not (allow_lab_http and endpoint == "http://rustfs.recoverylab.svc.cluster.local:9000"):
            raise LabError("Non-loopback S3 endpoints require HTTPS.")
    return local


def _decode_manifest(raw: bytes) -> dict:
    if len(raw) > MAX_MANIFEST_BYTES:
        raise LabError("Manifest exceeds the 1 MiB lab limit.")
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError) as exc:
        raise LabError("Invalid JSON in backup manifest.") from exc
    manifest, _, _ = parse_manifest(value)
    if manifest["archive_bytes"] > MAX_ARCHIVE_BYTES:
        raise LabError("Archive exceeds the 512 MiB single-upload lab limit.")
    return manifest


class S3Store:
    def __init__(self, client, bucket: str, prefix: str = "backups", *, local: bool = False):
        if not isinstance(bucket, str) or not BUCKET.fullmatch(bucket) or ".." in bucket:
            raise LabError("Invalid S3 bucket name.")
        prefix = prefix.strip("/")
        if not prefix or any(not PREFIX_SEGMENT.fullmatch(part) or part in (".", "..")
                             for part in prefix.split("/")):
            raise LabError("Invalid S3 backup prefix.")
        self.client = client
        self.bucket = bucket
        self.prefix = prefix
        self.local = local

    @classmethod
    def from_env(cls) -> "S3Store":
        endpoint = os.getenv("RECOVERYLAB_S3_ENDPOINT", "http://127.0.0.1:9000")
        local = _is_loopback_endpoint(endpoint, allow_lab_http=os.getenv("RECOVERYLAB_K8S_LAB_HTTP") == "1")
        try:
            import boto3
            from botocore.config import Config
        except ImportError as exc:
            raise LabError('Install S3 support with python -m pip install ".[s3]".') from exc
        try:
            config = Config(
                connect_timeout=5, read_timeout=60,
                retries={"mode": "standard", "max_attempts": 3},
                s3={"addressing_style": "path"},
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            )
            client = boto3.client(
                "s3", endpoint_url=endpoint,
                region_name=os.getenv("AWS_DEFAULT_REGION", "us-east-1"),
                config=config,
            )
        except Exception as exc:
            raise LabError(f"Unable to initialize S3 client ({_error_code(exc)}).") from exc
        return cls(client, os.getenv("RECOVERYLAB_S3_BUCKET", "recoverylab"),
                   os.getenv("RECOVERYLAB_S3_PREFIX", "backups"), local=local)

    def _call(self, method: str, **kwargs):
        try:
            return getattr(self.client, method)(Bucket=self.bucket, **kwargs)
        except Exception as exc:
            code = _error_code(exc)
            if method == "put_object" and code in ("412", "PreconditionFailed", "409", "ConditionalRequestConflict"):
                raise LabError("Backup object already exists or had a concurrent write; no replacement performed.") from exc
            raise LabError(f"S3 {method} failed ({code}).") from exc

    def _key(self, backup_id: str, name: str) -> str:
        return f"{self.prefix}/{_backup_id(backup_id)}/{name}"

    def initialize_local_bucket(self) -> dict:
        if not self.local:
            raise LabError("Bucket creation is restricted to the local lab; use an existing remote bucket.")
        try:
            self.client.head_bucket(Bucket=self.bucket)
            return {"bucket": self.bucket, "status": "exists"}
        except Exception as exc:
            if _error_code(exc) not in ("404", "NoSuchBucket", "NotFound"):
                raise LabError(f"S3 head_bucket failed ({_error_code(exc)}).") from exc
        self._call("create_bucket")
        return {"bucket": self.bucket, "status": "created"}

    def upload(self, backup_dir: Path) -> dict:
        manifest_path = backup_dir / "manifest.json"
        with manifest_path.open("rb") as source:
            manifest_bytes = source.read(MAX_MANIFEST_BYTES + 1)
        manifest = _decode_manifest(manifest_bytes)
        backup_id = _backup_id(manifest["backup_id"])
        archive = backup_dir / "database.dump"
        if (archive.stat().st_size != manifest["archive_bytes"] or
                sha256_file(archive) != manifest["archive_sha256"]):
            raise LabError("Local archive size or SHA-256 does not match the manifest.")
        try:
            self.client.head_object(Bucket=self.bucket, Key=self._key(backup_id, "manifest.json"))
        except Exception as exc:
            if _error_code(exc) not in ("404", "NoSuchKey", "NotFound"):
                raise LabError(f"S3 head_object failed ({_error_code(exc)}).") from exc
        else:
            raise LabError("Backup manifest already exists; no replacement performed.")
        # Publish data first, then the manifest as the catalog's publication marker.
        # Both are conditional writes, so a duplicate ID cannot replace an object.
        with archive.open("rb") as body:
            self._call("put_object", Key=self._key(backup_id, "database.dump"),
                       Body=body, ContentLength=manifest["archive_bytes"],
                       ContentType="application/octet-stream", IfNoneMatch="*")
        self._call("put_object", Key=self._key(backup_id, "manifest.json"),
                   Body=manifest_bytes, ContentLength=len(manifest_bytes),
                   ContentType="application/json", IfNoneMatch="*")
        return {"backup_id": backup_id,
                "location": f"s3://{self.bucket}/{self.prefix}/{backup_id}/",
                "status": "published", "archive_bytes": manifest["archive_bytes"]}

    def _read_remote_manifest(self, backup_id: str) -> tuple[bytes, dict]:
        response = self._call("get_object", Key=self._key(backup_id, "manifest.json"))
        body = response["Body"]
        try:
            raw = body.read(MAX_MANIFEST_BYTES + 1)
        except Exception as exc:
            raise LabError(f"S3 manifest read failed ({_error_code(exc)}).") from exc
        finally:
            body.close()
        manifest = _decode_manifest(raw)
        if manifest["backup_id"] != backup_id:
            raise LabError("Remote manifest ID does not match the requested backup.")
        return raw, manifest

    def catalog(self) -> list[dict]:
        entries = []
        token = None
        seen_tokens = set()
        pattern = re.compile(re.escape(self.prefix) + r"/([0-9a-f]{32})/manifest\.json")
        while True:
            args = {"Prefix": self.prefix + "/"}
            if token is not None:
                args["ContinuationToken"] = token
            page = self._call("list_objects_v2", **args)
            for item in page.get("Contents", []):
                match = pattern.fullmatch(item["Key"])
                if not match:
                    continue
                _, manifest = self._read_remote_manifest(match.group(1))
                entries.append({
                    "backup_id": manifest["backup_id"],
                    "schema_version": manifest["schema_version"],
                    "archive_bytes": manifest["archive_bytes"],
                    "archive_sha256": manifest["archive_sha256"],
                    "completed_at": manifest.get("completed_at"),
                })
            if not page.get("IsTruncated", False):
                break
            token = page.get("NextContinuationToken")
            if not token or token in seen_tokens:
                raise LabError("S3 returned an invalid catalog continuation token.")
            seen_tokens.add(token)
        return sorted(entries, key=lambda item: (str(item["completed_at"] or ""), item["backup_id"]), reverse=True)

    def download(self, backup_id: str, root: Path) -> Path:
        _backup_id(backup_id)
        root.mkdir(parents=True, exist_ok=True)
        target = root / backup_id
        if target.exists() or target.is_symlink():
            raise LabError("Local backup directory already exists; choose a different download directory.")
        raw, manifest = self._read_remote_manifest(backup_id)
        stage = Path(tempfile.mkdtemp(prefix=".partial-", dir=root))
        try:
            response = self._call("get_object", Key=self._key(backup_id, "database.dump"))
            body = response["Body"]
            digest = hashlib.sha256()
            size = 0
            try:
                with (stage / "database.dump").open("wb") as output:
                    while chunk := body.read(1024 * 1024):
                        size += len(chunk)
                        if size > manifest["archive_bytes"]:
                            raise LabError("Downloaded archive exceeds its manifest size.")
                        digest.update(chunk)
                        output.write(chunk)
            except LabError:
                raise
            except Exception as exc:
                raise LabError(f"S3 archive read failed ({_error_code(exc)}).") from exc
            finally:
                body.close()
            if size != manifest["archive_bytes"] or digest.hexdigest() != manifest["archive_sha256"]:
                raise LabError("Downloaded archive size or SHA-256 does not match the manifest.")
            (stage / "manifest.json").write_bytes(raw)
            if target.exists() or target.is_symlink():
                raise LabError("Local backup directory appeared during download.")
            stage.rename(target)
            return target
        finally:
            if stage.exists():
                shutil.rmtree(stage)
