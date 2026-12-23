# Recovery reliability experiments (v0.6)

RecoveryLab runs bounded, sequential Kubernetes recovery experiments using a previously published, trusted lab backup. It records actual outcomes, measured restore and verification durations, and observed Job completion wall time. The experiment is not a production load test or a measured service RTO.

## Prepare the existing monitored cluster

Reuse the [Kubernetes lab](kubernetes.md) and [monitoring setup](monitoring.md). RustFS, the original backup and the report PVC must already exist. Build/load the new worker, then update the exporter deployment:

```powershell
git pull --ff-only
python -m recoverylab --version
docker build --provenance=false --sbom=false -f Dockerfile.k8s -t recoverylab:0.6.0 .
kind load docker-image recoverylab:0.6.0 --name recoverylab
kubectl --context kind-recoverylab apply -k kubernetes/monitoring
kubectl --context kind-recoverylab -n recoverylab rollout status deployment/recoverylab-exporter --timeout=300s
```

The command refuses Kubernetes benchmark execution unless the selected context is named `kind-recoverylab`, its cluster API endpoint uses HTTPS on loopback, and the report PVC is Bound. It never uses the ambient current context or deletes existing Jobs. This guard reduces accidental targeting of non-lab clusters; it is not a production authorization boundary.

## Run baseline measurements

Set the ID of your published, trusted demo backup:

```powershell
$backupId = "YOUR_32_HEX_BACKUP_ID"
python -m recoverylab kubernetes-benchmark $backupId --runs 5
```

Use 1–20 baseline runs. Each Job starts a fresh PostgreSQL sidecar and uses the same published backup. Jobs run one at a time, preserving reports for Prometheus. Progress appears on stderr, and the output JSON on stdout includes the saved benchmark path.

The aggregate is stored under `benchmarks/<benchmark-id>.json` locally, separately from the report PVC. It includes the measured durations for each case and min/median/max for successful baselines. A nearest-rank p95 is provided only with at least 20 successful baseline observations. Even 20 observations are a limited sample, not a production percentile estimate.

## Run a mixed benchmark and fault drill suite

```powershell
python -m recoverylab kubernetes-benchmark $backupId --runs 5 --fault-drills
```

After the five baseline Jobs, the runner submits four controlled failure Jobs followed by a final unmodified recovery:

| Case | Expected stage | Expected database operations |
| --- | --- | --- |
| Missing S3 object | `storage_download` | No restore; cleanup not needed |
| Missing downloaded archive | `archive_integrity` | No restore; cleanup not needed |
| Same-size archive corruption | `archive_integrity` | Digest mismatch; no restore |
| Incorrect validation fingerprint | `data_integrity` | Restore completes; validation fails; cleanup passes |
| Final valid recovery | None | Complete and pass all integrity checks and cleanup |

The storage-missing case requests a newly generated, overwhelmingly unlikely existing backup key and requires the actual S3 missing-key error. The three injected cases modify only the verifier's private temporary download **after** its initial S3 checksum validation. No published object, original local backup or source database is modified. The fingerprint drill changes a recorded expectation to model a validation-contract mismatch; it does not alter database records.

The suite requires each failure to occur at its expected stage and checks job terminal condition, report identity, integrity results, restore behavior and cleanup. A random worker crash, authorization failure, failed cleanup or unrelated stage is not considered a successful fault drill. Individual failed Jobs remain Failed because monitoring should see the unsuccessful recovery, while the aggregate experiment status is Passed if every outcome matches its expectation.

The last successful control checks that the original object remains recoverable. The earlier failure counts remain in the dashboard; the latest report becomes successful. A quick automated drill may finish before the 30-second alert pending duration expires, so not every fault necessarily fires an alert. For an interactive firing-alert drill, follow the monitoring guide.

To reproduce a single explicit fault using a verified private download:

```powershell
python -m recoverylab kubernetes-job $backupId --name recoverylab-corruption-demo --persist-reports --lab-fault same-size-corruption | kubectl --context kind-recoverylab create -f -
kubectl --context kind-recoverylab -n recoverylab wait --for=condition=failed job/recoverylab-corruption-demo --timeout=660s
kubectl --context kind-recoverylab -n recoverylab logs job/recoverylab-corruption-demo -c verifier
```

The CLI restricts `--lab-fault` to local or explicitly enabled in-cluster demo endpoints; do not use real backups or production credentials. If a Job never reaches a terminal condition, the runner stops further submission, retains the completed evidence and leaves the Job for inspection. An interrupted run also retains the available aggregate result. Use a fresh command to run another experiment.

## Interpreting the measurements

- **restore_seconds:** measured wall duration of PostgreSQL restore alone, including process overhead.
- **verification_seconds:** measured database verification including creation, restore, validation and cleanup; excludes S3 transfer.
- **job_wall_seconds:** elapsed client wall time from immediately before Job creation until its terminal condition is observed. Includes scheduling, image pull (when needed), sidecar startup, download, database operations, Job completion and polling delay; excludes subsequent log fetching. Job wall times may include up to the polling interval plus API overhead.
- Baseline statistics exclude intentional fault cases and the final control. Fault durations are reported separately and unattempted stages remain null.
- The baseline is a single small workload on a single node, with repeated runs sharing image caches and hardware. Do not present the results as production RTO, RPO, throughput or database scalability evidence.

The updated live CI workflow runs the mixed suite and checks both recovered and failed report counters and alert resolution.
