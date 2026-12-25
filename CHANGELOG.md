# Changelog

## Unreleased — v1.1 scale experiments

- Dedicated disposable PostgreSQL scale lab: 1, 10, 100 and opt-in 1,024 MiB logical payloads.
- Explicit RTO/RPO targets, acknowledged post-backup writes, measured checkpoint age and missing test events.
- Disk-spooled streaming CSV SHA-256 fingerprints, per-run JSON/CSV comparisons and retained failure evidence.
- Opt-in recurring local verification script and real PostgreSQL CI scale integration.
- No new performance claims before actual runs; existing v1.0 release and Go deferral unchanged.

## 1.0.0 — Python lab milestone

RecoveryLab's first complete, reproducible Python **lab** milestone. It is not a production backup service or production recovery-time guarantee.

- PostgreSQL 17 backup, isolated restore, archive checksums, data fingerprints, configurable table/column policies, machine-readable reports and cleanup checks.
- S3-compatible catalog with conditional publication and verified retrieval.
- Kubernetes recovery Jobs with a disposable PostgreSQL sidecar, retained JSON reports, Prometheus metrics and a provisioned Grafana dashboard.
- Five-run baseline benchmark and four private fault scenarios (missing object, missing archive, same-size corruption, and a data fingerprint mismatch), followed by a clean recovery.
- Helm chart 1.0.0 for storage and monitoring, with schema-validated options, configuration checksums, existing Secrets, optional Grafana, and PVC retention on uninstall.
- Python wheel, source distribution and Helm archive release workflow, with SHA-256 checksums.

The release preserves existing backup/manifest and report formats. It intentionally retains the fixed disposable lab namespace, no default externally exposed services, and trusted-archive-only limitation.

### Validation evidence

- [Actual local v0.6 benchmark](docs/verification-v0.6.md): five of five baseline recoveries and four of four expected faults, followed by a successful control recovery.
- [Helm validation evidence](docs/verification-v1.0.md): Helm 4.1.4 strict lint and package on Windows; all five CI jobs passed against the preceding chart and worker, including fresh Helm installation and retention checks. The version-bumped source is independently tested by CI before creating a release tag.

### Next milestone

Implement Go incrementally using the Python implementation and its tests as the reference contract. Do not remove Python or change the backup/report formats merely to support a language migration.
