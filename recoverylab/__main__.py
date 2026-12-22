"""Run with python -m recoverylab."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .engine import backup, verify
from .policy import load_policy
from .postgres import ComposePostgres, LabError


def main() -> int:
    parser = argparse.ArgumentParser(prog="recoverylab", description="PostgreSQL recovery verification lab")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--compose-file", type=Path, default=Path("compose.yaml"))
    parser.add_argument("--timeout", type=int, default=120, help="Per-command timeout in seconds")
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
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    adapter = ComposePostgres(args.compose_file, args.timeout)
    try:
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
