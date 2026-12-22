"""Run with python -m recoverylab."""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from . import __version__
from .engine import backup, verify
from .policy import load_policy
from .postgres import ComposePostgres, LocalRecoveryPostgres, LabError
from .kubernetes import IMAGE, make_job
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
    command = commands.add_parser("kubernetes-job", help="Generate a disposable recovery Job manifest")
    command.add_argument("backup_id")
    command.add_argument("--name")
    command.add_argument("--image", default=IMAGE)
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    if args.postgres_adapter == "local-recovery" and args.command not in {"verify", "verify-s3"}:
        parser.error("local-recovery adapter only supports verify and verify-s3")
    adapter = (LocalRecoveryPostgres(args.timeout) if args.postgres_adapter == "local-recovery"
               else ComposePostgres(args.compose_file, args.timeout))
    try:
        if args.command == "kubernetes-job":
            print(json.dumps(make_job(args.backup_id, args.name, args.image), indent=2))
            return 0
        if args.command in {"storage-init", "upload", "catalog", "download", "verify-s3"}:
            store = S3Store.from_env()
            if args.command == "storage-init":
                result = store.initialize_local_bucket()
            elif args.command == "upload":
                result = store.upload(args.backup_dir)
            elif args.command == "catalog":
                entries = store.catalog()
                result = {"count": len(entries), "backups": entries}
            elif args.command == "download":
                result = {"backup_dir": str(store.download(args.backup_id, args.downloads_dir))}
            else:
                with tempfile.TemporaryDirectory(prefix="recoverylab-s3-") as temporary:
                    directory = store.download(args.backup_id, Path(temporary))
                    report, path = verify(adapter, directory, args.reports_dir)
                result = {"report_path": str(path), "storage": "s3", **report}
                print(json.dumps(result, indent=2))
                return 0 if report["status"] == "passed" else 1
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
