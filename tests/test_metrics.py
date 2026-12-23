import contextlib
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen
from unittest.mock import patch

from recoverylab.__main__ import main
from recoverylab.metrics import make_server, render_metrics
from recoverylab.postgres import LabError


class MetricsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)

    def report(self, run_id, completed_at, *, failed=False, **fields):
        report = {
            "schema_version": 2, "run_id": run_id, "status": "failed" if failed else "passed",
            "archive_integrity": "passed", "data_integrity": "failed" if failed else "passed",
            "cleanup": "passed", "restore_seconds": 0.32, "verification_seconds": 0.91,
            "completed_at": completed_at,
            "backup_id": "b" * 32, "error": "private detail" if failed else None,
            **fields,
        }
        (self.path / f"{run_id}.json").write_text(json.dumps(report), encoding="utf-8")

    def test_empty_directory_does_not_invent_latest_run(self):
        metrics = render_metrics(self.path)
        self.assertIn('recoverylab_report_count{status="passed"} 0\n', metrics)
        self.assertIn("recoverylab_last_success_timestamp_seconds 0\n", metrics)
        self.assertNotIn("recoverylab_last_run_success", metrics)

    def test_latest_by_completed_timestamp_not_filename(self):
        self.report("f" * 32, "2026-12-23T10:00:00+00:00")
        self.report("a" * 32, "2026-12-23T10:01:00+00:00", failed=True, restore_seconds=0.5)
        result = render_metrics(self.path)
        self.assertIn('recoverylab_report_count{status="passed"} 1\n', result)
        self.assertIn('recoverylab_report_count{status="failed"} 1\n', result)
        self.assertIn("recoverylab_last_run_success 0\n", result)
        self.assertIn("recoverylab_last_data_integrity_success 0\n", result)
        self.assertIn("recoverylab_last_restore_seconds 0.5\n", result)
        self.assertIn("recoverylab_last_verification_seconds 0.91\n", result)
        self.assertNotIn("private detail", result)
        for value in ("a" * 32, "b" * 32, "f" * 32):
            self.assertNotIn(value, result)

    def test_malformed_inconsistent_and_nonfinite_reports(self):
        (self.path / f'{"c" * 32}.json').write_text("{broken", encoding="utf-8")
        self.report("a" * 32, "2026-12-23T10:00:00+00:00", restore_seconds=float("nan"))
        self.report("b" * 32, "2026-12-23T10:00:00+00:00", cleanup="failed")
        self.report("d" * 32, "2026-12-23T10:00:00")
        (self.path / "temporary").write_text("", encoding="utf-8")
        result = render_metrics(self.path)
        self.assertIn("recoverylab_invalid_report_count 4\n", result)
        self.assertNotIn("recoverylab_last_run_success", result)

    def test_not_attempted_metrics_are_absent(self):
        self.report("a" * 32, "2026-12-23T10:00:00+00:00", failed=True,
                    archive_integrity="not_checked", data_integrity="not_checked",
                    cleanup="not_needed", restore_seconds=None, verification_seconds=None)
        metrics = render_metrics(self.path)
        self.assertIn("recoverylab_last_run_success 0\n", metrics)
        self.assertNotIn("recoverylab_last_restore_seconds", metrics)
        self.assertNotIn("recoverylab_last_verification_seconds", metrics)
        self.assertNotIn("recoverylab_last_cleanup_success", metrics)

    def test_missing_directory_is_not_reported_as_empty(self):
        with self.assertRaises(LabError):
            render_metrics(self.path / "missing")

    def test_http_scrape_and_health(self):
        self.report("a" * 32, "2026-12-23T10:00:00+00:00")
        with make_server(self.path, "127.0.0.1", 0) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}"
            try:
                with urlopen(base + "/metrics", timeout=3) as response:
                    self.assertIn("version=0.0.4", response.headers["Content-Type"])
                    self.assertIn(b"recoverylab_last_run_success 1", response.read())
                with urlopen(base + "/healthz", timeout=3) as response:
                    self.assertEqual(response.read(), b"ok\n")
                with self.assertRaises(HTTPError) as error:
                    urlopen(base + "/unknown", timeout=3)
                self.assertEqual(error.exception.code, 404)
                error.exception.close()
            finally:
                server.shutdown()
                thread.join(timeout=3)

    def test_storage_download_failure_is_persisted_and_exported(self):
        args = ["recoverylab", "verify-s3", "a" * 32, "--reports-dir", str(self.path)]
        output = io.StringIO()
        with patch("sys.argv", args), patch("recoverylab.__main__.S3Store.from_env",
                                           side_effect=LabError("object missing")), contextlib.redirect_stdout(output):
            self.assertEqual(main(), 1)
        report = json.loads(output.getvalue())
        self.assertEqual(report["failure_stage"], "storage_download")
        self.assertIsNone(report["verification_seconds"])
        self.assertTrue(Path(report["report_path"]).is_file())
        self.assertIn("recoverylab_last_run_success 0\n", render_metrics(self.path))
