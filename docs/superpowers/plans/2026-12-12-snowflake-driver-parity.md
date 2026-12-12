# Snowflake Driver Parity Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The journeys runner runs a platform cell whose columns are Snowflake drivers and whose rows are client scenarios, and the platform accepts those scenarios.

**Architecture:** The oracle's `cell` and `reference` commands gain a `client` path beside the dbt path, chosen by the implementation's `runner`. The path writes the scenario's actions to a JSON file, runs one small client program per driver (all speaking one JSON protocol), compares each action's result with the Python connector's, and writes the existing ledger format. The platform's runner registry gains a `client` runner whose steps are a fixed set of actions.

**Tech Stack:** Python 3.12 (oracle, Python/ADBC/ODBC clients), Node.js 22, Go 1.24, Java 21, .NET 8, Docker multi-stage builds; temper-platform (Django) for the registry.

**Spec:** `docs/superpowers/specs/2026-12-12-snowflake-driver-parity-design.md`

## Global Constraints

- Drivers and versions: snowflake-connector-python 5.4.0 (reference), snowflake-jdbc 4.4.2, gosnowflake 2.4.1, snowflake-sdk 3.5.0, Snowflake.Data 6.6.0, Snowflake ODBC (current release, pinned in the Dockerfile) through pyodbc, adbc-driver-snowflake 1.11.0.
- Credentials reach clients by environment variable only: SNOWFLAKE_ACCOUNT (host_env) and SNOWFLAKE_PASSWORD (secret_env, a programmatic access token used as the password); SNOWFLAKE_USER, SNOWFLAKE_ROLE, SNOWFLAKE_WAREHOUSE from the component's connect; SNOWFLAKE_DATABASE set by the runner to the run's database. No client writes a credential to a file, log or result.
- Each run creates its own database (upper-case `J_<id>`) and drops it after the run, whatever happens.
- The ledger format, the reference snapshot format (`reference.json.gz` with `ending` and `tables`) and the Docker executor are unchanged.
- New behaviour gets its feature in `journeys/dbt/temper/features.yml` (temper) and `temper/features.yml` (temper-platform) before the code.
- Oracle tests run in the oracle container: `docker compose -f journeys/dbt/compose.yml run --rm --no-deps oracle pytest -q`; main has 8 known failures (scratchpad `oracle-main.log`), compare against them.

## The client protocol (every task uses this)

The runner writes `actions.json`; the client is run as `<client> <actions.json> <results.json>` and exits 0 when it wrote results, even if actions failed.

`actions.json`: `{"actions": [{"id": str, "action": str, "sql": str, "params": [str] | null, "cancel_after_s": number | null, "n": int | null}]}`

Actions, all on one connection except `concurrent`:
- `connect`: open the connection, run `SELECT CURRENT_VERSION()`, return its rows.
- `query`: run `sql`, bound to `params` (qmark `?`) when given; fetch every row.
- `execute`: run `sql` (DDL or DML), bound to `params` when given; return the row count.
- `cancel`: start `sql`, cancel it after `cancel_after_s` with the driver's cancel API, then run `SELECT 1` on the same connection.
- `concurrent`: run `sql` `n` times at once, on separate connections or the driver's pool.

`results.json`: `{"driver": "<name> <version>", "results": [{"id", "status": "ok"|"error"|"cancelled", "elapsed_ms": int, "error": {"code": str, "sqlstate": str, "message": str} | null, "columns": [str], "types": [str], "rows": [[str|null]], "rowcount": int | null, "after": [[str|null]] | null, "succeeded": int | null, "distinct": int | null}]}`

Value rendering, in every client: SQL NULL is JSON `null`; bytes are lowercase hex; booleans are `"true"`/`"false"`; dates, times and timestamps are ISO 8601, with the offset when the driver's value carries one; every other value is the language's default string conversion of exactly what the driver returned. Values are always JSON strings, never JSON numbers, so a driver's precision loss shows in its value, not in the encoding. `types` holds the driver's own type name per column (evidence only).

## Review Focus

1. A driver that returns NUMBER(38,0)'s maximum as a float (`1.2345678901234568e+37`) must compare as different from the exact integer, never "equal within tolerance". Pinned in Task 2.
2. The same instant rendered with different offsets (`...T02:30:00+00:00` vs `...T21:30:00-05:00`) is equal; a naive timestamp never equals one with an offset. Pinned in Task 2.
3. A client that crashes or writes no results file must make the cell crashed or stopped with the client's stderr as evidence, never "completed". Pinned in Task 3.
4. A client's error message can carry the account URL: results and logs are redacted, in any case, before the ledger. Pinned in Task 3.
5. The run's database is dropped when the client fails or times out. Pinned in Task 3.

---

### Task 1: Declare the features

**Files:**
- Modify: `journeys/dbt/temper/features.yml`

- [ ] **Step 1:** Add `runner.client`: "A platform cell whose implementation's runner is client runs a scenario's actions through one client program per driver, all speaking one JSON protocol, compares each action's status, values and error code with the reference driver's, and writes the same ledger and reference snapshot as a dbt cell. Elapsed times, session IDs and driver type names are kept as evidence, not compared."
- [ ] **Step 2:** Add `client.snowflake_drivers`: "The runner image holds clients for snowflake-connector-python 5.4.0, snowflake-jdbc 4.4.2, gosnowflake 2.4.1, snowflake-sdk 3.5.0, Snowflake.Data 6.6.0, the Snowflake ODBC driver through pyodbc, and adbc-driver-snowflake 1.11.0; the driver component's bin maps each version to its client. Credentials reach a client by environment variable only."
- [ ] **Step 3:** `cd journeys/dbt && go run ../../cmd/temper check` → ok. Commit "journeys: declare the client runner and the Snowflake driver clients".

### Task 2: Comparing client results

**Files:**
- Create: `journeys/dbt/recipe/oracle/journeys/client/__init__.py`, `journeys/dbt/recipe/oracle/journeys/client/compare.py`
- Test: `journeys/dbt/recipe/oracle/tests/test_client_compare.py`

**Interfaces:**
- Produces: `same_value(a: Optional[str], b: Optional[str]) -> bool`; `compare_action(ref: dict, got: dict) -> dict` returning `{"equal": bool, "difference": Optional[str], "rule": None}` (the ledger's outputs shape).

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("a,b,equal", [
    ("12345678901234567890123456789012345678", "12345678901234567890123456789012345678", True),
    ("12345678901234567890123456789012345678", "1.2345678901234568e+37", False),   # float precision loss
    ("10.50", "10.5", True), ("1E+2", "100", True),
    ("2024-03-10T02:30:00+00:00", "2024-03-09T21:30:00-05:00", True),           # same instant
    ("2024-03-10T02:30:00", "2024-03-10T02:30:00+00:00", False),                 # naive vs offset
    ("2024-03-10 02:30:00.123456", "2024-03-10T02:30:00.123456", True),
    ('{"a": 1, "b": [1, 2]}', '{"b":[1,2],"a":1}', True),                         # JSON text
    ("true", "true", True), ("deadbeef", "DEADBEEF", False), (None, None, True), (None, "", False),
])
def test_values_compare_by_meaning(a, b, equal):
    assert same_value(a, b) is equal

def test_an_action_differs_when_a_value_differs_and_names_it():
    ref = {"id": "types", "status": "ok", "columns": ["N"], "rows": [["12345678901234567890123456789012345678"]]}
    got = {**ref, "rows": [["1.2345678901234568e+37"]]}
    out = compare_action(ref, got)
    assert out["equal"] is False and "row 1, column N" in out["difference"]

def test_errors_match_by_code_not_message():
    ref = {"id": "e", "status": "error", "error": {"code": "001003", "sqlstate": "42000", "message": "a"}}
    assert compare_action(ref, {**ref, "error": {"code": "001003", "sqlstate": "42000", "message": "b"}})["equal"]
    assert not compare_action(ref, {**ref, "error": {"code": "002003", "sqlstate": "42S02", "message": "a"}})["equal"]

def test_concurrency_compares_counts_and_results_not_sessions():
    ref = {"id": "c", "status": "ok", "succeeded": 8, "distinct": 1, "rows": [["1"]]}
    assert compare_action(ref, {**ref, "elapsed_ms": 9})["equal"]
    assert not compare_action(ref, {**ref, "succeeded": 7})["equal"]

def test_cancel_compares_status_and_the_follow_up():
    ref = {"id": "x", "status": "cancelled", "after": [["1"]]}
    assert compare_action(ref, dict(ref))["equal"]
    assert not compare_action(ref, {**ref, "status": "ok"})["equal"]
    assert not compare_action(ref, {**ref, "after": None})["equal"]
```

- [ ] **Step 2:** Run `... oracle pytest -q tests/test_client_compare.py` → FAIL (module missing).
- [ ] **Step 3: Implement** `same_value` and `compare_action` in `compare.py`. `same_value` tries, in order: both NULL; exact `Decimal` comparison when both parse as decimals (a float rendering is a decimal too, so precision loss is unequal); instants when both parse with `datetime.fromisoformat` after replacing the first space with `T` (aware equals aware by instant; naive equals naive by value; mixed is unequal); parsed JSON when both are JSON objects or arrays; else exact text. `compare_action` compares `status`; then by status: error codes for errors; `after` for cancelled; for ok, `rowcount`, `succeeded`, `distinct` when present, then row count, column count and each value with `same_value`, naming the first difference as `row R, column NAME: <ref> vs <got>` (1-based). Nothing else (elapsed, types, driver) is compared.
- [ ] **Step 4:** Run the tests → PASS. Commit "journeys: compare client results by meaning".

### Task 3: The client path in the oracle

**Files:**
- Create: `journeys/dbt/recipe/oracle/journeys/client/run.py`
- Modify: `journeys/dbt/recipe/oracle/journeys/cli_cell.py`, `journeys/dbt/recipe/oracle/journeys/cli_reference.py`
- Test: `journeys/dbt/recipe/oracle/tests/test_client_run.py`

**Interfaces:**
- Consumes: `compare_action` (Task 2); `runner_io._sf_cp`, `runner_io._sf_conn`; `cli_run._secrets`; `run._redact`, `run.CellResult`, `run.RunResult`, `run.write_ledger`.
- Produces: `actions_from(spec: dict) -> list[dict]` (each step `{"cmd": ["client", <action>, <id>], "sql", "params"?, "cancel_after_s"?, "n"?}` becomes a protocol action); `client_for(bindings: list) -> tuple[str, Subject]` (the driver binding's `connect.bin` resolved by exact version, then major.minor, then major, as `subject_from` does; and the warehouse Subject); `run_actions(client: str, actions: list, subject: Subject, out: str, timeout: int) -> dict` (creates the run's database, runs the client, always drops the database, returns redacted results or raises `ClientFailed(stderr)`); `client_cell(spec, out, reference: Optional[dict]) -> CellResult`; `client_reference(spec, out) -> dict` (`{"ending", "tables": {action_id: result}}`).

- [ ] **Step 1: Write the failing tests** (the client is a fake script written into `tmp_path`; `_sf_conn` is faked as in `test_runner_io.py`):
  - `test_steps_become_protocol_actions`: a spec with steps `["client","connect","c"]` and `["client","query","q"]` with `sql` gives `[{"id":"c","action":"connect",...},{"id":"q","action":"query","sql":...}]`.
  - `test_a_driver_version_picks_its_client`: bin `{"5.4.0": "/clients/python-connector", "4": "/clients/jdbc"}`: version `5.4.0` → the python client, `4.4.2` → jdbc, `9` → `ValueError`.
  - `test_a_cell_matching_the_reference_completes_with_equal_outputs` and `test_a_value_that_differs_makes_the_cell_different`: ending `completed`, outputs keyed by action id with `equal` true / false.
  - `test_an_action_that_fails_where_the_reference_passed_stops_the_cell`: ending `stopped at step 2`.
  - `test_a_client_that_crashes_is_a_crash_with_its_stderr` (Review Focus 3): fake client exits 3 without results → `crash_count` 1, evidence holds its stderr, ending not `completed`.
  - `test_results_and_logs_never_carry_the_account_or_token` (Review Focus 4): fake client writes the account in upper case into an error message → the ledger has neither value.
  - `test_the_run_database_is_dropped_when_the_client_fails` (Review Focus 5): SQL recorded is `CREATE DATABASE "J_…"` then `DROP DATABASE IF EXISTS "J_…"` even after a crash.
  - `test_oracle_cell_and_reference_dispatch_on_the_runner`: a `client` spec through `cli_cell.main` / `cli_reference.main` writes a ledger / `reference.json.gz`; a `dbt` spec still takes the dbt path.
- [ ] **Step 2:** Run → FAIL (module missing).
- [ ] **Step 3: Implement** `run.py` and the dispatch: `cli_cell.main` and `cli_reference.main` call the client path first when `spec["implementation"].get("runner") == "client"`. The client runs with the environment the Global Constraints name, a timeout (`step_timeout`, default 1800 s), cwd a temporary folder; its stdout and stderr go to `logs/<driver>.<db>.log`, redacted. A cell runs once (the platform schedules repeats). The ending follows the protocol: the first action whose status differs from the reference's, where the reference was ok, stops the cell at that 1-based position; otherwise `completed`, and outputs decide same or different.
- [ ] **Step 4:** Run the oracle suite → the new tests pass, failures equal main's. Commit "journeys: a client path for oracle cell and reference".

### Task 4: The Python-based clients (connector, ADBC, ODBC)

**Files:**
- Create: `journeys/clients/python/client.py`, `journeys/clients/python/render.py`
- Test: `journeys/dbt/recipe/oracle/tests/test_client_render.py`

**Interfaces:**
- Produces: `render(value) -> Optional[str]` (the protocol's rendering rule, shared by all three Python-based clients); `client.py --driver connector|adbc|odbc <actions.json> <results.json>`.

- [ ] **Step 1: Write the failing tests** for `render`: `Decimal("10.50")` → `"10.50"`; `float("inf")` → `"inf"`; `b"\xde\xad"` → `"dead"`; `True` → `"true"`; `datetime(2024,3,10,2,30, tzinfo=timezone.utc)` → `"2024-03-10T02:30:00+00:00"`; naive datetime → no offset; `date(1,1,1)` → `"0001-01-01"`; `None` → `None`; `{"a": 1}` (a dict a driver may return for VARIANT) → its JSON text.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement `render`, and `client.py`: one harness over DB-API: `snowflake.connector.connect(...)`, `adbc_driver_snowflake.dbapi.connect(...)` with the same account, user, token, role, warehouse and database, and `pyodbc.connect` with a DSN-less string naming the Snowflake ODBC driver. `cancel` uses `cursor.cancel()` from a second thread (the connector's `abort_query` when the cursor lacks `cancel`); `concurrent` uses one connection per worker in a `ThreadPoolExecutor`. Error code comes from the driver's `errno` / `sqlstate` attributes; `driver` reports `<package> <version>` from `importlib.metadata`.
- [ ] **Step 4:** Run → PASS. Commit "clients: Python connector, ADBC and ODBC".

### Task 5: Node.js client

**Files:** Create `journeys/clients/nodejs/client.js`, `journeys/clients/nodejs/package.json` (`snowflake-sdk` pinned `3.5.0`, `package-lock.json` committed).

- [ ] **Step 1:** Implement the protocol with `snowflake.createConnection` (`authenticator: "PROGRAMMATIC_ACCESS_TOKEN"` if the driver needs it, else the token as password), `connection.execute({sqlText, binds, complete})`, `statement.cancel()` for `cancel`, `snowflake.createPool` for `concurrent`. Render with the protocol's rule; numbers go through `String(value)` exactly as the driver returned them.
- [ ] **Step 2:** `node --check client.js`; `node client.js --version` prints `snowflake-sdk 3.5.0`. Commit "clients: Node.js".

### Task 6: Go client

**Files:** Create `journeys/clients/go/main.go`, `go.mod` (`github.com/snowflakedb/gosnowflake/v2 v2.4.1`), `go.sum`.

- [ ] **Step 1:** Implement the protocol with `database/sql` and the gosnowflake DSN config (token as password). `cancel` uses `QueryContext` with a context cancelled after `cancel_after_s`; `concurrent` uses `db.SetMaxOpenConns(n)` and `n` goroutines. Error code and SQLSTATE come from `*gosnowflake.SnowflakeError`.
- [ ] **Step 2:** `go vet ./...`; `go build`; the binary's `--version` prints `gosnowflake 2.4.1`. Commit "clients: Go".

### Task 7: Java (JDBC) client

**Files:** Create `journeys/clients/jdbc/Client.java`.

- [ ] **Step 1:** Implement the protocol with `DriverManager.getConnection("jdbc:snowflake://<account>.snowflakecomputing.com/", props)`. `cancel` uses `Statement.cancel()` from a second thread; `concurrent` uses one connection per thread. Values: `ResultSet.getObject` then the rendering rule (`BigDecimal.toPlainString()` is not used: `toString()` of what the driver returned). Error code from `SQLException.getErrorCode()` and `getSQLState()`. JSON output with a minimal hand-written encoder (no extra dependency).
- [ ] **Step 2:** `javac -cp snowflake-jdbc-4.4.2.jar Client.java` compiles; `--version` prints `snowflake-jdbc 4.4.2`. Commit "clients: JDBC".

### Task 8: .NET client

**Files:** Create `journeys/clients/dotnet/Client.cs`, `Client.csproj` (`Snowflake.Data` `6.6.0`).

- [ ] **Step 1:** Implement the protocol with `SnowflakeDbConnection` and `ConnectionString` (token as password). `cancel` uses `ExecuteReaderAsync` with a `CancellationToken` cancelled after `cancel_after_s`; `concurrent` uses `n` connections and `Task.WhenAll`. Error code from `SnowflakeDbException.ErrorCode` and `SqlState`. `System.Text.Json` for output.
- [ ] **Step 2:** `dotnet build` succeeds; `--version` prints `Snowflake.Data 6.6.0`. Commit "clients: .NET".

### Task 9: The clients in the runner image

**Files:** Modify `journeys/dbt/recipe/runner/Dockerfile`.

- [ ] **Step 1:** Add build stages for Go (`go build`), Java (download `snowflake-jdbc-4.4.2.jar` from Maven Central, verify its SHA-256, `javac`) and .NET (`dotnet publish -c Release`); copy their outputs to `/clients/<name>`. In the final image add a JRE 21, the .NET 8 runtime, Node.js 22 with `npm ci` for the Node client, `snowflake-connector-python==5.4.0` (already present through dbt-snowflake: pin and check), `adbc-driver-snowflake==1.11.0`, `pyodbc`, unixODBC and the Snowflake ODBC driver (pinned release for the image's architecture, checksum verified). Add one wrapper per column under `/clients/bin/<name>` (`python-connector`, `adbc`, `odbc`, `nodejs`, `go`, `jdbc`, `dotnet`) that runs the client. Each wrapper's `--version` runs at build and must print the pinned version, or the build fails.
- [ ] **Step 2:** `docker build -q -f recipe/runner/Dockerfile -t journeys-sf-runner:latest .` (from `journeys/dbt`) succeeds; `docker run --rm --entrypoint sh journeys-sf-runner:latest -c 'for c in /clients/bin/*; do $c --version; done'` prints the seven pinned versions; dbt-core is still 1.12.8. Commit "runner image: Snowflake driver clients".

### Task 10: The scenarios

**Files:** Create `journeys/clients/scenarios/snowflake-drivers.yml`; Test: `journeys/dbt/recipe/oracle/tests/test_client_scenarios.py`.

- [ ] **Step 1: Write the failing test** `test_every_scenario_is_valid_protocol_with_attribution`: loading the file gives the ten scenarios in the spec's order (connect, count, types, binds, errors, large-result, cancel, concurrency, transaction, session-settings); every step's cmd is `["client", <action in the protocol>, <id>]`; every step has `quote`, `source` (a Snowflake driver documentation URL) and `read`; ids are unique within a scenario.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Write the file with the spec's ten scenarios. `count` creates and loads a 1,000-row table in the run's database; `types` is one `SELECT` with the spec's edge values (NUMBER(38,0) max `99999999999999999999999999999999999999`, NUMBER(38,37), `'inf'::FLOAT`, `'nan'::FLOAT`, DATE `0001-01-01` and `9999-12-31`, TIME, TIMESTAMP_NTZ/LTZ/TZ at `2024-03-10 02:30:00` America/New_York and `1969-12-31 23:59:59`, `TO_BINARY('deadbeef','HEX')`, `PARSE_JSON('{"a":[1,2]}')`, OBJECT, ARRAY, `'naïve 🧊'`, and a row of NULLs); `large-result` selects 200,000 generated rows with a checksum column; `cancel` runs `SELECT SYSTEM$WAIT(30)` with `cancel_after_s: 2`; `concurrency` runs `SELECT 1` with `n: 8`; `errors` holds three `query` actions (`SELEC 1`, a missing table, `SELECT 1/0`).
- [ ] **Step 4:** Run → PASS. Commit "clients: the ten Snowflake driver scenarios".

### Task 11: Live check, then the PR

- [ ] **Step 1:** For `connect`, `types`, `errors` and `cancel`, build a reference spec (python-connector) and a cell spec per column, as the dbt live check did, and run `oracle reference` then `oracle cell` in the image with `--env-file ~/.config/temper/snowflake.env`, under the platform's conditions (`--read-only`, tmpfs `/tmp`, `HOME=/tmp/home`). Expected: the reference completes; every column runs; each cell's outputs name any differing value; no `J_` database is left; a script finds neither the account identifier nor the token in any output file.
- [ ] **Step 2:** Oracle suite: the same failures as main; `make check-matrix` exits 0.
- [ ] **Step 3:** Push and open the temper PR. The body lists each column's first live results and states that no Snowflake result is published.

### Task 12: The platform's client runner (temper-platform)

**Files:** Modify `core/runners.py`, `temper/features.yml`; Test: `core/tests/unit/test_runners.py`.

- [ ] **Step 1:** Feature `platform.client_runner`: "An implementation whose runner is client may only run client actions: connect, query, execute, cancel and concurrent; anything else is refused when it's saved."
- [ ] **Step 2: Write the failing tests**: `validate_steps("client", [{"cmd": ["client", "query", "q"], "sql": "SELECT 1"}])` is `[]`; `["client", "shell", "x"]` and `["python", "x"]` each give one problem naming the allowed actions; the dbt runner's results are unchanged.
- [ ] **Step 3:** Add `"client": {"programs": {"client"}, "actions": {"connect", "query", "execute", "cancel", "concurrent"}, "reserved_flags": set()}` and check `cmd[1]` against `actions` for runners that declare them.
- [ ] **Step 4:** `make test` passes. Commit, push, open the PR.

After both PRs merge (operations, not code): create the driver components and pinned tracks, the `snowflake-drivers` product (python-connector the reference variant), the ten scenarios as implementations from `snowflake-drivers.yml`, and the matrix (target `snowflake`, K=2, not publishable); run it; write the private words and PDF.
