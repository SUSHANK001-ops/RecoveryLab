# v0.1 verification evidence

## Local PostgreSQL recovery — 22 December 2026

The project maintainer ran the Docker Compose lab on Windows PowerShell using Python and PostgreSQL 17, with both database services healthy.

| Check | Observed result |
| --- | --- |
| Backup archive integrity | Passed |
| Expected / recovered rows | 1,000 / 1,000 |
| Dataset SHA-256 comparison | Matched |
| Temporary recovery database cleanup | Passed |
| Restore duration | 0.4654 s |
| Complete verification duration | 2.0759 s |
| Overall result | Passed |

The source and recovered dataset fingerprints both reported
`bc1f419b01d5e894d880b142c9080f68792d1ab0578cb53e00c09d06e62d36e0`.

## Local test suite

The maintainer ran the complete unit and integration suite against the running lab:

```text
Ran 13 tests in 4.635s

OK
```

The integration test exercised a real PostgreSQL dump and restoration, matched the recovered data, checked that the temporary database was removed, rejected a same-size corrupted archive, and confirmed that the source fingerprint was unchanged. The twelve unit tests cover simulated error paths, including a failed restore, malformed metadata and unsuccessful cleanup.

The GitHub Actions workflow for commit `6028d7f` also completed successfully.

## Reproduce

```powershell
docker compose up -d --wait
python -m recoverylab run
$env:RECOVERYLAB_INTEGRATION = "1"
python -m unittest discover -s tests -v
Remove-Item Env:RECOVERYLAB_INTEGRATION
```

These are a single local demonstration and a local test-suite result, not a production benchmark, formal RTO measurement or availability guarantee. Durations depend on hardware, database size and runtime conditions.
