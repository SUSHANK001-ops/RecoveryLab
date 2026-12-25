"""Scale and recovery-objective experiments, restricted to disposable Compose data."""
from __future__ import annotations

import csv
import json
import math
import os
import statistics
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .engine import backup, verify, utc_now, write_json
from .policy import Check, Policy
from .postgres import ComposePostgres, LabError, SOURCE, SOURCE_DB

MIB = 1024 * 1024
PAYLOAD_BYTES = 1024
SIZES = (1, 10, 100, 1024)  # 1 MiB for CI; 1024 MiB is explicit opt-in.
PROJECT = "recoverylab-scale"


@contextmanager
def scale_lock():
    """Prevent overlapping CLI runs by this user on this workstation."""
    lock = Path(tempfile.gettempdir()) / "recoverylab-scale-benchmark.lock"
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise LabError(f"Scale benchmark already running or interrupted: {lock}. Inspect before removing stale lock.") from exc
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write(str(os.getpid()))
        yield
    finally:
        lock.unlink(missing_ok=True)


def validate_options(sizes, runs, rto, rpo, writes, interval):
    if not sizes or len(set(sizes)) != len(sizes) or any(type(s) is not int or s not in SIZES for s in sizes):
        raise LabError("Choose unique payload sizes from 1, 10, 100, 1024 MiB.")
    if type(runs) is not int or not 1 <= runs <= 10:
        raise LabError("Scale runs must be between 1 and 10 per size.")
    if any(type(x) not in (int, float) or not math.isfinite(x) or x <= 0 for x in (rto, rpo)):
        raise LabError("RTO and RPO targets must be finite positive seconds.")
    if type(writes) is not int or not 1 <= writes <= 20:
        raise LabError("Post-backup writes must be between 1 and 20.")
    if type(interval) not in (int, float) or not math.isfinite(interval) or not 0 <= interval <= 10:
        raise LabError("Write interval must be between 0 and 10 seconds.")


class ScalePostgres(ComposePostgres):
    def __init__(self, compose_file: Path, timeout: int = 900):
        if compose_file.name != "compose.scale.yaml":
            raise LabError("Scale experiments require compose.scale.yaml, not the standard lab.")
        super().__init__(compose_file, timeout)
        self.base = ["docker", "compose", "-p", PROJECT, "-f", str(compose_file.resolve())]

    def _sql(self, query: str) -> str:
        # All queries are fixed or interpolate bounded integer row counts.
        return self._run(SOURCE, [
            "psql", "-X", "-qAt", "-U", "postgres", "-d", SOURCE_DB,
            "-v", "ON_ERROR_STOP=1", "-c", query,
        ]).decode("utf-8").strip()

    def preflight(self):
        if self._sql("SELECT id FROM public.recoverylab_scale_marker") != "recoverylab-scale-v1":
            raise LabError("Dedicated scale marker missing; refuse to modify the source.")
        # Verify the recovery service is reachable before generating large data.
        self._run("recovery", ["pg_isready", "-U", "postgres", "-d", "postgres"])

    def seed(self, size_mib: int) -> dict:
        if type(size_mib) is not int or size_mib not in SIZES:
            raise LabError("Unsupported scale size.")
        self.preflight()
        rows = size_mib * MIB // PAYLOAD_BYTES
        # One transaction, no randomness or extension. 32 distinct MD5 chunks
        # per row create 1024 hex characters; MD5 here is fixture generation,
        # not the SHA-256 integrity contract. The target is logical payload,
        # not physical PostgreSQL storage or compressed archive size.
        self._sql(f"""
            BEGIN;
            TRUNCATE public.recoverylab_items, public.recoverylab_events RESTART IDENTITY;
            INSERT INTO public.recoverylab_items (id, payload)
            SELECT i, (
                SELECT string_agg(md5(i::text || ':' || j::text), '' ORDER BY j)
                FROM generate_series(1, 32) AS j
            ) FROM generate_series(1, {rows}) AS i;
            COMMIT;
        """)
        raw = self._sql("""
            SELECT json_build_object('rows', count(*),
              'logical_payload_bytes', coalesce(sum(octet_length(payload)), 0),
              'table_bytes', pg_total_relation_size('public.recoverylab_items'),
              'database_bytes', pg_database_size(current_database()))
            FROM public.recoverylab_items
        """)
        result = json.loads(raw)
        if result["rows"] != rows or result["logical_payload_bytes"] != size_mib * MIB:
            raise LabError("Generated dataset did not match the requested size.")
        return result

    def checkpoint(self) -> dict:
        # Server clock supplies both event and incident timestamps. INSERT
        # returns only after psql exits successfully (autocommit acknowledged).
        return json.loads(self._sql("""
            INSERT INTO public.recoverylab_events DEFAULT VALUES
            RETURNING json_build_object('id', id, 'recorded_at', recorded_at)
        """))

    def incident(self) -> dict:
        return json.loads(self._sql("""
            SELECT json_build_object('last_id', coalesce(max(id), 0),
                'recorded_at', clock_timestamp())
            FROM public.recoverylab_events
        """))


def timestamp(value: str) -> datetime:
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise LabError("Checkpoint timestamps must include a time zone.")
    return result.astimezone(timezone.utc)


def outcomes(report: dict, checkpoint: dict, incident: dict, wall: float, rto: float, rpo: float) -> dict:
    """Never mark RPO met if the archived data was not verified."""
    checks = {row["name"]: row for row in report.get("validation_results", [])}
    ledger = checks.get("event-ledger", {})
    actual = ledger.get("actual") or {}
    verified = (
        all(report.get(k) == "passed" for k in ("status", "archive_integrity", "data_integrity", "cleanup"))
        and ledger.get("status") == "passed" and actual.get("rows") == checkpoint["id"]
        and checks.get("payload", {}).get("status") == "passed"
    )
    if not verified:
        return {"recovery_verified": False, "rto_met": False, "rpo_met": False,
                "checkpoint_age_seconds": None, "missing_test_writes": None}
    age = (timestamp(incident["recorded_at"]) - timestamp(checkpoint["recorded_at"])).total_seconds()
    missing = incident["last_id"] - checkpoint["id"]
    if age < 0 or missing < 0:
        raise LabError("Invalid checkpoint/incident ordering; objective evidence is unreliable.")
    return {"recovery_verified": True, "rto_met": wall <= rto, "rpo_met": age <= rpo,
            "checkpoint_age_seconds": round(age, 4), "missing_test_writes": missing}


def _summary(rows: list[dict]) -> dict:
    result = {}
    for size in sorted({r["target_mib"] for r in rows}):
        selected = [r for r in rows if r["target_mib"] == size]
        good = [r for r in selected if r.get("recovery_verified")]
        stats = {}
        for field in ("backup_seconds", "restore_seconds", "verification_seconds", "recovery_wall_seconds",
                      "checkpoint_age_seconds", "missing_test_writes", "archive_bytes"):
            values = [r[field] for r in good if r.get(field) is not None]
            stats[field] = {"samples": len(values), "min": min(values) if values else None,
                            "median": statistics.median(values) if values else None,
                            "max": max(values) if values else None}
        result[str(size)] = {"attempted": len(selected), "verified": len(good),
                             "rto_met": sum(r.get("rto_met") is True for r in selected),
                             "rpo_met": sum(r.get("rpo_met") is True for r in selected),
                             "measurements": stats}
    return result


def write_comparison(path: Path, rows: list[dict]) -> None:
    fields = ("target_mib", "run", "stage", "backup_id", "archive_bytes", "backup_seconds",
              "restore_seconds", "verification_seconds", "recovery_wall_seconds",
              "checkpoint_age_seconds", "missing_test_writes", "recovery_verified",
              "rto_met", "rpo_met", "failure_stage", "error")
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="",
                                         dir=path.parent, delete=False) as handle:
            temp = Path(handle.name)
            writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def run_scale_benchmark(adapter, sizes, runs, rto, rpo, writes, interval, output_dir: Path):
    validate_options(sizes, runs, rto, rpo, writes, interval)
    benchmark_id = uuid.uuid4().hex
    root = output_dir / f"scale-{benchmark_id}"
    path = root / "summary.json"
    result = {"schema_version": 1, "benchmark_id": benchmark_id, "status": "failed",
              "started_at": utc_now(), "sizes_mib": list(sizes), "runs_per_size": runs,
              "rto_target_seconds": rto, "rpo_target_seconds": rpo,
              "post_backup_writes": writes, "write_interval_seconds": interval,
              "rto_scope": "local verification wall time through cleanup and report publication",
              "rpo_scope": "age of last verified ledger checkpoint at simulated incident",
              "datasets": [], "runs": [], "error": None}
    root.mkdir(parents=True, exist_ok=False)
    write_json(path, result)
    try:
        adapter.preflight()
        for size in sizes:
            print(f"Scale benchmark: generating {size} MiB logical payload", file=sys.stderr, flush=True)
            dataset = adapter.seed(size)
            result["datasets"].append({"target_mib": size, **dataset})
            for number in range(1, runs+1):
                row = {"target_mib": size, "run": number, "stage": "checkpoint"}
                result["runs"].append(row)
                try:
                    print(f"Scale benchmark: {size} MiB run {number}/{runs}", file=sys.stderr, flush=True)
                    checkpoint = adapter.checkpoint()
                    row["backup_checkpoint"] = checkpoint
                    policy = Policy((
                        Check("payload", "public", "recoverylab_items", ("id", "payload"), ("id",), dataset["rows"]),
                        Check("event-ledger", "public", "recoverylab_events", ("id", "recorded_at"), ("id",), checkpoint["id"]),
                    ))
                    row["stage"] = "backup"
                    directory = backup(adapter, root / "backups", policy)
                    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
                    row.update(backup_id=manifest["backup_id"], backup_seconds=manifest["backup_seconds"],
                               archive_bytes=manifest["archive_bytes"])
                    row["stage"] = "post-backup-writes"
                    for _ in range(writes):
                        if interval:
                            time.sleep(interval)
                        adapter.checkpoint()
                    incident = adapter.incident()
                    row["incident"] = incident
                    if incident["last_id"] != checkpoint["id"] + writes:
                        raise LabError("Unexpected concurrent writes; stop other scale workloads.")
                    row["stage"] = "verification"
                    start = time.perf_counter()
                    report, report_path = verify(adapter, directory, root / "reports")
                    wall = time.perf_counter() - start
                    row.update(report_path=str(report_path), report_status=report["status"],
                               restore_seconds=report["restore_seconds"], verification_seconds=report["verification_seconds"],
                               recovery_wall_seconds=round(wall, 4), failure_stage=report["failure_stage"],
                               error=report.get("error"))
                    row.update(outcomes(report, checkpoint, incident, wall, rto, rpo))
                    row["stage"] = "complete"
                except (LabError, OSError, ValueError, KeyError, TypeError) as exc:
                    row["error"] = str(exc)
                    raise
                finally:
                    write_json(path, result)
    except (LabError, OSError, ValueError, KeyError, TypeError) as exc:
        result["error"] = str(exc)
    except KeyboardInterrupt:
        result["error"] = "Interrupted; inspect the report and dedicated scale lab before retrying."
    result["summary_by_mib"] = _summary(result["runs"])
    if (result["error"] is None and len(result["runs"]) == len(sizes)*runs
            and all(r.get("recovery_verified") and r.get("rto_met") and r.get("rpo_met") for r in result["runs"])):
        result["status"] = "passed"
    result["completed_at"] = utc_now()
    write_json(path, result)
    write_comparison(root / "comparison.csv", result["runs"])
    return result, path
