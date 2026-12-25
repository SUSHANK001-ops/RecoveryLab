# RecoveryLab documentation

Start with the [project README](../README.md) and select the guide for your goal. The local lab uses disposable data, and every guide runs commands from the repository root unless otherwise stated.

## Operate the lab

| Guide | What it teaches |
| --- | --- |
| [Full operating walkthrough](usage.md) | From local PostgreSQL to S3, Kubernetes, monitoring, fault drills and packaging |
| [CLI reference](cli-reference.md) | All commands, parameters, data paths and exit behavior |
| [Troubleshooting](troubleshooting.md) | Diagnosing the problems actually encountered in this lab |
| [Validation policies](policies.md) | JSON check definitions, data fingerprints and constraints |
| [Object storage](storage.md) | Optional RustFS setup, archive/manifest publication and validated reads |
| [Kubernetes](kubernetes.md) | Worker image, local context, Jobs, sidecar and logs |
| [Observability](monitoring.md) | Persistent reports, exporter, alert rules and Grafana |
| [Scale and recovery objectives](scale-benchmark.md) | Larger synthetic datasets, explicit RTO/RPO, and comparative reports |
| [Benchmarks and fault drills](benchmarking.md) | Measured restore, verification and Job timing |
| [Helm](helm.md) | Chart packaging, configuration, clean installation and retention |
| [Testing and release delivery](testing.md) | Unit/integration tests, CI jobs, tagged releases and checksums |
| [Architecture and contracts](design.md) | Source code boundaries, manifests, reports and safety constraints |

## Reproducibility and evidence

| Version | Actual verification |
| --- | --- |
| 0.1 | [Compose backup and restore](verification-v0.1.md) |
| 0.2 | [Policy validation](verification-v0.2.md) |
| 0.3 | [S3 storage](verification-v0.3.md) |
| 0.4 | [Kubernetes Job](verification-v0.4.md) |
| 0.5 | [Metrics, alert firing and resolution](verification-v0.5.md) |
| 0.6 | [Five baselines, four faults, final recovery and recorded timings](verification-v0.6.md) |
| 1.0 | [Helm, packaging, CI and release](verification-v1.0.md) |
| 1.1 development | [Preliminary hosted CI 10/100 MiB scale results](verification-v1.1.md) |

The results describe this specific reproducible lab. They are not production SLAs, RTOs, RPOs or claims of production-scale durability.

## Development status

v1.0.0 is the published Python-based lab milestone; v1.1 development adds the dedicated scale benchmark. Keep this implementation as the maintained reference; a future Go port is deferred, not required for operation.
