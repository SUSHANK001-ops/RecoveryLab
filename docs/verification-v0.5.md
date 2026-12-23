# v0.5 observability verification

On 23 December 2026, the maintainer deployed RecoveryLab 0.5.0 monitoring to the existing Windows kind lab. The report PVC was Bound, the exporter and Prometheus were Ready and the recovery Job with `--persist-reports` reached Complete.

## Windows lab evidence

The exporter, read directly from its persistent report directory, returned:

| Measurement | Actual result |
| --- | --- |
| Retained passed reports | 1 |
| Retained failed reports | 0 |
| Invalid report count | 0 |
| Latest recovery | Passed |
| Archive integrity | Passed |
| Data integrity | Passed |
| Cleanup | Passed |
| Measured restore duration | 0.0743 s |
| Measured database verification duration | 0.6152 s |

An independent query to the Prometheus API returned `recoverylab_last_run_success = 1` for the exporter target. After replacing the slim Grafana image with the full image, the maintainer's dashboard screenshot displayed the passed recovery, report counts, archive and data integrity, cleanup, duration histories and healthy exporter scrape. The freshness value represented time since the successful report, not a restore duration.

The initial slim Grafana deployment displayed no data because the bundled Prometheus datasource plugin was unavailable. An old pod was also evicted for exceeding its 512 MiB temporary volume limit. The manifests now use the full pinned image, a 2 GiB bounded temporary data volume, no suggested plugin preinstalls and a single-pod Recreate strategy.

## Automated evidence

[GitHub Actions run for commit `4cd641c`](https://github.com/SUSHANK001-ops/RecoveryLab/actions/runs/51325948539) completed successfully. The Kubernetes integration checks persistent report metrics after deleting a completed Job, a real query through Grafana's datasource backend, a failed Job for a missing S3 object, and a firing failed-recovery alert. This is automated CI evidence; the maintainer's separate interactive failure-alert drill is not yet recorded.

These measurements come from a single small lab backup and exclude scheduling, PostgreSQL startup and object download. The dashboard presents the most recent report measurements as sampled gauges until a newer report arrives, not repeated continuous measurements.

Follow the [monitoring guide](monitoring.md) to reproduce the deployment and failure-alert test.
