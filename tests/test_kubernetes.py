import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from recoverylab.kubernetes import make_job
from recoverylab.postgres import LocalRecoveryPostgres, LabError, SOURCE, SOURCE_DB
from recoverylab.storage import _is_loopback_endpoint

ID = "a" * 32


class KubernetesTests(unittest.TestCase):
    def test_job_is_disposable_and_recovery_only(self):
        job = make_job(ID, "recoverylab-test")
        self.assertEqual(job["apiVersion"], "batch/v1")
        self.assertEqual(job["metadata"]["namespace"], "recoverylab")
        spec = job["spec"]
        self.assertEqual(spec["backoffLimit"], 0)
        self.assertEqual(spec["ttlSecondsAfterFinished"], 3600)
        pod = spec["template"]["spec"]
        self.assertFalse(pod["automountServiceAccountToken"])
        self.assertEqual(pod["restartPolicy"], "Never")
        db = pod["initContainers"][0]
        self.assertEqual(db["restartPolicy"], "Always")
        self.assertIn("listen_addresses=127.0.0.1", db["args"])
        self.assertIn("startupProbe", db)
        worker = pod["containers"][0]
        self.assertEqual(worker["args"], ["--postgres-adapter", "local-recovery", "verify-s3",
                                         ID, "--reports-dir", "/tmp/reports"])
        self.assertTrue(worker["securityContext"]["readOnlyRootFilesystem"])
        for container in (worker, db):
            self.assertFalse(container["securityContext"]["allowPrivilegeEscalation"])
            self.assertTrue(container["securityContext"]["runAsNonRoot"])
            self.assertEqual(container["securityContext"]["capabilities"]["drop"], ["ALL"])
        for volume in pod["volumes"]:
            self.assertIn("emptyDir", volume)
        for key in ("PGPASSWORD", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
            value = next(item for item in worker["env"] if item["name"] == key)
            self.assertIn("secretKeyRef", value["valueFrom"])
            self.assertNotIn("value", value)

    def test_persistent_reports_are_opt_in_and_not_mounted_into_postgres(self):
        pod = make_job(ID, persist_reports=True)["spec"]["template"]["spec"]
        worker = pod["containers"][0]
        self.assertEqual(worker["args"][-1], "/reports")
        self.assertIn({"name": "reports", "mountPath": "/reports"}, worker["volumeMounts"])
        self.assertIn({"name": "reports", "persistentVolumeClaim": {"claimName": "recoverylab-reports"}},
                      pod["volumes"])
        self.assertNotIn("reports", [m["name"] for m in pod["initContainers"][0]["volumeMounts"]])

    def test_invalid_identifiers(self):
        for value in ("../backup", "A" * 32, "a" * 31):
            with self.assertRaises(LabError):
                make_job(value)
        for name in ("Bad", "-bad", "x" * 64, "a/b"):
            with self.assertRaises(LabError):
                make_job(ID, name)
        self.assertNotEqual(make_job(ID)["metadata"]["name"], make_job(ID)["metadata"]["name"])

    def test_cli_emits_job_json(self):
        result = subprocess.run([sys.executable, "-m", "recoverylab", "kubernetes-job", ID,
                                 "--name", "test-job"], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(result.stdout)["metadata"]["name"], "test-job")

    def test_only_exact_lab_http_endpoint_is_allowed(self):
        endpoint = "http://rustfs.recoverylab.svc.cluster.local:9000"
        with self.assertRaises(LabError):
            _is_loopback_endpoint(endpoint)
        self.assertFalse(_is_loopback_endpoint(endpoint, allow_lab_http=True))
        for other in ("http://rustfs.recoverylab.svc.cluster.local:9001",
                      "http://example.com", endpoint + "/"):
            with self.assertRaises(LabError):
                _is_loopback_endpoint(other, allow_lab_http=True)


class LocalPostgresTests(unittest.TestCase):
    def test_cannot_access_source_or_arbitrary_database(self):
        adapter = LocalRecoveryPostgres()
        with self.assertRaises(LabError):
            adapter.dump(Path("archive"))
        with self.assertRaises(LabError):
            adapter.fingerprint(SOURCE, SOURCE_DB)
        with self.assertRaises(LabError):
            adapter.drop("postgres")

    def test_libpq_environment_cannot_redirect_recovery(self):
        env = {"PGPASSWORD": "example", "PGHOST": "source", "PGHOSTADDR": "192.0.2.1",
               "PGPORT": "9999", "PGSERVICE": "source", "PGOPTIONS": "bad"}
        with patch.dict(os.environ, env, clear=True), patch("recoverylab.postgres.subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, b"", b"")
            LocalRecoveryPostgres().create("recoverylab_" + ID)
            args, kwargs = run.call_args
            self.assertEqual(args[0][0], "createdb")
            self.assertEqual(kwargs["env"]["PGHOST"], "127.0.0.1")
            self.assertEqual(kwargs["env"]["PGPORT"], "5432")
            self.assertEqual(kwargs["env"]["PGPASSWORD"], "example")
            for key in ("PGHOSTADDR", "PGSERVICE", "PGOPTIONS"):
                self.assertNotIn(key, kwargs["env"])

    def test_no_password_fails_before_starting_process(self):
        with patch.dict(os.environ, {}, clear=True), patch("recoverylab.postgres.subprocess.run") as run:
            with self.assertRaises(LabError):
                LocalRecoveryPostgres().create("recoverylab_" + ID)
            run.assert_not_called()
