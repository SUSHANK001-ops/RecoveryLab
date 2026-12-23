# Run a disposable recovery Job on kind (v0.4+)

This is a **local, non-production lab** for trusted demo backups, with Kubernetes 1.33 or newer (native sidecar support). It uses the existing Python verifier and archive format. Use a dedicated kind cluster, not an existing EKS or production cluster.

## Architecture

- RustFS runs in a Deployment with a persistent volume and a private ClusterIP Service.
- The CLI generates a Kubernetes Job for a particular published backup ID. Generation alone does not contact Kubernetes.
- A native PostgreSQL 17 sidecar starts first, uses an ephemeral volume, and listens only on the Pod loopback interface.
- The verifier downloads and validates the archive, creates a generated recovery database, restores it, checks the stored policy and attempts cleanup. Its exit code determines Job success. Kubernetes automatically stops the sidecar when the verifier completes.
- The worker never needs the source database, a Docker socket or the Kubernetes API. Credentials are provided by a lab Secret rather than embedded in Job manifests.

## 1. Prepare the local cluster

Install Docker Desktop, kind, kubectl and Python 3.11+ first. From the repository root, run PowerShell:

```powershell
kind get clusters
# Only if the recoverylab cluster does not exist:
kind create cluster --name recoverylab --wait 180s
kubectl --context kind-recoverylab get nodes
python -m pip install ".[s3]"
docker build --provenance=false --sbom=false -f Dockerfile.k8s -t recoverylab:0.5.0 .
kind load docker-image recoverylab:0.5.0 --name recoverylab
docker exec recoverylab-control-plane crictl pull docker.io/rustfs/rustfs:1.0.7
docker exec recoverylab-control-plane crictl pull docker.io/library/postgres:17-bookworm
```

Use a recent kind release whose default Kubernetes version is at least 1.33, and a kubectl client within one minor version of the server. Registry images are pulled directly into the node: importing multi-platform images from Docker can fail with a missing content digest. These pulls may take several minutes and do not show a progress bar.

## 2. Deploy lab storage

The literal credentials below are intentionally disposable demo credentials. Never use them for a real account or production cluster.

```powershell
kubectl --context kind-recoverylab apply -f kubernetes/namespace.yaml
kubectl --context kind-recoverylab -n recoverylab create secret generic recoverylab-lab --from-literal=storage-access=recoverylab --from-literal=storage-secret=recoverylab-local-demo-only --from-literal=postgres-password=recoverylab-pg-local-demo-only --dry-run=client -o yaml | kubectl --context kind-recoverylab apply -f -
kubectl --context kind-recoverylab apply -f kubernetes/storage.yaml -f kubernetes/recovery-networkpolicy.yaml
kubectl --context kind-recoverylab -n recoverylab rollout status deployment/rustfs --timeout=600s
```

Open a separate PowerShell window and keep this port-forward running:

```powershell
kubectl --context kind-recoverylab -n recoverylab port-forward svc/rustfs 19000:9000
```

Port 19000 avoids conflicting with the earlier Compose storage lab on port 9000. Backups uploaded to the Compose service are not automatically available in this separate cluster.

## 3. Publish a backup to the cluster

In the original terminal:

```powershell
(Invoke-WebRequest http://127.0.0.1:19000/health -UseBasicParsing).StatusCode
$env:AWS_ACCESS_KEY_ID = "recoverylab"
$env:AWS_SECRET_ACCESS_KEY = "recoverylab-local-demo-only"
$env:AWS_DEFAULT_REGION = "us-east-1"
$env:RECOVERYLAB_S3_ENDPOINT = "http://127.0.0.1:19000"
$env:RECOVERYLAB_S3_BUCKET = "recoverylab"
$env:RECOVERYLAB_S3_PREFIX = "backups"
python -m recoverylab storage-init
```

Reuse an existing local backup directory, or create one using the Compose source fixture:

```powershell
docker compose up -d --wait
$backup = python -m recoverylab backup --policy examples/policy.json | ConvertFrom-Json
$backupDir = $backup.backup_dir
$backupId = Split-Path $backupDir -Leaf
python -m recoverylab upload $backupDir
python -m recoverylab catalog
```

## 4. Verify in Kubernetes

```powershell
python -m recoverylab kubernetes-job $backupId --name recoverylab-demo | kubectl --context kind-recoverylab create -f -
kubectl --context kind-recoverylab -n recoverylab get pods,jobs
kubectl --context kind-recoverylab -n recoverylab wait --for=condition=complete job/recoverylab-demo --timeout=660s
kubectl --context kind-recoverylab -n recoverylab logs job/recoverylab-demo -c verifier
```

Expected: one completed Job and a JSON report with archive integrity, data integrity, cleanup and overall status set to passed. A missing or corrupted backup fails the worker; use the logs to diagnose the cause. Repeat with a different Job name, or omit the name for a generated one. The default Job has no retries, a ten-minute deadline and a one-hour TTL after completion. Save the report before the Job is removed:

```powershell
New-Item -ItemType Directory -Force reports | Out-Null
kubectl --context kind-recoverylab -n recoverylab logs job/recoverylab-demo -c verifier | Out-File -Encoding utf8 reports/kubernetes-demo.json
```

The report's verification time does not include downloading the S3 object, Pod scheduling or starting PostgreSQL. By default the temporary report in the container and recovered database are not retained permanently. For opt-in persistent reports and observability in v0.5, see the [monitoring guide](monitoring.md).

## Troubleshooting and cleanup

```powershell
kubectl --context kind-recoverylab -n recoverylab describe job recoverylab-demo
kubectl --context kind-recoverylab -n recoverylab get pods,pvc
kubectl --context kind-recoverylab -n recoverylab logs job/recoverylab-demo -c postgres
kubectl --context kind-recoverylab -n recoverylab logs job/recoverylab-demo -c verifier
```

Stop the port-forward with Ctrl+C. Delete a completed Job if desired using `kubectl --context kind-recoverylab -n recoverylab delete job recoverylab-demo`. Keep the cluster and its storage until you have recorded the desired evidence. Deleting the dedicated kind cluster removes its lab storage.

## Security and measurement limitations

Same-pod loopback is used exclusively for PostgreSQL; the local-recovery adapter ignores ambient PostgreSQL connection settings and rejects source operations. The sidecar uses disposable credentials and ephemeral storage. The worker is non-root, has a read-only root filesystem and no service account token. The S3 endpoint is plaintext only for this exact internal lab service and only with explicit opt-in; other non-loopback endpoints require HTTPS. Do not reuse demo credentials or enable this lab exception outside a disposable cluster.

A NetworkPolicy expresses the intended verifier egress restriction, but default kind networking does not guarantee enforcement. This lab is not a production security boundary. Production use requires trusted authenticated backups, TLS, scoped credentials, an enforcing CNI, stronger isolation, resource sizing, production-grade report retention, monitoring, and operational review. Live integration is covered by the kind CI workflow; results depend on actually running the workflow.

References: [Kubernetes native sidecars](https://kubernetes.io/docs/concepts/workloads/pods/sidecar-containers/), [kind image loading](https://kind.sigs.k8s.io/docs/user/quick-start/).
