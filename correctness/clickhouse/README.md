# ClickHouse correctness audit

An audit of the guarantees ClickHouse documents for inserts, retries,
materialized views and replication. Each claim quotes the documentation
sentence that decides it, and each check runs against real ClickHouse servers
in Docker Compose, with and without faults.

This folder holds the method: the inventory, the Compose file, the workload
and the checks. It never holds results. Every run writes its matrix, statuses,
evidence and run logs into a checkout of the private results repository:

```sh
make correctness-clickhouse RESULTS=../temper-platform/results        # rerun and write the results
make check-correctness-clickhouse RESULTS=../temper-platform/results  # check the committed results
```

One scenario on one subject, without recording anything:

```sh
temper --root correctness/clickhouse scenarios run \
  --scenario replicated.faults --subject clickhouse.v26_11.replicated --build
```

## The inventory

`temper/features.yml` lists the whole surface an end user can reach, in 13
groups. The first slice tests five of them: `ingest`, `dedup`, `mv`,
`replication` and `mutate`. Every other feature is declared, so its cells read
missing in the matrix. The SQL query engine requires nothing: ClickHouse's own
fuzzers cover it.

`temper/invariants.yml` holds the 12 claims of the first slice.

## Pieces

| Piece | Where |
|---|---|
| Subjects | ClickHouse 26.11, 26.8 and 26.3. Each runs as one server (`single`) and as two replicas with three Keeper nodes (`replicated`). The quorum scenarios add a third replica. |
| Levels | `conformance`: one client, no faults. `concurrency`: eight clients, no faults. `faults`: six clients while servers are killed, stopped, frozen, restarted and cut off the network. |
| Timeouts | Shortened in `recipe/config`, with the defaults in comments, so a fault plays out in seconds. |
| Workload and checks | `recipe/probe/probe.py`, Python with no dependencies, over HTTP. |

## How a check decides

The probe keeps a ledger of every insert attempt outside ClickHouse. A batch's
rows are a function of its writer and batch number, so a retry resends the
same bytes. Writers retry every failed or timed-out insert until it succeeds.
They also resend some inserts that already succeeded, as a client does when
an acknowledgment is lost.

After the run, three answer keys decide the checks:

- **The ledger.** Every acknowledged batch has exactly its rows in the source
  table: none missing, none twice, none in part.
- **A recompute.** Each materialized view's target equals the view's query run
  over the source table. Every batch produces the same aggregate block, so a
  deduplication that hashed a view's output alone would fail this check.
- **The other replica.** Both replicas hold the same rows in every table.

Every verdict runs twice. The second time, the probe first plants a duplicate
batch, a half-deleted batch, a deleted view row and a stray row. A check that
does not see its planted fault fails the whole verdict. A check that
exercised fewer than two batches, or a fault run in which fewer than 10
attempts failed, also fails the verdict.

## Documented behavior the workload avoids

A fire-and-forget insert (`wait_for_async_insert=0`) is acknowledged before
the server flushes it. If the server crashes after the source table's write
and before a view's write, the view stays short of those rows, and the client
has no failure to retry. The documentation says this mode has "no guarantee
the data will be persisted". Under faults, the workload therefore sends
fire-and-forget inserts to a table with no views.

## Quorum writes and sequential reads

The `quorum.*` scenarios run three replicas with `insert_quorum=2` and
`insert_quorum_parallel=0`, so one replica is free to lag. Readers set
`select_sequential_consistency=1`. Each reader notes which inserts were
acknowledged before its read began, and the read must return every one of
them or fail. Each scenario ends by stopping one replica for good. Every
acknowledged insert must then be on the two that remain.

`recipe/repro/sequential_read_order.sh [version]` is a one-command check of
the sequential-read claim. It exits 1 when a sequential read returns without
an acknowledged insert.

## Delete visibility

The `delete.*` scenarios insert a batch, delete a third of it with
`DELETE FROM`, and read the batch back at once. No deleted row may come back,
then or at the end of the run. Every tenth batch skips its `DELETE`. It is the
control, and its read must still see the rows.
