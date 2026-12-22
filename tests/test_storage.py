import io
import json
import tempfile
import unittest
from pathlib import Path

from recoverylab.engine import backup
from recoverylab.postgres import LabError
from recoverylab.storage import S3Store, _is_loopback_endpoint
from test_engine import FakePostgres


class FakeS3Error(Exception):
    def __init__(self, code):
        self.response = {"Error": {"Code": code}}


class MemoryS3:
    """Small object-store fake; tests the storage protocol, not the SDK."""
    def __init__(self):
        self.objects = {}
        self.calls = []
        self.bucket_exists = False
        self.fail_manifest = False

    def head_bucket(self, **kwargs):
        if not self.bucket_exists:
            raise FakeS3Error("404")

    def create_bucket(self, **kwargs):
        self.calls.append("create_bucket")
        self.bucket_exists = True

    def head_object(self, Key, **kwargs):
        if Key not in self.objects:
            raise FakeS3Error("404")

    def put_object(self, Key, Body, IfNoneMatch, ContentLength, **kwargs):
        self.calls.append(("put", Key))
        assert IfNoneMatch == "*"
        if Key in self.objects:
            raise FakeS3Error("PreconditionFailed")
        if self.fail_manifest and Key.endswith("/manifest.json"):
            raise FakeS3Error("InternalError")
        content = Body.read() if hasattr(Body, "read") else Body
        assert ContentLength == len(content)
        self.objects[Key] = content

    def get_object(self, Key, **kwargs):
        self.calls.append(("get", Key))
        if Key not in self.objects:
            raise FakeS3Error("NoSuchKey")
        return {"Body": io.BytesIO(self.objects[Key])}

    def list_objects_v2(self, Prefix, ContinuationToken=None, **kwargs):
        keys = sorted(key for key in self.objects if key.startswith(Prefix))
        start = int(ContinuationToken or 0)
        # A tiny page size exercises real pagination behavior.
        next_offset = start + 1
        result = {"Contents": [{"Key": key} for key in keys[start:next_offset]],
                  "IsTruncated": next_offset < len(keys)}
        if result["IsTruncated"]:
            result["NextContinuationToken"] = str(next_offset)
        return result


class StorageTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.s3 = MemoryS3()
        self.store = S3Store(self.s3, "recoverylab", local=True)

    def make_backup(self):
        return backup(FakePostgres(), self.root / "backups")

    def test_initialize_local_idempotently(self):
        self.assertEqual(self.store.initialize_local_bucket()["status"], "created")
        self.assertEqual(self.store.initialize_local_bucket()["status"], "exists")
        self.assertEqual(self.s3.calls, ["create_bucket"])

    def test_remote_bucket_creation_is_refused(self):
        store = S3Store(self.s3, "recoverylab")
        with self.assertRaisesRegex(LabError, "restricted"):
            store.initialize_local_bucket()
        self.assertEqual(self.s3.calls, [])

    def test_upload_catalog_download_roundtrip(self):
        path = self.make_backup()
        info = self.store.upload(path)
        self.assertEqual(info["backup_id"], path.name)
        puts = [key for call, key in self.s3.calls if call == "put"]
        self.assertTrue(puts[0].endswith("/database.dump"))
        self.assertTrue(puts[1].endswith("/manifest.json"))
        self.assertEqual([r["backup_id"] for r in self.store.catalog()], [path.name])
        downloaded = self.store.download(path.name, self.root / "downloads")
        for name in ("database.dump", "manifest.json"):
            self.assertEqual((path / name).read_bytes(), (downloaded / name).read_bytes())

    def test_catalog_paginates_and_ignores_unpublished_orphans(self):
        first = self.make_backup()
        second = self.make_backup()
        self.store.upload(first)
        self.store.upload(second)
        self.s3.objects[f"backups/{'0' * 32}/database.dump"] = b"orphan"
        self.s3.objects["backups/not-a-backup/manifest.json"] = b"ignore"
        self.assertEqual({r["backup_id"] for r in self.store.catalog()}, {first.name, second.name})

    def test_duplicate_upload_does_not_overwrite(self):
        path = self.make_backup()
        self.store.upload(path)
        original = dict(self.s3.objects)
        with self.assertRaisesRegex(LabError, "already exists"):
            self.store.upload(path)
        self.assertEqual(self.s3.objects, original)

    def test_duplicate_with_missing_archive_does_not_republish(self):
        path = self.make_backup()
        self.store.upload(path)
        del self.s3.objects[f"backups/{path.name}/database.dump"]
        with self.assertRaisesRegex(LabError, "already exists"):
            self.store.upload(path)
        self.assertNotIn(f"backups/{path.name}/database.dump", self.s3.objects)

    def test_partial_upload_not_listed_and_retry_does_not_replace(self):
        path = self.make_backup()
        self.s3.fail_manifest = True
        with self.assertRaisesRegex(LabError, "put_object"):
            self.store.upload(path)
        self.assertEqual(self.store.catalog(), [])
        self.assertIn(f"backups/{path.name}/database.dump", self.s3.objects)
        self.s3.fail_manifest = False
        with self.assertRaisesRegex(LabError, "already exists"):
            self.store.upload(path)

    def test_corrupt_local_archive_never_uploads(self):
        path = self.make_backup()
        (path / "database.dump").write_bytes(b"corrupt")
        with self.assertRaisesRegex(LabError, "SHA-256"):
            self.store.upload(path)
        self.assertEqual(self.s3.objects, {})

    def test_same_size_remote_corruption_never_publishes_download(self):
        path = self.make_backup()
        self.store.upload(path)
        key = f"backups/{path.name}/database.dump"
        current = self.s3.objects[key]
        self.s3.objects[key] = bytes([current[0] ^ 1]) + current[1:]
        root = self.root / "downloads"
        with self.assertRaisesRegex(LabError, "SHA-256"):
            self.store.download(path.name, root)
        self.assertEqual(list(root.iterdir()), [])

    def test_missing_remote_archive_cleans_stage(self):
        path = self.make_backup()
        self.store.upload(path)
        del self.s3.objects[f"backups/{path.name}/database.dump"]
        root = self.root / "downloads"
        with self.assertRaisesRegex(LabError, "get_object"):
            self.store.download(path.name, root)
        self.assertEqual(list(root.iterdir()), [])

    def test_remote_manifest_id_mismatch_rejected(self):
        path = self.make_backup()
        self.store.upload(path)
        key = f"backups/{path.name}/manifest.json"
        manifest = json.loads(self.s3.objects[key])
        manifest["backup_id"] = "0" * 32
        self.s3.objects[key] = json.dumps(manifest).encode()
        with self.assertRaisesRegex(LabError, "ID"):
            self.store.catalog()

    def test_download_refuses_existing_directory_and_invalid_id(self):
        path = self.make_backup()
        root = self.root / "downloads"
        existing = root / path.name
        existing.mkdir(parents=True)
        with self.assertRaisesRegex(LabError, "already exists"):
            self.store.download(path.name, root)
        with self.assertRaisesRegex(LabError, "Backup ID"):
            self.store.download("../bad", root)
        self.assertTrue(existing.is_dir())

    def test_https_required_for_external_endpoint(self):
        self.assertTrue(_is_loopback_endpoint("http://127.0.0.1:9000"))
        self.assertFalse(_is_loopback_endpoint("https://s3.example.com"))
        for bad in ("http://s3.example.com", "ftp://localhost", "http://user:pass@localhost", "http://localhost/path"):
            with self.subTest(bad=bad), self.assertRaises(LabError):
                _is_loopback_endpoint(bad)
