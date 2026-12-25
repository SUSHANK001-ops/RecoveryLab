"""Run with python -m recoverylab."""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import uuid
from pathlib import Path

from . import __version__
from .engine import backup, verify, utc_now, write_json
from .policy import load_policy
from .postgres import ComposePostgres, LocalRecoveryPostgres, LabError
from .kubernetes import IMAGE, BACKUP_ID, make_job
from .metrics import make_server, render_metrics
from .faults import LAB_FAULTS, inject_download_fault
from .benchmark import run_benchmark
from .scale import ScalePostgres, run_scale_benchmark, scale_lock
from .storage import S3Store


def main() -> int:
    parser = argparse.ArgumentParser(prog="recoverylab", description="PostgreSQL recovery verification lab")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--compose-file", type=Path, default=Path("compose.yaml"))
    parser.add_argument("--timeout", type=int, default=120, help="Per-command timeout in seconds")
    parser.add_argument("--postgres-adapter", choices=["compose", "local-recovery"], default="compose")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("backup", "run"):
        command = commands.add_parser(name)
        command.add_argument("--backups-dir", type=Path, default=Path("backups"))
        command.add_argument("--policy", type=Path, help="JSON validation policy (optional)")
        if name == "run":
            command.add_argument("--reports-dir", type=Path, default=Path("reports"))
    command = commands.add_parser("verify")
    command.add_argument("backup_dir", type=Path)
    command.add_argument("--reports-dir", type=Path, default=Path("reports"))
    commands.add_parser("storage-init", help="Create the demo bucket on a local endpoint")
    command = commands.add_parser("upload", help="Publish a local backup to configured object storage")
    command.add_argument("backup_dir", type=Path)
    commands.add_parser("catalog", help="List published manifests in object storage")
    command = commands.add_parser("download", help="Fetch and validate a backup from object storage")
    command.add_argument("backup_id")
    command.add_argument("--downloads-dir", type=Path, default=Path("downloads"))
    command = commands.add_parser("verify-s3", help="Download and verify an object-storage backup")
    command.add_argument("backup_id")
    command.add_argument("--reports-dir", type=Path, default=Path("reports"))
    command.add_argument("--lab-fault", choices=LAB_FAULTS, help="Inject a fault into the private lab download only")
    command = commands.add_parser("kubernetes-job", help="Generate a disposable recovery Job manifest")
    command.add_argument("backup_id")
    command.add_argument("--name")
    command.add_argument("--image", default=IMAGE)
    command.add_argument("--persist-reports", action="store_true", help="Write reports to the monitoring PVC")
    command.add_argument("--lab-fault", choices=LAB_FAULTS)
    command = commands.add_parser("kubernetes-benchmark", help="Run sequential recovery benchmarks in the local kind lab")
    command.add_argument("backup_id")
    command.add_argument("--runs", type=int, default=5, help="Number of baseline runs (1-20)")
    command.add_argument("--fault-drills", action="store_true", help="Run four failure drills and a final recovery")
    command.add_argument("--job-timeout", type=int, default=660)
    command.add_argument("--output-dir", type=Path, default=Path("benchmarks"))
    command = commands.add_parser("scale-benchmark", help="Test logical dataset sizes and lab RTO/RPO in dedicated Compose project")
    command.add_argument("--sizes-mib", nargs="+", type=int, default=[10, 100], choices=[1, 10, 100, 1024])
    command.add_argument("--runs", type=int, default=3)
    command.add_argument("--rto-seconds", type=float, required=True)
    command.add_argument("--rpo-seconds", type=float, required=True)
    command.add_argument("--writes", type=int, default=3, help="Number of committed events after each backup")
    command.add_argument("--write-interval", type=float, default=1, help="Seconds between post-backup writes")
    command.add_argument("--output-dir", type=Path, default=Path("benchmarks"))
    command.add_argument("--scale-compose-file", type=Path, default=Path("compose.scale.yaml"))
    command.add_argument("--scale-timeout", type=int, default=900, help="Per-command timeout (seconds)")
    command = commands.add_parser("metrics", help="Render Prometheus metrics from local reports")
    command.add_argument("--reports-dir", type=Path, default=Path("reports"))
    command = commands.add_parser("serve-metrics", help="Serve Prometheus metrics over HTTP")
    command.add_argument("--reports-dir", type=Path, default=Path("reports"))
    command.add_argument("--listen", default="127.0.0.1", choices=["127.0.0.1", "0.0.0.0"])
    command.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    if args.postgres_adapter == "local-recovery" and args.command not in {"verify", "verify-s3"}:
        parser.error("local-recovery adapter only supports verify and verify-s3")
    adapter = (LocalRecoveryPostgres(args.timeout) if args.postgres_adapter == "local-recovery"
               else ComposePostgres(args.compose_file, args.timeout))
    try:
        if args.command == "kubernetes-job":
            print(json.dumps(make_job(args.backup_id, args.name, args.image,
                                     persist_reports=args.persist_reports, lab_fault=args.lab_fault), indent=2))
            return 0
        if args.command == "kubernetes-benchmark":
            summary, path = run_benchmark(args.backup_id, args.runs, args.fault_drills,
                                          args.output_dir, args.job_timeout)
            print(json.dumps({"benchmark_path": str(path), **summary}, indent=2))
            return 0 if summary["status"] == "passed" else 1
        if args.command == "scale-benchmark":
            if args.scale_timeout <= 0:
                parser.error("--scale-timeout must be positive")
            with scale_lock():
                summary, path = run_scale_benchmark(
                    ScalePostgres(args.scale_compose_file, args.scale_timeout),
                    args.sizes_mib, args.runs, args.rto_seconds, args.rpo_seconds,
                    args.writes, args.write_interval, args.output_dir,
                )
            print(json.dumps({"benchmark_path": str(path), **summary}, indent=2))
            return 0 if summary["status"] == "passed" else 1
        if args.command == "metrics":
            print(render_metrics(args.reports_dir), end="")
            return 0
        if args.command == "serve-metrics":
            if not 1 <= args.port <= 65535:
                parser.error("--port must be between 1 and 65535")
            with make_server(args.reports_dir, args.listen, args.port) as server:
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
            return 0
        if args.command == "verify-s3":
            started_at = utc_now()
            with tempfile.TemporaryDirectory(prefix="recoverylab-s3-") as temporary:
                try:
                    store = S3Store.from_env()
                    # Fault drills are restricted to the local lab. The object
                    # store is read-only on this path; only a private download
                    # can be modified after its digest has been checked.
                    internal_lab = (
                        os.getenv("RECOVERYLAB_K8S_LAB_HTTP") == "1"
                        and os.getenv("RECOVERYLAB_S3_ENDPOINT") == "http://rustfs.recoverylab.svc.cluster.local:9000"
                    )
                    if args.lab_fault and not (store.local or internal_lab):
                        raise LabError("Fault drills require the local RecoveryLab object store.")
                    directory = store.download(args.backup_id, Path(temporary))
                except (LabError, OSError) as exc:
                    run_id = uuid.uuid4().hex
                    path = args.reports_dir / f"{run_id}.json"
                    report = {
                        "schema_version": 1, "run_id": run_id, "storage": "s3",
                        "backup_id": args.backup_id if BACKUP_ID.fullmatch(args.backup_id) else None,
                        "started_at": started_at, "completed_at": utc_now(), "status": "failed",
                        "archive_integrity": "not_checked", "data_integrity": "not_checked",
                        "cleanup": "not_needed", "restore_seconds": None, "verification_seconds": None,
                        "expected_fingerprint": None, "actual_fingerprint": None,
                        "failure_stage": "storage_download", "error": str(exc), "cleanup_error": None,
                    }
                    if args.lab_fault:
                        report["lab_fault"] = args.lab_fault
                    write_json(path, report)
                else:
                    if args.lab_fault:
                        inject_download_fault(directory, Path(temporary), args.lab_fault)
                    report, path = verify(adapter, directory, args.reports_dir, lab_fault=args.lab_fault)
            print(json.dumps({"report_path": str(path), "storage": "s3", **report}, indent=2))
            return 0 if report["status"] == "passed" else 1
        if args.command in {"storage-init", "upload", "catalog", "download"}:
            store = S3Store.from_env()
            if args.command == "storage-init":
                result = store.initialize_local_bucket()
            elif args.command == "upload":
                result = store.upload(args.backup_dir)
            elif args.command == "catalog":
                entries = store.catalog()
                result = {"count": len(entries), "backups": entries}
            else:
                result = {"backup_dir": str(store.download(args.backup_id, args.downloads_dir))}
            print(json.dumps(result, indent=2))
            return 0
        if args.command == "verify":
            location = args.backup_dir
        else:
            policy = None
            if args.policy is not None:
                try:
                    policy = load_policy(args.policy)
                except (ValueError, OSError) as exc:
                    raise LabError(f"Invalid validation policy: {exc}") from exc
            location = backup(adapter, args.backups_dir, policy)
        if args.command == "backup":
            print(json.dumps({"backup_dir": str(location)}, indent=2))
            return 0
        report, path = verify(adapter, location, args.reports_dir)
        print(json.dumps({"backup_dir": str(location), "report_path": str(path), **report}, indent=2))
        return 0 if report["status"] == "passed" else 1
    except (LabError, OSError) as exc:
        print(f"recoverylab: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
