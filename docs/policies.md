# Configurable validation policies

A successful archive restore does not prove that the data needed by an application is present. A policy declares which datasets RecoveryLab should compare to the backup-time baseline.

## Example

```json
{
  "schema_version": 1,
  "checks": [
    {
      "name": "item-content",
      "schema": "public",
      "table": "recoverylab_items",
      "columns": ["id", "payload"],
      "order_by": ["id"],
      "min_rows": 1000
    }
  ]
}
```

Run `python -m recoverylab run --policy examples/policy.json` against the existing Docker Compose lab. For multiple application tables, add additional checks using their existing schema and column names. Run `verify` with the backup directory later; the policy is embedded in the manifest.

## Policy fields

| Field | Meaning |
| --- | --- |
| schema_version | Policy format version; currently 1 |
| checks | Between 1 and 50 named checks |
| name | Unique check identifier |
| schema, table | Existing PostgreSQL schema and table |
| columns | Between 1 and 32 distinct selected columns |
| order_by | Nonempty subset of columns; applied before remaining columns |
| min_rows | Optional nonnegative minimum row count, default 0 |

Identifiers support simple ASCII PostgreSQL names only, and are quoted individually. System schemas and arbitrary SQL expressions are rejected. For deterministic CSV output, each order column and remaining selected column is sorted as text with C collation and nulls last. This is not intended to replicate an application's query ordering.

## Pass/fail semantics

- Every check captures row count and SHA-256 before and after the archive is created. Any changed check or minimum-row violation prevents publication.
- The backup manifest embeds the expected values and policy; a later verification cannot silently pick a new baseline from the live source.
- The archive size and digest must match before a recovery database is created.
- On restore, every check runs. Count or digest mismatches, insufficient rows and query errors fail that check and the overall data-integrity result.
- All checks are attempted, and the disposable recovery database is cleaned up in the same way as the original workflow. A cleanup failure fails the run.
- The version-1 default backup path and older manifests remain supported.

## Boundaries

Only selected table content is compared; constraints, indexes, permissions, sequences and external application state are not exhaustively checked. PostgreSQL text output depends on compatible server versions, types and settings. The checks buffer CSV in memory, so they are for small local datasets, not large production tables. The before/after comparison cannot guarantee that the dump and checks share a transaction snapshot. Policy and archive integrity metadata are not signed; use only trusted project policies, manifests and backup artifacts.
