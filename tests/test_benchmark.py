import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from recoverylab.benchmark import Kubectl, matches, plan, run_benchmark
from recoverylab.engine import backup, verify
from recoverylab.faults import inject_download_fault
from recoverylab.kubernetes import make_job
from recoverylab.policy import load_policy
from recoverylab.postgres import LabError
from test_engine import FakePostgres
from test_policy import PolicyAdapter

ID = "a" * 32


def expected_report(case):
    result = {
        "run_id": "b" * 32, "backup_id": case.backup_id, "storage": "s3",
        "lab_fault": case.lab_fault, "failure_stage": case.expected_stage,
        "status": "passed", "archive_integrity": "passed", "data_integrity": "passed",
        "cleanup": "passed", "restore_seconds": 0.1, "verification_seconds": 0.5, "error": None,
    }
    stage = case.expected_stage
    if stage:
        result["status"] = "failed"
    if stage == "storage_download":
        result.update(archive_integrity="not_checked", data_integrity="not_checked", cleanup="not_needed",
                      restore_seconds=None, verification_seconds=None, error="S3 get_object failed (NoSuchKey).")
    elif stage == "archive_integrity":
        result.update(archive_integrity="failed", data_integrity="not_checked", cleanup="not_needed",
                      restore_seconds=None, error="archive invalid")
    elif stage == "data_integrity":
        result.update(data_integrity="failed", error="fingerprint mismatch")
    return result


class FakeKubectl:
    def __init__(self, fail_at=None, mismatch_at=None):
        self.calls = []
        self.fail_at = fail_at
        self.mismatch_at = mismatch_at

    def preflight(self):
        pass

    def execute(self, case, job_name, timeout):
        self.calls.append(job_name)
        if case.name == self.fail_at:
            raise LabError("simulated kubectl failure")
        report = expected_report(case)
        if case.name == self.mismatch_at:
            report["cleanup"] = "failed"
        return "Failed" if case.expected_stage else "Complete", report, 3.0


class BenchmarkTests(unittest.TestCase):
    def test_plan_bounds_and_case_order(self):
        for runs in (0, 21, True):
            with self.assertRaises(LabError):
                plan(ID, runs, False)
        with self.assertRaises(LabError):
            plan("../bad", 2, True)
        cases = plan(ID, 2, True)
        self.assertEqual([c.name for c in cases], [
            "baseline-01", "baseline-02", "missing-object", "missing-archive",
            "same-size-corruption", "fingerprint-mismatch", "recovery-check",
        ])
        self.assertNotEqual(cases[2].backup_id, ID)

    def test_expected_failure_requires_correct_stage_and_cleanup(self):
        for case in plan(ID, 1, True):
            report = expected_report(case)
            condition = "Failed" if case.expected_stage else "Complete"
            self.assertTrue(matches(case, condition, report))
            self.assertFalse(matches(case, "Complete" if condition == "Failed" else "Failed", report))
            self.assertFalse(matches(case, condition, {**report, "failure_stage": "unrelated"}))
            self.assertFalse(matches(case, condition, {**report, "cleanup": "failed"}))
            self.assertFalse(matches(case, condition, {**report, "backup_id": "c" * 32}))
        missing = plan(ID, 1, True)[1]
        self.assertFalse(matches(missing, "Failed", {**expected_report(missing), "error": "S3 get_object failed (AccessDenied)."}))

    def test_successful_benchmark_summarizes_only_baselines(self):
        with tempfile.TemporaryDirectory() as temp, contextlib.redirect_stderr(io.StringIO()):
            client = FakeKubectl()
            result, path = run_benchmark(ID, 2, True, Path(temp), 660, client=client)
            self.assertEqual(result["status"], "passed")
            self.assertEqual(result["summary"]["faults_detected"], 4)
            self.assertTrue(result["summary"]["final_recovery_passed"])
            self.assertEqual(len(set(client.calls)), 7)
            self.assertEqual(result["summary"]["baseline_latency_seconds"]["restore_seconds"]["samples"], 2)
            self.assertIsNone(result["summary"]["baseline_latency_seconds"]["restore_seconds"]["p95_nearest_rank"])
            self.assertEqual(json.loads(path.read_text()), result)

    def test_mismatch_fails_suite_even_if_final_recovery_passes(self):
        with tempfile.TemporaryDirectory() as temp, contextlib.redirect_stderr(io.StringIO()):
            result, _ = run_benchmark(ID, 1, True, Path(temp), 660,
                                      client=FakeKubectl(mismatch_at="fingerprint-mismatch"))
            self.assertEqual(result["status"], "failed")
            self.assertTrue(result["summary"]["final_recovery_passed"])
            self.assertEqual(result["summary"]["faults_detected"], 3)

    def test_infrastructure_error_stops_submission_and_retains_partial_summary(self):
        with tempfile.TemporaryDirectory() as temp, contextlib.redirect_stderr(io.StringIO()):
            client = FakeKubectl(fail_at="baseline-02")
            result, path = run_benchmark(ID, 2, True, Path(temp), 660, client=client)
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["summary"]["baseline_verified"], 1)
            self.assertEqual(len(client.calls), 2)
            self.assertTrue(path.is_file())

    def test_preflight_refuses_nonloopback_context(self):
        cfg = {"contexts": [{"name": "kind-recoverylab", "context": {"cluster": "kind-recoverylab"}}],
               "clusters": [{"name": "kind-recoverylab", "cluster": {"server": "https://example.org:6443"}}]}
        with patch.object(Kubectl, "get_json", return_value=cfg) as get:
            with self.assertRaises(LabError):
                Kubectl().preflight()
            self.assertEqual(get.call_count, 1)

    def test_preflight_requires_bound_pvc(self):
        cfg = {"contexts": [{"name": "kind-recoverylab", "context": {"cluster": "kind-recoverylab"}}],
               "clusters": [{"name": "kind-recoverylab", "cluster": {"server": "https://127.0.0.1:6443"}}]}
        with patch.object(Kubectl, "get_json", side_effect=[cfg, {"status": {"phase": "Pending"}}]):
            with self.assertRaises(LabError):
                Kubectl().preflight()

    def test_job_fault_and_persistence_args(self):
        pod = make_job(ID, persist_reports=True, lab_fault="same-size-corruption")["spec"]["template"]["spec"]
        worker = pod["containers"][0]
        self.assertEqual(worker["args"][-4:], ["--reports-dir", "/reports", "--lab-fault", "same-size-corruption"])
        with self.assertRaises(LabError):
            make_job(ID, lab_fault="unknown")


class FaultTests(unittest.TestCase):
    def test_faults_apply_only_to_private_copy_and_report_actual_stage(self):
        with tempfile.TemporaryDirectory() as temp, tempfile.TemporaryDirectory(prefix="recoverylab-s3-") as staging:
            original = Path(temp)
            adapter = FakePostgres()
            source = backup(adapter, original / "backups")
            original_bytes = {p.name: p.read_bytes() for p in source.iterdir()}
            for fault, stage in (
                ("missing-archive", "archive_integrity"),
                ("same-size-corruption", "archive_integrity"),
                ("fingerprint-mismatch", "data_integrity"),
            ):
                with self.subTest(fault=fault):
                    copy = Path(staging) / source.name
                    shutil.copytree(source, copy)
                    inject_download_fault(copy, Path(staging), fault)
                    if fault == "same-size-corruption":
                        self.assertEqual((copy / "database.dump").stat().st_size, len(original_bytes["database.dump"]))
                    adapter.calls.clear()
                    report, path = verify(adapter, copy, original / "reports", lab_fault=fault)
                    self.assertEqual(report["failure_stage"], stage)
                    self.assertEqual(report["lab_fault"], fault)
                    self.assertEqual(json.loads(path.read_text()), report)
                    if stage == "archive_integrity":
                        self.assertEqual(adapter.calls, [])
                    else:
                        self.assertEqual(report["cleanup"], "passed")
                    shutil.rmtree(copy)
                    self.assertEqual({p.name: p.read_bytes() for p in source.iterdir()}, original_bytes)
            with self.assertRaises(LabError):
                inject_download_fault(source, Path(staging), "missing-archive")
            self.assertEqual({p.name: p.read_bytes() for p in source.iterdir()}, original_bytes)

    def test_policy_fixture_mismatch_checks_all_policy_results(self):
        with tempfile.TemporaryDirectory() as temp, tempfile.TemporaryDirectory(prefix="recoverylab-s3-") as staging:
            adapter = PolicyAdapter()
            source = backup(adapter, Path(temp) / "backups", load_policy(Path("examples/policy.json")))
            copy = Path(staging) / source.name
            shutil.copytree(source, copy)
            inject_download_fault(copy, Path(staging), "fingerprint-mismatch")
            report, _ = verify(adapter, copy, Path(temp) / "reports", lab_fault="fingerprint-mismatch")
            self.assertEqual(report["failure_stage"], "data_integrity")
            self.assertEqual(report["cleanup"], "passed")
            self.assertEqual([r["status"] for r in report["validation_results"]], ["failed", "passed"])
