# Starburst: a driver grid and a release grid

Drafted 2026-12-18 for review.

## Why

Starburst sells AI on governed data wherever it lives: the Enterprise Intelligence Platform
(May 2026), Context Studio (November 2026), and underneath both, Iceberg, now the default
table format in Galaxy. Its buyers are large regulated enterprises with hybrid estates (nine
of the top 15 US banks), on Starburst Enterprise (SEP), self-managed, often air-gapped. They
upgrade slowly, on LTS releases, and can't afford surprises.

We already have a foothold: Starburst maintains dbt-trino, and our finding
starburstdata/dbt-trino#566 (dbt.type_timestamp() renders as timestamp(3), so microseconds
are lost) lives in their repo.

The pitch: "Before a bank moves to your next LTS, here's what changed in its drivers, dbt and
federation." Integration monitoring, framed around their upgrade cycle. The demo has to show
breadth, as the Snowflake driver matrix does: a rich grid where cells differ for real
reasons, not a grid of identical cells.

## Scope of this round

**Build the drivers matrix only (grid 1 below): `matrices/starburst-drivers.yml`, on
production, run through the worker.** The release grids (2 and 3) stay in this document as
the next step and are not built now. When they are, they become one matrix,
`starburst-releases`, with dbt v1 and the python client as its two targets, using the grid
change below. (Decided 2026-12-18.)

**One platform change comes with it:** a target's grid leaves out a row none of whose cells
can run on that target (every cell `no_implementation` or `not_applicable`). The SEP 482-e
grid then has no empty federated-types row. Today `core/grid.py` puts every scenario on
every target's grid.

## What we build

The full picture, of which this round builds grid 1. Everything runs in Docker on images anyone can pull: SEP runs
without a license (checked 2026-12-17 on 480-e.20 and 482-e.13: it starts, queries, creates
tables; the log notes only that no license file exists).

### 1. Trino drivers on SEP 482-e LTS and Trino 484 (the main grids)

The product is the set of Trino drivers: each driver, pinned to a version, is a column. The
targets are SEP 482-e (the current LTS, September 2026) and Trino OSS 484, both on Iceberg. The rows are what a user
does with a driver. The Python client is the reference column. This is the Snowflake driver
matrix's shape (`2026-12-12-snowflake-driver-parity-design.md`), on Trino.

Columns (current releases on 2026-12-18):

| Column | Driver | Version | Maintained by |
|---|---|---|---|
| python (reference) | `trino` (PyPI) | 0.341.0 | Trino project, 16.3M downloads last month |
| jdbc | `io.trino:trino-jdbc` | 484 | Trino project |
| go | `github.com/trinodb/trino-go-client` | v1.6.0 | Trino project |
| node | `trino-client` (npm) | 0.2.9 | Trino project |
| adbc | ADBC Driver Foundry's Trino driver, installed with `dbc install trino` | 0.9.0 | ADBC Driver Foundry |
| odbc | Starburst ODBC V3, through pyodbc | 3.2.6.286 | Starburst |
| dotnet | `trinodb/trino-csharp-client`, built from source | a pinned commit | Trino project; only if it builds (below) |

Rows, simplest first. They port the Snowflake drivers' scenarios to Trino SQL, minus vector
(Trino has no vector type), plus one federation row:

1. **connect**: open a connection, run `SELECT version()`.
2. **count**: create an Iceberg table, load 1,000 rows, `SELECT count(*)`.
3. **type-lattice**: one query per type, each at its edge values: `tinyint` to `bigint` at
   their limits, `decimal(38,0)` and `decimal(38,37)`, `real` and `double` with infinity and
   NaN, `varchar` with multi-byte text, `char(n)`, `varbinary`, `boolean`, `date` at
   0001-01-01 and 9999-12-31, `time(0..12)`, `timestamp(p)` at p = 0, 3, 6, 9 and 12 (the
   #566 family), `timestamp(p) with time zone` across a DST change and before 1970, `json`,
   `array`, `map`, `row`, `uuid`, `ipaddress`, NULL in every column.
4. **binds**: the same values sent as bound parameters, inserted into Iceberg, read back.
5. **errors**: a syntax error, a missing table, a division by zero: the error code, name
   and message each driver surfaces.
6. **large-result**: a result Trino pages over many requests (several MB): row count and a
   checksum of every row.
7. **cancel**: start a long query, cancel after 2 seconds; it ends cancelled and the same
   connection then runs `SELECT 1`.
8. **concurrency**: 8 queries at once; all succeed with the right results.
9. **transaction**: START TRANSACTION, INSERT, ROLLBACK on an Iceberg table, then confirm the
   row is gone. On SEP 482-e over REST this works (checked 2026-12-18: the rollback held).
   Drivers differ in how they expose it: ODBC fails to connect unless autocommit is on, so
   that column needs its own path to a transaction, and a driver that can't is a finding.
10. **session-settings**: `SET TIME ZONE`, then read a `timestamp with time zone` and
    `current_timezone()`: the value follows the session.
11. **federated-types** (on the Trino OSS target only, see below): one query joining an Iceberg table with a PostgreSQL table and a SQL
    Server table, returning each source's awkward types through Trino: PostgreSQL
    `numeric` without precision, `jsonb`, `uuid`, `timestamptz`; SQL Server `datetime2(7)`,
    `money`, `uniqueidentifier`, `nvarchar`. What a driver does with a type Trino mapped from
    another database.

**Two targets, two grids.** SEP 482-e runs rows 1 to 10. Trino OSS 484, with the
federation companions, runs all 11, federated-types included. SEP's PostgreSQL and SQL
Server connectors are documented as needing a license, so no SEP cell uses them; federation
is shown through Starburst's upstream, Trino OSS. The point is a sample of the real
deliverable, what Starburst can buy, not full SEP federation coverage. The Trino 484 grid
also shows, driver by driver, whether SEP 482-e and upstream Trino answer alike.
(Decided 2026-12-18.)

### 2 and 3. Releases: dbt-trino and the Python client across releases

The product is the release line: each release is a column, sorted by the Trino release it
is built on, oldest first, so a break shows as a vertical stripe where it starts. SEP 480-e
is the reference: the LTS a bank most likely runs today.

| Column | Image | What it is |
|---|---|---|
| SEP 480-e (reference) | `starburstdata/starburst-enterprise:480-e.20` | previous LTS, May 2026 |
| SEP 482-e | `starburstdata/starburst-enterprise:482-e.13` | current LTS, Sep 2026 |
| Trino 482 | `trinodb/trino:482` | upstream of 482-e: a difference between these two columns is Starburst's own code |
| Trino 483 | `trinodb/trino:483` | what the next SEP LTS will inherit |
| Trino 484 | `trinodb/trino:484` | latest Trino |

Each pinned by digest, as every track is. Two matrices with these same columns, one target
each:

- **dbt v1** (dbt-core 1.12.8 + dbt-trino 1.12.0, the `v1` track `dbt-warehouses` uses): the
  11 dbt scenarios as they run today (first-project, project-build, incremental, snapshots,
  observability, and the six feature-* checks). The feature-* rows compare with the rows
  committed in their own projects (answer_key: expected), so #566 shows in every column as
  long-standing. The other five compare with SEP 480-e.
- **python client** (the reference driver of grid 1, its own matrix): the client scenarios above
  (federated-types on the Trino columns only), plus **pushdown**, also on the Trino columns
  only: `EXPLAIN` of a filtered federated join, checking which filters reach
  PostgreSQL and SQL Server. Pushdown is a property of the server, not the driver, so it
  belongs here, where releases differ, not in grid 1. Smaller, after the dbt grid.

## How it fits the platform

Nothing changes in the platform's model, grid or reports.

- **Components.** New warehouse components for this matrix, with tracks per release, each
  image pinned by digest: SEP, and a Trino component separate from the existing `trino` one.
  A component's start command and companions are set per component, not per track
  (`Component.connect`), so putting the federation companions on the existing `trino`
  component would start SQL Server in every cell of the public `dbt-warehouses` matrix. The
  existing `trino` component stays as it is. (My call.) Each driver is a `runner-tool` component with tracks
  pinned to exact versions, as the Snowflake drivers are.
- **Matrices.** `matrices/starburst-drivers.yml` (product: the drivers; targets: SEP 482-e and Trino 484),
  `matrices/starburst-dbt-releases.yml` (product: the releases; target: dbt v1) and
  `matrices/starburst-client-releases.yml` (product: the releases; target: the python client).
  The release grids are separate matrices because `core/grid.py` puts every scenario of a
  matrix on every target's grid: in one matrix, each grid would carry the other's rows as
  empty cells. (My call.)
- **Scenarios.** The dbt rows reuse the existing scenarios unchanged. The client rows are new
  scenarios with one implementation each, runner `client`, in a new
  `recipe/clients/scenarios/starburst-drivers.yml`.
- **Repeats:** k = 2, as the Snowflake drivers.
- **Not publishable yet.** `publishable: false` on both until we have read SEP's license
  terms on publishing results (same rule as for Galaxy). Everything stays in a private
  report until then.

## Runs on production, through the worker

A hard requirement: every component and scenario is loaded into temper.turbolytics.io with
`tp import`, every matrix with `tp matrix apply`, and every cell runs through `tp worker`
and the Docker executor (`core/docker_executor.py`), exactly as the dbt and Supabase
matrices do. Nothing runs only on a laptop or by hand. Done means `tp run` on production
fills all three grids. What that implies, as checked on 2026-12-18:

- **Importing client scenarios is new platform work.** `tp import` reads dbt journeys and
  Supabase journeys only (`core/journey_files.py`: `dbt_catalog`, `supabase_catalog`). Client
  scenarios (`recipe/clients/scenarios/*.yml`) and driver components have no reader, so the
  Snowflake driver matrix's path onto production can't be reused as is. It needs
  `tp import clients <dir>`: the scenario file's rows become scenarios with one `client`
  implementation each, and the drivers become `runner-tool` components.
- **New subjects need a mapping.** The SEP and federated Trino subjects go in
  `SUBJECT_COMPONENT` in `core/journey_files.py`, and their services and companions in
  `journeys/dbt/compose.yml`, where the dbt reader already turns `depends_on` into
  companions.
- **The worker's container rules.** Every service, companion and the runner get the cell
  limits (`TEMPER_CELL_CPUS` 2, `TEMPER_CELL_MEMORY` 4g by default), `no-new-privileges`, and
  a per-cell network with no internet unless a step downloads. No file is mounted into a
  service: each server is configured and seeded by its start command, as `trino_local` and
  `trino_catalog` are. A health check is a command run inside the container: SEP has no
  `trino` CLI, `curl` or `wget`, only `bash`. SEP's JVM takes 80% of the container's memory
  (`MaxRAMPercentage=80`), so it fits the 4g limit.
- **The worker runs on the operator's Mac (arm64).** The Starburst ODBC driver and SQL Server
  ship amd64 only, so on this worker both run emulated, and ODBC, being inside the one runner
  image, makes that image amd64. **Decided (2026-12-18): run emulated for now.** The runner
  image is built for amd64 with the ODBC driver in it, and SQL Server runs as an amd64
  companion, both under emulation on the Mac worker. The worker runs one runner image, so
  every matrix's cells run emulated on that worker until an amd64 worker exists. A native
  amd64 worker later needs no change to the matrices.

## How it fits the runner

- **The SEP and Trino services.** The same setup as `trino_local` in
  `journeys/dbt/compose.yml`: the Iceberg connector on the JDBC catalog, with
  `trino_catalog` (PostgreSQL) as its companion and tables on the server's own disk. SEP
  reads config from `/etc/starburst`, and its start command writes the catalog files there,
  then `exec /usr/lib/starburst/bin/run-starburst` (the image's default command). Checked
  2026-12-18 on 480-e.20 and 482-e.13 under the worker's rules (2 CPUs, 4g, internal network,
  no mounts): Iceberg CREATE, CTAS, INSERT, MERGE, DELETE and `$snapshots` all work; SEP
  peaks under 2 GB and is ready in about 20 s. SEP has no `trino` CLI, `curl` or `wget`; this
  health command, bash builtins only, works:
  `bash -c 'exec 3<>/dev/tcp/localhost/8080; printf "GET /v1/info HTTP/1.0\r\n\r\n" >&3; r=$(cat <&3); [[ $r == *"\"starting\":false"* ]]'`
- **Federation, Trino OSS only.** Two more companions on every Trino OSS component (never
  on SEP): `postgres:17.12` (already pinned) and
  SQL Server (`mcr.microsoft.com/mssql/server:2022`, amd64, emulated on the Mac worker,
  pinned by digest), each seeded with the federated tables at start, and a catalog file for
  each written by the server's start command, as `lake.properties` is today. PostgreSQL
  seeds through `/docker-entrypoint-initdb.d`, as `trino_catalog` does. SQL Server has no
  init mechanism: its start command writes the seed SQL, runs `sqlcmd` in the background
  once the server answers, then `exec`s `sqlservr`; its health check waits for the seed to
  finish, not just the port. Checked under the worker's rules: SQL Server peaks about 2.2 GB
  emulated, ready in about 35 s. The same companions serve grids 1 and 3.
- **Licensing, as checked 2026-12-18.** Iceberg: no license line in Starburst's docs, and it
  works unlicensed. PostgreSQL and SQL Server connectors: their pages list "A valid
  Starburst Enterprise license" as a requirement, and the feature matrix lists "pushdown
  (enhanced)" as a licensed add-on, yet both connectors work unlicensed on 480-e and 482-e,
  and their pushdown plans match OSS Trino 482 line for line. So unlicensed SEP is plain
  Trino pushdown, and running those connectors goes against the documented requirement.
  Decided 2026-12-18: no SEP cell uses them; federation runs on Trino OSS only.
- **Clients.** The Snowflake clients in `recipe/clients/` gain a Trino connection: the same
  program per language, the same JSON protocol and actions, a new `--driver`. Connection
  details come from the environment (host, port, user, catalog, schema), as Snowflake's do.
  Plain HTTP, user only, no password.
- **Driver installs, as checked on 2026-12-18:**
  - ODBC: a public `.deb` with no login
    (`starburstdata-downloads-v2.s3.us-east-2.amazonaws.com/odbc/v3/2026/3.2.6.286/linux/amd64/`),
    **amd64 only**. It doesn't register itself: append
    `/opt/starburstdata/starburst-odbc/etc/odbcinst.ini.template` to `/etc/odbcinst.ini`. The
    DSN needs `SSL=0`, `AuthenticationType=None`, `UID`; pyodbc needs `autocommit=True`.
  - ADBC: `pip install dbc` then `dbc install trino`, which downloads the driver at build;
    URI `trino://<user>@<host>:<port>?SSL=false`.
- **Comparison, unchanged.** The protocol and `recipe/oracle/journeys/client/compare.py` stay
  as the Snowflake matrix uses them: timestamps compare to the nanosecond. The Python client
  returns `datetime`, which holds only microseconds, so on `timestamp(9)` and finer the
  reference column loses digits and JDBC, Go and ADBC (which keep them) read `different`.
  pyodbc did the same on the probe (`…56.123456` for `…56.123456789`; ADBC kept all nine).
  That is handled the way the Snowflake report handles it: the cells stay `different`, and
  the report's findings explain them with the `language_limit` origin, drawn as a
  documented limit in its own colour. No change to the protocol, the comparison, the ledger,
  or the Snowflake matrix.

## Decisions

- Python is the reference driver: by far the most used, and Starburst's own Python tooling
  builds on it. A difference means "differs from the Python client", not "wrong"; the
  report says which side matches Trino's documented behaviour.
- SEP 480-e is the reference release: what a bank upgrading to 482-e runs today.
- dbt v1 only. No dbt v2 comparison in this matrix.
- Iceberg format v2, fixed and named in each grid's title.
- One LTS pair (480-e, 482-e). Older lines still patched (476-e, 477-e, 479-e) are left out.
- The ODBC column is in from the start: it is the only Starburst-made driver, and the one
  their customers ask about.

## Approaches considered

- **Drivers as the main grid, releases second (chosen).** Drivers disagree for real reasons,
  especially on types, so the grid is rich, and it reuses the Snowflake client runner.
- **Releases as the only grid, dbt-trino rows.** Cheapest (the dbt rows already run on
  Trino), but most cells are identical unless a release breaks something: a thin demo.
- **All five areas at once (drivers, dbt, Iceberg interop, catalogs, federation).** The
  whole story, but weeks of runner work before anything can be shown.

## Later

- Iceberg interop: engines as columns (Spark, PyIceberg, DuckDB, Trino), as the Snowflake
  design already plans. Needs two engines in one cell.
- Catalogs: Hive Metastore against an Iceberg REST catalog (Polaris or Nessie). SEP 480-e's
  notes say the packaged Hive Metastore image is gone from the August 2026 LTS on, so banks
  on 480-e face that migration.
- Iceberg format v3, as its own matrix with the same rows and columns.
- Galaxy, after reading its terms. Kafka ingest and BI tools stay out.

## Left to the builder

- The exact edge values in type-lattice, binds and federated-types, and how each client
  renders Trino's `json`, `map`, `row`, `ipaddress` and `uuid` as text.
- SEP's health check, given no `trino` CLI in the image.
- Which SQL Server image, given it has no arm64 build (it runs emulated on Apple Silicon).
- Whether the .NET client builds from source cleanly; if not, the column waits.
- What the `2026.6.x` SEP tags on Docker Hub are. If they turn out to be a newer LTS, it
  replaces 482-e as the target and the current LTS column.
- How each client implements cancel and concurrency with its driver's API.
- How a federated-types or pushdown cell on a SEP target is kept out (an implementation
  bound to the federated Trino components only, or an exclusion), and how those empty
  cells read on the SEP grid: never as stopped.
