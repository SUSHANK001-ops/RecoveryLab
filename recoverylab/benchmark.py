"""Sequential, bounded recovery benchmarks for the dedicated local kind cluster."""
from __future__ import annotations

import json
import math
import statistics
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from .engine import utc_now, write_json
from .kubernetes import BACKUP_ID, NAMESPACE, make_job
from .postgres import LabError

CONTEXT = "kind-recoverylab"


@dataclass(frozen=True)
class Scenario:
    name: str
    backup_id: str
    expected_stage: str | None = None
    lab_fault: str | None = None


def plan(backup_id: str, runs: int, fault_drills: bool) -> list[Scenario]:
    if not BACKUP_ID.fullmatch(backup_id):
        raise LabError("Backup ID must contain exactly 32 lowercase hexadecimal characters.")
    if type(runs) is not int or not 1 <= runs <= 20:
        raise LabError("Benchmark runs must be between 1 and 20.")
    cases = [Scenario(f"baseline-{i:02d}", backup_id) for i in range(1, runs + 1)]
    if fault_drills:
        cases.extend([
            Scenario("missing-object", uuid.uuid4().hex, "storage_download"),
            Scenario("missing-archive", backup_id, "archive_integrity", "missing-archive"),
            Scenario("same-size-corruption", backup_id, "archive_integrity", "same-size-corruption"),
            Scenario("fingerprint-mismatch", backup_id, "data_integrity", "fingerprint-mismatch"),
            Scenario("recovery-check", backup_id),
        ])
    return cases


def _duration(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def matches(case: Scenario, condition: str, report: dict) -> bool:
    """A failed Job alone is not proof the injected fault was detected."""
    if (report.get("backup_id") != case.backup_id
            or report.get("lab_fault") != case.lab_fault
            or not isinstance(report.get("run_id"), str)
            or not BACKUP_ID.fullmatch(report["run_id"])
            or report.get("failure_stage") != case.expected_stage
            or report.get("storage") != "s3"):
        return False
    if case.expected_stage is None:
        return (
            condition == "Complete" and report.get("status") == "passed"
            and all(report.get(field) == "passed" for field in ("archive_integrity", "data_integrity", "cleanup"))
            and _duration(report.get("restore_seconds")) and _duration(report.get("verification_seconds"))
        )
    if condition != "Failed" or report.get("status") != "failed":
        return False
    if case.expected_stage == "storage_download":
        error = report.get("error")
        return (
            isinstance(error, str) and any(code in error for code in ("(NoSuchKey)", "(NotFound)", "(404)"))
            and report.get("archive_integrity") == report.get("data_integrity") == "not_checked"
            and report.get("cleanup") == "not_needed"
            and report.get("restore_seconds") is None and report.get("verification_seconds") is None
        )
    if case.expected_stage == "archive_integrity":
        return (
            report.get("archive_integrity") == "failed" and report.get("data_integrity") == "not_checked"
            and report.get("cleanup") == "not_needed" and report.get("restore_seconds") is None
            and _duration(report.get("verification_seconds"))
        )
    return (
        case.expected_stage == "data_integrity"
        and report.get("archive_integrity") == "passed" and report.get("data_integrity") == "failed"
        and report.get("cleanup") == "passed"
        and _duration(report.get("restore_seconds")) and _duration(report.get("verification_seconds"))
    )


class Kubectl:
    """No implicit current context or arbitrary cluster option is supported."""
    def run(self, *args: str, payload: dict | None = None) -> str:
        try:
            result = subprocess.run(
                ["kubectl", "--context", CONTEXT, "-n", NAMESPACE, *args],
                input=json.dumps(payload) if payload is not None else None,
                capture_output=True, text=True, encoding="utf-8", timeout=30, check=False,
            )
        except FileNotFoundError as exc:
            raise LabError("kubectl is not installed or not on PATH.") from exc
        except subprocess.TimeoutExpired as exc:
            raise LabError(f"kubectl {args[0]} timed out.") from exc
        except OSError as exc:
            raise LabError(f"Unable to execute kubectl: {exc}") from exc
        if result.returncode != 0:
            raise LabError(f"kubectl {args[0]} failed: {result.stderr.strip()[:1200]}")
        return result.stdout

    def get_json(self, *args: str) -> dict:
        try:
            value = json.loads(self.run(*args))
        except ValueError as exc:
            raise LabError("kubectl did not return valid JSON.") from exc
        if not isinstance(value, dict):
            raise LabError("Unexpected Kubernetes JSON response.")
        return value

    def preflight(self) -> None:
        cfg = self.get_json("config", "view", "--minify", "-o", "json")
        try:
            contexts = cfg["contexts"]
            clusters = cfg["clusters"]
            context = contexts[0]
            cluster = clusters[0]
            endpoint = urlsplit(cluster["cluster"]["server"])
            valid = (
                len(contexts) == len(clusters) == 1
                and context["name"] == CONTEXT and context["context"]["cluster"] == CONTEXT
                and cluster["name"] == CONTEXT and endpoint.scheme == "https"
                and endpoint.hostname in {"127.0.0.1", "localhost", "::1"}
            )
        except (TypeError, ValueError, KeyError, IndexError) as exc:
            raise LabError("Unable to validate the dedicated kind context.") from exc
        if not valid:
            raise LabError("Benchmark is restricted to the local kind-recoverylab API endpoint.")
        pvc = self.get_json("get", "pvc", "recoverylab-reports", "-o", "json")
        if pvc.get("status", {}).get("phase") != "Bound":
            raise LabError("Deploy the monitoring report PVC and wait for Bound before benchmarking.")

    def execute(self, case: Scenario, job_name: str, timeout: int) -> tuple[str, dict, float]:
        job = make_job(case.backup_id, job_name, persist_reports=True, lab_fault=case.lab_fault)
        start = time.perf_counter()
        self.run("create", "-f", "-", payload=job)
        deadline = start + timeout
        while True:
            obj = self.get_json("get", "job", job_name, "-o", "json")
            for item in obj.get("status", {}).get("conditions", []):
                if item.get("status") == "True" and item.get("type") in {"Complete", "Failed"}:
                    elapsed = round(time.perf_counter() - start, 4)
                    report = self.get_json("logs", f"job/{job_name}", "-c", "verifier")
                    return item["type"], report, elapsed
            if time.perf_counter() >= deadline:
                raise LabError(f"Job {job_name} did not reach a terminal condition within {timeout}s; inspect it before retrying.")
            time.sleep(1)


def _statistics(values: list[float]) -> dict:
    if not values:
        return {"samples": 0, "min": None, "median": None, "max": None, "p95_nearest_rank": None}
    ordered = sorted(values)
    return {
        "samples": len(ordered), "min": ordered[0],
        "median": round(statistics.median(ordered), 4), "max": ordered[-1],
        # Do not present a percentile from a handful of runs as robust evidence.
        "p95_nearest_rank": ordered[math.ceil(0.95 * len(ordered)) - 1] if len(ordered) >= 20 else None,
    }


def run_benchmark(backup_id: str, runs: int, fault_drills: bool, output_dir: Path,
                  timeout: int, *, client: Kubectl | None = None) -> tuple[dict, Path]:
    cases = plan(backup_id, runs, fault_drills)
    if type(timeout) is not int or not 10 <= timeout <= 900:
        raise LabError("Job timeout must be between 10 and 900 seconds.")
    client = client or Kubectl()
    benchmark_id = uuid.uuid4().hex
    path = output_dir / f"{benchmark_id}.json"
    result = {
        "schema_version": 1, "benchmark_id": benchmark_id, "backup_id": backup_id,
        "context": CONTEXT, "started_at": utc_now(), "status": "failed",
        "runs_requested": runs, "fault_drills": fault_drills, "error": None, "scenarios": [],
    }
    # Publish a separate aggregate, never inside the monitored report PVC.
    # Each result is retained even if a later Job cannot complete.
    try:
        client.preflight()
        for case in cases:
            job_name = f"recoverylab-bench-{benchmark_id[:8]}-{case.name}"
            print(f"RecoveryLab benchmark: {case.name} ({job_name})", file=sys.stderr, flush=True)
            try:
                condition, report, wall = client.execute(case, job_name, timeout)
            except (LabError, OSError) as exc:
                result["scenarios"].append({
                    "scenario": case.name, "job": job_name, "expected_stage": case.expected_stage,
                    "lab_fault": case.lab_fault, "matched_expectation": False,
                    "error": str(exc), "job_condition": None,
                })
                raise
            matched = matches(case, condition, report)
            result["scenarios"].append({
                "scenario": case.name, "job": job_name, "backup_id": case.backup_id,
                "run_id": report.get("run_id"), "expected_stage": case.expected_stage,
                "observed_stage": report.get("failure_stage"), "lab_fault": case.lab_fault,
                "job_condition": condition, "report_status": report.get("status"),
                "archive_integrity": report.get("archive_integrity"), "data_integrity": report.get("data_integrity"),
                "cleanup": report.get("cleanup"), "matched_expectation": matched,
                "restore_seconds": report.get("restore_seconds"), "verification_seconds": report.get("verification_seconds"),
                "job_wall_seconds": wall, "error": report.get("error"),
            })
    except (LabError, OSError) as exc:
        result["error"] = str(exc)
    except KeyboardInterrupt:
        result["error"] = "Benchmark interrupted; inspect the last submitted Job before retrying."
    rows = result["scenarios"]
    baseline = [r for r in rows if r["scenario"].startswith("baseline-") and r["matched_expectation"]]
    drills = [r for r in rows if r["expected_stage"] is not None and r["matched_expectation"]]
    control = next((r for r in rows if r["scenario"] == "recovery-check"), None)
    result["summary"] = {
        "baseline_verified": len(baseline), "baseline_requested": runs,
        "faults_detected": len(drills), "faults_requested": 4 if fault_drills else 0,
        "final_recovery_passed": bool(control and control["matched_expectation"]) if fault_drills else None,
        "baseline_latency_seconds": {
            field: _statistics([r[field] for r in baseline])
            for field in ("restore_seconds", "verification_seconds", "job_wall_seconds")
        },
    }
    if len(rows) == len(cases) and all(r["matched_expectation"] for r in rows) and result["error"] is None:
        result["status"] = "passed"
    result["completed_at"] = utc_now()
    write_json(path, result)
    return result, path
