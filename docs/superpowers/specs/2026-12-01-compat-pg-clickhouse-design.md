# pg_clickhouse as a compatibility subject

Status: built and run, 2026-12-02. Method 1.2.1. "As built" at the end lists what changed while building.

## Why

pg_clickhouse is ClickHouse's PostgreSQL extension. Its docs say it "runs
analytics queries on ClickHouse right from PostgreSQL without rewriting any
SQL". That is the claim the compatibility matrix measures, and it is the same
claim pg_duckdb makes. A public report on it is the opening for a paid audit
of ClickHouse's other PostgreSQL products.

## The problem

pg_clickhouse is a foreign data wrapper. ClickHouse runs a query only when
the query reads a foreign table. The corpus creates ordinary tables, so
replayed as written, PostgreSQL would run all 63,310 statements and the run
would measure nothing. pg_duckdb has a setting that forces its engine onto
ordinary tables. pg_clickhouse has none.

## Goals

- Every corpus query that can read ClickHouse data does, with no change to
  the query text.
- The same inventory, weights, outcomes, buckets, confirmation and report
  page as every other subject.
- The product runs as shipped: default settings, pinned versions.

## Not goals

- Tuning ClickHouse or pg_clickhouse to raise the score.
- Testing ClickHouse's own SQL dialect or its native clients.
- Any change to another subject's results.

## The inventory

The run measures pg_clickhouse against the same inventory as every other
subject: 2,301 features in nine lists, each generated from PostgreSQL's own
source and docs by
[inventory.py](../../../compat/postgres/recipe/oracle/compat/inventory.py).

| List | Features |
|---|---|
| [sql.command](../../../compat/postgres/temper/lattices/sql.command.yml) | 185 |
| [sql.syntax](../../../compat/postgres/temper/lattices/sql.syntax.yml) | 95 |
| [sql.type](../../../compat/postgres/temper/lattices/sql.type.yml) | 56 |
| [sql.function](../../../compat/postgres/temper/lattices/sql.function.yml) | 595 |
| [sql.operator](../../../compat/postgres/temper/lattices/sql.operator.yml) | 59 |
| [sql.standard](../../../compat/postgres/temper/lattices/sql.standard.yml) | 458 |
| [catalog.table](../../../compat/postgres/temper/lattices/catalog.table.yml) | 211 |
| [server.setting](../../../compat/postgres/temper/lattices/server.setting.yml) | 381 |
| [server.errcode](../../../compat/postgres/temper/lattices/server.errcode.yml) | 261 |

The lists come from PostgreSQL 17.12. The pg_clickhouse image ships 17.11.
The control subject shows whether that one minor version changes any answer.

## Approaches

1. **Mirror the tables (chosen).** On the product side, each table the
   corpus creates becomes a ClickHouse table behind a foreign table of the
   same name. Statements then replay unchanged. This is how a user adopts the
   product, and it reuses the whole method.
2. **Purpose-built lattices.** Small lattices from pg_clickhouse's reference,
   one generated query per member. Fast, but a separate report outside the
   matrix. Rejected: the outreach needs the same score and page as pg_duckdb.
3. **Shadow copies per query.** Keep ordinary tables and copy them to
   ClickHouse before each query. Rejected: far slower, and writes through the
   product would never be tested.

## Design

**Subject.** `pg_clickhouse.release`: pg_clickhouse 0.11.1 on PostgreSQL
17.11 (`ghcr.io/clickhouse/pg_clickhouse:17-0.11.1`), with one ClickHouse
server. All three sides use that image, as pg_duckdb's sides do, so the
PostgreSQL minor version is the same everywhere. Sides a and a2 keep
ordinary tables. Side b mirrors. Images are pinned by digest.

**Mirroring, side b only.** When the corpus runs `CREATE TABLE` for a
permanent, ordinary table, the harness instead:

1. Creates a ClickHouse table (`MergeTree ORDER BY tuple()`, with the two
   settings pg_clickhouse's docs require for `UPDATE`). Each column takes the
   ClickHouse type that pg_clickhouse's own type table maps to the declared
   PostgreSQL type. A column is `Nullable` unless declared `NOT NULL`.
2. Creates a foreign table with the corpus's column names, types, `NOT NULL`
   and `DEFAULT`.

Each PostgreSQL database gets its own ClickHouse database.

A table stays ordinary, and its statements count as handed to PostgreSQL,
when it is temporary, partitioned, inherited, created from a query, or has a
column type with no ClickHouse counterpart in pg_clickhouse's type table.

Primary keys, unique and foreign-key constraints, and indexes are dropped
from the mirrored table, because PostgreSQL refuses them on foreign tables.
The ledger records each table as mirrored or ordinary, with the reason.

**Which engine ran it.** After a statement, the harness reads `EXPLAIN` on
side b, as it does for pg_duckdb. A plan with a `Foreign Scan` was run by the
product. A plan without one was run by PostgreSQL and proves nothing. The
ledger also records whether the whole query was pushed down (one `Foreign
Scan` at the top) or only part of it.

**Scope.** From pg_clickhouse's docs: queries, and `INSERT`, `COPY FROM`,
`UPDATE`, `DELETE` and `TRUNCATE` on foreign tables. Schema commands are not
claimed. Each entry cites the docs, as `scope.yml` requires.

**Documented differences.** Rules in `documented.yml` for what the reference
already states, each with its citation. Examples: `IN` returning 0 where
PostgreSQL returns NULL, time zones across daylight-saving changes, POSIX
versus RE2 regular expressions, `UPDATE 0` and `DELETE 0` row counts, and
`TRUNCATE` not undone by `ROLLBACK`.

**Knock-ons.** No new rule. A table whose rows diverged is already handled:
the isolated check copies PostgreSQL's rows in, here through the foreign
table, and reruns the statement alone.

## Calls made here, open to correction

- **ClickHouse version:** the newest release in pg_clickhouse's tested range
  (its README says 23.3 to 26.9), checked against its CI when pinned. Testing
  outside that range would let the vendor dismiss a finding.
- **Partial pushdown counts.** A query PostgreSQL finished locally over
  ClickHouse data is still the product's answer, so it can pass or fail a
  feature. The report shows the full-pushdown share beside the score.
- **Method version stays 1.2.** No outcome, verdict rule or score changes.
- **A spike finding to confirm in the run:** `ROLLBACK` did not undo an
  `INSERT` into a foreign table. The docs state this only for `TRUNCATE`.
  The regression tests roll back often, so this will block many statements.

## Left to the builder

- The exact inverse type table, generated from the reference's table and
  kept in one file with its citation.
- Whether `CREATE TABLE ... (LIKE ...)` mirrors in the first version.
- Timeouts and memory caps for the ClickHouse container.

## Verification

- The harness's own tests cover the mirror rule, the type table, and the
  engine check, each against a plan or statement fixture.
- A control subject, `pg_clickhouse.control`, runs the image against itself
  with mirroring off. Any difference there is the harness's.
- The run happens after the YugabyteDB replay finishes: the Docker VM has
  8 GB, and two replays would not fit.

## As built

- **ClickHouse 26.10.2.103.** pg_clickhouse 0.11.1's own CI tests it
  (`.github/workflows/clickhouse.yml` at the tag), so it is the newest tested
  release. The README's "26.9" is older than the workflow.
- **The ClickHouse table is created from the foreign table's catalog
  columns,** not from the statement's text. PostgreSQL resolves the types, so
  aliases and `serial` need no special handling.
- **Three statements need the harness's help,** because PostgreSQL treats a
  foreign table differently from a table. `DROP TABLE` becomes `DROP FOREIGN
  TABLE`. After `ALTER TABLE`, the ClickHouse table gets the same column
  change. After `ROLLBACK`, a column change is undone in ClickHouse too.
- **A column change ClickHouse cannot hold is undone,** and later differences
  on that table are blocked. That is the harness's limit, not the product's.
- **No table-less rewrite.** pg_duckdb's run gives `SELECT 1 + 1` a one-row
  relation so DuckDB runs it. Here PostgreSQL would fold the expression before
  ClickHouse saw it, so such a query stays "handed to PostgreSQL".
- **The engine check also runs inside a transaction,** behind a savepoint.
  Applications run nearly every statement in one.
- **Types with no single ClickHouse type keep the table ordinary:** `numeric`
  without a precision, `timestamp without time zone`, `interval`, `inet`,
  and every type the table does not list.
- **PostgreSQL 17.11 stops on one regression statement** that 17.12 fixes
  (`array_agg(DISTINCT r ORDER BY r USING <, r USING *<)`). The harness now
  records a statement that stops PostgreSQL's own server as noise, on every
  side, and continues.
- **The extension lives in its own schema,** so an application that drops the
  `public` schema keeps the foreign server.
- **The isolated check compares a table by fetching its rows.** Its usual
  fingerprint casts a whole row, which pg_clickhouse refuses on a foreign
  table.
- **Method 1.2.1.** The run used main's method 1.2.1. pg_clickhouse has no
  base release to inherit issues from: all three sides run PostgreSQL 17.11.
- **A schema command PostgreSQL refuses on a foreign table is skipped on
  side b.** Indexes, constraints, comments and locks are examples. The
  statement runs behind a savepoint, so a refusal doesn't abort an
  application's transaction. The ledger records each skip.
- **A difference on a statement the product doesn't claim counts as handed
  to PostgreSQL.** Schema commands are the main case. The difference still
  marks the table as diverged for later statements.
- **Two documented rules were added after the first run:** constraints are
  not enforced on foreign tables, and `UPDATE` or `DELETE` that ClickHouse
  cannot run whole is refused.

## Known limits of the first run

- **The harness sets `DateStyle` to `Postgres, MDY`,** as PostgreSQL's
  regression tests do. pg_clickhouse sends date constants in the session's
  style and ClickHouse cannot parse them. Applications that keep the default
  style would not see those errors.
- **A foreign table has no keys.** Statements that depend on a primary key,
  such as `ON CONFLICT` or grouping by the key alone, fail on side b for that
  reason and not because of a product defect.
- **The runs were started by hand,** each under its own Compose project. The
  scenario runner names its project after the scenario, so two sessions
  cannot use it at once.
