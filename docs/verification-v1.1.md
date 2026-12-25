# v1.1 development — preliminary scale verification

**Run date:** 25 December 2026. **Status:** real PostgreSQL 17 scale and corruption tests passed; this is hosted CI evidence, not a published v1.1 release or a laptop benchmark.

- [Source commit e039b3b](https://github.com/SUSHANK001-ops/RecoveryLab/commit/e039b3b3f50d94d20a2bba68fd4e25e559676ca0)
- [GitHub Actions run 51753688352](https://github.com/SUSHANK001-ops/RecoveryLab/actions/runs/51753688352)
- [Scale integration job](https://github.com/SUSHANK001-ops/RecoveryLab/actions/runs/51753688352/job/159992217736)
- [JSON/CSV verification artifact](https://github.com/SUSHANK001-ops/RecoveryLab/actions/runs/51753688352/artifacts/17835858827) (subject to GitHub retention)
- Benchmark ID `83a709c873ad47ab93070f677d9732a2`.

## Measured results

One run per logical payload size on an Ubuntu-hosted GitHub Actions runner, in the dedicated Compose project. The payload is deterministic synthetic text (1,024 bytes per row), not a production dataset. Both runs used three post-backup ledger writes at one-second intervals, with lab RTO target 240 seconds and lab RPO target 300 seconds.

| Measurement | 10 MiB | 100 MiB |
| --- | ---: | ---: |
| Payload rows | 10,240 | 102,400 |
| Logical payload bytes | 10,485,760 | 104,857,600 |
| PostgreSQL database bytes | 20,125,363 | 130,070,195 |
| Compressed archive bytes | 6,028,653 | 60,276,222 |
| Backup seconds | 1.2527 | 7.0499 |
| Restore seconds | 0.2280 | 1.7305 |
| Verification seconds | 0.8442 | 3.7606 |
| Lab recovery wall seconds (RTO measurement) | 0.8447 | 3.7614 |
| Verified checkpoint age (RPO measurement), seconds | 4.6880 | 10.4948 |
| Missing post-backup test writes | 3 | 3 |
| Integrity / cleanup | Passed | Passed |
| Lab RTO and RPO objectives | Both met | Both met |

The opt-in integration test also verified 1 and 10 MiB payloads, measured missing test events, and confirmed that a deliberately corrupted private backup archive was rejected at archive-integrity checking without attempting restore. It completed successfully.

## Interpretation and next steps

The 100 MiB payload recovered successfully, taking longer than the 10 MiB payload. The verified recovery point is older at larger scale because backup and subsequent writes consume time. Both recovered *all backed-up selected data*; the three writes made after backup are intentionally absent. Those missing events are not an integrity failure but demonstrate the difference between backup correctness and recovery-point freshness.

There is one timing observation per size. Do not extrapolate production RTO/RPO, tail percentiles, failover readiness, or 1 GiB performance from this result. The lab does not recover writes from WAL or measure live concurrent backup consistency. The next acceptance step is a three-run 10/100 MiB laptop comparison and an optional 1 GiB experiment, plus an intentional RPO miss. See [scale runbook](scale-benchmark.md).
