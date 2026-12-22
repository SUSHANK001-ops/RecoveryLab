# v0.3.1 storage recovery verification

On 22 December 2026, the maintainer successfully ran the RustFS 1.0.7 object-storage lab on Windows after the original MinIO registry pull returned HTTP 401. The replacement container returned HTTP 200 from its health endpoint.

| Operation | Observed result |
| --- | --- |
| Local bucket initialization | Created |
| Archive and manifest publication | Published |
| Catalog enumeration | One backup |
| Archive size | 6,064 bytes |
| Archive integrity | Passed |
| item-content and item-ids checks | Passed |
| Expected and recovered records | 1,000 / 1,000 |
| Restore duration | 0.4599 s |
| Database verification duration | 3.2213 s |
| Recovery database cleanup | Passed |
| Overall result | Passed |

The two checks cover different projections of the same 1,000 records. The catalog returned SHA-256 `7bc8eeb937d350d64d450b29a25f4cf9fcccddcbac704d8ee4fe6400b93a43ee` for the archive; the verified restored checks matched their embedded expected fingerprints.

GitHub Actions run 6 for commit `0436aa9` completed successfully, including the S3-compatible storage and PostgreSQL integration jobs.

See the [storage guide](storage.md) for reproduction steps. These are a single small-dataset lab result, not production performance or durability measurements. The report's verification duration begins after the S3 download completes; it is not an end-to-end download-and-restore duration.
