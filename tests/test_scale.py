import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from recoverylab.engine import write_json
from recoverylab.postgres import ComposePostgres, LabError, SOURCE, SOURCE_DB
from recoverylab.scale import ScalePostgres, validate_options, outcomes, run_scale_benchmark


def passed_report(checkpoint_id):
    return {"status": "passed", "archive_integrity": "passed",
            "data_integrity": "passed", "cleanup": "passed",
            "restore_seconds": 0.2, "verification_seconds": 0.5,
            "failure_stage": None, "validation_results": [
                {"name": "payload", "status": "passed", "actual": {"rows": 1024}},
                {"name": "event-ledger", "status": "passed", "actual": {"rows": checkpoint_id}},
            ]}


class FakeScale:
    def __init__(self):
        self.events = 0
        self.start = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def preflight(self):
        pass

    def seed(self, size):
        self.events = 0
        return {"rows": size * 1024, "logical_payload_bytes": size * 1024**2,
                "database_bytes": size * 1024**2 + 5000, "table_bytes": size * 1024**2 + 100}

    def checkpoint(self):
        self.events += 1
        return {"id": self.events, "recorded_at": (self.start + timedelta(seconds=self.events)).isoformat()}

    def incident(self):
        return {"last_id": self.events, "recorded_at": (self.start + timedelta(seconds=self.events)).isoformat()}


class ScaleTests(unittest.TestCase):
    def test_reject_invalid_options(self):
        for opts in [
            ([2], 1, 10, 10, 1, 0), ([1, 1], 1, 10, 10, 1, 0), ([1], 0, 10, 10, 1, 0),
            ([1], 1, float("nan"), 10, 1, 0), ([1], 1, 10, 0, 1, 0),
            ([1], 1, 10, 10, 0, 0), ([1], 1, 10, 10, 1, 11),
        ]:
            with self.subTest(opts=opts), self.assertRaises(LabError):
                validate_options(*opts)

    def test_scale_only_uses_separate_project(self):
        with self.assertRaises(LabError):
            ScalePostgres(Path("compose.yaml"))
        adapter = ScalePostgres(Path("compose.scale.yaml"))
        self.assertEqual(adapter.base[:5], ["docker", "compose", "-p", "recoverylab-scale", "-f"])
        with patch.object(adapter, "_sql", return_value="not-scale"):
            with self.assertRaisesRegex(LabError, "marker"):
                adapter.seed(1)

    def test_failed_recovery_never_meets_objectives(self):
        report = passed_report(1)
        report["data_integrity"] = "failed"
        result = outcomes(report, {"id": 1}, {"last_id": 2}, 0.1, 10, 10)
        self.assertFalse(result["recovery_verified"])
        self.assertFalse(result["rto_met"])
        self.assertFalse(result["rpo_met"])
        self.assertIsNone(result["missing_test_writes"])

    def test_age_and_loss_are_distinct_and_thresholds_conclusive(self):
        cp = {"id": 4, "recorded_at": "2026-01-01T00:00:00+00:00"}
        cut = {"last_id": 7, "recorded_at": "2026-01-01T00:00:12+00:00"}
        result = outcomes(passed_report(4), cp, cut, 3.1, 3, 12)
        self.assertTrue(result["recovery_verified"])
        self.assertFalse(result["rto_met"])
        self.assertTrue(result["rpo_met"])
        self.assertEqual(result["checkpoint_age_seconds"], 12)
        self.assertEqual(result["missing_test_writes"], 3)
        with self.assertRaises(LabError):
            outcomes(passed_report(4), cp, {**cut, "last_id": 3}, 1, 10, 10)

    def test_repeated_sizes_write_reports_and_objective_misses(self):
        adapter = FakeScale()

        def fake_backup(_adapter, root, policy):
            directory = root / f"backup-{adapter.events}-{len(list(root.glob('*')))}"
            write_json(directory / "manifest.json", {"backup_id": directory.name,
                                                     "archive_bytes": 123, "backup_seconds": 0.9})
            return directory

        def fake_verify(_adapter, directory, reports):
            report = passed_report(adapter.events - 2)
            path = reports / f"{directory.name}.json"
            write_json(path, report)
            return report, path

        with tempfile.TemporaryDirectory() as tmp, patch("recoverylab.scale.backup", fake_backup), patch("recoverylab.scale.verify", fake_verify):
            result, path = run_scale_benchmark(adapter, [1, 10], 2, 100, 1, 2, 0, Path(tmp))
            self.assertEqual(result["status"], "failed")  # recovery succeeded, RPO did not
            self.assertEqual(len(result["runs"]), 4)
            self.assertEqual(result["summary_by_mib"]["10"]["verified"], 2)
            self.assertEqual(result["summary_by_mib"]["10"]["rpo_met"], 0)
            self.assertEqual(result["runs"][0]["missing_test_writes"], 2)
            self.assertTrue((path.parent / "comparison.csv").is_file())
            self.assertEqual(json.loads(path.read_text()), result)

    def test_backup_error_retains_evidence(self):
        adapter = FakeScale()
        with tempfile.TemporaryDirectory() as tmp, patch("recoverylab.scale.backup", side_effect=LabError("backup fault")):
            result, path = run_scale_benchmark(adapter, [1], 2, 10, 10, 1, 0, Path(tmp))
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["runs"][0]["stage"], "backup")
            self.assertIn("backup fault", result["error"])
            self.assertTrue(path.exists())

    def test_streamed_fingerprint_hashes_csv_bytes_including_newlines(self):
        raw = b'1,"alpha\nbeta"\n2,gamma\n'
        adapter = ComposePostgres(Path("compose.yaml"))

        def fake_run(service, args, *, stdout=None):
            self.assertIsNotNone(stdout)
            stdout.write(raw)
            return b""

        with patch.object(adapter, "_run", side_effect=fake_run):
            result = adapter.fingerprint(SOURCE, SOURCE_DB)
            self.assertEqual(result.rows, 2)
            self.assertEqual(result.sha256, hashlib.sha256(raw).hexdigest())
