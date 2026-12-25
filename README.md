# RecoveryLab

**A backup is only useful if it can be recovered.**

RecoveryLab is a Python-based PostgreSQL disaster-recovery verification lab. It turns a backup into measurable evidence: restore it in an isolated database, compare its contents against the backup-time validation contract, record the result, and make failures observable.

[CI](https://github.com/SUSHANK001-ops/RecoveryLab/actions/workflows/ci.yaml) · [v1.0.0 release](https://github.com/SUSHANK001-ops/RecoveryLab/releases/tag/v1.0.0) · [Documentation](docs/README.md) · [MIT license](LICENSE)

[![RecoveryLab CI](https://github.com/SUSHANK001-ops/RecoveryLab/actions/workflows/ci.yaml/badge.svg?branch=main)](https://github.com/SUSHANK001-ops/RecoveryLab/actions/workflows/ci.yaml)
[![Release](https://img.shields.io/badge/release-v1.0.0-2563eb)](https://github.com/SUSHANK001-ops/RecoveryLab/releases/tag/v1.0.0)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-17-4169E1?logo=postgresql&logoColor=white)](compose.yaml)
[![License](https://img.shields.io/badge/license-MIT-238636)](LICENSE)

> **Scope:** a reproducible development lab for disposable sample data and trusted backup archives. It is not a production backup service, a production security boundary, or an RTO/RPO guarantee.

## Why RecoveryLab?

A successful `pg_dump` proves that a command completed, not that an application can recover its data. RecoveryLab verifies archive integrity **and** restored table content, reports exactly where a recovery failed, and tests the monitoring response. All of this can run on a single laptop without a cloud account.

| Capability | Implementation |
| --- | --- |
| Backup & validation | PostgreSQL 17 custom-format archive; SHA-256, deterministic CSV fingerprints and optional JSON policies |
| Object storage | RustFS / S3-compatible API; conditional publication with a manifest marker |
| Isolated recovery | Fresh database in Compose or fresh PostgreSQL sidecar in a Kubernetes Job |
| Observability | Persisted JSON reports, Prometheus metrics and six alert rules, provisioned Grafana dashboard |
| Reliability experiments | Sequential control runs, isolated fault drills and measured latency |
| Delivery | GitHub Actions, Helm, Python wheel and source distribution, release checksums |

## Architecture

```mermaid
flowchart LR
    subgraph Host["Local workstation / CI"]
        S[(Source PostgreSQL 17)]
        CLI["Python CLI"]
        A["database.dump + manifest.json"]
        CLI -->|"pg_dump + fingerprint"| S
        S --> A
        A -->|"local verify"| L[(Separate recovery DB)]
    end
    subgraph Cluster["Disposable kind cluster"]
        O[(RustFS / S3)]
        subgraph J["Recovery Job Pod"]
            V["Verifier"]
            DB[(PostgreSQL sidecar)]
            V -->|"restore + validate + cleanup"| DB
        end
        R[(Report PVC)]
        E["Read-only exporter"]
        P["Prometheus"]
        G["Grafana"]
        O -->|"verified download"| V
        V -->|"JSON result"| R
        R --> E
        P -->|"scrape"| E
        G -->|"query"| P
    end
    A -->|"archive then manifest"| O
    L -->|"JSON result"| LR["Local reports"]
```

The worker does not connect back to the live source database. It checks the archive before restoring it and checks data against the stored manifest rather than today's source. [Design and file contracts](docs/design.md).

## Quick start: verify your first backup

**Requirements:** Python 3.11+, Docker Engine/Desktop and Docker Compose v2. Windows PowerShell commands below; the local Python commands also work on Linux/macOS.

```powershell
git clone https://github.com/SUSHANK001-ops/RecoveryLab.git
cd RecoveryLab
docker compose up -d --wait
python -m recoverylab --version
python -m recoverylab run --policy examples/policy.json
```

The source container seeds 1,000 demo rows on first initialization. The last command creates the archive in `backups/`, restores it into the separate recovery container, verifies both policy checks, cleans up the disposable database and writes a report under `reports/`.

Look for `status: passed`, `archive_integrity: passed`, `data_integrity: passed`, `cleanup: passed` and passing `validation_results` with 1,000 rows each. Actual IDs, hashes and timing depend on the backup/run. No extra Python dependency is needed for the Compose-only lab.

### Verify a backup again, without creating another one

```powershell
$backup = python -m recoverylab backup --policy examples/policy.json | ConvertFrom-Json
python -m recoverylab verify $backup.backup_dir
```

### Choose your next experiment

| Goal | Guide |
| --- | --- |
| Run the complete workflow on Windows | [Step-by-step operating guide](docs/usage.md) |
| Upload, list, download and verify S3 backups | [Object storage](docs/storage.md) |
| Run a recovery in Kubernetes | [Kubernetes Jobs](docs/kubernetes.md) |
| Monitor success, failure and freshness | [Prometheus & Grafana](docs/monitoring.md) |
| Repeat recoveries and prove failures are detected | [Reliability experiments](docs/benchmarking.md) |
| Compare realistic synthetic sizes and evaluate RTO/RPO | [Scale experiments](docs/scale-benchmark.md) |
| Install/validate a packaged stack | [Helm](docs/helm.md) |
| Understand every command and exit code | [CLI reference](docs/cli-reference.md) |
| Diagnose problems without deleting your data | [Troubleshooting](docs/troubleshooting.md) |

## v1.1 development: scale and recovery objectives

The separate scale lab adds reproducible 1, 10, 100 and opt-in 1,024 MiB logical payload experiments, bounded post-backup committed writes, explicit lab RTO/RPO targets and JSON/CSV comparisons. See [scale benchmark guide](docs/scale-benchmark.md). The hosted CI run verified 10 and 100 MiB with both lab objectives met; see [preliminary scale evidence](docs/verification-v1.1.md). Run the smaller experiment first; 1 GiB and laptop performance are still unmeasured.

## Verified results

The following are real results, not projected performance. A Windows kind lab ran five baseline recoveries, four controlled failure scenarios and a final intact recovery on 23 December 2026, using a 1,000-row PostgreSQL demo backup (worker v0.6.0). Version 1.0.0 retains the same behavior and passed its own CI suite.

| Experiment | Observed outcome |
| --- | --- |
| Baselines | 5 / 5 passed |
| Controlled faults | 4 / 4 detected at the expected stage |
| Final intact recovery | Passed |
| Monitoring drill | Failed-recovery alert fired, then resolved after a successful recovery |

| Measured duration | Min (s) | Median (s) | Max (s) |
| --- | ---: | ---: | ---: |
| Database restore | 0.0763 | 0.1562 | 0.2043 |
| Database verification | 0.4151 | 0.7848 | 0.9969 |
| End-to-end Kubernetes Job | 7.9069 | 10.4020 | 12.9713 |

Job time includes startup, scheduling, transfer and polling. Verification does not include those costs. Five observations are not enough for a stable p95 or any production recovery-time claim.

[Benchmark evidence](docs/verification-v0.6.md) · [Monitoring drill evidence](docs/verification-v0.5.md) · [v1.0 CI and release evidence](docs/verification-v1.0.md)

## Run tests and inspect CI

```powershell
python -m unittest discover -s tests -v
python lab/sync_helm_chart.py --check
```

65 unit tests passed in the release workspace; three integration tests require the opt-in PostgreSQL / S3 labs. See [test and CI instructions](docs/testing.md) for running all 68 locally and the five hosted CI jobs.

## Repository map

| Path | Responsibility |
| --- | --- |
| `recoverylab/` | CLI, orchestration, PostgreSQL adapter, validation policies, storage, metrics, Jobs and benchmarks |
| `compose.yaml` | Isolated sample source and recovery PostgreSQL containers |
| `compose.storage.yaml` | Optional loopback S3-compatible storage |
| `lab/` | Seed data, monitoring assertions and Helm-generation script |
| `examples/` | Sample validation policy |
| `kubernetes/` | Canonical storage, NetworkPolicy and monitoring manifests |
| `charts/recoverylab/` | Helm packaging generated from the canonical resources |
| `tests/` | Unit, contract and opt-in integration tests |
| `docs/` | Operation, architecture, troubleshooting and actual verification evidence |
| `.github/workflows/` | CI and tagged release pipeline |

## Safety, limitations and cleanup

Only restore trusted lab backups. SHA-256 detects mismatches but does not authenticate an archive. No production credentials, backup retention, PITR, snapshot-consistent verification, external notifications, or production network isolation are provided. The policy verifies selected tables/columns only. Reports and object storage use PVCs in the cluster; Grafana and Prometheus runtime storage is ephemeral.

```powershell
docker compose -f compose.storage.yaml down
docker compose down
```

These stop the local Compose services while preserving named volumes. Do not add `--volumes`, delete PVCs, or delete a kind cluster unless you intentionally want to remove its lab state. Helm is for a **fresh** lab; do not install over manually managed resources.

Python remains the active implementation; a Go port is deferred. See [changelog](CHANGELOG.md) and [documentation](docs/README.md).

## License

[MIT](LICENSE).
