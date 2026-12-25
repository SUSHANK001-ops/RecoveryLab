# CLI reference

Run `python -m recoverylab` from the repository root. If installed from the Python wheel, the equivalent entry point is `recoverylab`. For the local seeded lab, keep the repository because it contains Compose files and sample policies.

```powershell
python -m recoverylab --help
python -m recoverylab verify --help
```

Global options precede the subcommand. `--compose-file` defaults to `compose.yaml`, `--timeout` defaults to 120 seconds per PostgreSQL command, and `--postgres-adapter` defaults to `compose`. The internal `local-recovery` adapter is for the isolated worker and supports only `verify` and `verify-s3`.

## Backup and verification

| Command | Purpose and options |
| --- | --- |
| `backup` | Create a backup directory. `--policy PATH`, `--backups-dir PATH` (default `backups`) |
| `run` | Create and immediately verify a backup. Same options plus `--reports-dir PATH` (default `reports`) |
| `verify BACKUP_DIR` | Restore and validate an existing local backup; optional `--reports-dir PATH` |

The backup directory contains `database.dump` and `manifest.json`. The stored policy controls verification. A report can be failed even if the archive restored successfully: the data checks or cleanup may have failed.

## Object storage

Install optional dependencies with `python -m pip install ".[s3]"`. Configure the local demo endpoint using the [storage guide](storage.md); never send actual AWS credentials to an arbitrary endpoint.

| Command | Purpose |
| --- | --- |
| `storage-init` | Create/check the disposable local bucket; remote bucket creation is refused |
| `upload BACKUP_DIR` | Publish archive and manifest in S3 without replacing existing objects |
| `catalog` | List published manifests and their backup IDs |
| `download BACKUP_ID` | Download/validate to a new directory; optional `--downloads-dir PATH` (default `downloads`) |
| `verify-s3 BACKUP_ID` | Verify the remote backup through a temporary validated local download; optional `--reports-dir PATH` |

Use the exact 32-character lowercase hexadecimal backup ID for remote operations, not a local path. Do not confuse the run ID (one verification) with the backup ID (archive identity). `verify-s3 --lab-fault` is restricted to the disposable local/in-cluster lab and changes only a private download.

Environment variables: `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_DEFAULT_REGION`, `RECOVERYLAB_S3_ENDPOINT`, `RECOVERYLAB_S3_BUCKET`, and `RECOVERYLAB_S3_PREFIX` (default `backups`). Boto3 resolves credentials; do not log or commit real Secrets.

## Kubernetes experiments

| Command | Purpose and options |
| --- | --- |
| `kubernetes-job BACKUP_ID` | Print a Job manifest (does not submit it). Options: `--name NAME`, `--image IMAGE` (default `recoverylab:1.0.0`), `--persist-reports`, `--lab-fault FAULT` |
| `kubernetes-benchmark BACKUP_ID` | Sequentially submit Jobs to the guarded local kind context. Options: `--runs N` (1-20, default 5), `--fault-drills`, `--job-timeout SECONDS` (default 660), `--output-dir PATH` (default `benchmarks`) |
| `scale-benchmark --rto-seconds S --rpo-seconds S` | Dedicated Compose-only scale and objective test. Options: `--sizes-mib 1 10 100 1024` (chosen subset), `--runs 1–10`, `--writes 1–20`, `--write-interval 0–10`, `--scale-timeout S`, `--output-dir DIR`. See [scale guide](scale-benchmark.md). |

Available private fixture fault names: `missing-archive`, `same-size-corruption`, `fingerprint-mismatch`. The benchmark additionally tests a missing S3 object and a clean final control. Keep the original archive unchanged.

The benchmark requires a bound report PVC and the HTTPS loopback API context `kind-recoverylab`. Ordinary generated Jobs always use namespace `recoverylab`; pick the intended context explicitly when using kubectl. Commands are documented in [Kubernetes Jobs](kubernetes.md) and [benchmarking](benchmarking.md).

## Metrics

| Command | Purpose |
| --- | --- |
| `metrics` | Print Prometheus exposition from reports; `--reports-dir PATH` |
| `serve-metrics` | Serve read-only metrics, default `127.0.0.1:8080`; `--reports-dir PATH`, `--listen 127.0.0.1` or `0.0.0.0`, `--port PORT` |

Use loopback for a local process. The in-cluster exporter listens on the Pod interface, exposes `/healthz` and `/metrics`, and is reached over its private Service. Do not expose the lab publicly.

## Results and exit codes

| Code | Meaning |
| --- | --- |
| 0 | Successful command, or benchmark with all expectations matched |
| 1 | Operational failure, failed verification or unmatched benchmark |
| 2 | CLI argument parsing failure |

In PowerShell check `$LASTEXITCODE` immediately after a Python command. JSON output is on stdout; diagnostic errors/progress are on stderr. The report distinguishes `passed`, `failed`, and stages that were not attempted. A failed Job is the correct result for an intentional negative drill. An aggregate passing benchmark means the negative cases failed exactly as designed.

Local output paths `backups/`, `reports/`, `downloads/`, `benchmarks/` and `dist/` are deliberately ignored by Git. Do not publish private archives or reports.
