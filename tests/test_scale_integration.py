"""Opt-in; requires the dedicated scale Compose project, never the normal lab."""
import os
import tempfile
import unittest
from pathlib import Path

from recoverylab.engine import verify
from recoverylab.scale import ScalePostgres, run_scale_benchmark


@unittest.skipUnless(os.getenv("RECOVERYLAB_SCALE_INTEGRATION") == "1", "requires dedicated scale Docker lab")
class ScaleIntegrationTests(unittest.TestCase):
    def test_real_scale_recovery_and_objectives(self):
        adapter = ScalePostgres(Path("compose.scale.yaml"))
        with tempfile.TemporaryDirectory() as tmp:
            result, path = run_scale_benchmark(adapter, [1, 10], 1, 120, 120, 2, 0, Path(tmp))
            self.assertEqual(result["status"], "passed", result)
            self.assertEqual([r["logical_payload_bytes"] for r in result["datasets"]], [2**20, 10*2**20])
            self.assertEqual([r["missing_test_writes"] for r in result["runs"]], [2, 2])
            self.assertTrue(all(r["recovery_verified"] for r in result["runs"]))
            self.assertTrue((path.parent / "comparison.csv").is_file())
            # Corrupt a disposable scale archive and confirm verification stops before restore.
            archive_dir = path.parent / "backups" / result["runs"][0]["backup_id"]
            archive = archive_dir / "database.dump"
            with archive.open("r+b") as f:
                first = f.read(1)
                f.seek(0)
                f.write(bytes([first[0] ^ 1]))
            report, _ = verify(adapter, archive_dir, path.parent / "reports")
            self.assertEqual(report["failure_stage"], "archive_integrity")
            self.assertIsNone(report["restore_seconds"])
            self.assertEqual(report["cleanup"], "not_needed")
