# Object storage and backup catalog (v0.3)

RecoveryLab can publish trusted local backup artifacts to an S3-compatible endpoint and later download and verify them. The PostgreSQL engine remains independent of storage.

## Run the optional local RustFS lab

Use disposable sample data only. The lab uses the official RustFS 1.0.7 image from Docker Hub. The S3 API is bound to loopback and the console is disabled. The previously pinned MinIO image returned HTTP 401 during registry pulls, so v0.3.1 replaces the local backend without changing the S3 API or backup format. Existing local backups remain valid. The storage volume is separate from the old MinIO volume; if an earlier MinIO instance contains data, retain its volume and transfer objects explicitly rather than mounting it into RustFS. For production, use a properly secured, maintained storage deployment.

From the project root in PowerShell:

```powershell
python -m pip install ".[s3]"
docker compose up -d --wait
docker compose -f compose.storage.yaml up -d

$env:AWS_ACCESS_KEY_ID = "recoverylab"
$env:AWS_SECRET_ACCESS_KEY = "recoverylab-local-demo-only"
$env:AWS_DEFAULT_REGION = "us-east-1"
$env:RECOVERYLAB_S3_ENDPOINT = "http://127.0.0.1:9000"
$env:RECOVERYLAB_S3_BUCKET = "recoverylab"

python -m recoverylab storage-init
```

The credentials above are deliberately public local-demo defaults. Never use them outside the isolated lab, never send real AWS credentials to a third-party endpoint, and never commit secrets. If storage is still starting, wait until the following returns a successful status before initializing the bucket:

```powershell
(Invoke-WebRequest -Uri "http://127.0.0.1:9000/health" -UseBasicParsing).StatusCode
```

To change the host port, set `RECOVERYLAB_STORAGE_PORT` before starting Compose and use the matching endpoint. To override the demo credentials, set `RECOVERYLAB_STORAGE_USER` and `RECOVERYLAB_STORAGE_PASSWORD` before starting it, then update the two corresponding AWS environment variables.

## Create, upload, list and verify

```powershell
$backup = python -m recoverylab backup --policy examples/policy.json | ConvertFrom-Json
python -m recoverylab upload $backup.backup_dir
python -m recoverylab catalog
$backupId = Split-Path $backup.backup_dir -Leaf
python -m recoverylab verify-s3 $backupId
```

The last command uses the backup ID (the final folder name), not a filesystem path; alternatively copy the backup ID printed by upload or catalog. The following workflow can be used with a preexisting backup and explicit backup ID as well:

```powershell
python -m recoverylab download BACKUP_ID
python -m recoverylab verify downloads/BACKUP_ID
```

Replace BACKUP_ID with the actual 32-character lowercase hexadecimal ID. The `download` command retains validated artifacts under downloads; `verify-s3` uses a temporary download directory and saves a verification report.

## S3 artifact layout

```text
s3://recoverylab/backups/<backup-id>/database.dump
s3://recoverylab/backups/<backup-id>/manifest.json
```

Both writes use conditional creation, not replacement. The archive is uploaded first and the manifest is written last as the publication marker. Catalog enumeration follows S3 pagination and includes only correctly named, parseable published manifests. Listing a manifest is not proof of recoverability. Verification requires successfully downloading and hashing the archive and then restoring it.

A failed manifest upload can leave an uncatalogued archive. The tool intentionally does not overwrite or delete objects; use a fresh backup ID for another attempt and manage orphan retention separately. Download refuses to replace an existing directory and publishes local files only after the manifest ID, length and content SHA-256 have been validated.

## Existing remote buckets

The lab uses normal boto3 credential discovery and supports an explicitly configured HTTPS endpoint, preexisting bucket and optional `RECOVERYLAB_S3_PREFIX` (default backups). Remote bucket creation is refused. Use least-privilege permissions scoped to the selected bucket and prefix (ListBucket, GetObject, PutObject), an appropriate region, TLS, encryption, retention and access logging. No real AWS bucket is needed or created by the local lab.

The S3-compatible provider must support conditional PutObject with If-None-Match. The current storage integration is designed for the local RustFS service, not an independently verified AWS deployment. SDK/server combinations may differ. The lab caps archives at 512 MiB and manifests at 1 MiB, uses single-object uploads, and does not yet configure encryption, retention, retries for partial publications, multipart transfers, or lifecycle deletion. Hashes detect accidental corruption but do not authenticate an archive.

## Tests and stopping the lab

```powershell
$env:RECOVERYLAB_INTEGRATION = "1"
$env:RECOVERYLAB_STORAGE_INTEGRATION = "1"
python -m unittest discover -s tests -v
Remove-Item Env:RECOVERYLAB_INTEGRATION
Remove-Item Env:RECOVERYLAB_STORAGE_INTEGRATION

docker compose -f compose.storage.yaml down
```

The object-storage integration test uses a unique tests/ prefix in the local bucket and retains its small synthetic artifacts; it does not delete remote objects. Docker volumes retain local object storage and source data. Use the storage Compose file with `down --volumes` only if you explicitly intend to erase the entire disposable object-storage lab.
