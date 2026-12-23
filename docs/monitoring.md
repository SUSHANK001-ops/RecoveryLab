# Recovery observability (v0.5)

RecoveryLab emits metrics from completed JSON verification reports, not from an assumed successful backup. A dedicated read-only exporter exposes them to Prometheus. A provisioned Grafana dashboard visualizes the latest completed recovery and retained outcomes; Prometheus evaluates alert rules.

## 1. Reuse the existing kind lab

Follow [Kubernetes recovery](kubernetes.md) first. Keep the cluster, RustFS and its published backup. Build and load the new image; this does not change existing backups.

```powershell
git pull --ff-only
python -m recoverylab --version
docker build --provenance=false --sbom=false -f Dockerfile.k8s -t recoverylab:0.5.0 .
kind load docker-image recoverylab:0.5.0 --name recoverylab
```

The build's attestation flags are for the disposable local/CI image import workaround, not a recommendation to omit provenance from releases.

## 2. Deploy the report PVC and Prometheus

```powershell
kubectl --context kind-recoverylab apply -k kubernetes/monitoring
kubectl --context kind-recoverylab -n recoverylab rollout status deployment/recoverylab-exporter --timeout=600s
kubectl --context kind-recoverylab -n recoverylab rollout status deployment/recoverylab-prometheus --timeout=900s
kubectl --context kind-recoverylab -n recoverylab get pods,pvc,svc
```

Prometheus may take several minutes to download. Its storage is temporary, but reports are retained on the 1 GiB `recoverylab-reports` PVC. The exporter has a read-only report mount and no database/S3 credentials or Kubernetes API token.

## 3. Run a recovery that persists its report

Use the previously published backup's actual ID:

```powershell
$backupId = "YOUR_32_HEX_BACKUP_ID"
python -m recoverylab kubernetes-job $backupId --name recoverylab-observed --persist-reports | kubectl --context kind-recoverylab create -f -
kubectl --context kind-recoverylab -n recoverylab wait --for=condition=complete job/recoverylab-observed --timeout=660s
kubectl --context kind-recoverylab -n recoverylab logs job/recoverylab-observed -c verifier
```

Without `--persist-reports`, the report remains ephemeral as in v0.4. With the flag, the verifier publishes the JSON atomically to the PVC and logs the same report. Earlier Jobs' ephemeral reports are not automatically imported. The PostgreSQL data volume is always disposable.

Open another terminal:

```powershell
kubectl --context kind-recoverylab -n recoverylab port-forward svc/recoverylab-prometheus 19090:9090
```

In the browser, visit http://127.0.0.1:19090/query and run these PromQL expressions after the next 10-second scrape:

| Metric | Interpretation |
| --- | --- |
| `up{job="recoverylab"}` | Scrape health (1 is reachable) |
| `recoverylab_report_count{status="passed"}` | Number of retained passed reports |
| `recoverylab_report_count{status="failed"}` | Number of retained failed reports |
| `recoverylab_invalid_report_count` | Number of malformed report files |
| `recoverylab_last_run_success` | Latest completed report passed (1) or failed (0) |
| `recoverylab_last_restore_seconds` | Latest measured restore duration |
| `recoverylab_last_verification_seconds` | Latest measured database verification duration |
| `recoverylab_last_success_timestamp_seconds` | Completion timestamp of most recent retained success; 0 means none |

The exporter also exposes latest archive, data and cleanup success gauges when those checks were actually attempted. No backup IDs, run IDs, errors or per-table labels are exported. Empty report directories yield zero counts, not a fabricated result. Malformed files are counted separately. A missing report directory produces an unsuccessful scrape.

To render or serve metrics from the normal local report directory without Kubernetes, use:

```powershell
python -m recoverylab metrics --reports-dir reports
python -m recoverylab serve-metrics --reports-dir reports
```

The standalone server binds to loopback by default; its endpoint is http://127.0.0.1:8080/metrics. Use the Kubernetes Deployment for cluster scraping.

## 4. Optional provisioned Grafana dashboard

The full Grafana image is deliberately used because it includes bundled datasource plugins; slim variants omit them. The initial image pull may take longer. Grafana uses a bounded 2 GiB temporary data volume and disables automatic installation or updating of suggested plugins. It uses Recreate during updates to avoid duplicate Grafana Pods competing for resources on a small single-node cluster. This means temporary dashboard downtime during a rollout; the separate report PVC and Prometheus remain intact. It is independent of report collection, so you can first validate Prometheus alone.

```powershell
kubectl --context kind-recoverylab -n recoverylab create secret generic recoverylab-grafana --from-literal=admin-password=recoverylab-grafana-local-demo-only --dry-run=client -o yaml | kubectl --context kind-recoverylab apply -f -
kubectl --context kind-recoverylab apply -k kubernetes/monitoring/grafana
kubectl --context kind-recoverylab -n recoverylab rollout status deployment/recoverylab-grafana --timeout=1200s
```

In another terminal, keep the port-forward running:

```powershell
kubectl --context kind-recoverylab -n recoverylab port-forward svc/recoverylab-grafana 13000:3000
```

Open http://127.0.0.1:13000, log in with user `admin` and the disposable password set above, then open **Dashboards > RecoveryLab > RecoveryLab — Recovery Reliability**. The datasource and dashboard are automatically provisioned; do not expose these local services publicly. If Grafana Pods show Evicted, inspect Kubernetes events and node disk capacity; a previous 512 MiB temporary volume limit caused eviction in the Windows lab. If panels display No data with warning icons but direct Prometheus queries succeed, verify that the Deployment uses the full Grafana image and that the provisioned datasource health check succeeds.

## 5. Validate a failure alert

Use a deliberately nonexistent backup ID in this lab:

```powershell
python -m recoverylab kubernetes-job 00000000000000000000000000000000 --name recoverylab-missing --persist-reports | kubectl --context kind-recoverylab create -f -
kubectl --context kind-recoverylab -n recoverylab wait --for=condition=failed job/recoverylab-missing --timeout=660s
kubectl --context kind-recoverylab -n recoverylab logs job/recoverylab-missing -c verifier
```

Expected: a failed verification report with `failure_stage: storage_download`; restore was not attempted. After scrapes and a 30-second pending interval, `RecoveryLabLatestRunFailed` should fire on Prometheus's Alerts page (http://127.0.0.1:19090/alerts). Restart a new successful Job to clear the latest-failure alert; retain failed reports as evidence.

Other rules detect an unreachable exporter, no completed reports for five minutes, unreadable reports, a last success older than 24 hours, and database verification taking more than 30 seconds. These are example lab thresholds, not production SLOs. There is no Alertmanager or external notification delivery.

## Limitations and lifecycle

- The report PVC uses ReadWriteOnce and the intended deployment is a single-node local kind cluster. The retained report count is a gauge (files may be removed), not a monotonically increasing counter. Time-series history and Grafana users/settings are temporary; data sources and the dashboard are reprovisioned on restart.
- A Job that is never scheduled, is killed before producing a report, or cannot write to the PVC may not produce a metric. Check Kubernetes Job state separately. The freshness/no-report alerts help detect missing reports but are not a complete cluster monitoring solution.
- The exporter scans the small trusted report directory each scrape; there is no retention automation or multi-tenant isolation, and report contents are not cryptographically authenticated. Production deployment needs retention, storage, transport authentication, limited credentials, workload monitoring and an enforcing network policy implementation.
- The latest run's metrics intentionally omit unattempted stages and durations rather than outputting zeros. The dashboard may display No data for these after a failure.
- Deleting completed Jobs does not delete the PVC. Deleting the PVC or kind cluster removes the corresponding lab data. Preserve report files before deleting either.

References: [Prometheus text exposition](https://prometheus.io/docs/instrumenting/exposition_formats/), [Grafana provisioning](https://grafana.com/docs/grafana/latest/administration/provisioning/).
