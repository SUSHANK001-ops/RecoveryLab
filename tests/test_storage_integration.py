"""Opt-in real S3-compatible storage + PostgreSQL integration; uses a unique test prefix."""
import os
import tempfile
import unittest
import uuid
from pathlib import Path

from recoverylab.engine import backup, verify
from recoverylab.policy import load_policy
from recoverylab.postgres import ComposePostgres, LabError
from recoverylab.storage import S3Store


@unittest.skipUnless(os.getenv("RECOVERYLAB_STORAGE_INTEGRATION") == "1", "requires S3 storage lab")
class StorageIntegrationTests(unittest.TestCase):
    def test_storage_roundtrip(self):
        configured = S3Store.from_env()
        if not configured.local:
            self.fail("Storage integration requires a disposable local endpoint.")
        store = S3Store(configured.client, configured.bucket,
                        f"tests/{uuid.uuid4().hex}", local=True)
        store.initialize_local_bucket()
        # Verify the provider itself enforces conditional creation, independently
        # of the application's head-object duplicate guard.
        probe = f"{store.prefix}/conditional-write-probe"
        store.client.put_object(Bucket=store.bucket, Key=probe, Body=b"original", IfNoneMatch="*")
        with self.assertRaises(Exception) as rejected:
            store.client.put_object(Bucket=store.bucket, Key=probe, Body=b"replacement", IfNoneMatch="*")
        response = getattr(rejected.exception, "response", {})
        self.assertIn(response.get("Error", {}).get("Code"),
                      ("412", "PreconditionFailed", "409", "ConditionalRequestConflict"))
        original = store.client.get_object(Bucket=store.bucket, Key=probe)["Body"]
        try:
            self.assertEqual(original.read(), b"original")
        finally:
            original.close()
        adapter = ComposePostgres(Path("compose.yaml"))
        policy = load_policy(Path("examples/policy.json"))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = backup(adapter, root / "backups", policy)
            response = store.upload(source)
            self.assertEqual(response["status"], "published")
            with self.assertRaisesRegex(LabError, "already exists"):
                store.upload(source)
            entries = store.catalog()
            self.assertEqual([e["backup_id"] for e in entries], [source.name])
            downloaded = store.download(source.name, root / "downloads")
            self.assertEqual((source / "database.dump").read_bytes(),
                             (downloaded / "database.dump").read_bytes())
            report, _ = verify(adapter, downloaded, root / "reports")
            self.assertEqual(report["status"], "passed", report)
            self.assertEqual(report["cleanup"], "passed")
            self.assertEqual([r["status"] for r in report["validation_results"]], ["passed", "passed"])
        # Test artifacts are intentionally retained under the unique tests/ prefix.
