"""Prometheus exposition for completed RecoveryLab report files.

No database or storage credentials are needed at scrape time. Report counts are
gauges, not counters: deleting files changes the observed history.
"""
from __future__ import annotations

import json
import math
import re
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .postgres import LabError

RUN_FILE = re.compile(r"([0-9a-f]{32})\.json")
MAX_REPORT_BYTES = 1024 * 1024
STATUSES = {"passed", "failed"}
CHECK_STATUSES = {"passed", "failed", "not_checked", "not_needed"}


def _duration(value: object) -> float | None:
    if value is None:
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("invalid duration")
    return float(value)


def _read(path: Path, run_id: str) -> dict:
    if path.is_symlink() or not path.is_file():
        raise ValueError("not a regular report file")
    with path.open("rb") as handle:
        raw = handle.read(MAX_REPORT_BYTES + 1)
    if len(raw) > MAX_REPORT_BYTES:
        raise ValueError("report exceeds size limit")
    report = json.loads(raw)
    if not isinstance(report, dict) or type(report.get("schema_version")) is not int:
        raise ValueError("invalid report")
    if (report["schema_version"] not in (1, 2) or report.get("run_id") != run_id
            or report.get("status") not in STATUSES):
        raise ValueError("invalid report metadata")
    completed = datetime.fromisoformat(report["completed_at"])
    if completed.tzinfo is None or completed.utcoffset() is None:
        raise ValueError("completion requires a timezone")
    timestamp = completed.timestamp()
    if not math.isfinite(timestamp) or timestamp <= 0:
        raise ValueError("invalid completion time")
    for check in ("archive_integrity", "data_integrity", "cleanup"):
        if report[check] not in CHECK_STATUSES:
            raise ValueError("invalid integrity result")
    if report["status"] == "passed" and any(
        report[key] != "passed" for key in ("archive_integrity", "data_integrity", "cleanup")
    ):
        raise ValueError("inconsistent successful report")
    report["_completed_timestamp"] = timestamp
    for name in ("restore_seconds", "verification_seconds"):
        report[name] = _duration(report[name])
    return report


def render_metrics(directory: Path) -> str:
    """Summarize valid, atomically published reports without exporting IDs or errors."""
    reports = []
    invalid = 0
    try:
        for path in directory.iterdir():
            match = RUN_FILE.fullmatch(path.name)
            if match is None:
                continue  # temporary files and unrelated files are not reports
            try:
                reports.append(_read(path, match.group(1)))
            except (OSError, ValueError, KeyError, TypeError, OverflowError):
                invalid += 1
    except OSError as exc:
        raise LabError("Unable to read the report directory.") from exc

    lines: list[str] = []

    def gauge(name: str, description: str, samples: list[tuple[str, float | int]]) -> None:
        metric = "recoverylab_" + name
        lines.extend([f"# HELP {metric} {description}", f"# TYPE {metric} gauge"])
        for labels, value in samples:
            lines.append(f"{metric}{labels} {value}")

    counts = {status: sum(r["status"] == status for r in reports) for status in sorted(STATUSES)}
    gauge("report_count", "Retained completed reports by outcome.",
          [(f'{{status="{status}"}}', count) for status, count in counts.items()])
    gauge("invalid_report_count", "Malformed or unreadable report files.", [("", invalid)])
    latest = max(reports, key=lambda r: (r["_completed_timestamp"], r["run_id"]), default=None)
    successes = [r["_completed_timestamp"] for r in reports if r["status"] == "passed"]
    gauge("last_success_timestamp_seconds", "Completion of newest successful report; zero if none.",
          [("", max(successes, default=0))])
    if latest is not None:
        gauge("last_run_timestamp_seconds", "Completion of latest report.",
              [("", latest["_completed_timestamp"])])
        gauge("last_run_success", "Latest report passed (1) or failed (0).",
              [("", int(latest["status"] == "passed"))])
        for check in ("archive_integrity", "data_integrity", "cleanup"):
            value = latest[check]
            if value in STATUSES:
                gauge("last_" + check + "_success", f"Latest {check} passed (1) or failed (0).",
                      [("", int(value == "passed"))])
        for field in ("restore_seconds", "verification_seconds"):
            if latest[field] is not None:
                gauge("last_" + field, f"Latest measured {field}; omitted if not attempted.",
                      [("", latest[field])])
    return "\n".join(lines) + "\n"


def make_server(directory: Path, listen: str, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/metrics":
                try:
                    body = render_metrics(directory).encode("utf-8")
                except LabError:
                    self.respond(503, b"Report directory unavailable.\n", "text/plain")
                else:
                    self.respond(200, body, "text/plain; version=0.0.4; charset=utf-8")
            elif self.path == "/healthz":
                try:
                    next(directory.iterdir(), None)
                except OSError:
                    self.respond(503, b"unavailable\n", "text/plain")
                else:
                    self.respond(200, b"ok\n", "text/plain")
            else:
                self.respond(404, b"not found\n", "text/plain")

        def respond(self, code: int, body: bytes, content_type: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args) -> None:
            pass  # avoid one log entry per scrape

    return ThreadingHTTPServer((listen, port), Handler)
