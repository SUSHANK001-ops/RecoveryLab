# Design notes

## Separation of responsibilities

- `postgres.py`: PostgreSQL tool operations using Docker Compose or a recovery-only local adapter for the Job's sidecar.
- `policy.py`: declarative policy parser and deterministic SELECT/COPY query construction.
- `engine.py`: orchestration and serialization; accepts a PostgreSQL adapter protocol.
- `storage.py`: optional S3-compatible publication, catalog and integrity-checked downloads.
- `kubernetes.py`: generation of a disposable recovery Job, optionally persisting reports.
- `metrics.py`: bounded, read-only report parsing and low-cardinality Prometheus gauge exposition.
- `faults.py`: isolated, explicit faults on verified temporary S3 downloads.
- `benchmark.py`: local kind context checks, sequential Job orchestration, expected-stage assertions and summary statistics.
- `__main__.py`: argument parsing, output and exit codes.
- `tests/`: unit tests with an injected fake adapter and opt-in real PostgreSQL integration tests.

A fresh recovery database receives a randomly generated name. Restore uses no owner or ACL restoration, no cleanup of existing objects, and aborts on errors. Source operations are limited to fingerprinting and backup. The Compose demo runs both database containers without external networking. Kubernetes uses a pod-local recovery database, separately deployed RustFS storage and an optional reports PVC.

## Backup and report contracts

The version-1 backup directory contains exactly the logical inputs:

- `database.dump`: PostgreSQL custom-format archive.
- `manifest.json`: JSON object with `schema_version` (1), `backup_id` (32 lowercase hex characters), `started_at`, `completed_at` (UTC timestamp), `archive_name` (database.dump), `archive_bytes` (positive integer), `archive_sha256` (lowercase hex), `expected_fingerprint` (rows, sha256) and `backup_seconds` (nonnegative seconds).

The fingerprint is SHA-256 over the exact UTF-8 bytes emitted by PostgreSQL COPY in CSV format for the seeded table ordered by id, together with the parsed CSV row count. This works for the deterministic lab schema, not arbitrary databases.

Reports are JSON objects with schema_version, run_id, backup_id, started_at, completed_at, status, archive_integrity, data_integrity, cleanup, restore_seconds, verification_seconds, expected_fingerprint, actual_fingerprint, failure_stage, error, and cleanup_error. Unavailable values are null. CLI exit 0 means successful command, 1 means operational failure, and 2 means argument parsing failure. Non-success reports must not be interpreted as evidence of successful recovery.

A future implementation must accept both version-1 and version-2 backup formats, use their corresponding fingerprint algorithms and return equivalent statuses and exit codes. Durations, timestamps and generated IDs will differ; normalize those when comparing implementations. Python remains the sole active implementation.

## Policy-enabled manifests and reports

Explicit `--policy` uses manifest schema version 2. The archive metadata is unchanged, but `expected_fingerprint` is replaced by `validation_policy` (policy schema version 1) and `expected_checks` (check name to fingerprint map). Each declared check must have exactly one matching expected fingerprint and meet its minimum row count. The verification report has schema version 2 and a `validation_results` array with each check's name, min_rows, expected, actual, status and error. Legacy fingerprint fields are null for policy-enabled reports. Each check fingerprints the exact UTF-8 CSV bytes, sorting selected columns as text under C collation, with explicit null ordering. See [policy format](policies.md).

## Object storage contract

Version 1 and 2 manifests and archives retain their original formats in object storage. An object prefix per backup ID contains the archive and a manifest publication marker. Conditional creation preserves existing keys; a download verifies size, SHA-256 and manifest ID before local publication. See [storage](storage.md) for the lab and provider constraints.

## Workload lifecycle and safety boundaries

The Job starts a native PostgreSQL sidecar, restores into a generated database, records an outcome and attempts cleanup. The sidecar and its database volume disappear when the Pod terminates; the optional report PVC remains. The exporter does not need credentials or write access to backups or reports. Prometheus reads the exporter and evaluates example alert rules; Grafana queries Prometheus. Helm packages the canonical manifests, and a generator plus CI protects against drift.

For production, stronger integrity/authentication, snapshot consistency, privilege isolation, restore resource limits and audited retention must be designed and tested first. Python remains the maintained implementation; a Go port is deferred.
