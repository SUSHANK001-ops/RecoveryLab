"""Backup format and verification orchestration; independent of the CLI."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import Protocol

from .postgres import Fingerprint, LabError, RECOVERY, SOURCE, SOURCE_DB


class PostgresAdapter(Protocol):
    def dump(self, archive: Path) -> None: ...
    def create(self, database: str) -> None: ...
    def restore(self, database: str, archive: Path) -> None: ...
    def drop(self, database: str) -> None: ...
    def fingerprint(self, service: str, database: str) -> Fingerprint: ...


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # A temporary file in the same directory makes publication atomic.
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as handle:
        temp = Path(handle.name)
        try:
            json.dump(data, handle, indent=2, sort_keys=True)
            handle.write("\n")
        except BaseException:
            handle.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def backup(adapter: PostgresAdapter, root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    backup_id = uuid.uuid4().hex
    stage = Path(tempfile.mkdtemp(prefix=".partial-", dir=root))
    target = root / backup_id
    start = perf_counter()
    started_at = utc_now()
    try:
        before = adapter.fingerprint(SOURCE, SOURCE_DB)
        archive = stage / "database.dump"
        adapter.dump(archive)
        after = adapter.fingerprint(SOURCE, SOURCE_DB)
        if before != after:
            raise LabError("Lab dataset changed during backup; retry with a stable source.")
        size = archive.stat().st_size
        if size == 0:
            raise LabError("Backup archive is empty.")
        write_json(stage / "manifest.json", {
            "schema_version": 1,
            "backup_id": backup_id,
            "started_at": started_at,
            "completed_at": utc_now(),
            "archive_name": "database.dump",
            "archive_bytes": size,
            "archive_sha256": sha256_file(archive),
            "expected_fingerprint": asdict(before),
            "backup_seconds": round(perf_counter() - start, 4),
        })
        stage.rename(target)
        return target
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def _read_manifest(backup_dir: Path) -> tuple[dict, Fingerprint]:
    try:
        data = json.loads((backup_dir / "manifest.json").read_text(encoding="utf-8"))
        if data["schema_version"] != 1 or data["archive_name"] != "database.dump":
            raise ValueError("unsupported format")
        if not isinstance(data["backup_id"], str) or not re.fullmatch(
            r"[0-9a-f]{32}", data["backup_id"]
        ):
            raise ValueError("invalid backup ID")
        if type(data["archive_bytes"]) is not int or data["archive_bytes"] <= 0:
            raise ValueError("invalid archive size")
        if not re.fullmatch(r"[0-9a-f]{64}", data["archive_sha256"]):
            raise ValueError("invalid archive digest")
        fingerprint = Fingerprint(**data["expected_fingerprint"])
        if type(fingerprint.rows) is not int or fingerprint.rows < 0:
            raise ValueError("invalid row count")
        if not re.fullmatch(r"[0-9a-f]{64}", fingerprint.sha256):
            raise ValueError("invalid fingerprint")
    except (KeyError, TypeError, ValueError, OSError) as exc:
        raise LabError(f"Invalid backup manifest: {exc}") from exc
    return data, fingerprint


def verify(adapter: PostgresAdapter, backup_dir: Path, reports_dir: Path) -> tuple[dict, Path]:
    """Verify an existing backup without writing to or reading the source."""
    run_id = uuid.uuid4().hex
    report_path = reports_dir / f"{run_id}.json"
    report = {
        "schema_version": 1,
        "run_id": run_id,
        "backup_id": None,
        "started_at": utc_now(),
        "status": "failed",
        "archive_integrity": "not_checked",
        "data_integrity": "not_checked",
        "cleanup": "not_needed",
        "restore_seconds": None,
        "expected_fingerprint": None,
        "actual_fingerprint": None,
        "failure_stage": None,
        "error": None,
        "cleanup_error": None,
    }
    database = f"recoverylab_{run_id}"
    stage = "manifest"
    attempted_create = False
    start = perf_counter()
    try:
        manifest, expected = _read_manifest(backup_dir)
        report["backup_id"] = manifest["backup_id"]
        report["expected_fingerprint"] = asdict(expected)
        stage = "archive_integrity"
        archive = backup_dir / "database.dump"
        if archive.stat().st_size != manifest["archive_bytes"] or (
            sha256_file(archive) != manifest["archive_sha256"]
        ):
            report["archive_integrity"] = "failed"
            raise LabError("Archive size or SHA-256 does not match the manifest.")
        report["archive_integrity"] = "passed"
        stage = "create"
        attempted_create = True
        adapter.create(database)
        stage = "restore"
        restore_start = perf_counter()
        try:
            adapter.restore(database, archive)
        finally:
            report["restore_seconds"] = round(perf_counter() - restore_start, 4)
        stage = "data_integrity"
        actual = adapter.fingerprint(RECOVERY, database)
        report["actual_fingerprint"] = asdict(actual)
        if actual != expected:
            report["data_integrity"] = "failed"
            raise LabError("Restored dataset does not match the backup fingerprint.")
        report["data_integrity"] = "passed"
        report["status"] = "passed"
    except (LabError, OSError) as exc:
        if stage == "archive_integrity":
            report["archive_integrity"] = "failed"
        report["failure_stage"] = stage
        report["error"] = str(exc)
    finally:
        if attempted_create:
            try:
                adapter.drop(database)
                report["cleanup"] = "passed"
            except (LabError, OSError) as exc:
                report["cleanup"] = "failed"
                report["cleanup_error"] = str(exc)
                report["status"] = "failed"
                if report["failure_stage"] is None:
                    report["failure_stage"] = "cleanup"
                    report["error"] = "Recovery database cleanup failed."
        report["completed_at"] = utc_now()
        report["verification_seconds"] = round(perf_counter() - start, 4)
        write_json(report_path, report)
    return report, report_path
