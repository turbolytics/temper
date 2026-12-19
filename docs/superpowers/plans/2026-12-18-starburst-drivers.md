# Starburst drivers matrix Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One matrix, `starburst-drivers`, on temper.turbolytics.io: six Trino drivers (columns) × eleven client scenarios (rows) on two targets (SEP 482-e LTS and Trino OSS 484 with federation sources), loaded with `tp import` and `tp matrix apply`, run by `tp worker`.

**Architecture:** temper gains Trino servers in `journeys/dbt/compose.yml` (SEP, a federated Trino, and their seeded sidecars), Trino connections in the existing client programs and in the oracle's client path, and a scenario file. temper-platform gains `tp import clients`, two subject mappings, per-target grid rows, and the matrix file. Nothing new in the executor: cells run as the Snowflake driver cells do.

**Tech Stack:** Python 3.12 (oracle, platform, Python/ADBC/ODBC clients), Go 1.25, Java 21, Node 22, Docker / buildx, Trino 484, Starburst Enterprise 482-e.

**Spec:** `docs/superpowers/specs/2026-12-18-starburst-matrix-design.md` (temper). Only grid 1 and the grid change are in scope; the release grids are not.

## Global Constraints

- Two repos: temper (`/Users/danielmican/code/github.com/turbolytics/temper`) and temper-platform (`/Users/danielmican/code/github.com/turbolytics/temper-platform`). Both are on `main`: start a branch `starburst-drivers` in each before the first commit.
- Everything must load and run on production through `tp import`, `tp matrix apply`, `tp run` and `tp worker`. Nothing runs only on a laptop. Speed doesn't matter; emulation is fine.
- Worker rules every service must meet: 2 CPUs, 4g, `no-new-privileges`, an `--internal` network, no mounted files; configured and seeded by its start command only; health checked by a command inside its own container.
- Every image pinned by digest (`@sha256:`), every downloaded file pinned by SHA-256, as the Snowflake clients are.
- Driver versions: `trino` 0.341.0 (PyPI), `io.trino:trino-jdbc` 484, `github.com/trinodb/trino-go-client` v1.6.0, `trino-client` 0.2.9 (npm), ADBC Trino driver 0.9.0 via `dbc` 0.3.1 with `adbc-driver-manager` 1.13.0, Starburst ODBC 3.2.6.286 through `pyodbc` 5.5.0.
- Server images: `starburstdata/starburst-enterprise:482-e.13`, `trinodb/trino:484` (already pinned in compose.yml), `postgres:17.12` (already pinned), `mcr.microsoft.com/mssql/server:2022` (amd64).
- No SEP cell uses the PostgreSQL or SQL Server connectors (their docs require a license). Federation runs on Trino OSS only.
- The runner image is built for amd64 (Starburst ODBC is amd64 only). An arm64 build must still succeed, without the ODBC column.
- Comparison is unchanged: `recipe/oracle/journeys/client/compare.py` and the protocol stay as they are.
- `publishable: false` on the matrix.

## Review Focus

1. **A driver that fails to connect reads `stopped`, not `crashed`.** ODBC refuses to connect without `autocommit=True`: a client must report the connect action as an error result, never exit without writing results. Pinned in Task 4.
2. **The cell and its reference share one SEP container.** Two clients in one execution must not see each other's tables: each `run_actions` call gets its own schema. Pinned in Task 2.
3. **SQL Server's seed finishes after its port opens.** Trino must not start until the seed is done, or the federated table is missing on a slow, emulated start. Pinned in Task 1.
4. **Existing matrices' grids don't change.** A matrix whose targets can all run every row renders exactly as before. Pinned in Task 9.
5. **The Python reference loses digits past microseconds.** Rendering a `timestamp(12)` must not crash any client; the difference shows as `different`. Pinned in Task 4.

---

## temper

### Task 1: Trino servers and their sidecars in compose.yml

**Files:**
- Modify: `journeys/dbt/compose.yml` (beside `trino_local`)
- Create: `journeys/dbt/subjects/starburst.local.yml`, `journeys/dbt/subjects/trino.federated.yml`
- Modify: `journeys/dbt/temper/features.yml` (declare `client.starburst_services` before the code)

**Interfaces:**
- Produces: Compose services `starburst_local` (port 8080, catalog `lake`), `trino_federated` (port 8080, catalogs `lake`, `pg`, `mssql`), `fed_pg`, `fed_mssql`; both servers depend on the existing `trino_catalog`. Subjects `starburst.local` and `trino.federated` with `adapter: dbt-trino`, `connect: {via: compose, service: <service>, port: 8080, user: temper, catalog: lake}`, `fresh: {new_schema: true}`.

- [ ] **Step 1:** Declare `client.starburst_services` in `features.yml`: SEP 482-e and Trino 484 on Iceberg (JDBC catalog in `trino_catalog`); Trino 484 also has `pg` (PostgreSQL 17.12) and `mssql` (SQL Server 2022) catalogs seeded with the federated-types tables; every service is configured and seeded by its start command, with no mounted file.
- [ ] **Step 2:** Pin the new images. Run `docker buildx imagetools inspect starburstdata/starburst-enterprise:482-e.13` and `docker buildx imagetools inspect mcr.microsoft.com/mssql/server:2022-latest`, and use the index digests.
- [ ] **Step 3:** Add `starburst_local`. Use the same `lake.properties` as `trino_local`, written to `/etc/starburst/catalog/` by its start command, then `exec /usr/lib/starburst/bin/run-starburst`. Health check (bash builtins only, as checked 2026-12-18):
  `bash -c 'exec 3<>/dev/tcp/localhost/8080; printf "GET /v1/info HTTP/1.0\r\n\r\n" >&3; r=$(cat <&3); [[ $r == *"\"starting\":false"* ]]'`
- [ ] **Step 4:** Add `fed_pg`: `postgres:17.12`, `POSTGRES_DB=src`, seeded through `/docker-entrypoint-initdb.d` by its start command (as `trino_catalog` is). One table `public.fed_types` with `id int`, `n numeric` (no precision), `j jsonb`, `u uuid`, `ts timestamptz`, `t text`; three rows, one all NULL but `id`.
- [ ] **Step 5:** Add `fed_mssql`: `ACCEPT_EULA=Y`, `MSSQL_SA_PASSWORD` a fixed throwaway value (a sidecar on an internal network). Its start command writes the seed SQL, runs `(until sqlcmd ... -Q "SELECT 1"; do sleep 2; done; sqlcmd ... -i seed.sql && touch /tmp/seeded) &`, then `exec /opt/mssql/bin/sqlservr`. The seed creates database `src` with `dbo.fed_types`: `id int`, `d datetime2(7)`, `m money`, `g uniqueidentifier`, `s nvarchar(50)`, `x decimal(38,10)`; three rows, one all NULL but `id`. Health check: `test -f /tmp/seeded`, with `retries` high enough for an emulated start (at least 120 at 2s).
- [ ] **Step 6:** Add `trino_federated`: `trinodb/trino:484` (same digest as `trino_local`). Its start command writes `lake.properties` (as `trino_local`), `pg.properties` (`connector.name=postgresql`, `connection-url=jdbc:postgresql://fed_pg:5432/src`) and `mssql.properties` (`connector.name=sqlserver`, `connection-url=jdbc:sqlserver://fed_mssql:1433;databaseName=src;encrypt=false`). `depends_on` (healthy): `trino_catalog`, `fed_pg`, `fed_mssql`. Health check as `trino_local`'s.
- [ ] **Step 7:** Write the two subject files, as `trino.local.yml` is, each with a comment saying what it runs.
- [ ] **Step 8:** Verify under the worker's limits:
  Run: `docker compose -f journeys/dbt/compose.yml up -d starburst_local trino_federated && docker compose -f journeys/dbt/compose.yml ps`
  Expected: both servers `healthy`. Then `docker compose exec trino_federated trino --execute "SELECT count(*) FROM mssql.dbo.fed_types"` → `3`, and the same for `pg.public.fed_types`. Tear down with `down -v`.
- [ ] **Step 9:** Commit: `git commit -m "dbt journeys: SEP 482-e and a federated Trino 484, with seeded PostgreSQL and SQL Server sidecars"`

### Task 2: The oracle's client path runs against Trino

**Files:**
- Modify: `journeys/dbt/recipe/oracle/journeys/client/run.py`
- Test: `journeys/dbt/recipe/oracle/tests/test_client_run.py`

**Interfaces:**
- Consumes: `runner_io._trino_cp(subject)`, `runner_io._trino_conn(cp)`.
- Produces: `session_env(subject: Subject) -> ContextManager[Dict[str, str]]`, which yields the client's environment and drops what it created on exit. For `adapter == "dbt-trino"` it yields `TRINO_HOST`, `TRINO_PORT`, `TRINO_USER`, `TRINO_CATALOG`, `TRINO_SCHEMA`; otherwise it yields today's Snowflake variables. `run_actions` uses it in place of the Snowflake-only setup. Clients read only these variables.

- [ ] **Step 1: Write the failing tests**

```python
def test_trino_session_creates_its_own_schema_and_drops_it(fake_trino):
    subject = trino_subject(service="starburst_local")
    with session_env(subject) as env:
        assert env["TRINO_HOST"] == "starburst_local" and env["TRINO_CATALOG"] == "lake"
        assert re.fullmatch(r"j_[0-9a-f]{8}", env["TRINO_SCHEMA"])
        assert fake_trino.executed[0] == f'CREATE SCHEMA lake."{env["TRINO_SCHEMA"]}"'
    assert any(s.startswith(f'DROP SCHEMA lake."{env["TRINO_SCHEMA"]}"') for s in fake_trino.executed)

def test_two_sessions_in_one_execution_get_different_schemas(fake_trino):
    with session_env(trino_subject()) as a, session_env(trino_subject()) as b:
        assert a["TRINO_SCHEMA"] != b["TRINO_SCHEMA"]

def test_a_failed_drop_never_replaces_the_runs_outcome(fake_trino):
    fake_trino.fail_on("DROP")
    with session_env(trino_subject()) as env:
        pass  # no exception escapes
```

`fake_trino` patches `runner_io._trino_conn` the way the existing tests patch `_sf_conn`.

- [ ] **Step 2:** Run `cd journeys/dbt/recipe/oracle && python -m pytest tests/test_client_run.py -v`. Expected: FAIL, `session_env` not defined.
- [ ] **Step 3:** Implement `session_env`. Before dropping the schema, drop the tables in it, since the Iceberg JDBC catalog may refuse `DROP SCHEMA ... CASCADE`. Keep the Snowflake branch's behaviour byte for byte. The existing Snowflake tests must pass unchanged.
- [ ] **Step 4:** Run the whole oracle suite: `python -m pytest tests -q`. Expected: all pass.
- [ ] **Step 5:** Commit: `git commit -m "oracle: client cells run against Trino, each run in its own schema"`

### Task 3: The scenario file

**Files:**
- Create: `journeys/dbt/recipe/clients/scenarios/starburst-drivers.yml`
- Test: `journeys/dbt/recipe/oracle/tests/test_client_scenarios.py`

**Interfaces:**
- Produces: the same format as `snowflake-drivers.yml`, plus two top-level additions that Task 8 reads.
  - `drivers:` a list of `{slug, name, version, bin}`:
    - `trino-python` → `/clients/bin/trino-python`
    - `trino-jdbc` → `/clients/bin/trino-jdbc`
    - `trino-go` → `/clients/bin/trino-go`
    - `trino-node` → `/clients/bin/trino-node`
    - `trino-adbc` → `/clients/bin/trino-adbc`
    - `starburst-odbc` → `/clients/bin/starburst-odbc`

    Each `bin` maps the version (Global Constraints) to the path.
  - `warehouse:` on a scenario, an optional component pattern. Only `federated-types` sets it, to `trino-federated`.
  - Scenario ids, in this order: `connect`, `count`, `type-lattice`, `binds`, `errors`, `large-result`, `cancel`, `concurrency`, `transaction`, `session-settings`, `federated-types`.

- [ ] **Step 1: Write the failing test.** `test_starburst_scenarios_load_and_attribute_every_step` loads the file the same way the Snowflake file is tested. It asserts the 11 ids in order, that every step has `quote`, `source` (a trino.io or docs.starburst.io URL) and `read`, that every `cmd` is a valid client action, and that only `federated-types` sets `warehouse`.
- [ ] **Step 2:** Run it. Expected: FAIL, file missing.
- [ ] **Step 3:** Write the file. Port the Snowflake scenarios' structure to Trino SQL per the spec's row list. `type-lattice` has one query per type, with the edge values the spec lists. `timestamp(p)` covers p = 0, 3, 6, 9 and 12. `transaction` is START TRANSACTION, INSERT, ROLLBACK, then a count. `errors` steps carry `expect: error`. `cancel` uses `cancel_after_s: 2`.
- [ ] **Step 4:** Run the test. Expected: PASS.
- [ ] **Step 5:** Commit: `git commit -m "clients: the Starburst driver scenarios"`

### Task 4: Python, ADBC and ODBC Trino clients

**Files:**
- Modify: `journeys/dbt/recipe/clients/python/client.py`, `journeys/dbt/recipe/clients/python/render.py`
- Test: `journeys/dbt/recipe/oracle/tests/test_client_render.py`

**Interfaces:**
- Consumes: the environment from Task 2.
- Produces:
  - `--driver trino` reports version `trino 0.341.0`
  - `--driver adbc-trino` reports `adbc-driver-trino 0.9.0`
  - `--driver odbc-starburst` reports `starburst-odbc 3.2.6.286`

  Same CLI and protocol otherwise.

- [ ] **Step 1: Write the failing tests.** Render tests for Trino values:
  - `timestamp(12)` `'2024-01-01 12:34:56.123456789012'` keeps all its digits when the driver gives a string.
  - A Python `datetime` renders to microseconds without raising.
  - `map(varchar, integer)` renders as canonical JSON with sorted keys.
  - `row(a integer, b varchar)` renders as a JSON object.
  - `uuid` and `ipaddress` render as their text.
  - A `Decimal` with 38 digits renders exactly.

  Add a connect test, `test_odbc_connect_error_is_a_result_not_an_exit`: a connect that raises must produce an error result for the connect action, and the client must exit 0.
- [ ] **Step 2:** Run `python -m pytest tests/test_client_render.py -v`. Expected: the new tests FAIL.
- [ ] **Step 3:** Implement the three drivers' `connect`:
  - `trino.dbapi.connect`, with no `legacy_primitive_types`, as a user would.
  - `adbc_driver_manager.dbapi.connect(driver="trino", db_kwargs={"uri": "trino://<user>@<host>:<port>/<catalog>/<schema>?SSL=false"})`.
  - `pyodbc.connect(..., autocommit=True)` with `Driver={Starburst ODBC Driver 64-bit};SSL=0;AuthenticationType=None;UID=...`.

  Extend `render` for the types above, plus their `driver_version` strings.
- [ ] **Step 4:** Run the tests. Expected: PASS. The existing Snowflake render tests pass unchanged.
- [ ] **Step 5:** Commit: `git commit -m "clients: Python, ADBC and ODBC reach Trino"`

### Task 5: JDBC, Go and Node Trino clients

**Files:**
- Modify: `journeys/dbt/recipe/clients/jdbc/Client.java`, `journeys/dbt/recipe/clients/go/main.go`, `go.mod`, `go.sum`, `journeys/dbt/recipe/clients/nodejs/client.js`, `package.json`, `package-lock.json`

**Interfaces:**
- Consumes: the Task 2 environment.
- Produces: each client accepts `--driver trino` and reports its version:
  - JDBC: `trino-jdbc 484`, connecting to `jdbc:trino://<host>:<port>/<catalog>/<schema>?user=<user>`.
  - Go: `trino-go-client v1.6.0`, with DSN `http://<user>@<host>:<port>?catalog=<c>&schema=<s>`.
  - Node: `trino-client 0.2.9`.

  The Snowflake behaviour is unchanged when `--driver` is absent.

- [ ] **Step 1:** Add the dependencies.
  - Go: `go get github.com/trinodb/trino-go-client@v1.6.0`.
  - Node: `npm install trino-client@0.2.9 --save-exact`.
  - JDBC: the jar comes from Maven in Task 6.
- [ ] **Step 2:** Implement `--driver trino` in each client. Cancel and concurrency use each driver's own API. A connect failure is an error result, never a missing results file.
- [ ] **Step 3:** Verify each client against a local SEP. Start `starburst_local` (Task 1), then run each client from a build of its stage. Use `count.json` and `type-lattice.json`, the actions the oracle writes for those two scenarios. Run on the compose network with the Task 2 variables set and a schema created by hand.
  Expected: `results.json` with `status: ok` for every action of `count`, and one result per `type-lattice` action.
- [ ] **Step 4:** Commit: `git commit -m "clients: JDBC, Go and Node reach Trino"`

### Task 6: The runner image carries the Trino clients

**Files:**
- Modify: `journeys/dbt/recipe/runner/Dockerfile`
- Modify: `journeys/dbt/temper/features.yml` (declare `client.starburst_drivers`, worded like `client.snowflake_drivers`)

**Interfaces:**
- Produces: `/clients/bin/{trino-python,trino-jdbc,trino-go,trino-node,trino-adbc,starburst-odbc}`, the paths Task 3's `drivers:` names.

- [ ] **Step 1:** Declare `client.starburst_drivers` in `features.yml`, with the versions from Global Constraints.
- [ ] **Step 2:** Make the image changes.
  - **JDBC:** in the `client-jdbc` stage, download `io/trino/trino-jdbc/484/trino-jdbc-484.jar` from Maven Central, pinned by its SHA-256.
  - **Python, ADBC and ODBC:** put `trino==0.341.0`, `pyodbc==5.5.0`, `adbc-driver-manager==1.13.0`, `pyarrow` and `dbc==0.3.1` in their own venv at `/clients/trino-python/.venv`, so they never meet dbt-trino's pins. Run `dbc install trino` at build into a system path the read-only runner can load from.
  - **Starburst ODBC:** on amd64, install the `.deb` from `starburstdata-downloads-v2.s3.us-east-2.amazonaws.com/odbc/v3/2026/3.2.6.286/linux/amd64/starburst-odbc_3.2.6-286_amd64.deb`, pinned by SHA-256. Register it by appending `/opt/starburstdata/starburst-odbc/etc/odbcinst.ini.template` to `/etc/odbcinst.ini`. On arm64, skip it and print that Starburst ODBC is amd64 only.
  - **Wrappers:** add the six, and extend the build's `check` with each version. Check `starburst-odbc` only on amd64.
- [ ] **Step 3:** Build both architectures.
  Run: `docker buildx build --platform linux/amd64 -f journeys/dbt/recipe/runner/Dockerfile -t journeys-run-runner:latest --load .` (with the build contexts the Makefile passes), then the same with `linux/arm64` and a throwaway tag.
  Expected: both builds succeed; every `check` passes.
- [ ] **Step 4:** Commit: `git commit -m "runner: the Trino driver clients, amd64 with Starburst ODBC"`

## temper-platform

### Task 7: Subject mappings for the new servers

**Files:**
- Modify: `core/journey_files.py` (`SUBJECT_COMPONENT`)
- Test: `core/tests/integration/test_import.py`

**Interfaces:**
- Produces: components `starburst-enterprise` (from `starburst.local`) and `trino-federated` (from `trino.federated`), each with its Compose companions.

- [ ] **Step 1: Write the failing test.** `test_starburst_and_federated_trino_become_components` writes the two subject files and a compose.yml with their services into a temp journeys dir. It asserts that `dbt_catalog` yields:
  - `starburst-enterprise`, with one companion, `trino_catalog`
  - `trino-federated`, with the companions `trino_catalog`, `fed_pg` and `fed_mssql`, each image pinned by digest
- [ ] **Step 2:** Run `make test` (or the integration test alone). Expected: FAIL, "Subjects with no component mapping".
- [ ] **Step 3:** Add `"starburst.local": ("starburst-enterprise", "Starburst Enterprise")` and `"trino.federated": ("trino-federated", "Trino with federated sources")`.
- [ ] **Step 4:** Run the test. Expected: PASS.
- [ ] **Step 5:** Commit: `git commit -m "Import: SEP and a federated Trino as components"`

### Task 8: `tp import clients`

**Files:**
- Modify: `core/journey_files.py` (add `clients_catalog`), `tp/importers.py` (`READERS`), `tp/cli.py` (`_import_args`)
- Test: `core/tests/unit/test_import_helpers.py`

**Interfaces:**
- Consumes: Task 3's file format.
- Produces: `clients_catalog(path: str) -> Dict[str, list]`, in the shape `dbt_catalog` returns. Each entry in `drivers:` becomes a component `{slug, name, kind: "runner-tool", roles: ["driver"], connect: {"bin": {version: bin}}}`. Each scenario becomes one implementation `{slug: "client", runner: "client", roles: {"driver": "*", "warehouse": <warehouse or "*">}, steps, answer_key: "reference"}`. `tp import clients <file>` posts it through `apply_catalog`.

- [ ] **Step 1: Write the failing tests.**

```python
def test_clients_catalog_turns_drivers_into_runner_tools(tmp_path):
    cat = clients_catalog(write_scenarios(tmp_path, drivers=[TRINO_PY], scenarios=[CONNECT]))
    assert cat["components"] == [{"slug": "trino-python", "name": "trino (Python)", "kind": "runner-tool",
                                  "roles": ["driver"], "image_repository": "",
                                  "connect": {"bin": {"0.341.0": "/clients/bin/trino-python"}},
                                  "secret_env": [], "host_env": ""}]

def test_a_scenario_with_a_warehouse_runs_only_there(tmp_path):
    cat = clients_catalog(write_scenarios(tmp_path, scenarios=[CONNECT, FEDERATED]))
    roles = {s["slug"]: s["implementations"][0]["roles"] for s in cat["scenarios"]}
    assert roles == {"connect": {"driver": "*", "warehouse": "*"},
                     "federated-types": {"driver": "*", "warehouse": "trino-federated"}}

def test_a_step_the_client_runner_refuses_stops_the_import(tmp_path):
    with pytest.raises(ValueError, match="client"):
        clients_catalog(write_scenarios(tmp_path, scenarios=[step_with_cmd(["client", "drop", "x"])]))
```

- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement `clients_catalog`. Steps keep `cmd`, `phase`, `quote`, `source`, `read`, `sql`, `params`, `expect`, `compare`, `cancel_after_s` and `n`, and pass through `validate_steps("client", steps)`. Register `"clients"` in `READERS` and in the `kind` choices. Unlike the other two kinds, `clients` takes a file, not a directory.
- [ ] **Step 4:** Run `make test`. Expected: all pass.
- [ ] **Step 5:** Commit: `git commit -m "tp import clients: driver scenarios and driver components"`

### Task 9: A grid leaves out the rows its target can't run

**Files:**
- Modify: `core/grid.py` (`build_grid`, `matrix_grid`), and every reader of a grid's rows: `core/dashboard_data.py`, `core/dashboard.py`, `core/report_export.py`, `core/matrix_report.py`, `core/matrix_image.py`, `core/templates/app/matrix.html`
- Test: `core/tests/unit/test_grid.py`

**Interfaces:**
- Produces: `build_grid(columns, rows, targets, results, answer_key_target=None, reference_variant=None, runnable: Optional[Set[Tuple[str, str]]] = None) -> dict`. Each entry of `grids` gains `"rows"`, the scenarios of `rows` (in order) for which `(scenario, target)` is in `runnable`, or all of them when `runnable` is None. Its `cells` follow those rows. The top-level `"rows"` stays the full list. `matrix_grid` builds `runnable` from `plan(matrix)`: every `(scenario, target)` with any cell not in `no_implementation` or `not_applicable`.

- [ ] **Step 1: Write the failing tests.**

```python
def test_a_grid_leaves_out_a_row_its_target_cant_run():
    g = build_grid(COLS, ["connect", "federated-types"], [T("sep-482"), T("trino-484")], {},
                   runnable={("connect", "sep-482"), ("connect", "trino-484"), ("federated-types", "trino-484")})
    sep, trino = g["grids"]
    assert sep["rows"] == ["connect"] and len(sep["cells"]) == 1
    assert trino["rows"] == ["connect", "federated-types"] and len(trino["cells"]) == 2

def test_without_runnable_every_grid_keeps_every_row():
    g = build_grid(COLS, ["a", "b"], [T("x")], {})
    assert g["grids"][0]["rows"] == ["a", "b"] == g["rows"]
```

- [ ] **Step 2:** Run `make test`. Expected: the new tests FAIL.
- [ ] **Step 3:** Implement it. Then switch every consumer that pairs the top-level `rows` with a grid's `cells` to that grid's own `rows`.
- [ ] **Step 4:** Run `make test`. Expected: all pass, including the dashboard, report and export tests, with their existing fixtures unchanged. That proves existing matrices render as before.
- [ ] **Step 5:** Commit: `git commit -m "Grid: a target's grid leaves out the rows it can't run"`

### Task 10: The matrix file

**Files:**
- Create: `matrices/starburst-drivers.yml`

**Interfaces:**
- Consumes: the component slugs from Tasks 7 and 8, and the image digests from Task 1.

- [ ] **Step 1:** Write the file in the format `tp matrix dump` writes (see `matrices/supabase-partners.yml`).
  - **Tracks:**
    - one per driver: track = version, no image
    - `starburst-enterprise` `482-e`, version `482-e.13`, its pinned image
    - `trino-federated` `484`, version `484`, the pinned `trinodb/trino:484`
  - **Product:** `{slug: starburst-drivers, name: Trino drivers, role: driver}`.
  - **Variants,** in this order: `python` (reference: true, trino-python), `jdbc`, `go`, `node`, `adbc`, `odbc`.
  - **Matrix:** `{slug: starburst-drivers, product: starburst-drivers, k: 2, schedule: '', publishable: false}`, with the 11 scenarios in Task 3's order.
  - **Targets,** both role `warehouse`, `answer_key: false`:
    - `sep-482`: `starburst-enterprise` `482-e`
    - `trino-484`: `trino-federated` `484`
- [ ] **Step 2:** Commit: `git commit -m "matrices: starburst-drivers"`

### Task 11: On production

No code. Each step's check is what production shows. Use an operator `TP_TOKEN`.

- [ ] **Step 1:** Open a PR in each repo and merge, temper first (the worker mounts `TEMPER_DIR`).
- [ ] **Step 2:** On the worker Mac, build the amd64 runner image (Task 6, Step 3) as the worker's `TEMPER_RUNNER_IMAGE`, and pull `starburstdata/starburst-enterprise:482-e.13` and `mcr.microsoft.com/mssql/server:2022` at their digests.
- [ ] **Step 3:** Load the catalog.
  Run: `tp import dbt ../temper/journeys/dbt` then `tp import clients ../temper/journeys/dbt/recipe/clients/scenarios/starburst-drivers.yml`.
  Expected: both print `Imported ...`, and `starburst-enterprise`, `trino-federated` and the six drivers exist in the catalog.
- [ ] **Step 4:** Run `tp matrix apply matrices/starburst-drivers.yml`, then `tp matrix dump turbolytics starburst-drivers | diff - matrices/starburst-drivers.yml`. Expected: no difference other than the header comment.
- [ ] **Step 5:** Reproduce one cell of each target before the full run, exactly as the worker runs it. `tp reproduce` takes matrix, scenario and variant; check `tp reproduce --help` for how it picks a target when a matrix has two, and pass the target if it asks:
  - `bin/tp reproduce turbolytics/starburst-drivers connect odbc`, on target `sep-482`
  - `bin/tp reproduce turbolytics/starburst-drivers federated-types jdbc`, on target `trino-484`

  Expected: each completes with a ledger. Neither reads `crashed`.
- [ ] **Step 6:** Run `tp run turbolytics/starburst-drivers` with `tp worker` running.
  Expected:
  - every cell measured, with no `no_result` left except the ones excluded by design
  - the SEP 482-e grid shows 10 rows and the Trino 484 grid 11
  - any `crashed` cell is a driver crash with its stderr in the evidence, not an infrastructure failure
- [ ] **Step 7:** Look at the grid on the dashboard, and list each `different` and `stopped` cell with its cause (a driver, Trino, or a language limit) for the report's findings.
