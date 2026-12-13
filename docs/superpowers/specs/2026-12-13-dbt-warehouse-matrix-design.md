# dbt across warehouses: a feature-compatibility matrix

Status: design, awaiting approval (2026-12-13)

## Intent

Show how completely dbt's features work on each warehouse, in one matrix rich
enough to demo. The readers are dbt Labs' partner team: Raymond Wong (partner
programs) and Kyle Dempsey (partner solutions architecture) first. Partners
write the adapters dbt depends on, and dbt Labs publishes guidance for them, so
dbt Labs depends on code it doesn't write. The matrix shows where that code
holds up and where it doesn't, with the wrong value in hand.

The value of the demo is how rich the matrix is. This is not an upgrade report:
it doesn't compare dbt v1 with v2.

## Goals

- 11 rows × 7 warehouses = 77 cells, each run twice (k = 2).
- Two grids, as in the Snowflake drivers report:
  - **Projects** (5 rows, which exist today): the first project (tutorial),
    jaffle-shop, incremental, snapshots and Elementary.
  - **Feature checks** (6 rows, new): type lattice, cross-database macros,
    incremental strategies, snapshot strategies, contracts and constraints,
    and tests and unit tests.
- Columns: Postgres, DuckDB, ClickHouse, Trino, Spark (Docker), and Redshift
  and Snowflake (hosted).
- One run produces two outputs:
  - a **private PDF** with all 77 cells, sent to dbt Labs;
  - a **public page** with the five Docker columns, 55 cells.
- A cell that differs names the part and the value: "`datediff` returned 365,
  expected 366", not "macros: different".

## Non-goals

- dbt v2, or v1 compared with v2. Everything runs on dbt 1.x, the only line
  every column's adapter supports. A v2 comparison can come later: DuckDB,
  ClickHouse and Spark now have v2 adapters, all in Docker.
- BigQuery and Databricks. They cost money and setup. Spark stands in for
  Databricks' engine. Add them only if Raymond or Kyle say they would make the
  sale.
- SQL Server, Exasol, Oracle and other Docker adapters (considered, not
  chosen).
- Performance, Python models, the Semantic Layer and docs generation.

## Anti-goals

- **A harness gap shown as a dbt bug.** If our project or config is why a
  cell fails, the cell is wrong. Kyle's team will check exactly this.
- **Checks we invented presented as dbt Labs' own.** Each part cites its
  source, either a `dbt-tests-adapter` case or "ours".
- **Hosted results on the public page.** Redshift and Snowflake never appear
  in public output without the vendor's permission.
- **An unsupported feature shown as broken** when the adapter documents that it
  doesn't support it. That is a documented limit, which has its own state
  (temper-platform#68).

## Approaches considered

- **A. Run `dbt-tests-adapter` directly** with each adapter, and report pass
  counts. Strongest provenance. But it is a second runner outside the journey
  pipeline, reports only pass or fail, and its base tests need adapter-specific
  overrides, so a failure can be our harness, not dbt. Not chosen.
- **B. Each feature check is a dbt project, run as a journey (chosen).** One
  model per part. Where `dbt-tests-adapter` defines a case, the part takes its
  SQL, seeds and expected rows, and cites it. It reuses the runner image, the
  platform worker, table comparison, the matrix report and the PDF, and a cell
  can show the wrong value.

## Decided

**Matrix shape (temper-platform).** One product whose variants are the seven
warehouses, one target (dbt 1.x), and 11 scenarios, k = 2. Postgres is the
reference variant. Hosted variants read their secrets by name, as Redshift and
Snowflake do today.

**The answer key.**
- Project rows compare each warehouse's tables with Postgres's build, as the
  dbt reports do today.
- Feature-check rows compare each warehouse's tables, Postgres's included,
  with expected rows committed in the check's project. Postgres can be wrong
  too.

**dbt version.** dbt-core 1.12.8, the runner's current pin. Each adapter is
pinned at its latest 1.x release. New in the runner: `dbt-trino` and
`dbt-spark`.

**Feature checks.** Each check is one row. Its parts are models (or snapshots,
or tests). The cell shows how many parts held and links to those that didn't.

| Check | Parts | Steps a user would type |
|---|---|---|
| Type lattice | One seed and one model per common type, at its edge values: largest and smallest integers and decimals, FLOAT infinity and NaN, time zones, pre-1970 times, year 1, Unicode, empty strings and NULLs. What type each warehouse creates is shown. Values decide equality. | `dbt seed`, `dbt build` |
| Cross-database macros | One model per portable macro, on fixed inputs: `datediff`, `dateadd`, `date_trunc`, `last_day`, `safe_cast`, `cast_bool_to_text`, `split_part`, `listagg`, `string_literal`, `concat`, `hash`, `position`, `replace`, `length`, `right`, `any_value`, `bool_or`, `array_construct`, `array_append`, `array_concat` and the rest dbt documents as cross-database. | `dbt build` |
| Incremental strategies | One model per strategy: append, merge, delete+insert, insert_overwrite and microbatch. Each is built, fed new and changed rows, and run again. It holds when the table equals a full refresh. | `dbt seed`, `dbt run`, change the seed, `dbt run` |
| Snapshot strategies | Timestamp, check columns, and hard deletes (`invalidate_hard_deletes` or `hard_deletes`). | `dbt snapshot`, change the source, `dbt snapshot` |
| Contracts and constraints | A contracted model with not null, unique, primary key, foreign key and check constraints. It shows which constraints the warehouse enforces, and which it only records, by inserting a row that breaks each. | `dbt build`, then the violating inserts |
| Tests and unit tests | Generic tests (unique, not_null, accepted_values, relationships), a singular test, and a dbt unit test. Each is expected to pass on good data and fail on planted bad data. | `dbt build` on good data, then on bad data |

**Unsupported features.** Where an adapter's docs say it doesn't support a
part (such as ClickHouse not enforcing constraints, or a strategy an adapter
rejects), the part is a documented limit with a link to that doc. The cell uses
the limit state from temper-platform#68.

**Trino and Spark.**
- Trino uses a catalog that supports MERGE, UPDATE and DELETE, so the
  incremental and snapshot rows test dbt-trino, not the memory connector.
- Spark runs as a Thrift Server, the setup dbt-spark's own tests use, with
  Delta tables so merge works.
- Both images are pinned by digest, as every column is today.

**Publishing.** The platform generates both outputs from one run. The public
page leaves out hosted variants, and its words say why ("hosted warehouses are
in the private report"). The site only renders. Hosted columns must never reach
public output through any path.

**Process.** Every new behavior gets its feature in `temper/features.yml`
first, with a test that fails first. `make test` in temper-platform and
`make check-matrix` in temper pass before each PR. Page words follow the site's
voice: no Temper terms, each term defined before use, vendor claims sourced.

## Constraints

- **Hosted warehouses:** results stay private. Snowflake credentials come from
  `~/.config/temper/snowflake.env` by name, never printed. Redshift works as
  it does today.
- **The platform executor starts one container per warehouse component**
  (`core/docker_executor.py`, `service_containers`). Trino with Iceberg on
  MinIO needs three. See "Left to the builder".
- **Cells run on an internal network with no internet** unless a step
  downloads packages. Spark's Delta jars and Trino's plugins must be in their
  images, not downloaded at start.
- **A journey stops at its first failing step today.** A feature check must
  report each part separately, so one part that fails to build can't hide the
  others. See "Left to the builder".

## Left to the builder

1. **How a feature check reports parts separately.** For example, one
   `dbt build` and reading `run_results.json` for each model's status, or one
   step per part that doesn't stop the journey. Required: a part that errors
   shows its own error and the other parts still compare.
2. **How committed expected rows reach the comparison.** For example, loading
   them as an approved golden (`core.models.Golden`) that every variant's cell
   compares with, or a new reference kind. Required: every column, Postgres
   included, compares with the expected rows, and the cell names the part.
3. **Trino's catalog (decided 2026-12-13).** Trino 484 on Iceberg, with tables on
   Trino's own disk and Iceberg's JDBC catalog in a small PostgreSQL: two
   containers. A single container doesn't work. Trino's Delta Lake connector
   refuses writes to a local disk even with `delta.enable-non-concurrent-writes`,
   and its Iceberg connector has no file metastore. So the platform executor gains
   companion containers (plan Task 15). Both are configured by their start
   commands, never a mounted file.
4. **The Spark image (decided 2026-12-13).** Built in temper (`recipe/spark`) from
   `apache/spark:3.5.10-java17`, with Delta 3.3.2's jars baked in and checked by
   SHA-256. Delta's own image downloads its jars at start, which an internal
   network can't do. The image is local to the worker, used by its image ID.
5. **Which `dbt-tests-adapter` cases each part ports,** and how the page shows
   the citation.
6. **The exact type lattice values.** Start from the drivers report's lattice.

## Done when

- A k = 2 run fills all 154 executions.
- Every differing cell names its part and value, and has been checked by hand
  against its evidence, so no harness gap remains.
- The private PDF (77 cells) and the public page (55 cells) build from that
  run, and the public output contains no hosted column.
