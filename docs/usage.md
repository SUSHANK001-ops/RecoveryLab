# End-to-end operating guide (Windows PowerShell)

This guide runs RecoveryLab 1.0.0 on a laptop using disposable data. It is intentionally staged: stop at the first stage that meets your goal. You do not need AWS, an EKS cluster, a public website, or Go.

## 0. Choose your starting point

- **Fresh clone:** start at stage 1.
- **Existing Compose lab:** keep its data volume; skip cloning and start with `docker compose up -d --wait`.
- **Existing kind lab:** keep the `kind-recoverylab` cluster, RustFS and report PVCs. Do not create a second cluster unless intentionally testing Helm, and do not install Helm over the manually applied manifests.
- **Only using the release package:** download from the [v1.0.0 release](https://github.com/SUSHANK001-ops/RecoveryLab/releases/tag/v1.0.0). The Python source distribution contains the lab files; the wheel contains the CLI. For this tutorial, cloning the repository is simplest.

Check prerequisites with:

```powershell
python --version
docker version
docker compose version
git --version
```

For Kubernetes experiments also check `kind version`, `kubectl version --client`, and optionally `helm version`. Kubernetes 1.33+ is required for native sidecars.

## 1. Local backup and restore

For a new checkout:

```powershell
git clone https://github.com/SUSHANK001-ops/RecoveryLab.git
cd RecoveryLab
```

For an existing checkout, instead use `git pull --ff-only` from its root. Start PostgreSQL and verify sample data:

```powershell
docker compose up -d --wait
docker compose ps
python -m recoverylab --version
python -m recoverylab run --policy examples/policy.json
```

The source and recovery containers use no external network. The source has a persisted database seeded by `lab/init.sql` on initial startup. The Python adapter executes PostgreSQL utilities inside the correct container. It creates a new recovery database for each run, verifies it and drops only the generated recovery database. The JSON output identifies the new archive and report.

To keep a backup ID for subsequent experiments:

```powershell
$backup = python -m recoverylab backup --policy examples/policy.json | ConvertFrom-Json
$backupDir = $backup.backup_dir
$backupId = Split-Path $backupDir -Leaf
Get-ChildItem $backupDir
python -m recoverylab verify $backupDir
```

Keep these variables in this terminal. `$backupId` is the actual archive ID, not the report run ID. You can replace these variables with the path/ID of a trusted existing backup if reopening PowerShell.

Expected: archive and data integrity and cleanup pass, and both policy checks match 1,000 demo rows. Inspect `manifest.json` and the returned report path. Never edit the original archive or stored manifest to make a failed run pass.

## 2. Optional S3 storage on Compose

```powershell
python -m pip install ".[s3]"
docker compose -f compose.storage.yaml up -d
(Invoke-WebRequest -Uri "http://127.0.0.1:9000/health" -UseBasicParsing).StatusCode
```

Wait for status 200. The following credentials are public local-demo defaults, never real AWS credentials:

```powershell
$env:AWS_ACCESS_KEY_ID = "recoverylab"
$env:AWS_SECRET_ACCESS_KEY = "recoverylab-local-demo-only"
$env:AWS_DEFAULT_REGION = "us-east-1"
$env:RECOVERYLAB_S3_ENDPOINT = "http://127.0.0.1:9000"
$env:RECOVERYLAB_S3_BUCKET = "recoverylab"
$env:RECOVERYLAB_S3_PREFIX = "backups"
python -m recoverylab storage-init
python -m recoverylab upload $backupDir
python -m recoverylab catalog
python -m recoverylab verify-s3 $backupId
```

Archive objects are published first and manifests last. The verification downloads, validates and restores the backup; a catalog entry alone is not proof. To retain a download, use `python -m recoverylab download $backupId`; do not overwrite an existing download directory. If an archive is already published, inspect the catalog and verify it rather than uploading the same ID unnecessarily.

## 3. Kubernetes and monitoring - choose one deployment method

**Manual/Kustomize path (recommended for the existing local lab).** Follow [Kubernetes setup](kubernetes.md) to create the cluster only if absent, build and load `recoverylab:1.0.0`, pre-pull the registry images, create the namespace and demo Secret, and start cluster RustFS. This is a distinct store from the Compose service.

For someone who already ran v0.6 locally, retain the PVCs and existing deployments. Update the worker and exporter on the same manual deployment:

```powershell
kubectl --context kind-recoverylab get nodes
docker build --provenance=false --sbom=false -f Dockerfile.k8s -t recoverylab:1.0.0 .
kind load docker-image recoverylab:1.0.0 --name recoverylab
kubectl --context kind-recoverylab apply -k kubernetes/monitoring
kubectl --context kind-recoverylab -n recoverylab rollout status deployment/recoverylab-exporter --timeout=600s
kubectl --context kind-recoverylab -n recoverylab rollout status deployment/recoverylab-prometheus --timeout=900s
```

For a **fresh** cluster, complete the [storage and Secret setup](kubernetes.md) before running the monitoring commands. Then follow the [Grafana setup](monitoring.md#4-optional-provisioned-grafana-dashboard) if you want the dashboard.

**Helm path (alternative for a fresh cluster only).** Follow [Helm installation](helm.md) to create a separate `kind-recoverylab-helm` context, install Secrets externally and deploy the packaged chart. That separately named context supports individual Jobs, but the benchmark is restricted to the `kind-recoverylab` context. Don't run the manual apply commands over a Helm-owned deployment, or the reverse.

## 4. Move the same backup into cluster storage

The following assumes the existing **manual** `kind-recoverylab` context. In a separate terminal, leave the port-forward running:

```powershell
kubectl --context kind-recoverylab -n recoverylab port-forward svc/rustfs 19000:9000
```

In the command terminal use the credentials from stage 2, but change the endpoint:

```powershell
$env:RECOVERYLAB_S3_ENDPOINT = "http://127.0.0.1:19000"
(Invoke-WebRequest -Uri "http://127.0.0.1:19000/health" -UseBasicParsing).StatusCode
python -m recoverylab storage-init
python -m recoverylab catalog
```

If `$backupId` does not exist in this cluster catalog, publish it using `python -m recoverylab upload $backupDir`. If it is already there, reuse it. Do not mix the local Compose and cluster endpoints (9000 vs 19000).

## 5. Verify an isolated Kubernetes Job

Use a fresh Job name each time. The following generates one by timestamp:

```powershell
$job = "recoverylab-check-" + (Get-Date -Format "yyyyMMddHHmmss")
python -m recoverylab kubernetes-job $backupId --name $job --persist-reports | kubectl --context kind-recoverylab create -f -
kubectl --context kind-recoverylab -n recoverylab wait --for=condition=complete job/$job --timeout=660s
kubectl --context kind-recoverylab -n recoverylab logs job/$job -c verifier
```

The Job uses pod-local PostgreSQL, and the worker never needs source access. A healthy run ends Complete; the persistent report is retained independently of the Job. The `--persist-reports` flag requires the report PVC from monitoring.

## 6. Inspect the monitoring pipeline

Open two separate PowerShell terminals and keep them running:

```powershell
kubectl --context kind-recoverylab -n recoverylab port-forward svc/recoverylab-prometheus 19090:9090
```

```powershell
kubectl --context kind-recoverylab -n recoverylab port-forward svc/recoverylab-grafana 13000:3000
```

Open Prometheus at [127.0.0.1:19090](http://127.0.0.1:19090) and query `up{job="recoverylab"}`, `recoverylab_last_run_success`, and `recoverylab_report_count{status="passed"}`. Use Grafana at [127.0.0.1:13000](http://127.0.0.1:13000), admin and the demo password you set in the monitoring guide. Select the RecoveryLab dashboard.

Metrics come from retained JSON reports, not the existence of backups. Wait for a scrape after changing the latest report. A skipped integrity stage is not the same as a failed check. Missing metrics should be investigated, not interpreted as a success.

## 7. Prove failures are detected

An intentionally missing object causes a real failed download report, without attempting restore. For a live alert firing and resolution demo, follow [monitoring.md](monitoring.md#5-validate-a-failure-alert).

To exercise the full suite using the valid published backup ID:

```powershell
python -m recoverylab kubernetes-benchmark $backupId --runs 5 --fault-drills
```

Expect five successful baselines, four expected failed Jobs, and a final successful recovery. A failed fault Job is intentional; the aggregate is successful only if its expected stage and cleanup match. The benchmark JSON is written to `benchmarks/`. Read the summary, not just the Kubernetes Failed count.

## 8. Helm validation and release

No cluster changes are required to package:

```powershell
helm lint charts/recoverylab --namespace recoverylab --kube-version 1.33.1 --strict
New-Item -ItemType Directory -Force dist | Out-Null
helm package charts/recoverylab --destination dist
```

Expected archive: `dist/recoverylab-1.0.0.tgz`. Use the [published release](https://github.com/SUSHANK001-ops/RecoveryLab/releases/tag/v1.0.0) for distribution and [testing documentation](testing.md) for CI/release details.

## 9. Stop without losing evidence

Stop each port-forward with Ctrl+C. Stop Compose services using `docker compose -f compose.storage.yaml down` and `docker compose down` (no `--volumes`). Leave Kubernetes PVCs and clusters intact if you will resume later. Back up your evidence separately before any storage cleanup. Complete Jobs have a TTL and may disappear, but reports mounted on the report PVC survive Job deletion.

See [troubleshooting](troubleshooting.md) if any stage fails. Capture the exact command and logs, not credentials.
