import json
import tempfile
import unittest
from pathlib import Path

from recoverylab.engine import backup, verify
from recoverylab.policy import load_policy, parse_policy
from recoverylab.postgres import ComposePostgres, Fingerprint, LabError
from test_engine import FakePostgres

GOOD = Fingerprint(1000, "a" * 64)
OTHER = Fingerprint(1000, "b" * 64)
MISMATCH = Fingerprint(1000, "c" * 64)


def example():
    return json.loads(Path("examples/policy.json").read_text())


class PolicyValidationTests(unittest.TestCase):
    def test_example_round_trips(self):
        policy = load_policy(Path("examples/policy.json"))
        self.assertEqual(len(policy.checks), 2)
        self.assertEqual(parse_policy(policy.to_dict()), policy)

    def test_query_uses_quoted_identifiers_and_stable_order(self):
        query = parse_policy(example()).checks[0].copy_query()
        self.assertIn('SELECT "id", "payload" FROM "public"."recoverylab_items"', query)
        self.assertIn('ORDER BY ("id"::text) COLLATE "C" NULLS LAST, ("payload"::text)', query)
        self.assertNotIn(";", query)

    def test_rejects_raw_sql_in_identifiers(self):
        for key, bad in [("table", "items; SELECT 1"), ("schema", 'bad"schema'),
                         ("columns", ["id", "payload, 1"]), ("order_by", ["id DESC"])]:
            with self.subTest(key=key):
                data = example()
                data["checks"][0][key] = bad
                with self.assertRaises(ValueError):
                    parse_policy(data)

    def test_rejects_empty_duplicate_and_invalid_checks(self):
        data = example()
        invalid = [
            {"schema_version": True, "checks": data["checks"]},
            {"schema_version": 2, "checks": data["checks"]},
            {"schema_version": 1, "checks": []},
            {"schema_version": 1, "checks": [data["checks"][0]] * 2},
            {"schema_version": 1, "checks": [{**data["checks"][0], "order_by": ["unknown"]}]},
            {"schema_version": 1, "checks": [{**data["checks"][0], "min_rows": True}]},
            {"schema_version": 1, "checks": [{**data["checks"][0], "min_rows": -1}]},
            {"schema_version": 1, "checks": [{**data["checks"][0], "schema": "pg_catalog"}]},
            {"schema_version": 1, "checks": [{**data["checks"][0], "sql": "SELECT 1"}]},
        ]
        for policy in invalid:
            with self.subTest(policy=policy), self.assertRaises(ValueError):
                parse_policy(policy)

    def test_recovery_scope_guard_applies_to_custom_checks(self):
        adapter = ComposePostgres(Path("compose.yaml"))
        check = parse_policy(example()).checks[0]
        with self.assertRaises(LabError):
            adapter.fingerprint_check("recovery", "lab", check)


class PolicyAdapter(FakePostgres):
    def __init__(self):
        super().__init__()
        self.checks = {"item-content": GOOD, "item-ids": OTHER}
        self.recovered_checks = dict(self.checks)
        self.source_override = {}

    def fingerprint_check(self, service, database, check):
        key = f"check:{service}:{check.name}"
        self._call(key)
        if service == "source":
            return self.source_override.get(check.name, self.checks[check.name])
        return self.recovered_checks[check.name]


class PolicyEngineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.adapter = PolicyAdapter()
        self.policy = parse_policy(example())

    def make_backup(self):
        directory = backup(self.adapter, self.root / "backups", self.policy)
        self.adapter.calls.clear()
        return directory

    def run_verify(self, path):
        report, saved = verify(self.adapter, path, self.root / "reports")
        self.assertEqual(json.loads(saved.read_text()), report)
        return report

    def test_multi_check_success_and_source_independence(self):
        location = self.make_backup()
        manifest = json.loads((location / "manifest.json").read_text())
        self.assertEqual(manifest["schema_version"], 2)
        self.assertEqual(manifest["validation_policy"], self.policy.to_dict())
        self.assertEqual(set(manifest["expected_checks"]), {"item-content", "item-ids"})
        report = self.run_verify(location)
        self.assertEqual(report["schema_version"], 2)
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["cleanup"], "passed")
        self.assertEqual([r["status"] for r in report["validation_results"]], ["passed", "passed"])
        self.assertFalse(any("source" in call for call in self.adapter.calls))

    def test_one_mismatch_fails_overall_but_evaluates_other_checks(self):
        location = self.make_backup()
        self.adapter.recovered_checks["item-content"] = MISMATCH
        report = self.run_verify(location)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["data_integrity"], "failed")
        self.assertEqual(report["failure_stage"], "data_integrity")
        self.assertEqual(report["cleanup"], "passed")
        self.assertEqual([r["status"] for r in report["validation_results"]], ["failed", "passed"])

    def test_query_error_fails_check_and_attempts_others(self):
        location = self.make_backup()
        self.adapter.fail.add("check:recovery:item-content")
        report = self.run_verify(location)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["cleanup"], "passed")
        self.assertEqual(report["validation_results"][0]["status"], "failed")
        self.assertIsNone(report["validation_results"][0]["actual"])
        self.assertEqual(report["validation_results"][1]["status"], "passed")

    def test_minimum_rows_rejects_backup_before_dump(self):
        self.adapter.source_override["item-content"] = Fingerprint(999, "a" * 64)
        root = self.root / "backups"
        with self.assertRaisesRegex(LabError, "minimum"):
            backup(self.adapter, root, self.policy)
        self.assertNotIn("dump", self.adapter.calls)
        self.assertEqual(list(root.iterdir()), [])

    def test_missing_expected_check_rejects_manifest_before_restore(self):
        location = self.make_backup()
        manifest_path = location / "manifest.json"
        data = json.loads(manifest_path.read_text())
        del data["expected_checks"]["item-ids"]
        manifest_path.write_text(json.dumps(data))
        report = self.run_verify(location)
        self.assertEqual(report["failure_stage"], "manifest")
        self.assertEqual(self.adapter.calls, [])

    def test_policy_schema_cannot_be_downgraded_by_version_alone(self):
        location = self.make_backup()
        manifest_path = location / "manifest.json"
        data = json.loads(manifest_path.read_text())
        data["schema_version"] = 1
        data["expected_fingerprint"] = data["expected_checks"]["item-ids"]
        manifest_path.write_text(json.dumps(data))
        self.assertEqual(self.run_verify(location)["failure_stage"], "manifest")
        self.assertEqual(self.adapter.calls, [])

    def test_corrupted_archive_skips_policy_checks(self):
        location = self.make_backup()
        path = location / "database.dump"
        data = path.read_bytes()
        path.write_bytes(bytes([data[0] ^ 1]) + data[1:])
        report = self.run_verify(location)
        self.assertEqual(report["failure_stage"], "archive_integrity")
        self.assertEqual([r["status"] for r in report["validation_results"]], ["not_checked", "not_checked"])
        self.assertEqual(self.adapter.calls, [])

    def test_changed_second_check_rejects_backup(self):
        original = self.adapter.dump
        def change(archive):
            original(archive)
            self.adapter.source_override["item-ids"] = MISMATCH
        self.adapter.dump = change
        root = self.root / "backups"
        with self.assertRaisesRegex(LabError, "changed"):
            backup(self.adapter, root, self.policy)
        self.assertEqual(list(root.iterdir()), [])
