# Scale experiments and recovery objectives (v1.1 development)

This milestone follows practitioner feedback to test recovery at larger dataset sizes and against explicit recovery objectives. It is a local reliability experiment, not a production disaster-recovery service. The v1.0 Kubernetes fault drills and existing backup/report formats remain unchanged.

## 1. What the experiment measures

| Measurement | Definition |
| --- | --- |
| Requested payload | Exactly 1, 10, 100, or 1,024 MiB of synthetic text (1 MiB = 1,048,576 bytes). 1 MiB is intended for smoke tests. |
| Physical size | PostgreSQL table including indexes and whole database size, measured separately in bytes. |
| Archive size | Actual compressed pg_dump archive bytes; not the logical payload. |
| Backup time | Existing backup duration, including before/after fingerprint checks and archive creation. |
| Restore time | Time spent inside pg_restore, excluding database creation and validation. |
| Verification time | Existing engine duration from manifest validation through cleanup; excludes report publication. |
| Lab RTO measurement | Host monotonic wall time starting immediately after the simulated incident is recorded, through local database creation, archive verification, restore, validation, cleanup and report publication. It excludes Kubernetes scheduling, failover, application readiness and production network overhead. |
| Lab RPO measurement | Database-server timestamp difference between the simulated incident and the last included ledger checkpoint, only when verified restored data matches the checkpoint contract. |
| Missing test writes | Number of acknowledged ledger events committed after backup and before the incident that are absent from the verified backup. Distinct from RPO (time). |

A run passes only when the archive, restore, selected data and cleanup pass **and** the measured RTO/RPO meet the user-supplied targets. An intact but older backup can legitimately miss RPO. A failed recovery cannot meet either objective. These thresholds are chosen lab objectives, not production service guarantees.

### Write workload

For each run, the source commits a checkpoint, takes a backup while the source is stable (the existing engine rejects changes during backup), then commits a bounded series of events with a configurable interval. A simulated incident is recorded using the same source server clock. The recovered ledger and payload must match the archived policies; the original source is never destroyed. This is an append-only **post-backup** workload, not a concurrent-write-safe backup/PITR implementation. No WAL archiving or application failover is measured. The event timestamp is assigned before commit; checkpoint age is a conservative lab measure, not a database commit timestamp.

The source fixture uses deterministic MD5-derived text chunks only for data generation—not security. Integrity checking remains SHA-256 over exact CSV bytes, spooled to a temporary disk file instead of retaining full large exports in RAM. PostgreSQL sorting, archive compression, temporary disk files and I/O still have costs. Keep other workloads quiet when comparing results.

## 2. Start a separate sandbox

Run from the repository root; Docker Desktop must be running. No AWS, RustFS, kind or existing cluster is required.

```powershell
docker compose -p recoverylab-scale -f compose.scale.yaml up -d --wait
docker compose -p recoverylab-scale -f compose.scale.yaml ps
```

The source, marker, named volume and recovery service belong to **recoverylab-scale**, not the original recoverylab project. Scale seeding replaces only the synthetic tables in this dedicated source after checking its marker. Do not point it at real data or run two scale experiments concurrently. The CLI has a local lock; if it is stale after a crash, confirm no benchmark is active before removing the named lock file printed in the error.

Check free disk space on the host, Docker VM and temporary directory before starting. Use 1 MiB first, then 10 and 100 MiB. A 1 GiB logical payload needs several GiB for database, compressed archive, sorting, temporary CSV and retained runs; keep at least 10 GiB free for a single run and stop if disk pressure rises. Actual requirements vary. The experiment keeps its artifacts and does not automatically delete them.

## 3. Run controlled experiments

Smoke test:

```powershell
python -m recoverylab scale-benchmark --sizes-mib 1 --runs 1 --rto-seconds 120 --rpo-seconds 180 --writes 2 --write-interval 1
```

Scale comparison (start here after the smoke test passes):

```powershell
python -m recoverylab scale-benchmark --sizes-mib 10 100 --runs 3 --rto-seconds 120 --rpo-seconds 180 --writes 3 --write-interval 1
```

Opt-in 1 GiB logical payload, only after checking disk and smaller results:

```powershell
python -m recoverylab scale-benchmark --sizes-mib 1024 --runs 1 --rto-seconds 600 --rpo-seconds 900 --writes 3 --write-interval 1 --scale-timeout 1800
```

These are example lab thresholds, not pre-determined results. Choose a target before the experiment, not afterward. Exit code 1 means a validation error, operational failure, incomplete suite or objective miss; inspect JSON rather than assuming the archive itself is corrupt.

To intentionally demonstrate RPO non-compliance without corrupting a backup, run 1 MiB with a 1-second RPO and three writes separated by two seconds. The intact recovery should verify but the benchmark should return failed with `rpo_met: false`:

```powershell
python -m recoverylab scale-benchmark --sizes-mib 1 --runs 1 --rto-seconds 120 --rpo-seconds 1 --writes 3 --write-interval 2
```

For archive corruption and other fault investigation, [run the existing isolated Kubernetes fault suite](benchmarking.md). The opt-in scale integration test also mutates a private temporary archive and checks that restoration is blocked before creating a recovery database.

## 4. Inspect evidence

Each unique `benchmarks/scale-<id>/` directory contains:

- `summary.json`: input settings, measured size, checkpoint and incident timestamp, objective status, stage and errors for each run, min/median/max grouped by size.
- `comparison.csv`: compact run-level measurements suitable for Excel or plotting.
- `backups/<id>/`: original local backup and manifest.
- `reports/<run-id>.json`: existing verification report with the full policy checks and exact failure stage.

Never discard failed runs or mix failed observations into successful timing statistics. Inspect `error`, `stage`, `failure_stage`, `recovery_verified`, `rto_met` and `rpo_met`. Compare samples of equal size, targets and machine configuration. Report sample count and min/median/max; three observations do not support a reliable tail percentile.

CI runs real 1/10 MiB integration tests and a separate 10/100 MiB one-run comparison. The CI job saves JSON, CSV and verification reports as an artifact, not database archives. Results must be checked after the run; a green unit test does not constitute a scale benchmark.

## 5. Optional recurring verification

For a local scheduled demonstration, test `powershell -File lab/run_scale_scheduled.ps1` manually first. In Windows Task Scheduler, create a task that runs the script daily while logged in and Docker Desktop is running:

- Program: `powershell.exe`
- Arguments: `-NoProfile -File "D:\RecoveryLab\lab\run_scale_scheduled.ps1"` (adjust repository path if needed).
- Configure **Do not start a new instance** if it is already running.
- Review Task Scheduler status and new benchmark directories; the script returns the CLI exit code.

This is opt-in: merely checking out the repository does not schedule anything, start containers or consume cloud resources. Keep only the artifacts you need; the script does not silently prune or delete your data.

Stop the dedicated lab without deleting its volume:

```powershell
docker compose -p recoverylab-scale -f compose.scale.yaml down
```

Do not add `--volumes` unless you intentionally want to delete the synthetic scale source. Every fresh scale benchmark reseeds the synthetic tables. The original Compose lab and Kubernetes storage are not affected.

## 6. Publish evidence responsibly

The earlier 1,000-row benchmark and [preliminary hosted CI 10/100 MiB observations](verification-v1.1.md) are verified evidence; the latter has just one run per size and is not a laptop benchmark. Record your machine, PostgreSQL version, dataset logical/physical/archive size, configuration, selected targets and actual results before announcing v1.1. This branch does not claim that 1 GiB has been tested.
