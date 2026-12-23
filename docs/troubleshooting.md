# Troubleshooting without losing lab data

Start with the smallest component that could explain the symptom. Keep the local context explicit, and never delete an entire cluster or PVC merely to clear an error.

| Symptom | Check and resolution |
| --- | --- |
| Docker Compose is unavailable or unhealthy | Start Docker Desktop; `docker compose ps` and `docker compose logs source recovery`. Wait for the health checks. |
| MinIO registry 401 in an old checkout | Current lab uses RustFS 1.0.7 in `compose.storage.yaml`. Do not reuse the old MinIO volume as a RustFS volume. |
| PowerShell web request HTML parsing warning | `Invoke-WebRequest -UseBasicParsing` for the localhost health endpoint, as shown in storage guide. |
| S3 `NoSuchKey` | Check `python -m recoverylab catalog`, actual backup ID, bucket/prefix and port 9000 (Compose) vs 19000 (cluster port-forward). An intentional missing object is a valid fault result. |
| Duplicate object or existing download | Existing objects/directories are not overwritten. Reuse the published valid ID or create a fresh backup; choose a different download directory. |
| `kind load docker-image` missing content digest | A multi-platform image index may reference content absent from Docker. For registry images pull directly inside the dedicated kind node; for the local worker rebuild without attestation index as in Kubernetes guide. |
| `ImagePullBackOff` for the worker | Check `python -m recoverylab --version`, exact image tag and `docker exec recoverylab-control-plane crictl images`. Build and load the matching image; do not retry endlessly. |
| PVC Pending or Pod Evicted | Inspect `kubectl get pvc`, events, Pod description, node disk and memory. Keep reports/data PVCs. An earlier Grafana 512Mi temporary limit caused eviction; current manifest uses 2Gi and Recreate. |
| `python` missing in exporter | Use `/opt/recoverylab/bin/python` (virtual environment path), not bare `python` in the container. |
| Grafana shows No data but Prometheus responds | Verify direct metric query and exporter logs, check Grafana's provisioned datasource and full image instead of slim; also allow a scrape interval. After a failed download, unattempted-stage metrics are intentionally absent. |
| Helm reports existing resource ownership errors | Manual resources were not installed by Helm. Do not delete PVCs or adopt resources blindly. Use a fresh lab context, or keep the manual/Kustomize path. |
| Benchmark refuses cluster or report storage | It requires HTTPS loopback API at context `kind-recoverylab` and a Bound report PVC. Do not bypass this safeguard or target a real cluster. |
| Job name already exists | Generate a new unique name. Inspect/export existing Job logs instead of deleting evidence. |

## Useful inspection commands

```powershell
docker compose ps
docker compose -f compose.storage.yaml ps
kind get clusters
kubectl --context kind-recoverylab get nodes
kubectl --context kind-recoverylab -n recoverylab get pods,jobs,pvc,svc
kubectl --context kind-recoverylab -n recoverylab get events --sort-by=.lastTimestamp | Select-Object -Last 15
kubectl --context kind-recoverylab -n recoverylab logs deployment/recoverylab-exporter --tail=100
kubectl --context kind-recoverylab -n recoverylab exec deployment/recoverylab-exporter -- /opt/recoverylab/bin/python -m recoverylab metrics --reports-dir /reports
```

Inspect an individual Job with its actual name (replace the sample variable):

```powershell
$job = "YOUR_JOB_NAME"
kubectl --context kind-recoverylab -n recoverylab describe job $job
kubectl --context kind-recoverylab -n recoverylab logs job/$job -c verifier
kubectl --context kind-recoverylab -n recoverylab logs job/$job -c postgres
```

With the Prometheus port-forward active:

```powershell
(Invoke-RestMethod "http://127.0.0.1:19090/api/v1/query?query=recoverylab_last_run_success").data.result | ConvertTo-Json -Depth 5
```

Value 1 = latest retained completed recovery passed; 0 = failed. An empty result is not a successful check. Compare it with exporter output and the actual Job report. Preserve a failed report; a later passing control resolves the latest-run-failed alert rather than erasing the history.

## Before cleanup

Do not use `docker compose down --volumes`, `kubectl delete pvc`, `kubectl delete namespace` or `kind delete cluster` unless you intentionally want to destroy the associated disposable data and have preserved any desired evidence. Helm's keep annotation is not protection against those operations. Stop port-forwards and Compose services without removing volumes if simply pausing the lab.
