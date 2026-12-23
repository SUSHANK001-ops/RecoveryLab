# v0.6.0 live benchmark verification

Verified on 23 December 2026 using the Windows Docker Desktop / kind lab, context `kind-recoverylab`. This records the actual CLI benchmark output, not simulated timings.

- Worker version: `0.6.0`
- Benchmark: `39ff0a42c0bf466a99e1675ac5bee786`
- Backup: `39151b0837634e23b9a75120e3dcee88` (6,064 bytes, policy-based PostgreSQL 17 demo with 1,000 rows)
- Started: `2026-12-23T12:17:27.517388+00:00`
- Completed: `2026-12-23T12:19:07.107366+00:00`

```powershell
python -m recoverylab kubernetes-benchmark 39151b0837634e23b9a75120e3dcee88 --runs 5 --fault-drills
```

## Results

Aggregate status: **passed**. Five of five baseline recoveries passed, four of four intentional faults were detected at the expected stage, and the final unmodified recovery passed. All ten Jobs matched their expected outcomes.

| Scenario | Job condition | Observed failure stage | Cleanup | Restore (s) | Verification (s) | Job wall (s) |
| --- | --- | --- | --- | ---: | ---: | ---: |
| baseline-01 | Complete | — | passed | 0.2043 | 0.9252 | 12.9713 |
| baseline-02 | Complete | — | passed | 0.1562 | 0.9969 | 10.4285 |
| baseline-03 | Complete | — | passed | 0.1941 | 0.7649 | 10.4020 |
| baseline-04 | Complete | — | passed | 0.0870 | 0.7848 | 9.1417 |
| baseline-05 | Complete | — | passed | 0.0763 | 0.4151 | 7.9069 |
| missing-object | Failed | storage_download | not_needed | — | — | 8.9750 |
| missing-archive | Failed | archive_integrity | not_needed | — | 0.0003 | 7.8089 |
| same-size-corruption | Failed | archive_integrity | not_needed | — | 0.0005 | 9.0926 |
| fingerprint-mismatch | Failed | data_integrity | passed | 0.0909 | 0.5913 | 9.1316 |
| recovery-check | Complete | — | passed | 0.0839 | 0.6208 | 9.1374 |

The missing-object case failed during storage download. Both archive faults stopped before restore; the same-size corruption was detected by the digest check. The fingerprint mismatch restored the archive, failed the stored validation expectation, and successfully cleaned up. The final control passed archive integrity, data integrity and cleanup.

## Baseline latency

| Metric | Samples | Min (s) | Median (s) | Max (s) |
| --- | ---: | ---: | ---: | ---: |
| `restore_seconds` | 5 | 0.0763 | 0.1562 | 0.2043 |
| `verification_seconds` | 5 | 0.4151 | 0.7848 | 0.9969 |
| `job_wall_seconds` | 5 | 7.9069 | 10.4020 | 12.9713 |

Nearest-rank p95 was intentionally omitted for five observations. Job wall time includes scheduling, startup, download, verification, completion and client polling overhead; the verification metric excludes S3 transfer and startup. This is one small, repeated, single-node lab workload, not a production RTO, RPO, throughput or scalability measurement.

## Continuous integration

The [v0.6.0 GitHub Actions run](https://github.com/SUSHANK001-ops/RecoveryLab/actions/runs/51328956828) also completed successfully: both Python unit-test matrix jobs (3.11 and 3.12), PostgreSQL integration, S3-compatible storage integration, and live kind integration (including mixed fault drills and alert resolution).
