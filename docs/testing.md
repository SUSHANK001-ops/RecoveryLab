# Testing, CI and release delivery

## Local tests

No running services are required for the unit suite:

```powershell
python -m unittest discover -s tests -v
python lab/sync_helm_chart.py --check
```

At the 1.0.0 milestone, 68 tests are discovered: 65 unit tests pass and three integration tests are skipped unless enabled. Unit tests exercise the engine through fake adapters, validation and unsafe input rejection, storage publication constraints, Job generation, metrics, benchmark expectations and release consistency.

Enable the real PostgreSQL tests with the Compose lab running:

```powershell
docker compose up -d --wait
$env:RECOVERYLAB_INTEGRATION = "1"
python -m unittest discover -s tests -v
Remove-Item Env:RECOVERYLAB_INTEGRATION
```

To include the S3 integration test as well, prepare the local RustFS stack, demo credentials and bucket using [storage.md](storage.md), then run:

```powershell
$env:RECOVERYLAB_INTEGRATION = "1"
$env:RECOVERYLAB_STORAGE_INTEGRATION = "1"
python -m unittest discover -s tests -v
Remove-Item Env:RECOVERYLAB_INTEGRATION
Remove-Item Env:RECOVERYLAB_STORAGE_INTEGRATION
```

Only use the disposable local bucket. Tests retain their small S3 test-prefix objects.

## GitHub Actions

The [CI workflow](../.github/workflows/ci.yaml) runs on push and pull requests. It contains five jobs: Python 3.11 and 3.12 unit checks (3.12 also builds and smoke-tests the distribution), PostgreSQL integration, storage integration, and live kind integration.

The live cluster job builds/loads the worker, packages and installs the Helm chart, checks the configuration, publishes a real policy backup, runs a recovery, checks report persistence after Job deletion and alert firing, runs a mixed benchmark, verifies alert resolution and verifies PVCs/Secrets remain after Helm uninstall. The job uses fresh resources rather than touching the developer's local cluster.

[Verified v1.0 CI run](https://github.com/SUSHANK001-ops/RecoveryLab/actions/runs/51333371617).

## Releases

The [tagged release workflow](../.github/workflows/release.yaml) requires that a tag matches the Python version and a successful main-branch CI run exists for the same commit. Then it tests, builds, installs the wheel as a smoke test, packages Helm, creates SHA-256 checksums and publishes the GitHub release.

The [v1.0.0 release](https://github.com/SUSHANK001-ops/RecoveryLab/releases/tag/v1.0.0) was published by [successful release run 51334543070](https://github.com/SUSHANK001-ops/RecoveryLab/actions/runs/51334543070). Assets are the Python wheel, complete source distribution, Helm chart archive and `SHA256SUMS`. The Docker worker is built from the repository for the local lab, not published by this release workflow.

Before a future version tag: update the Python, image and chart versions consistently; regenerate the chart; update changelog; run tests; push; wait for CI; create an annotated tag for the exact tested commit. Never move or recreate an existing published version tag for a documentation-only change.

Verify a downloaded artifact locally on Windows with `Get-FileHash PATH -Algorithm SHA256` and compare to its line in `SHA256SUMS`. Download from the repository's Releases page.
