"""Run after docker compose up -d --wait, using only disposable lab data."""
import os
import tempfile
import unittest
from pathlib import Path

from recoverylab.engine import backup, verify
from recoverylab.postgres import ComposePostgres, RECOVERY, SOURCE, SOURCE_DB


@unittest.skipUnless(os.getenv("RECOVERYLAB_INTEGRATION") == "1", "requires Docker lab")
class RealPostgresTests(unittest.TestCase):
    def test_dump_restore_and_corruption(self):
        adapter = ComposePostgres(Path("compose.yaml"))
        before = adapter.fingerprint(SOURCE, SOURCE_DB)
        self.assertEqual(before.rows, 1000)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = backup(adapter, root / "backups")
            report, _ = verify(adapter, path, root / "reports")
            self.assertEqual(report["status"], "passed", report)
            self.assertEqual(report["actual_fingerprint"]["rows"], 1000)
            self.assertEqual(report["cleanup"], "passed")
            # Verify that the generated database is really gone.
            database = f'recoverylab_{report["run_id"]}'
            rows = adapter._run(RECOVERY, [
                "psql", "-X", "-qAt", "-U", "postgres", "-d", "postgres",
                "-c", f"SELECT count(*) FROM pg_database WHERE datname = '{database}'"
            ])
            self.assertEqual(rows.strip(), b"0")
            archive = path / "database.dump"
            data = archive.read_bytes()
            archive.write_bytes(bytes([data[0] ^ 1]) + data[1:])
            report, _ = verify(adapter, path, root / "reports")
            self.assertEqual(report["failure_stage"], "archive_integrity")
            self.assertEqual(report["cleanup"], "not_needed")
        self.assertEqual(before, adapter.fingerprint(SOURCE, SOURCE_DB))

    def test_configurable_policy_restore_and_minimum(self):
        from recoverylab.policy import load_policy, parse_policy
        from recoverylab.postgres import LabError

        adapter = ComposePostgres(Path("compose.yaml"))
        policy = load_policy(Path("examples/policy.json"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = backup(adapter, root / "backups", policy)
            report, _ = verify(adapter, path, root / "reports")
            self.assertEqual(report["status"], "passed", report)
            self.assertEqual(report["schema_version"], 2)
            self.assertEqual([r["status"] for r in report["validation_results"]], ["passed", "passed"])
            self.assertEqual([r["actual"]["rows"] for r in report["validation_results"]], [1000, 1000])
            self.assertEqual(report["cleanup"], "passed")
            data = policy.to_dict()
            data["checks"][0]["min_rows"] = 1001
            with self.assertRaisesRegex(LabError, "minimum"):
                backup(adapter, root / "rejected", parse_policy(data))
            self.assertEqual(list((root / "rejected").iterdir()), [])
