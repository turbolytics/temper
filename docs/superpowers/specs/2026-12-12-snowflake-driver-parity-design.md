# Snowflake driver parity: a client runner and its first matrix

Drafted 2026-12-12 for review.

## Why

Snowflake ships an official driver for each major language, and most of its traffic goes
through them: in the last 30 days the Python connector had 106.7M PyPI downloads and the
Node.js driver 16.4M npm downloads. Snowflake is moving three of them (Python, JDBC, ODBC)
onto a new shared Rust core, the Universal Core. A rewrite under several drivers is where
regressions hide, and the dbt-on-Snowflake run already found one driver crash that dbt
reports as a failed login (dbt-labs/dbt#17506).

The matrix answers a question Snowflake and its users care about: does the same query give
the same answer, and the same failure, through every official driver? It also shows what
Temper does better than any single test suite: one scenario, many clients, one baseline.

The same runner later serves Iceberg interop, where the columns are engines (PyIceberg,
DuckDB, Spark, Trino) instead of drivers. That matrix gets its own design.

## What we build

One grid. The product is the set of Snowflake drivers: each driver, pinned to a version, is
a column. The target is Snowflake (the trial account). The rows are scenarios: what a user
does with a driver, from connecting to cancelling a query. The Python connector is the
reference column: every other cell is compared with the Python connector's result for the
same scenario.

Columns (current stable releases on 2026-12-12):

| Column | Driver | Version |
|---|---|---|
| python (reference) | snowflake-connector-python | 5.4.0 |
| jdbc | snowflake-jdbc | 4.4.2 |
| go | gosnowflake | 2.4.1 |
| nodejs | snowflake-sdk | 3.5.0 |
| dotnet | Snowflake.Data | 6.6.0 |
| odbc | Snowflake ODBC driver (via pyodbc) | the current release, pinned at build |
| adbc | adbc-driver-snowflake | 1.11.0 |

Universal Core columns (JDBC 5.x, ODBC 4.x, the Python Universal Core build) come second,
once we confirm how each is installed: the sources disagree on which are generally
available, and JDBC 5.x ships as separate artifacts.

Rows, in order (simplest first):

1. **connect**: open a connection with the token, run `SELECT CURRENT_VERSION()`.
2. **count**: `SELECT COUNT(*)` over a table the scenario creates and loads.
3. **types**: one query returning edge values for each type: NUMBER(38,0) at its maximum,
   NUMBER(38,37), FLOAT infinity and NaN, DATE at 0001-01-01 and 9999-12-31, TIME,
   TIMESTAMP_NTZ, TIMESTAMP_LTZ and TIMESTAMP_TZ across a DST change and before 1970,
   BINARY, BOOLEAN, VARIANT, OBJECT, ARRAY, strings with multi-byte characters, NULL in every
   column.
4. **binds**: the same values sent as bound parameters, inserted, and read back.
5. **errors**: a syntax error, a missing table and a division by zero: the error code,
   SQLSTATE and message each driver surfaces.
6. **large result**: a result big enough that Snowflake returns it in chunks (several MB):
   the row count and a checksum of every row.
7. **cancel**: start `SELECT SYSTEM$WAIT(30)`, cancel it after 2 seconds; the query ends as
   cancelled and the same connection then runs `SELECT 1`.
8. **concurrency**: run 8 queries at once over the driver's pool or separate connections;
   all succeed with the right results and distinct session IDs.
9. **transaction**: BEGIN, INSERT, ROLLBACK, then confirm the row is gone.
10. **session settings**: set TIMEZONE, then read a TIMESTAMP_LTZ: the value follows the
    session.

## How it fits the platform

Nothing changes in the platform's model, grid or reports: the matrix uses existing pieces.

- **Product and columns:** a product `snowflake-drivers` whose variants are the drivers. Each
  driver is a component (kind `runner-tool`) with tracks pinned to exact versions, as the dbt
  component is. The python variant is the reference.
- **Target:** the existing `snowflake` hosted component, with its host_env and secret_env.
- **Scenarios:** each row is a scenario with one implementation whose runner is `client`.
- **Isolation:** each run gets its own database, dropped after the run, as the dbt cells do.

The platform's runner registry (`core/runners.py`) gains a `client` runner. Its steps are
actions, not programs: `{"cmd": ["client", "<action>", ...]}`, where the action is one of a
fixed set (`connect`, `query`, `execute`, `bind`, `cancel`, `concurrent`). Like dbt's
`programs`, the registry refuses any other action when an implementation is saved.

## How it fits the runner

The runner image and the oracle live in temper. The oracle's `cell` and `reference`
commands dispatch on the implementation's runner: `dbt` runs as today, `client` runs the
new path. The Docker executor is unchanged: same image argument, same spec, same ledger.

- **One image, one client per language.** The image holds a small client program for each
  driver: Python, Java, Go, Node.js, .NET, ODBC (Python with pyodbc) and ADBC (Python). Each
  driver version is installed at build and pinned. The driver component's `bin` maps a
  version to its client, as the dbt component maps a dbt version to its binary.
- **One protocol for every client.** The oracle writes the scenario's actions to a JSON file
  and runs the client with it. The client runs each action in order and writes one JSON
  result per action: status (ok, error, cancelled), elapsed time, the error code, SQLSTATE
  and message, and for a query its column names, the driver's type for each column, and
  every value rendered as text by a fixed rule (below). Clients are small: they do what a
  user's code does, nothing more.
- **Comparison.** The oracle compares each action's result with the reference client's. A
  value matches when its text is equal after normalising numbers (compared by value) and
  timestamps (compared as instants, with the time zone each driver reports). A driver that
  returns a NUMBER(38,0) as a 64-bit float, or drops a time zone, shows as a different result
  for that action, named in the cell. Errors match when the error code matches.
- **Ledger.** One row per cell, in today's format: the ending ("completed", "stopped at step
  N" when an action fails where the reference succeeded), and `outputs` keyed by action.
- **Reference, as for dbt.** `oracle reference` runs the scenario once with the Python client
  and saves its action results, the same way it saves a dbt reference build's tables. Every
  cell of that scenario compares with the saved results. The reference's own cells show
  whether the Python connector itself completes.
- **What is compared, and what isn't.** Compared: each action's status, its values, and for
  an error its code. Not compared, but kept as evidence: elapsed times, session and query
  IDs, and each driver's own type names (a Java `BigDecimal` and a Python `Decimal` are the
  same value). Concurrency compares the number of queries that succeeded and their results,
  not which session ran them. Cancel compares that the query ended as cancelled and that the
  connection then works.

My calls, for the reviewer to check:

- **Where the code lives.** The Docker executor mounts the oracle from
  `journeys/dbt/recipe/oracle` and every worker runs one runner image, so the client runner
  is a package in that oracle, and the clients are built into the same runner image. Go,
  Java and .NET clients are compiled in build stages, so the image carries only their
  runtimes, not their toolchains. If the image grows past what's comfortable, splitting it
  is a later change to the executor, not to the matrix.
- **Network.** Snowflake serves large results from cloud storage through presigned URLs, so
  the client needs outbound network access. Hosted targets already have it.
- **Features.** The runner's new behaviour is declared in `journeys/dbt/temper/features.yml`
  beside the dbt runner's, before the code, and the platform's `client` runner gets its own
  feature and tests in temper-platform.

## Decisions

- The Python connector is the reference: it is the most-used driver, and Snowflake's own
  tools build on it. A difference means "differs from the Python connector", not "wrong";
  the report states which side matches Snowflake's documented behaviour.
- Columns pin the current stable release of each driver. The Universal Core versions are
  added as their own columns, so a regression in the rewrite shows next to the stable line.
- Repeats: 2 per cell, as the other Snowflake matrices.
- Credentials: the token and account identifier reach each client by environment variable
  name, as they reach dbt. No client writes them to a file, log or result.
- Privacy: Snowflake is hosted, so the matrix isn't publishable and results go only into a
  private PDF. Driver bugs found this way can be filed publicly, as #17506 was.
- Credits: every scenario runs on the X-Small warehouse and takes seconds; the large result
  is the most expensive and stays a few MB.

## Approaches considered

- **A shared client runner with one multi-language image (chosen).** It reuses the platform,
  the executor, the ledger and the reports unchanged; only the runner gains a path.
- **One image per driver, run as platform components.** It isolates toolchains, but the
  executor starts one runner container per cell, so each driver image would need the oracle
  inside it, seven copies of the comparison code.
- **Each driver's own test framework (pytest, JUnit, go test) with results ingested.** It
  loses the shared scenario definition: the rows would no longer be the same steps in every
  column, which is the point of the matrix.

## Left to the builder

- The exact edge values in the types and binds scenarios, and the normalisation rule's
  details (float formatting, binary as hex, VARIANT as canonical JSON).
- How each client implements cancel and concurrency with its driver's own API.
- Installing the ODBC driver and the Universal Core builds in the image.
- Whether the image is built for amd64 as well as arm64.
