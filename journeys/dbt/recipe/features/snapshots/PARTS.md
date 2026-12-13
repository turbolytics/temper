# Snapshot strategies: parts

Three snapshots of one source (https://docs.getdbt.com/docs/build/snapshots). Batch 1
holds ids 1 to 3. Batch 2 renames id 2, with a later `updated_at`, and deletes id 3.
After a snapshot of each batch, each part is a view of its snapshot's rows, each
`current` (no `dbt_valid_to`) or `closed`. Validity times aren't compared, because a
check snapshot and a hard-delete snapshot take them from the clock.

| Part | Snapshot | Expected after the second snapshot | Source |
|---|---|---|---|
| `snap_timestamp_shape` | strategy timestamp on `updated_at` | ann current, bob closed, bobby current, cat current (without hard deletes, a deleted row stays current) | ours, on dbt's docs |
| `snap_check_shape` | strategy check on `name` | the same | ours, on dbt's docs |
| `snap_hard_deletes_shape` | strategy timestamp, `hard_deletes: invalidate` | ann current, bob closed, bobby current, cat closed | ours, on [dbt's hard_deletes docs](https://docs.getdbt.com/reference/resource-configs/hard-deletes) |

Spark gets `file_format: delta`, which dbt-spark's snapshots need. Other adapters
ignore it.

## What each warehouse did (run of 2026-12-13, checked by hand)

- **PostgreSQL, DuckDB, Spark and Trino:** every part held.
- **ClickHouse 26.11 (dbt-clickhouse 1.10.4): `hard_deletes: invalidate` is ignored.**
  The deleted id 3 stays current, and dbt prints no warning. dbt-core 1.12 passes the
  setting as `strategy.hard_deletes`, while dbt-clickhouse's snapshot macro
  (`macros/materializations/snapshot.sql`) checks only the older
  `strategy.invalidate_hard_deletes`. Checked by hand in the runner's installed packages.
