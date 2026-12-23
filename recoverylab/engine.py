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

from .policy import Check, Policy, parse_policy
from .postgres import Fingerprint, LabError, RECOVERY, SOURCE, SOURCE_DB


class PostgresAdapter(Protocol):
    def dump(self, archive: Path) -> None: ...
    def create(self, database: str) -> None: ...
    def restore(self, database: str, archive: Path) -> None: ...
    def drop(self, database: str) -> None: ...
    def fingerprint(self, service: str, database: str) -> Fingerprint: ...
    def fingerprint_check(self, service: str, database: str, check: Check) -> Fingerprint: ...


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


def _capture_policy(
    adapter: PostgresAdapter, service: str, database: str, policy: Policy
) -> dict[str, Fingerprint]:
    fingerprints = {}
    for check in policy.checks:
        result = adapter.fingerprint_check(service, database, check)
        if result.rows < check.min_rows:
            raise LabError(f"Check '{check.name}' has {result.rows} rows; minimum is {check.min_rows}.")
        fingerprints[check.name] = result
    return fingerprints


def backup(adapter: PostgresAdapter, root: Path, policy: Policy | None = None) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    backup_id = uuid.uuid4().hex
    stage = Path(tempfile.mkdtemp(prefix=".partial-", dir=root))
    target = root / backup_id
    start = perf_counter()
    started_at = utc_now()
    try:
        before = (
            _capture_policy(adapter, SOURCE, SOURCE_DB, policy)
            if policy is not None else adapter.fingerprint(SOURCE, SOURCE_DB)
        )
        archive = stage / "database.dump"
        adapter.dump(archive)
        after = (
            _capture_policy(adapter, SOURCE, SOURCE_DB, policy)
            if policy is not None else adapter.fingerprint(SOURCE, SOURCE_DB)
        )
        if before != after:
            raise LabError("Lab dataset changed during backup; retry with a stable source.")
        size = archive.stat().st_size
        if size == 0:
            raise LabError("Backup archive is empty.")
        manifest = {
            "schema_version": 2 if policy is not None else 1,
            "backup_id": backup_id,
            "started_at": started_at,
            "completed_at": utc_now(),
            "archive_name": "database.dump",
            "archive_bytes": size,
            "archive_sha256": sha256_file(archive),
            "backup_seconds": round(perf_counter() - start, 4),
        }
        if policy is None:
            manifest["expected_fingerprint"] = asdict(before)
        else:
            manifest["validation_policy"] = policy.to_dict()
            manifest["expected_checks"] = {
                name: asdict(fingerprint) for name, fingerprint in before.items()
            }
        write_json(stage / "manifest.json", manifest)
        stage.rename(target)
        return target
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def _parse_fingerprint(data: object) -> Fingerprint:
    if not isinstance(data, dict) or set(data) != {"rows", "sha256"}:
        raise ValueError("invalid fingerprint fields")
    fingerprint = Fingerprint(**data)
    if type(fingerprint.rows) is not int or fingerprint.rows < 0:
        raise ValueError("invalid row count")
    if not isinstance(fingerprint.sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", fingerprint.sha256):
        raise ValueError("invalid fingerprint")
    return fingerprint


def parse_manifest(data: object) -> tuple[dict, Fingerprint | dict[str, Fingerprint], Policy | None]:
    """Validate a parsed manifest, for both local and object storage callers."""
    try:
        if type(data["schema_version"]) is not int or data["schema_version"] not in (1, 2) or data["archive_name"] != "database.dump":
            raise ValueError("unsupported format")
        if not isinstance(data["backup_id"], str) or not re.fullmatch(
            r"[0-9a-f]{32}", data["backup_id"]
        ):
            raise ValueError("invalid backup ID")
        if type(data["archive_bytes"]) is not int or data["archive_bytes"] <= 0:
            raise ValueError("invalid archive size")
        if not re.fullmatch(r"[0-9a-f]{64}", data["archive_sha256"]):
            raise ValueError("invalid archive digest")
        if data["schema_version"] == 1:
            if "validation_policy" in data or "expected_checks" in data:
                raise ValueError("policy fields require manifest schema version 2")
            return data, _parse_fingerprint(data["expected_fingerprint"]), None

        policy = parse_policy(data["validation_policy"])
        raw = data["expected_checks"]
        if not isinstance(raw, dict) or set(raw) != {c.name for c in policy.checks}:
            raise ValueError("expected checks must match the policy exactly")
        fingerprints = {name: _parse_fingerprint(fp) for name, fp in raw.items()}
        for check in policy.checks:
            if fingerprints[check.name].rows < check.min_rows:
                raise ValueError(f"expected row count is below minimum for '{check.name}'")
        return data, fingerprints, policy
    except (KeyError, TypeError, ValueError, OSError) as exc:
        raise LabError(f"Invalid backup manifest: {exc}") from exc


def _read_manifest(backup_dir: Path) -> tuple[dict, Fingerprint | dict[str, Fingerprint], Policy | None]:
    try:
        data = json.loads((backup_dir / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise LabError(f"Invalid backup manifest: {exc}") from exc
    return parse_manifest(data)


def verify(adapter: PostgresAdapter, backup_dir: Path, reports_dir: Path, *, lab_fault: str | None = None) -> tuple[dict, Path]:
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
    if lab_fault is not None:
        report["lab_fault"] = lab_fault
    database = f"recoverylab_{run_id}"
    stage = "manifest"
    attempted_create = False
    start = perf_counter()
    try:
        manifest, expected, policy = _read_manifest(backup_dir)
        report["backup_id"] = manifest["backup_id"]
        if policy is None:
            report["expected_fingerprint"] = asdict(expected)
        else:
            report["schema_version"] = 2
            report["validation_results"] = [
                {"name": check.name, "min_rows": check.min_rows,
                 "expected": asdict(expected[check.name]), "actual": None,
                 "status": "not_checked", "error": None}
                for check in policy.checks
            ]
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
        if policy is None:
            actual = adapter.fingerprint(RECOVERY, database)
            report["actual_fingerprint"] = asdict(actual)
            if actual != expected:
                report["data_integrity"] = "failed"
                raise LabError("Restored dataset does not match the backup fingerprint.")
        else:
            failed = []
            for check, result in zip(policy.checks, report["validation_results"], strict=True):
                try:
                    actual = adapter.fingerprint_check(RECOVERY, database, check)
                    result["actual"] = asdict(actual)
                    if actual.rows < check.min_rows or actual != expected[check.name]:
                        raise LabError("Restored row count or fingerprint differs from policy expectations.")
                    result["status"] = "passed"
                except (LabError, OSError) as exc:
                    result["status"] = "failed"
                    result["error"] = str(exc)
                    failed.append(check.name)
            if failed:
                raise LabError("Validation checks failed: " + ", ".join(failed))
        report["data_integrity"] = "passed"
        report["status"] = "passed"
    except (LabError, OSError) as exc:
        if stage == "archive_integrity":
            report["archive_integrity"] = "failed"
        if stage == "data_integrity":
            report["data_integrity"] = "failed"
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
