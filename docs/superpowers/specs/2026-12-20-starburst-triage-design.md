# Starburst drivers: triage of the first production run

Status: draft (2026-12-20)

## Intent

The Starburst drivers matrix ran in full on production on 2026-12-20 (temper-platform run 5: 299
executions, 0 platform failures). Of its 138 cells, 76 matched the answer key, 31 differed and 31
stopped or crashed. Read cell by cell, most of the red is ours: the answer key, the scenarios, the
toolchains or the test environment. The grid should show only what the drivers do, so a reader can
believe every red cell.

This design fixes what is ours, keeps what the drivers really do as findings, and reruns the
matrix.

## Decisions (the owner, 2026-12-20)

1. **The answer key is server-side text.** The reference build reads every value as Trino's own
   text, so no driver's conversion is the yardstick. Today it is the Python client's, whose
   `datetime` keeps only microseconds.
2. **`trino-transaction` tests that a write inside a transaction is refused, the same way by every
   driver.** That is what users of these catalogs meet. Our `lake` catalog "only supports writes
   using autocommit".

## Evidence (run 5)

Every row is from production, and the crashes were reproduced locally with `tp reproduce`.

| # | What run 5 showed | Whose |
|---|---|---|
| 1 | `trino-transaction`: the Python reference stops at step 4, `NOT_IN_TRANSACTION`. `START TRANSACTION` sent as SQL opens nothing: Trino needs the client to carry the transaction ID. So the INSERT runs outside it. JDBC and ODBC stop at "Catalog only supports writes using autocommit: lake". | Ours: the scenario |
| 2 | `trino-timestamp-precision`: the Python reference stops at step 1, "date value out of range". Rounding `9999-12-31 23:59:59.999999999` to microseconds overflows into year 10000. In `trino-type-lattice` the reference renders TIME(12) `23:59:59.999999999999` as `00:00:00`, and errors on `REAL`. Go and JDBC read as different while being more exact. | Ours: the answer key |
| 3 | Node renders `varbinary` as base64 (`3q2+7w==`), against the client protocol's lowercase hex. | Ours: a toolchain |
| 4 | `trino-errors` on ODBC differs only on the error code: ODBC exposes SQLSTATE, not Trino's error code. ADBC and Node return no row count for `INSERT … SELECT`, which reads as a difference. | Ours: comparison rules |
| 5 | Five cells "crashed: client wrote no results". The toolchain writes `out.json` once, at the end, so a native crash loses every step's result and hides which step crashed. | Ours: the toolchains |
| 6 | ODBC exits 139 (a segmentation fault) 2 to 3 s into `trino-type-lattice` and `trino-binds` on SEP. Starburst ships the driver for `linux/amd64` only, and it runs emulated on the arm64 worker. | Unknown until run natively |
| 7 | `trino-cancel`: the Python reference crashed on SEP with `ABANDONED_QUERY`. Node stopped with "abandoned by the client". The `trino-type-lattice` reference on SEP stopped with an abandoned query too. | Ours, likely: the cancel step stops reading while it waits |
| 8 | ADBC stops at `trino-type-lattice` step 16: "Nanosecond resolution temporal type 86399999999999 is not safely convertible". | The driver stack: `adbc_driver_manager`'s DB-API `fetchall` |
| 9 | On `trino-484`, table-loading scenarios are slow: `trino-count`'s reference build took 26 min, against 24 s on SEP. | Ours: the scenario's catalog or size |
| 10 | ODBC on `trino-484` stops at step 1 of 10 scenarios: "mismatched input '{'". Our client sends plain `SELECT version()`. The driver rewrites it, and SEP accepts the rewrite. | The driver, by default: see fix 10 |

## The fixes

### 1. `trino-transaction`: a write inside a transaction is refused

- A new client action, `begin`, opens a transaction through the driver's own API: autocommit off,
  or the driver's explicit transaction call. It never sends `START TRANSACTION` as SQL. `rollback`
  becomes the driver's rollback call.
- The scenario: create the table (autocommit), `begin`, INSERT, `rollback`, then count. The INSERT
  is expected to fail with Trino's refusal ("Catalog only supports writes using autocommit"), and
  the count is expected to be 0.
- A driver with no transaction API (the Node client) records the `begin` step as unsupported, with
  its own message. That is a capability finding, not a failure of the scenario.
- The comparison checks that the INSERT failed and that the count is 0. It does not compare
  message text, which differs by driver.

### 2. The answer key is server-side text

- The reference build connects the Trino Python client with `legacy_primitive_types=True`. Values
  then arrive as the server sent them: the same query, in the same order, with no client
  conversion. A wrapper query with per-type casts would lose the inner `ORDER BY`, and rows compare
  in order.
- The Python toolchain normalizes the three raw forms that differ from the client protocol:
  `varbinary` arrives as base64 and becomes lowercase hex, a zoned timestamp's zone name becomes
  its ISO offset, and ROW, ARRAY and MAP become JSON text.
- Every column, the Python one included, compares with that text by the existing rules: numbers
  exactly, timestamps as instants, JSON as parsed values. Fractions compare to 12 digits, the
  server's limit, and REAL columns compare as 32-bit floats. The Python client's rounding then
  counts against Python, not against the other five.
- The reference build still runs through the reference variant's toolchain (Python), so it needs
  no new image.

### 3. Node follows the client protocol

- `varbinary` renders as lowercase hex.
- The `trino-type-lattice` scenario, compared with the text answer key, is the shared fixture: it
  runs every type through every driver, so a toolchain that drifts from the protocol shows as a
  difference. A per-language unit fixture would test render functions on hand-made values, not the
  drivers.

### 4. Comparison rules fit what drivers expose

- An error's code is compared only when both sides expose one. SQLSTATE is compared when both have
  it. A driver that exposes neither compares on status alone.
- A row count a driver doesn't report (`None`) reads as "not reported", shown on the cell. It is
  not a difference.

### 5. Toolchains write each result as it finishes

- Each toolchain appends one action's result to `out.json` before starting the next. A crash then
  keeps the earlier steps and names the step that crashed.

### 6. ODBC segfaults: run natively before blaming the driver

- Rerun `trino-type-lattice` and `trino-binds` on ODBC on an amd64 machine. If they pass there, the
  odbc column stays on an amd64 worker, as the phased-cells design anticipated. If they crash there
  too, they are driver findings.

### 7. Cancel and abandoned queries: the worker stalled (found 2026-12-20)

- Not a cancel bug. Locally, the cancel step reads `cancelled` for Python, JDBC and Go on both
  servers, 3 runs in a row each, in about 2 s. The Python reference build cancels too.
- Run 5's abandoned queries follow stalls of the worker machine. Nothing ran from 16:13:39 to
  16:56:27 with work queued, and the next cell (Python's cancel on SEP) took 386 s, against 21 s for
  its second attempt. Node's two abandoned cancels took 418 s and 208 s. Trino abandons a query when
  its client stops polling for 5 minutes, and a paused Docker VM makes the server's clock jump on
  resume.
- The fix is a worker that doesn't stall: an always-on machine, or at least `caffeinate -dims` on a
  Mac kept on power. Node's "no query id to cancel" is the driver's (see findings).

### 8. ADBC Arrow conversion

- Not ours. The error comes from `adbc_driver_manager`'s DB-API `fetchall`, which converts Arrow
  values to Python: the path Python users call. It moves to the driver findings.

### 9. Slow loads on `trino-484`: the same stalls (found 2026-12-20)

- Not the scenario. Locally, `trino-count` takes 1.6 s on `trino-484` (the load 1.2 s), the same as
  on SEP, and run 5's other `trino-484` cells took about 30 s each with the servers' start.
- The 26 min and 12 min reference builds sit in the same stretch of the run as the stalls in fix 7.
  No change to the scenario or the catalog.

### 10. ODBC on open-source Trino (checked 2026-12-20)

- Not a setting. The driver posts each statement in a JSON envelope that only SEP accepts (see the
  driver findings). With `STARBURST_ODBC_OPTIONS='UseNativeQuery=1'` it fails the same way. The
  odbc column keeps the driver's defaults, and its `trino-484` cells read "Can't connect".
- `STARBURST_ODBC_OPTIONS` stays in the Python toolchain, empty by default, for checking a driver
  option by hand.
- Still open: the native check of fix 6 (ODBC's exit 139 on `trino-type-lattice` and `trino-binds`)
  needs an amd64 machine. Run `recipe/clients/try-toolchain.sh` there with the starburst-odbc image.

## Generic or Starburst-only

Most of these fixes live in the shared client framework (the toolchains, the client protocol and
`journeys/client/compare.py`), so they apply to every driver matrix built on it, snowflake-drivers
included.

- **Generic:** fixes 3, 4, 5 and 7. Fix 1's `begin` action is generic, and its expectation (the
  write is refused) is Trino's.
- **Generic mechanism, per-warehouse detail:** fix 2. A reference build asks its driver for the
  server's raw values (actions marked `as_text`), for any warehouse. How a driver delivers them is
  per warehouse: the Trino Python client's raw mode here, and the Snowflake connector's own when
  snowflake-drivers adopts it.
- **Starburst-only:** fixes 6, 9 and 10.

So once the generic fixes land, snowflake-drivers reruns too: its comparison rules change, and its
answer key changes once it has a cast table.

## Driver findings to keep

- **Starburst ODBC 3.2.6 can't run any query on open-source Trino 484.** It posts each statement
  wrapped in a JSON envelope (`{"query":"SELECT version()","preparedStatements":{}}`, read from
  Trino's `system.runtime.queries`). SEP accepts the envelope. Trino parses the whole body as SQL and
  fails at the `{`. `UseNativeQuery=1` changes nothing, so this isn't a query rewrite a setting turns
  off (checked 2026-12-20).
- **The ADBC Trino driver panics on extreme timestamps,** in Go at `adbc-drivers/trino`
  `trino.go:332` (`trinoTimestampInserter.AppendValue`), and takes the process down.
- **The Node client has no transactions and no bound parameters.** Unsupported. The Go client does
  open transactions through `database/sql` (`BeginTx`): run 5's "Client does not support
  transactions" came from sending `START TRANSACTION` as SQL, which the old scenario did.
- **ADBC from Python can't fetch some temporal values:** `adbc_driver_manager`'s DB-API `fetchall`
  stops with "Nanosecond resolution temporal type 86399999999999 is not safely convertible".
- **The Node client can't cancel a query that hasn't returned rows yet,** because trino-client names
  the query's ID only on a page with rows.
- **The Node client loses `BIGINT` precision** (`9223372036854775807` reads `9223372036854776000`)
  and rounds timestamps to milliseconds.
- **The Python client rounds TIME and TIMESTAMP values past 6 decimal places,** and wraps or
  overflows at the extremes.
- **To verify:** JDBC returns a zoned timestamp in UTC (`12:00Z`), not the session's time zone
  (`08:00-04:00`). It may be the JDBC toolchain's rendering.

## Non-goals

- Publishing the matrix. It stays private until we have read SEP's terms on publishing results.
- New scenarios or drivers.
- Moving the matrix to an amd64 worker, unless fix 6 shows it's needed.

## Rerun

- The answer key changes for every row with a query, so the whole matrix reruns once fixes 1 to 5,
  7 and 8 are in. With fix 9, it should take a few hours, not 7.
- Fixes 6 and 10 are checks first. They run as single cells with `tp reproduce` and change the
  matrix only if they say so.

## Left to the builder

- How each raw form normalizes in fix 2, checked against Trino 484 and SEP 482-e, including
  `TIME WITH TIME ZONE`, `IPADDRESS`, `UUID` and `JSON`.
- How a `ROW` compares when one side carries field names and the other doesn't. My call: compare
  the field values in order, and keep the names as evidence.
- Where the edge-value fixture for fix 3 lives, so all six toolchains' tests read one file.

## After runs 6 to 9 (2026-12-22)

Fix 2 was right, and half done: the platform still read the Python column as the answer key. Thirteen cells
read "same" that weren't. The platform's half is temper-platform's answer-key-build branch (volatile tables,
and a stop compared with the text answer key's own build). This repository's half:

- **An error must be the one the scenario means.** Fix 4 compared an error on status alone when the two sides
  exposed nothing comparable, so ODBC on `trino-484`, failing every statement at its JSON envelope, read
  "same" on `trino-errors`. Each expected-error step now names the server's own words for it (`error_says`:
  "mismatched input 'SELEC'", "does not exist", "Division by zero", "only supports writes using autocommit"),
  which every driver passes on. A driver's error must carry them, and so must the answer key's, or its build
  stops at that step.
- **A value cut to the driver's precision is the same, to that many digits.** Trino holds 12 fractional
  digits, and no driver's language does. In Trino's TIME(p) and TIMESTAMP(p) columns (where the answer key
  is the server's text; not Snowflake's, whose answer key is its connector's reading), a value cut (never
  rounded) to 9, 6 or 3 digits compares equal, with
  the note "to 9 digits" on its output, so Go's nanoseconds and pyodbc's microseconds read the same. Rounding
  stays a difference, and so does a cut to whole seconds: JDBC's `1970-01-01T00:00` for
  `1969-12-31 23:59:59.999999999999`, Python's `00:00:00` for TIME(12) `23:59:59.999999999999`, and Node's
  millisecond rounding.
