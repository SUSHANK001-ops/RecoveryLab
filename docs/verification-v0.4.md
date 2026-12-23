# v0.4 Kubernetes recovery verification

On 23 December 2026, the maintainer completed an actual recovery Job on Windows using kind v0.33.0, Kubernetes v1.37.0, PostgreSQL 17, RustFS 1.0.7 and RecoveryLab 0.4.0.

## Observed deployment

- A dedicated single-node kind cluster reached Ready.
- The locally built recovery worker was loaded into the node. RustFS's multi-platform image import failed with a missing content digest; pulling the registry image directly into the node with `crictl pull` resolved the issue.
- The RustFS Deployment reached 1/1 Ready, its 1 GiB PVC was Bound, and its private ClusterIP Service returned HTTP 200 through a local port-forward.
- The existing 6,064-byte policy-based backup `39151b0837634e23b9a75120e3dcee88` was published to the in-cluster bucket and appeared in the catalog with the expected archive SHA-256 `7bc8eeb937d350d64d450b29a25f4cf9fcccddcbac704d8ee4fe6400b93a43ee`.
- Job `recoverylab-demo` reached the Complete condition.

## Verification report

| Field | Observed result |
| --- | --- |
| Run ID | `eb5d7a4172ad48279a0573322d2a563a` |
| Start (UTC) | 2026-12-23 10:58:24.873205 |
| Completion (UTC) | 2026-12-23 10:58:25.783529 |
| Overall status | Passed |
| Archive integrity | Passed |
| Data integrity | Passed |
| item-content | 1,000 expected / 1,000 restored, identical SHA-256 |
| item-ids | 1,000 expected / 1,000 restored, identical SHA-256 |
| Measured restore duration | 0.3244 s |
| Measured verification duration | 0.9103 s |
| Cleanup | Passed |

Both checks validate projections of the same 1,000-record dataset; they do not represent 2,000 distinct records. Verification measures database creation, restore, fingerprint checks and cleanup after the download, not scheduling, sidecar initialization or transfer time. This is one small demo run, not a statistical benchmark or production RTO.

[CI run 10](https://github.com/SUSHANK001-ops/RecoveryLab/actions/runs/51081786694) for commit `06ce4f3` also completed successfully in all five jobs, including the Kubernetes 1.33 kind integration, Python unit-test matrix, PostgreSQL integration and S3 storage integration.

Reproduce using the [Kubernetes lab guide](kubernetes.md).
