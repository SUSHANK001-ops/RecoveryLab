# Design notes: v0.1

## Separation of responsibilities

- `postgres.py`: implementation of PostgreSQL tool operations using Docker Compose.
- `engine.py`: orchestration and serialization; accepts a PostgreSQL adapter protocol.
- `__main__.py`: argument parsing, output and exit codes.
- `tests/`: unit tests with an injected fake adapter and an opt-in real PostgreSQL integration test.

A fresh recovery database receives a randomly generated name. Restore uses no owner or ACL restoration, no cleanup of existing objects, and aborts on errors. Source operations are limited to fingerprinting and backup. The demo runs both containers without external networking.

## Contracts for a future Go implementation

The version-1 backup directory contains exactly the logical inputs:

- `database.dump`: PostgreSQL custom-format archive.
- `manifest.json`: JSON object with `schema_version` (1), `backup_id` (32 lowercase hex characters), `started_at`, `completed_at` (UTC timestamp), `archive_name` (database.dump), `archive_bytes` (positive integer), `archive_sha256` (lowercase hex), `expected_fingerprint` (rows, sha256) and `backup_seconds` (nonnegative seconds).

The fingerprint is SHA-256 over the exact UTF-8 bytes emitted by PostgreSQL COPY in CSV format for the seeded table ordered by id, together with the parsed CSV row count. This works for the deterministic lab schema, not arbitrary databases.

Reports are JSON objects with schema_version, run_id, backup_id, started_at, completed_at, status, archive_integrity, data_integrity, cleanup, restore_seconds, verification_seconds, expected_fingerprint, actual_fingerprint, failure_stage, error, and cleanup_error. Unavailable values are null. CLI exit 0 means successful command, 1 means operational failure, and 2 means argument parsing failure. Non-success reports must not be interpreted as evidence of successful recovery.

A Go implementation should accept the same version-1 backup format, use the same fingerprint algorithm and return equivalent statuses and exit codes. Durations, timestamps and generated IDs will differ; normalize those when comparing implementations.

## Next milestone

Add versioned, configurable validation queries and integration tests for more restore failures. Keep backups immutable after publication. For production, stronger integrity/authentication, snapshot consistency, privilege isolation, restore resource limits and audited retention must be designed and tested first.
