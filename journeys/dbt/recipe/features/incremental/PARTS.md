# Incremental strategies: parts

One incremental model per strategy dbt documents
(https://docs.getdbt.com/docs/build/incremental-strategy). The source (`src`) shows the
batches run so far: batch 1 holds ids 1 to 3, and batch 2 changes id 2 (amount 20 to 25)
and adds id 4. The first `dbt run` builds each table in full. The second applies the
strategy. Each expected table is what the strategy is defined to produce, written by
hand from dbt's description of it.

| Part | Strategy | Expected after the second run | Source |
|---|---|---|---|
| `inc_append` | append | ids 1, 2 (20), 3, 2 (25), 4: new rows are added, the old id 2 stays | ours, on dbt's docs |
| `inc_merge` | merge on `id` | ids 1, 2 (25), 3, 4 | ours, on dbt's docs |
| `inc_delete_insert` | delete+insert on `id` | ids 1, 2 (25), 3, 4 | ours, on dbt's docs |
| `inc_insert_overwrite` | insert_overwrite, `partition_by: [part]` | partition a keeps ids 1 and 3, partition b is replaced by ids 2 (25) and 4 | ours, on dbt's docs |
| `inc_microbatch` | microbatch by day, window 2024-01-01 to 2024-01-03 | ids 1, 2 (25), 3, 4: the second run reprocesses both days | ours, on [dbt's microbatch docs](https://docs.getdbt.com/docs/build/incremental-microbatch) |

Configuration a user of each adapter adds, from dbt's docs:
- **Spark:** `file_format: delta` on Spark only. dbt-spark's merge needs a table format
  with MERGE (https://docs.getdbt.com/reference/resource-configs/spark-configs).
- **Microbatch:** `unique_key: id`, which dbt's docs list as required for dbt-postgres,
  and `partition_by: [event_date]`, required for dbt-spark. The other adapters ignore
  `partition_by` or use it as an ordinary partition.
- **Microbatch window:** each run passes `--event-time-start` and `--event-time-end`,
  so the batches don't depend on the day the check runs.
