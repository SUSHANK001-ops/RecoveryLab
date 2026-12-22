import json
import tempfile
import unittest
from pathlib import Path

from recoverylab.engine import backup, verify
from recoverylab.postgres import ComposePostgres, Fingerprint, LabError

GOOD = Fingerprint(1000, "a" * 64)
BAD = Fingerprint(999, "b" * 64)


class FakePostgres:
    def __init__(self):
        self.calls = []
        self.source_fingerprints = [GOOD, GOOD]
        self.recovered = GOOD
        self.fail = set()

    def _call(self, name):
        self.calls.append(name)
        if name in self.fail:
            raise LabError(f"{name} failed")

    def fingerprint(self, service, database):
        self._call(f"fingerprint:{service}")
        return self.source_fingerprints.pop(0) if service == "source" else self.recovered

    def dump(self, archive):
        self._call("dump")
        archive.write_bytes(b"test-custom-archive")

    def create(self, database):
        self._call("create")

    def restore(self, database, archive):
        self._call("restore")

    def drop(self, database):
        self._call("drop")


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.adapter = FakePostgres()

    def make_backup(self):
        path = backup(self.adapter, self.root / "backups")
        self.adapter.calls.clear()
        return path

    def check_report(self, path):
        report, report_path = verify(self.adapter, path, self.root / "reports")
        self.assertEqual(json.loads(report_path.read_text()), report)
        return report

    def test_success(self):
        path = self.make_backup()
        report = self.check_report(path)
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["archive_integrity"], "passed")
        self.assertEqual(report["data_integrity"], "passed")
        self.assertEqual(report["cleanup"], "passed")
        self.assertEqual(self.adapter.calls, ["create", "restore", "fingerprint:recovery", "drop"])

    def test_same_size_corruption_never_restores(self):
        path = self.make_backup()
        archive = path / "database.dump"
        raw = archive.read_bytes()
        archive.write_bytes(bytes([raw[0] ^ 1]) + raw[1:])
        report = self.check_report(path)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["failure_stage"], "archive_integrity")
        self.assertEqual(report["archive_integrity"], "failed")
        self.assertEqual(self.adapter.calls, [])

    def test_bad_manifest(self):
        path = self.make_backup()
        (path / "manifest.json").write_text("{}")
        report = self.check_report(path)
        self.assertEqual(report["failure_stage"], "manifest")
        self.assertEqual(self.adapter.calls, [])

    def test_missing_archive(self):
        path = self.make_backup()
        (path / "database.dump").unlink()
        report = self.check_report(path)
        self.assertEqual(report["failure_stage"], "archive_integrity")
        self.assertEqual(self.adapter.calls, [])

    def test_restore_error_attempts_cleanup(self):
        path = self.make_backup()
        self.adapter.fail.add("restore")
        report = self.check_report(path)
        self.assertEqual(report["failure_stage"], "restore")
        self.assertEqual(report["cleanup"], "passed")
        self.assertEqual(self.adapter.calls, ["create", "restore", "drop"])

    def test_data_mismatch(self):
        path = self.make_backup()
        self.adapter.recovered = BAD
        report = self.check_report(path)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["failure_stage"], "data_integrity")
        self.assertEqual(report["data_integrity"], "failed")
        self.assertEqual(self.adapter.calls[-1], "drop")

    def test_cleanup_error_overrides_success(self):
        path = self.make_backup()
        self.adapter.fail.add("drop")
        report = self.check_report(path)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["failure_stage"], "cleanup")
        self.assertEqual(report["data_integrity"], "passed")
        self.assertEqual(report["cleanup"], "failed")

    def test_primary_error_survives_cleanup_error(self):
        path = self.make_backup()
        self.adapter.fail.update({"restore", "drop"})
        report = self.check_report(path)
        self.assertEqual(report["failure_stage"], "restore")
        self.assertIn("restore failed", report["error"])
        self.assertIn("drop failed", report["cleanup_error"])

    def test_create_error_attempts_cleanup(self):
        path = self.make_backup()
        self.adapter.fail.add("create")
        report = self.check_report(path)
        self.assertEqual(report["failure_stage"], "create")
        self.assertEqual(self.adapter.calls, ["create", "drop"])

    def test_backup_error_leaves_no_published_backup(self):
        self.adapter.fail.add("dump")
        root = self.root / "backups"
        with self.assertRaises(LabError):
            backup(self.adapter, root)
        self.assertEqual(list(root.iterdir()), [])

    def test_changed_source_rejects_backup(self):
        self.adapter.source_fingerprints = [GOOD, BAD]
        root = self.root / "backups"
        with self.assertRaises(LabError):
            backup(self.adapter, root)
        self.assertEqual(list(root.iterdir()), [])

    def test_drop_refuses_arbitrary_database(self):
        adapter = ComposePostgres(Path("compose.yaml"))
        with self.assertRaises(LabError):
            adapter.drop("lab")
