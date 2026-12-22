# v0.2 verification evidence

On 22 December 2026, the project maintainer ran the policy-enabled recovery workflow on the Windows PostgreSQL 17 Docker Compose lab.

| Check | Observed result |
| --- | --- |
| item-content | Passed, 1,000 expected and recovered rows, matching SHA-256 |
| item-ids | Passed, 1,000 expected and recovered rows, matching SHA-256 |
| Archive integrity | Passed |
| Cleanup | Passed |
| Restore duration | 0.5139 s |
| Complete verification duration | 2.3875 s |
| Overall status | Passed |

The two checks measure different projections of the same seeded table; they do not represent 2,000 unique recovered records.

The complete suite also passed: 25 unit tests and two real PostgreSQL integration tests.

```text
Ran 27 tests in 9.103s

OK
```

The GitHub Actions workflow for commit `31435e2` completed successfully.

## Reproduce

```powershell
docker compose up -d --wait
python -m recoverylab run --policy examples/policy.json
$env:RECOVERYLAB_INTEGRATION = "1"
python -m unittest discover -s tests -v
Remove-Item Env:RECOVERYLAB_INTEGRATION
```

These are observed results from a small local dataset, not a statistical benchmark, production recovery guarantee, or RTO measurement.
