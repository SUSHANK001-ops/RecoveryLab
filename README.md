# RecoveryLab

**Verify that a PostgreSQL backup can actually be recovered.**

RecoveryLab is an open-source infrastructure automation project, starting with PostgreSQL and a local Docker Compose lab. A successful backup is not proof of a successful recovery.

> v1.0.0 — local demonstration only. Not production-ready; use only disposable lab data and trusted archives.

## What RecoveryLab does

- Creates a PostgreSQL custom-format backup using `pg_dump`.
- Records the archive size, SHA-256 and a deterministic fingerprint of the seeded dataset.
- Restores a verified archive into a new database on a separate container.
- Checks the restored data and records the measured restore duration.
- Supports optional JSON policies with named table/column checks, minimum row counts and individual validation outcomes.
- Publishes, lists and retrieves backups in S3-compatible object storage, with archive integrity validation before recovery.
- Generates disposable Kubernetes recovery Jobs with a pod-local PostgreSQL sidecar and in-cluster S3 storage.
- Retains optional Kubernetes verification reports and exposes Prometheus metrics, Grafana dashboards and lab alert rules.
- Runs sequential Kubernetes recovery benchmarks and isolated fault drills with measured outcomes.
- Emits machine-readable JSON reports, fails with a non-zero exit code, and attempts cleanup even when recovery fails.

The default local workflow needs no cloud account, exposed database ports or extra Python packages. S3-compatible storage is optional.

## Architecture

```mermaid
flowchart LR
    A[(Source PostgreSQL)] -->|pg_dump| B[Archive + manifest]
    B --> C{Checksum matches?}
    C -->|Yes| D[(Disposable recovery database)]
    C -->|No| F[Failed report]
    D --> E{Dataset fingerprint matches?}
    E --> G[JSON report + cleanup]
```

In the Docker Compose lab, the source and recovery services have no network access and no published ports. The CLI reaches PostgreSQL tools through Docker Compose exec, using each container's local Unix socket. The recovery operations accept only generated database names; they never drop the source database.

## Quick start (Windows PowerShell, macOS or Linux)

Prerequisites: Python 3.11+, Docker Engine/Desktop running, Docker Compose v2. Open your terminal in this directory.

```powershell
docker compose up -d --wait
python -m recoverylab --help
python -m recoverylab run
```

The last command creates a backup in `backups/<id>/` and a report in `reports/<id>.json`. The printed JSON includes those paths. A passing run should report 1,000 verified sample records, successful cleanup and a measured restore duration; the actual duration depends on your machine.

### Configurable validation policies (v0.2)

```powershell
python -m recoverylab run --policy examples/policy.json
```

A policy specifies named checks, table names, selected columns, ordering columns, and optional minimum row counts. The bundled example validates both the content and IDs of the demo table. Several tables can be included by adding checks for existing application tables.

RecoveryLab captures expected fingerprints before and after the dump, records the policy and results in a version-2 manifest, then applies the stored policy after restoring. A single failed check fails the overall verification, but other checks still run and cleanup is attempted. A minimum row count below the configured threshold rejects the backup before publication.

No policy file is required at restore time. The default command without `--policy` continues to create and verify the original version-1 manifest format. See [policy format](docs/policies.md) for details.

### Verify an existing backup

```powershell
python -m recoverylab backup
# Substitute the backup directory printed by the command above:
python -m recoverylab verify backups/<backup-id>
```

The `<backup-id>` is a placeholder, not a literal PowerShell argument. Verification does not read the live source database.

### Optional object storage (v0.3)

Follow the [S3 storage and local RustFS lab guide](docs/storage.md) to configure the optional storage backend. The CLI supports `storage-init` (local bucket only), `upload`, `catalog`, `download`, and `verify-s3`. Both the archive and manifest are created conditionally; a published manifest indicates a catalog entry, while successful recovery is confirmed independently.

### Optional Kubernetes recovery Jobs (v0.4)

Follow the [kind deployment and recovery guide](docs/kubernetes.md) to run the verifier as a Kubernetes Job. The in-cluster RustFS service holds the archive, while a native PostgreSQL 17 sidecar provides a fresh recovery database for every Job. The worker requires neither Docker access nor a connection to the source database. Use Kubernetes 1.33+ and disposable trusted lab archives only.

### Optional recovery observability (v0.5)

Follow the [monitoring guide](docs/monitoring.md) to persist Kubernetes Job reports, scrape metrics with Prometheus, view the provisioned Grafana dashboard, and test a failed-recovery alert. The local CLI also supports `metrics` and `serve-metrics` for an existing report directory.

### Optional reliability benchmark and fault drills (v0.6)

Follow the [benchmarking guide](docs/benchmarking.md) to execute repeated recoveries, measure Job completion and validate controlled faults on disposable downloads without changing the published backup. The [verified Windows lab benchmark](docs/verification-v0.6.md) passed five baseline recoveries, detected four intentional faults, and passed a final recovery (median verification: 0.7848 s; median Job wall time: 10.402 s). These are small-lab measurements, not production RTOs.

### Optional Helm packaging

The [Helm chart and guide](docs/helm.md) package the v1.0.0 lab with configurable images, PVC sizes and optional Grafana. Use a fresh disposable namespace/cluster; do not install over the existing manual deployment. The chart and Python worker share version 1.0.0. See the [release notes](CHANGELOG.md) for validation evidence and release packaging.

### Run tests

```powershell
python -m unittest discover -s tests -v
$env:RECOVERYLAB_INTEGRATION = "1"
python -m unittest discover -s tests -v
Remove-Item Env:RECOVERYLAB_INTEGRATION
```

On a bash shell use `RECOVERYLAB_INTEGRATION=1 python -m unittest discover -s tests -v` instead of setting the PowerShell environment variable. The two integration tests require both lab services to be running; they cover a successful restore, same-size archive corruption, configurable policy checks and minimum-row rejection. An additional optional storage integration test exercises the full S3-compatible upload, catalog, download and actual PostgreSQL restore; see the [storage guide](docs/storage.md) for its environment. The remaining tests exercise the engine, policy parser, object-store adapter Kubernetes Job generator, report metrics exporter, private fault fixtures and benchmark orchestration. CI also includes a kind job for live cluster verification, monitoring assertions and mixed recovery experiments.

### Stop the lab

```powershell
docker compose down
```

This stops the containers; the named source volume is retained. Only when you want to delete all disposable lab volumes and reset the demo dataset, run `docker compose down --volumes`. Local backups and reports are still retained.

## Verified local results

See [v0.1 verification evidence](docs/verification-v0.1.md), [v0.2 verification evidence](docs/verification-v0.2.md), [v0.3.1 storage verification](docs/verification-v0.3.md), [v0.4 Kubernetes verification](docs/verification-v0.4.md), [v0.5 monitoring verification](docs/verification-v0.5.md), [v0.6 live benchmark verification](docs/verification-v0.6.md), and [Helm packaging verification](docs/verification-v1.0.md) for the actual Windows lab runs, test results and measurement limitations.

## Outputs and terminology

- **Backup manifest:** backup ID, capture timestamps, archive digest, size and expected dataset fingerprint.
- **Verification report:** run ID, integrity results, failure stage, measured restore time, cleanup status and error detail.
- **Restore duration:** wall-clock duration of the restore command, including process overhead. It is not a measured production recovery time objective (RTO).
- **Verification duration:** measured database verification workflow including creation, restore, data checks and cleanup, excluding S3 download, Pod scheduling and database startup.

See [architecture and design limits](docs/design.md) for the format and future Go migration.

## Roadmap

| Version | Scope |
|---|---|
| v0.1 | Local backup, restore, data validation and failure reports |
| v0.2 | Configurable validation policies and additional test scenarios |
| v0.3 | S3-compatible storage and backup catalog |
| v0.4 | Isolated Kubernetes recovery Jobs |
| v0.5 | Prometheus metrics, dashboards and alerts |
| v0.6 | Reliability benchmarks and fault injection in lab |
| v1.0 | Python lab milestone, Helm packaging and tagged release workflow |
| v2.0 | Go implementation with shared contract and parity tests |

## Limitations

Validation checks only explicitly selected columns and tables; it does not verify every database object or concurrent production workload. Fingerprints currently buffer the selected CSV in memory, so this is intended for small lab datasets. Before/after checks do not guarantee that a changing database snapshot matches the fingerprint. The SHA-256 digest detects accidental corruption but does not authenticate an archive; only restore backups you trust. Both servers use the same major PostgreSQL version. There is no production credentials management, retention policy, PITR, RPO assessment, cross-version compatibility, production Kubernetes hardening, automated report retention or external alert delivery yet. Cleanup is best-effort if Docker itself fails.

## License

MIT.
