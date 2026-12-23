# Helm packaging (chart 1.0.0)

Install the same disposable RecoveryLab storage and monitoring stack as the manual Kubernetes manifests using a single Helm release. Chart version 1.0.0 packages the existing Python worker 1.0.0. The release retains the v0.6 backup/report formats and tested recovery behavior.

The CLI still creates on-demand isolated recovery Jobs, not Helm hooks. Their names, namespace, Secrets, storage service and report PVC are a fixed contract. Consequently the chart supports only namespace `recoverylab` and one installation in that namespace.

## Validate without changing your existing cluster

Requires Helm 3 or 4 and Kubernetes 1.33 or later. CI pins Helm 3.21.4; Helm 4.1.4 successfully linted and packaged the preceding chart. From the repository root:

```powershell
helm version
helm lint charts/recoverylab --namespace recoverylab --kube-version 1.33.1 --strict
helm template recoverylab charts/recoverylab --namespace recoverylab --kube-version 1.33.1
New-Item -ItemType Directory -Force dist
helm package charts/recoverylab --destination dist
```

These commands do not install or replace resources in your existing kind cluster.

## Install in a fresh disposable lab

Do **not** install over a namespace already created with the manual manifests. Helm does not automatically own these resources. Leave your current working lab and its persistent backups alone. Only proceed with a new, explicitly selected local kind cluster if you have enough Docker resources for another node.

```powershell
kind create cluster --name recoverylab-helm
kind load docker-image recoverylab:1.0.0 --name recoverylab-helm
docker exec recoverylab-helm-control-plane crictl pull docker.io/rustfs/rustfs:1.0.7
docker exec recoverylab-helm-control-plane crictl pull docker.io/library/postgres:17-bookworm
kubectl --context kind-recoverylab-helm apply -f kubernetes/namespace.yaml
kubectl --context kind-recoverylab-helm -n recoverylab create secret generic recoverylab-lab --from-literal=storage-access=recoverylab --from-literal=storage-secret=recoverylab-local-demo-only --from-literal=postgres-password=recoverylab-pg-local-demo-only
kubectl --context kind-recoverylab-helm -n recoverylab create secret generic recoverylab-grafana --from-literal=admin-password=recoverylab-grafana-local-demo-only
helm install recoverylab charts/recoverylab --kube-context kind-recoverylab-helm --namespace recoverylab --wait --timeout 15m
kubectl --context kind-recoverylab-helm -n recoverylab get pods,pvc,svc
```

The commands assume the worker image has already been built; otherwise follow [the Kubernetes build instructions](kubernetes.md). The demo Secrets are deliberately created outside Helm and are not stored in chart values. Never use the example credentials in a production environment. All Services are ClusterIP; access them using localhost port-forwards.

For a fresh Helm lab, forward the RustFS Service using a free local port such as 29000 instead of the existing lab's 19000:

```powershell
kubectl --context kind-recoverylab-helm -n recoverylab port-forward svc/rustfs 29000:9000
```

In a separate terminal, configure the same local demo credentials as in [the object-storage guide](storage.md), but use `http://127.0.0.1:29000` as the endpoint, then initialize the bucket and upload a trusted demo backup. Submit an ordinary Job and explicitly select the new context:

```powershell
$backupId = "YOUR_32_HEX_BACKUP_ID"
python -m recoverylab kubernetes-job $backupId --name recoverylab-helm-demo --persist-reports | kubectl --context kind-recoverylab-helm create -f -
kubectl --context kind-recoverylab-helm -n recoverylab wait --for=condition=complete job/recoverylab-helm-demo --timeout=660s
kubectl --context kind-recoverylab-helm -n recoverylab logs job/recoverylab-helm-demo -c verifier
```

The benchmark runner remains restricted to context `kind-recoverylab` on a loopback endpoint. Use ordinary Jobs for this separately named cluster. CI exercises the benchmark with a fresh Helm-installed cluster named `recoverylab`.

## Chart configuration

| Value | Default | Purpose |
| --- | --- | --- |
| `storage.image` | `rustfs/rustfs:1.0.7` | Demo object store |
| `storage.size` | `1Gi` | Object-store PVC request |
| `reports.size` | `1Gi` | Verification-report PVC request |
| `worker.image` | `recoverylab:1.0.0` | Exporter image |
| `prometheus.image` | `prom/prometheus:v3.17.0` | Metrics collector |
| `grafana.enabled` | `true` | Optional dashboard; disable for smaller labs |
| `grafana.image` | `grafana/grafana:13.4.1` | Dashboard runtime |

Use the same compatible worker image in generated Jobs (`--image`); the benchmark uses the version's default image. Image overrides are intended for compatible local builds only. If Grafana is disabled at install time, its Secret is unnecessary. PVC sizes apply to new claims; expansion depends on the StorageClass and shrinking claims is not supported.

Helm redeploys Prometheus or Grafana when their bundled config changes via checksum annotations. Prometheus history and Grafana's runtime data are still ephemeral. JSON verification reports and backup objects remain on their separate PVCs.

## Ownership and cleanup

The chart marks both PVCs with `helm.sh/resource-policy: keep` to retain data during uninstall. This does **not** protect data from namespace/cluster deletion, PVC deletion or storage failures. Externally created Secrets also remain. A later reinstall into the same retained namespace may conflict with the retained claims; inspect ownership and back up data before any deliberate migration. Do not delete PVCs just to resolve Helm ownership errors.

For the existing manual lab, continue using the existing Kustomize guides. No automatic migration or production backup/restore procedure is provided.

## Maintainer workflow

The canonical lab manifests are in `kubernetes/`. To prevent two deployment methods from drifting, regenerate the equivalent chart resources and packaged config files after editing the source manifests:

```powershell
python lab/sync_helm_chart.py
python lab/sync_helm_chart.py --check
```

CI checks this generated content, lints and packages the chart, installs it on a clean kind cluster, runs the real restore/monitoring and mixed-fault benchmark suite, then verifies PVCs and externally supplied Secrets remain after uninstall.
