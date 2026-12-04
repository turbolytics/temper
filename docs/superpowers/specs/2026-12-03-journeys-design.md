# Journeys: a third test path

Status: design, 2026-12-03. Follows a spike that ran three dbt journeys against
four systems (see "The spike" below).

## Intent and why

Temper has two test paths today: **compatibility** (does each statement give
PostgreSQL's answer?) and **correctness** (do documented guarantees hold under
faults?). This adds a third: **journeys**.

A journey is one onboarding flow a new user follows, mined from a vendor's own
tutorial or a popular tool's quickstart, and run with the real tool against the
product. dbt is the first tool, because it is the most widely used
transformation framework for data analysts, so a dbt project is often a team's
first real test of a "Postgres-compatible" product.

The business point is a reframing. Journeys do not sell novel bugs. They show
what already-known bugs **block** for users. The spike found no new bugs: both
findings map to open issues (YugabyteDB #34630, pg_duckdb #1098). That is the
product, not a disappointment. The report lets us say, with evidence and a
citation to the vendor's own tutorial, "your open issue stops `dbt run`, the
first thing a new analyst does." A duplicate is an asset here: it reprices an
exotic or known crash as a default-onboarding crash.

Five journeys give enough surface to open a conversation with many vendors at
once: the same five journeys run against any product that claims to run dbt.

**Two reports, not one.** The same five journeys publish as two separate
reports, because they answer two different questions for two different buyers:

- **Postgres-compatible databases** (pg_duckdb, pg_clickhouse, YugabyteDB, a
  managed PostgreSQL): every subject speaks PostgreSQL's dialect, so PostgreSQL
  is the row-level answer key. The claim is "is this a faithful drop-in for
  Postgres under a real dbt project?"
- **Cloud data warehouses** (Snowflake, BigQuery, Redshift, MotherDuck): no
  shared dialect, so there is no row-level answer key. The claim is "does dbt
  onboarding complete on this warehouse, and do the project's own tests pass?"

Same journey corpus, same subject files, different column sets and different
oracles. That difference is what makes them two reports rather than two column
bands on one page (see "Reports" below).

## Goals

- A journey is an ordered list of steps. Each step carries attribution: the
  command as the source prints it, the source URL, and the date the source was
  read. Attribution is a required field, enforced by a test.
- The product is the system under test. The real tool (dbt) runs live against
  it, so the product's own catalog queries, transactions and plan choices are
  exercised, not a recorded statement replay.
- PostgreSQL 17 is a column and, in the Postgres-compatible report, the
  row-level answer key. A journey that does not complete on PostgreSQL is marked
  invalid (a broken journey, never a product finding). In the warehouse report
  there is no shared-dialect answer key, so the verdict is step success plus the
  project's own dbt tests passing (see "Reports").
- Everything after the initial mining is deterministic: pinned images by
  digest, pinned tool versions, pinned project commits, fixed seed data, a
  fixed verdict rule, and a fixed repeat count. The only non-deterministic
  input is reading the tutorials, which happens once per journey and is then
  frozen into the committed step list.
- A product's own flakiness is a first-class, reported outcome, not
  non-determinism in our pipeline. Each journey x product runs K times on fresh
  state and the report shows the distribution ("crashed 4 of 5").
- Results are private (compat-results repo). The public site renders a
  generated JSON file and computes nothing.
- One command reproduces any cell on a clean machine.

## Non-goals

- Not a statement-by-statement comparison with PostgreSQL. That is
  compatibility. A journey compares the finished tables and each step's success.
- Not dbt's adapter test suite or dbt_utils' own tests as a standalone matrix.
  Those are collections of independent statements and belong under
  compatibility as a test application, not here. (A journey may still *run*
  `dbt test` as a step; the point is we do not lift dbt's adapter suite into a
  separate per-test matrix.)
- Not a fault-injection path. Journeys run the happy path a tutorial describes.
  Faults are correctness's job.

## Anti-goals

- No hidden normalization. Every rule that lets two different-looking results
  count as equal (timestamptz vs timestamp, numeric scale, row order) is a
  named, documented rule the report can show. A silent normalization that hid
  a real difference would make the report worthless.
- No logic on the site. If the site computes a count, a label, an order or a
  verdict, that is a defect. The pipeline writes it; the site prints it.
- No journey we cannot attribute. A step without a source, a quote and a date
  does not ship.

## Constraints

- AGENTS.md: new behavior gets a feature in `temper/features.yml` before the
  code; every test states what it proves with `temper.Covers`; `make matrix`
  and `make check-matrix` pass; the guide and spec change in the same commit as
  the behavior they describe.
- Results invariants: compat-results holds results and generated outputs only;
  the model, rendering and layout live in temper. No ledger edits outside the
  pipeline.
- The Docker VM is shared with other runs. The runner names its own Compose
  project per subject so it never collides with another session's containers,
  and tears down what it starts.
- The user posts to vendors; nothing is filed or commented without sign-off.

## The spike (what we already know)

Run 2026-12-03, in a throwaway folder. dbt-core 1.12.8, dbt-postgres 1.11.0.

- Three journeys completed on PostgreSQL 17.12, so all three are valid.
- `pip install dbt` now installs dbt 2, which refuses the postgres adapter. The
  journeys pin dbt 1.x, the path every Postgres-compatible product is on today.
- YugabyteDB: the Elementary journey crashes the server on `dbt run` at dbt's
  default 4 threads (10-11 dropped backends, 4 of 4 runs); 1 thread does not
  crash. Same backtrace as open #34630 (`ScanQueryForLocks(parsetree=0x0)` on
  the query-layer retry), root cause in #31135. Trigger: concurrent
  `CREATE TABLE AS (SELECT ... FROM (subquery) ...)` while the catalog version
  churns. Deterministic standalone repro found (6 concurrent CTAS + a catalog
  churner).
- pg_duckdb: under `duckdb.force_execution`, the jaffle-shop demo fails its own
  data test `order_total - tax_paid = subtotal` on 26 of 61948 rows, because
  the `::numeric` typing is not preserved and `64.65 - 3.65` returns
  `61.00000000000001`. Maps to open #1098 (casts around arithmetic not
  preserved) and #309.
- pg_clickhouse completed all three with the data held in ClickHouse behind
  foreign tables; benign type differences only (DateTime arrives as
  timestamptz).

## Approaches

**A. A dedicated `journeys/dbt/` project, reusing the compat pipeline shape
(chosen).** A self-contained Temper project beside `compat/postgres/` and
`correctness/clickhouse/`, with its own recipe and a small oracle. It reuses
the results -> page -> site pattern compat already uses, and the Docker/Compose
setup. The K-repeat loop and the answer-key comparison live in the journeys
oracle. Ships a report in days, matches every existing invariant, and leaves
the door open to fold journeys into Temper core later.

**B. Extend Temper's `runner: temper` scenario format to support ordered
attributed steps, an answer key and K repeats natively.** Cleanest long term:
one format for correctness and journeys. But it changes the core spec, loader,
matrix and guide, which is weeks of work before any report. Deferred; A does
not foreclose it.

**C. A standalone harness outside the results -> page -> site pipeline.** Fast
to shape, but it breaks the "results are private / the site computes nothing"
invariants and the attribution contract, and gives us a one-off that no one
else can rerun. Rejected.

We pick A. The scenario runner is reused for orchestration where it fits
(bringing services up, tearing them down), but the journey-specific logic
(ordered steps, attribution, K repeats, answer-key comparison) is the oracle's.

## How it is built

### Layout (temper repo, the method, never results)

```
journeys/dbt/
  temper.yml                     the project
  compose.yml                    product images pinned by digest (reused from compat)
  METHOD                         the method version, e.g. 1.0.0
  README.md
  journeys/
    first-project.yml            jaffle_shop-classic, README steps 5-9
    project-build.yml            dbt-labs/jaffle-shop demo, dbt build + dbt_utils
    observability.yml            Elementary quickstart on top of a project
    incremental.yml              dbt incremental-models tutorial (to mine)
    snapshots.yml                dbt snapshots / SCD2 tutorial (to mine)
  subjects/
    postgres.local.yml           Docker PostgreSQL 17 (baseline / answer key)
    postgres.remote.yml          a managed PostgreSQL (RDS, Cloud SQL)
    postgres.local.dbt2.yml      same engine, dbt-core 2.x (adapter refused -> a finding)
    pg_duckdb.yml                force_execution on
    pg_clickhouse.yml            tutorial setup phase loads data into ClickHouse
    yugabyte.yml
    motherduck.yml               a credentialed target
    snowflake.yml                ... any engine x deployment x toolchain, one file each
  reports/
    dbt-postgres.yml             subject group: Postgres-compatible databases
    dbt-warehouse.yml            subject group: cloud data warehouses
  recipe/
    runner/Dockerfile            dbt-core + adapter + the project at a pinned commit
    oracle/                      Python: run a journey K times, compare, write the ledger
    normalize.py                 the declared equality rules
```

### A journey file

```yaml
# journeys/first-project.yml
id: first-project
name: A first dbt project
source: https://github.com/dbt-labs/jaffle-shop-classic
commit: fd7bfacae4f497ff044a6a0275268676bf1b64c3   # the project, pinned
phases:
  - id: connect
    steps:
      - cmd: [dbt, debug]
        quote: "$ dbt debug"
        source: https://github.com/dbt-labs/jaffle-shop-classic#running-this-project
        read: 2026-12-03
  - id: load
    steps:
      - cmd: [dbt, seed]
        quote: "$ dbt seed"
        source: https://github.com/dbt-labs/jaffle-shop-classic#running-this-project
        read: 2026-12-03
  - id: build
    steps:
      - cmd: [dbt, run]
        quote: "$ dbt run"
        source: ...
        read: 2026-12-03
        answer_key: [customers, orders]     # tables to compare to PostgreSQL
  - id: test
    steps: [{cmd: [dbt, test], ...}]
  - id: docs
    steps: [{cmd: [dbt, docs, generate], ...}]
```

- `quote` is the command as the source prints it. `cmd` is what we run. Both
  are stored, because our host, port and threads differ from the tutorial text.
- A step with `answer_key` compares the named finished tables to PostgreSQL's.
- A loader test fails if any step lacks `quote`, `source` or `read`.

### Subjects: engine x deployment x toolchain, self-describing

A subject is an engine in a particular deployment, driven by a particular
toolchain, and the same engine can be several subjects. The id is a compound
key, matching the repo's convention (`clickhouse.v26_11.single` vs
`.replicated`, `pg_clickhouse.release` vs `.control`): `postgres.local`,
`postgres.remote`, `snowflake`, `bigquery`. The `subjects/` directory is flat;
every dimension lives in the id, never in a folder taxonomy.

Each subject declares how to reach that deployment, which adapter drives it, and
how a clean run is isolated. Nothing else in the pipeline looks at these fields.

```yaml
# subjects/postgres.local.yml
id: postgres.local
adapter: dbt-postgres          # pins dbt-core 1.x: dbt 2 refuses this adapter
connect: {via: compose, service: reference}
fresh: {new_database: true}

# subjects/snowflake.yml
id: snowflake
adapter: dbt-snowflake
connect: {via: env, secret: snowflake-creds}   # git-ignored, mode 600, never logged
fresh: {new_schema: true}
teardown: {drop_schema: true}
```

- `connect.via: compose` brings up a service in `compose.yml`; `via: env`
  injects credentials from a git-ignored secret, reusing the MotherDuck token
  pattern already in this repo (never committed, redacted from logs).
- `fresh`/`teardown` say how a clean run is isolated: a new container, or a new
  schema or dataset dropped afterward. The runner reads them; the oracle, the
  verdict and the report do not. A subject is a subject.
- The report column is the subject's human label ("Local PostgreSQL", "Remote
  PostgreSQL", "Snowflake"). So "the same five journeys on local Postgres vs a
  managed Postgres vs a warehouse" is an ordinary set of columns, and a
  difference between them is itself a finding.

**The dbt version is a subject dimension, carried by the adapter, not a journey
field.** A journey is toolchain-agnostic mined steps (`dbt deps`, `dbt seed`,
`dbt run`); the tutorial never pins a dbt version. What determines which
dbt-core works is the engine's adapter, which already lives on the subject. So
testing two dbt versions against one engine is two subjects, with the version in
the id:

```yaml
# subjects/postgres.local.dbt2.yml
id: postgres.local.dbt2
adapter: dbt-postgres
dbt_core: "2.x"
connect: {via: compose, service: reference}
fresh: {new_database: true}
```

This turns the incompatibility into a finding instead of a config error. The
`postgres.local.dbt2` column does not fail out of band; its journeys **stop at
the connect phase** with "The 'postgres' adapter is not yet supported by dbt" —
a legitimate onboarding-blocked cell. You add a `.dbt2` column only where
testing that toolchain tells you something.

### Reports: a named subject group over the shared journey corpus

A report is a named group of subjects. The journeys and subject files are
defined once and shared; a report manifest picks which columns appear and
publishes as its own page. Two manifests give two separate reports.

```yaml
# reports/dbt-postgres.yml
id: dbt-postgres
title: dbt onboarding on Postgres-compatible databases
answer_key: postgres.local            # row-level comparison available
subjects: [postgres.local, postgres.remote, pg_duckdb, pg_clickhouse, yugabyte]

# reports/dbt-warehouse.yml
id: dbt-warehouse
title: dbt onboarding on cloud data warehouses
answer_key: null                      # no shared dialect; project's own tests decide
subjects: [snowflake, bigquery, redshift, motherduck]
```

- Each manifest runs the shared journey corpus against its own column set and
  emits its own `page.json` -> its own site page, exactly as the compat pipeline
  emits one report per product.
- `answer_key` is a property of the **report**, not the subject. The
  Postgres-compatible report names `postgres.local` as the row-level key, so a
  cell can be "wrong result". The warehouse report has no key, so its primary
  verdict is step success plus the project's own dbt tests; cross-warehouse row
  comparison stays a secondary differential where a dialect allows it.
- A subject can appear in both groups if it genuinely fits both, but the
  manifest makes that an explicit editorial choice, not an accident of a tag.

**The journey x subject grid is sparse, and gaps are declared.** Not every
journey runs on every subject: the snapshots or incremental journey may not be
meaningful on an engine, and credentialed subjects run fewer journeys on a
budget. A journey declares the subjects it applies to; a cell that is
deliberately empty carries a reason, the way Temper's lattice rule forbids a
silent gap (`temper.Exempts` with a reason, never a blank). "We did not run
snapshots on Snowflake" shows up as an exempted cell reading "credentialed, K=1
budget", not an absence the reader has to interpret.

### Step outcomes

Per step, per run:

- **passed**: the command exited 0, and if it has an `answer_key`, the finished
  tables equal PostgreSQL's under the declared normalization rules.
- **wrong result**: exited 0, but a compared table differs from PostgreSQL's.
  The user would not notice; the journey continues. Listed first in the report.
- **stopped**: the command failed (non-zero exit, dropped connection, crash).
  The journey stops here.
- **not reached**: an earlier step stopped the journey.

A journey ends: completed, completed with wrong results, or stopped at phase N.

### Determinism and the K repeats

- Pinned inputs: product image digests, dbt-core and adapter versions, project
  commits, seed data, the committed step list. The runner image is built once
  and pinned.
- The only non-deterministic input is the initial mining. Once a journey file
  is committed, it is frozen.
- Each journey x product runs **K times** (default K = 5), each on a fresh
  database or schema, no shared state. The recorded result is the distribution
  over runs, e.g. `{stopped: 4, passed: 1}` with per-run crash counts.
- A per-run step verdict is a pure function of (exit code, answer-key
  comparison). No wall-clock, no randomness in the verdict.
- A product's flakiness is thus reported ("crashed 4 of 5"), not smoothed away.

### The answer-key comparison and normalization

PostgreSQL 17 runs the same journey. For each `answer_key` table, the oracle
compares the product's rows to PostgreSQL's. Equality is decided by named rules
in `normalize.py`, each documented and shown in the report:

- `type_alias`: timestamptz equals timestamp when the values are equal.
- `numeric_scale`: numeric values equal ignoring trailing-zero scale
  (`1040` equals `1040.0000`).
- `row_order`: rows compared as a multiset unless the step has an explicit
  `order by`.

A difference that no rule covers is a **wrong result**. The report names the
rule or names the difference; nothing is hidden.

### Results model (compat-results repo, private)

```
dbt/
  ledger/<journey>.<subject>/runs.jsonl      K runs: per-step outcomes, crash counts, evidence refs
  reports/<report-id>/                        one per manifest (dbt-postgres, dbt-warehouse)
    page.json                                everything that report's page shows
    matrix.json
  review.yml                                 hand-written: narrative, attribution confirmation,
                                             and the issue each finding maps to (#34630, #1098)
```

The ledger is keyed by `<journey>.<subject>` and is shared: a subject that sits
in both manifests is run once, and each report reads the cells its manifest
names. `make publish-journeys-report RESULTS=../compat-results` runs the
oracle's `page` step once per report manifest, reading the shared ledger plus
`review.yml` and writing each `page.json` to `site/journeys/<report-id>/`. The
site reads only `page.json`.

### The report UI (three levels, fed entirely by page.json)

- **Level 1, the matrix.** One matrix per report. Journeys down the side, the
  report's subjects across (in the Postgres-compatible report, PostgreSQL first
  as the answer key). Each cell shows the aggregate outcome and the
  K-distribution: "completed", "stopped at Build (4/5)", "1 wrong result"; an
  exempted cell shows its reason. The top line states the positioning: "N of 5
  onboarding journeys break on this product."
- **Level 2, a cell.** Phases down the side (connect, setup, load, build, test,
  docs), each with its per-run spread. The stopping phase is marked.
- **Level 3, a step.** The quoted command, the source link and the date read,
  the command we ran, and the evidence: logs, and for a crash the backtrace.
  Where a finding maps to a vendor issue, the step links to it.

### Features and tests (AGENTS.md)

- `journeys.*` features in `journeys/dbt/temper/features.yml` before the code:
  the loader and its attribution rule, the oracle and its outcomes, the
  normalization rules, the K-repeat distribution, the answer-key comparison.
- `site.journeys` features for the three UI levels, with `temper.Covers` tests
  on generated fixtures, exactly like compat's report tests.
- `make matrix` and `make check-matrix` pass. The guide gains a journeys entry
  if a new command is added.

## The five journeys

| # | Journey | Source | State |
|---|---|---|---|
| 1 | A first dbt project | dbt-labs/jaffle-shop-classic README | validated |
| 2 | Project build with dbt_utils | dbt-labs/jaffle-shop demo README (dbt 1.x branch) | validated |
| 3 | Observability package | Elementary official quickstart | validated |
| 4 | Incremental models | dbt official incremental-models docs | to mine |
| 5 | Snapshots (SCD type 2) | dbt official snapshots docs | to mine |

The same five journeys feed both reports. The validated start is the
**Postgres-compatible report**: PostgreSQL 17 (answer key), pg_duckdb,
pg_clickhouse and YugabyteDB — 5 journeys x 4 subjects = 20 cells, each run
K times. The **warehouse report** (Snowflake, BigQuery, Redshift, MotherDuck)
is the next column set; each is one more subject file. Credentialed subjects run
fewer repeats (K = 1-2) because each run costs money, and "fresh state" is a new
schema or dataset, not a new container.

The two reports exist because the answer key differs, not because the journeys
do (see "Reports"): PostgreSQL cannot be a row-level answer key across SQL
dialects, so the warehouse report's primary verdict is step success plus the
project's own dbt tests passing (jaffle_shop and Elementary ship their own),
with cross-warehouse row comparison as a secondary differential.

## Rollout

1. Build `journeys/dbt/` with journeys 1-3 (already proven), the oracle, and the
   `dbt-postgres` report manifest.
2. Mine journeys 4 and 5 from dbt's official docs, with attribution.
3. Run all 20 Postgres-compatible cells, K = 5, into compat-results.
4. Write `review.yml`: the narrative and the two issue mappings.
5. Build and publish the `dbt-postgres` report page.
6. Link: the #34630 comment (drafted) and a #1098 comment/citation, each
   pointing at the published journey, posted by the user.
7. Later: add the warehouse subjects and the `dbt-warehouse` manifest as a
   second report, starting with MotherDuck (its credential pattern already
   exists in the repo).

## What is left to the builder

- Mining journeys 4 and 5 (the one research step), with attribution.
- The oracle's comparison code and the final `normalize.py` rule set.
- The exact `review.yml` schema for journeys (reuse compat's where it fits).
- The three site templates and their generated-fixture tests.
- Confirming K = 5 is enough to show the YugabyteDB race reliably; raise it if
  a 4-threads run ever passes more than rarely.
