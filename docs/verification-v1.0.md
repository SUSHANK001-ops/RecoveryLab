# Verification leading to the Python 1.0.0 milestone

The v0.6.0 worker and initial chart 0.1.0 were validated on 23 December 2026. Version 1.0.0 carries forward the same tested deployment definitions and recovery behavior; the version bump and release packaging are checked separately.

## Local Helm packaging

On Windows PowerShell, the author ran Helm 4.1.4:

```powershell
helm lint charts/recoverylab --namespace recoverylab --kube-version 1.33.1 --strict
helm package charts/recoverylab --destination dist
```

Observed result: one chart linted, zero failed. The only lint message was an informational icon recommendation. The package was created as `dist/recoverylab-0.1.0.tgz` (5,556 bytes). This verifies local chart validation and archive creation; it does not indicate a local Helm installation or a new benchmark run.

## Automated end-to-end verification

[GitHub Actions run 51331935306](https://github.com/SUSHANK001-ops/RecoveryLab/actions/runs/51331935306) finished with all five jobs successful:

- Python 3.11 unit tests and chart drift check.
- Python 3.12 unit tests and chart drift check.
- PostgreSQL integration.
- S3-compatible storage integration.
- Kubernetes integration: Helm lint and package, namespace rejection and disabled-Grafana rendering, fresh Helm installation, backup publication, recovery Job, retained report/metrics and failure alert, mixed recovery/fault suite, and verification that the two PVCs and externally supplied Secrets remain after Helm uninstall.

These are disposable lab tests, not a demonstration of production storage durability or disaster recovery.

See the [measured benchmark](verification-v0.6.md) for actual timings and their scope.

## Version-bumped source checks

The v1.0.0 source passed chart generation consistency and 65 local unit tests (three live integration tests skipped because their lab services were not running in the build workspace). Setuptools built the wheel and source distribution, and an isolated virtual environment installed the wheel and returned version `1.0.0`. The source archive includes the Compose files, Helm/Kubernetes configuration, lab tooling, docs and tests. The new CI run independently verifies the versioned images, full real recovery suite and packaging before a release is published.

## Final release verification

The v1.0.0 Python CLI version and local Helm archive `dist/recoverylab-1.0.0.tgz` were confirmed in Windows PowerShell.

The [main-branch v1.0.0 CI run](https://github.com/SUSHANK001-ops/RecoveryLab/actions/runs/51333371617) completed with all five jobs successful. The subsequent [tagged release workflow](https://github.com/SUSHANK001-ops/RecoveryLab/actions/runs/51334543070) also completed successfully, including the build and checksum/publish steps. [Release v1.0.0](https://github.com/SUSHANK001-ops/RecoveryLab/releases/tag/v1.0.0) is the published Python/Helm milestone. The local benchmark timings remain those measured on v0.6.0, rather than a newly measured v1.0.0 local benchmark.
