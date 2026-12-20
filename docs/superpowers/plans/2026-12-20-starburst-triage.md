# Starburst Triage Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix what is ours in the Starburst drivers matrix (answer key, transaction scenario, comparison rules, toolchains), so a rerun's red cells show only what the drivers do.

**Architecture:** The reference build asks the Trino Python client for raw values (`legacy_primitive_types=True`): the server's own text, in the same query and order. The comparison learns the rules the run 5 evidence asks for. A new `begin`/`rollback` pair opens transactions through each driver's API. Toolchains write each result as it finishes, and judge keeps a crashed run's partial results. temper-platform only learns the two new action names.

**Tech Stack:** Python 3.12 (oracle, Python toolchain), Go 1.25, Java 21, Node 22, Docker / compose, Trino 484, Starburst Enterprise 482-e. temper-platform (Django) for one change.

**Spec:** `docs/superpowers/specs/2026-12-20-starburst-triage-design.md` (temper PR #150).

## Global Constraints

- The answer key is server-side text: values as the Trino server sends them, never a driver's conversion.
- `trino-transaction` tests that a write inside a transaction is refused, the same way by every driver, through each driver's own transaction API. Never `START TRANSACTION` as SQL.
- The client protocol (`docs/superpowers/plans/2026-12-12-snowflake-driver-parity.md`): values are JSON strings, bytes are lowercase hex, timestamps ISO 8601 with the offset when the value has one.
- Every toolchain image keeps its pins (bases, jars and the .deb by digest or SHA-256) and its build-time version check.
- Oracle tests run with: `docker compose -f journeys/dbt/compose.yml run --rm --no-deps oracle pytest -q <files>`, from the repository root. Baseline: 76 passed in `tests/test_client_compare.py tests/test_client_render.py tests/test_client_phases.py`.
- A change to behavior that `journeys/dbt/temper/features.yml` describes updates the description in the same commit.
- Google tech-writing style in every doc and comment: no semicolons.
- No production change (imports, matrix apply, runs) without the owner's go-ahead (Task 9).

## Review Focus

1. **NULL in raw mode.** A NULL from the server stays JSON `null`, never `"None"`. → Task 4, `test_server_text_keeps_null`.
2. **A zoned timestamp with a fixed offset, not a region.** `2024-07-01 08:00:00.000 +05:30` keeps `+05:30`. → Task 4, `test_server_text_fixed_offset`.
3. **A toolchain that crashes before writing anything** still reads "client wrote no results", as today. → Task 3, `test_a_crash_with_no_results_is_unchanged`.
4. **A reported row count that is wrong** (0 against the reference's 1,000) is still a difference. Only an unreported one (`None`) is equal. → Task 2, `test_rowcount_zero_still_differs`.
5. **A query that returns no rows in raw mode** compares equal with a driver's empty result. → Task 4, `test_raw_mode_empty_result_renders_empty`.

---

### Task 1: The spec and the feature declarations say what we build

The design written on 2026-12-20 predates three things the code showed: the Python client's raw mode, the fraction and REAL rules, and where the ADBC error comes from. This task records them before any code.

**Files:**
- Modify: `docs/superpowers/specs/2026-12-20-starburst-triage-design.md`
- Modify: `journeys/dbt/temper/features.yml` (`runner.client`), plus a new feature `client.reference_text`

- [ ] **Step 1: Edit the spec**
  - Fix 2: the reference build connects with `legacy_primitive_types=True`, so values arrive as the server sent them, in the same query and order. No per-type casts and no query wrapping, because a wrapper loses the inner `ORDER BY`. The Python toolchain normalizes three raw forms to the protocol: `varbinary` from base64 to hex, a zoned timestamp's zone name to its offset, and ROW, ARRAY and MAP to JSON. The per-warehouse part is the reference driver's raw mode. Snowflake's comes later.
  - Fix 3: the `trino-type-lattice` scenario against the text answer key is the shared fixture. A per-language unit fixture would test render functions on hand-made values, not the drivers.
  - Fix 8: the ADBC error comes from `adbc_driver_manager`'s DB-API `fetchall` (Arrow to Python), the path Python users call. Move it to "Driver findings to keep". Add "the Node client can't cancel a query that hasn't returned rows yet (no query ID)".
  - The comparison: fractions up to 12 digits, compared exactly. REAL columns compare as 32-bit floats.
- [ ] **Step 2: Edit `features.yml`**
  - `runner.client`: add "opens and rolls back a transaction through each driver's API (begin, rollback); compares an error's code only when both sides expose one, otherwise its SQLSTATE; a row count a driver doesn't report is not a difference; keeps a crashed run's partial results".
  - New `client.reference_text`: "A client scenario's reference build reads every value as the Trino server sent it (the Python client's raw mode), normalized to the client protocol, so no driver's conversion is the answer key." `requires: [runner.client]`.
- [ ] **Step 3: Commit**

```bash
git add docs/superpowers/specs/2026-12-20-starburst-triage-design.md journeys/dbt/temper/features.yml
git commit -m "docs: the triage design meets the code: raw values, 12-digit fractions, the ADBC finding"
```

### Task 2: Comparison rules fit what drivers expose

**Files:**
- Modify: `journeys/dbt/recipe/oracle/journeys/client/compare.py`
- Test: `journeys/dbt/recipe/oracle/tests/test_client_compare.py`

**Interfaces:**
- Produces: `same_value(a, b, as_double=False, wall_clock=False, as_real=False) -> bool`. `compare_action` passes `as_real=True` for a reference column whose type is `REAL`, and keeps `as_double` for the other float types.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("ref,got,equal", [
    ({"code": "1", "sqlstate": "42000"}, {"code": "", "sqlstate": "42000"}, True),    # ODBC: no Trino code
    ({"code": "1", "sqlstate": "42000"}, {"code": "", "sqlstate": "22012"}, False),   # SQLSTATE differs
    ({"code": "1", "sqlstate": ""}, {"code": "", "sqlstate": ""}, True),              # nothing to compare
    ({"code": "1", "sqlstate": ""}, {"code": "46", "sqlstate": ""}, False),           # both codes, unequal
])
def test_error_codes_compare_only_what_both_sides_expose(ref, got, equal):
    out = compare_action({"status": "error", "error": ref}, {"status": "error", "error": got})
    assert out["equal"] is equal

def test_an_unreported_rowcount_is_not_a_difference():
    ref, got = {"status": "ok", "rowcount": 1000}, {"status": "ok", "rowcount": None}
    assert compare_action(ref, got, sql="INSERT INTO t SELECT 1")["equal"] is True

def test_rowcount_zero_still_differs():
    ref, got = {"status": "ok", "rowcount": 1000}, {"status": "ok", "rowcount": 0}
    assert compare_action(ref, got, sql="INSERT INTO t SELECT 1")["equal"] is False

@pytest.mark.parametrize("a,b,equal", [
    ('[1, "x"]', '{"a": 1, "b": "x"}', True),     # a ROW with and without field names
    ('[1, "x"]', '{"a": 1, "b": "y"}', False),
    ("23:59:59.999999999999", "23:59:59.999999999", False),   # 12 digits against 9
    ("12:34:56.1234567890", "12:34:56.123456789", True),      # a trailing zero
    ("2024-03-10 02:30:00.123456789012", "2024-03-10T02:30:00.123456789012", True),
])
def test_rows_fractions_and_names(a, b, equal):
    assert same_value(a, b) is equal

def test_real_compares_as_a_32_bit_float():
    assert same_value("3.4028235E38", "3.4028234663852886e+38", as_real=True) is True
    assert same_value("3.4028235E38", "3.4028234663852886e+38", as_double=True) is False
```

- [ ] **Step 2: Run them to see them fail**

Run: `docker compose -f journeys/dbt/compose.yml run --rm --no-deps oracle pytest -q tests/test_client_compare.py`
Expected: the new tests fail, and the existing ones pass.

- [ ] **Step 3: Implement in `compare.py`**
  - `_same_error(ref, got) -> bool`: codes when both are non-empty (`_same_code`), else SQLSTATEs when both are non-empty, else True. `compare_action` uses it in place of the code-only check, with the difference naming what it compared.
  - Rowcount: skip the key when `got`'s value is `None`.
  - ROW: in the JSON branch of `same_value`, an object against an array compares the object's values in order with the array.
  - `_TIME` and `_FRACTION`: `\d{1,12}`, padded to 12 digits (picoseconds).
  - `as_real`: compare `struct.pack("f", float(x))` of both sides.
- [ ] **Step 4: Run them to see them pass**

Run: the Step 2 command, then all three baseline files.
Expected: all pass. The baseline count grows by the new tests.

- [ ] **Step 5: Commit**

```bash
git add journeys/dbt/recipe/oracle/journeys/client/compare.py journeys/dbt/recipe/oracle/tests/test_client_compare.py
git commit -m "client compare: error codes only when both expose one, unreported row counts, ROW names, 12-digit fractions, REAL"
```

### Task 3: Judge keeps a crashed run's partial results

**Files:**
- Modify: `journeys/dbt/recipe/oracle/journeys/client/phases.py` (`judge`, `_why_no_results`)
- Modify: `journeys/dbt/recipe/oracle/journeys/client/run.py` (`results_cell`, `reference_from_results`)
- Test: `journeys/dbt/recipe/oracle/tests/test_client_phases.py`

**Interfaces:**
- Produces: `results_cell(spec, actions, results, reference, subject=None, crash: Optional[str] = None)` and `reference_from_results(spec, actions, results, crash: Optional[str] = None)`. With `crash`, the first action without a result ends the run as `stopped at step N: <crash>`, and the cell's run has `crash_count=1`. The platform reads that as crashed at step N, with no platform change.

- [ ] **Step 1: Write the failing tests** (in the file's existing style for a judged phase)

```python
def test_a_crash_keeps_the_results_before_it(tmp_path):
    # run.json {"exit_code": 139}; toolchain-out.json holds results for actions 1 and 2 of 4
    cell = judge_with(tmp_path, run={"exit_code": 139}, results=FIRST_TWO, reference=REF_FOUR)
    assert cell["ending"] == "stopped at step 3: client exited 139"
    assert cell["crash_count"] == 1
    assert set(cell["outputs"]) >= {"a1", "a2"} and cell["outputs"]["a1"]["equal"] is True

def test_a_reference_crash_keeps_its_first_results(tmp_path):
    saved = judge_reference_with(tmp_path, run={"exit_code": 139}, results=FIRST_TWO)
    assert saved["ending"] == "stopped at step 3: client exited 139"
    assert set(saved["tables"]) == {"a1", "a2"}

def test_a_crash_with_no_results_is_unchanged(tmp_path):
    cell = judge_with(tmp_path, run={"exit_code": 139, "missing": True}, results=None, reference=REF_FOUR)
    assert cell["ending"] == "crashed: client wrote no results"
```

`judge_with` and `judge_reference_with` are small helpers in the test file: they write `prepare.json`, `run.json` and `private/toolchain-out.json`, call `judge`, and read the ledger or `reference.json.gz`.

- [ ] **Step 2: Run them to see them fail**

Run: `docker compose -f journeys/dbt/compose.yml run --rm --no-deps oracle pytest -q tests/test_client_phases.py`
Expected: the first two fail. The third passes, which pins today's behavior.

- [ ] **Step 3: Implement**
  - `judge`: when `run.json` has a non-zero `exit_code` and the results file exists (no `missing`, `not_regular` or `oversized`), read the partial results and pass `crash=f"client exited {code}"` to `results_cell` or `reference_from_results`. Timed-out runs keep today's path.
  - `results_cell` and `reference_from_results`: with `crash`, the first action without a result sets the ending and `crash_count=1`. Earlier actions compare, or are saved, as today.
- [ ] **Step 4: Run them to see them pass**

Run: the Step 2 command, then all three baseline files.
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add journeys/dbt/recipe/oracle/journeys/client/phases.py journeys/dbt/recipe/oracle/journeys/client/run.py journeys/dbt/recipe/oracle/tests/test_client_phases.py
git commit -m "client judge: a crashed run keeps the results it wrote and names the step it crashed at"
```

### Task 4: The reference build reads server-side text

**Files:**
- Modify: `journeys/dbt/recipe/oracle/journeys/client/run.py` (`actions_from`)
- Modify: `journeys/dbt/recipe/clients/python/render.py` (new `server_text`)
- Modify: `journeys/dbt/recipe/clients/python/client.py` (`connect_trino`, `fetch`, `main`)
- Test: `journeys/dbt/recipe/oracle/tests/test_client_run.py`, `journeys/dbt/recipe/oracle/tests/test_client_render.py`

**Interfaces:**
- Produces: each action gains `"as_text": true` when `spec.get("kind") == "reference"`, and `false` otherwise. `server_text(value, trino_type: str) -> Optional[str]` in `render.py`.
- Consumes: Task 2's ROW and fraction rules, which the raw forms rely on.

- [ ] **Step 1: Write the failing tests**

```python
# test_client_run.py
def test_a_reference_builds_actions_ask_for_text():
    assert all(a["as_text"] for a in actions_from({**SPEC, "kind": "reference"}))
    assert not any(a["as_text"] for a in actions_from(SPEC))

# test_client_render.py
@pytest.mark.parametrize("value,ty,text", [
    ("3q2+7w==", "varbinary", "deadbeef"),
    ("2024-07-01 08:00:00.000 America/New_York", "timestamp(3) with time zone", "2024-07-01T08:00:00.000-04:00"),
    ("2024-07-01 12:00:00.000000000000 UTC", "timestamp(12) with time zone", "2024-07-01T12:00:00.000000000000+00:00"),
    ("23:59:59.999999999999", "time(12)", "23:59:59.999999999999"),
    ("99999999999999999999999999999999999999", "decimal(38,0)", "99999999999999999999999999999999999999"),
    ([1, "x"], "row(a integer, b varchar)", '[1, "x"]'),
    ({"k": 1}, "map(varchar, integer)", '{"k": 1}'),
    (True, "boolean", "true"),
])
def test_server_text_normalizes_raw_values(value, ty, text):
    assert server_text(value, ty) == text

def test_server_text_keeps_null():
    assert server_text(None, "varchar") is None

def test_server_text_fixed_offset():
    assert server_text("2024-07-01 08:00:00.000 +05:30", "timestamp(3) with time zone") == "2024-07-01T08:00:00.000+05:30"

def test_raw_mode_empty_result_renders_empty():
    assert compare_action({"status": "ok", "columns": ["c"], "rows": []},
                          {"status": "ok", "columns": ["c"], "rows": []})["equal"] is True
```

- [ ] **Step 2: Run them to see them fail**

Run: `docker compose -f journeys/dbt/compose.yml run --rm --no-deps oracle pytest -q tests/test_client_run.py tests/test_client_render.py`
Expected: an ImportError for `server_text`, and a KeyError for `as_text`.

- [ ] **Step 3: Implement**
  - `actions_from`: add `"as_text"` as in Interfaces.
  - `server_text`: `varbinary` is base64, so decode it to lowercase hex. A `with time zone` value's trailing zone name or offset becomes its ISO offset for that instant, via `zoneinfo`. Keep the fractional digits exactly as sent, and put a `T` between date and time. Lists and dicts go to `json.dumps` with leaves by the same rule. Booleans are `"true"` or `"false"`. NULL is `None`. Everything else is `str(value)`.
  - `client.py`: for `driver == "trino"`, when any action has `as_text`, connect with `legacy_primitive_types=True`. `fetch` renders each value with `server_text(value, column_type)`, taking the column type from `cur.description`. Other drivers ignore `as_text`.
- [ ] **Step 4: Run them to see them pass**

Run: the Step 2 command, then all three baseline files.
Expected: all pass.

- [ ] **Step 5: Check it against a live server**

Run the trino-python toolchain image, built from this branch, against `starburst-local` with `trino-type-lattice`'s actions, each marked `as_text`. Use the Task 6 helper once it exists, or `docker run` with the in.json mounted.
Expected: TIME(12) row 2 reads `23:59:59.999999999999`, `varbinary` reads `deadbeef`, and `real` is `ok` (run 5's reference errored on it).

- [ ] **Step 6: Commit**

```bash
git add journeys/dbt/recipe/oracle/journeys/client/run.py journeys/dbt/recipe/clients/python/render.py journeys/dbt/recipe/clients/python/client.py journeys/dbt/recipe/oracle/tests/test_client_run.py journeys/dbt/recipe/oracle/tests/test_client_render.py
git commit -m "client reference: the reference build reads values as the Trino server sent them"
```

### Task 5: `trino-transaction` refuses a write inside a transaction

**Files:**
- Modify: `journeys/dbt/recipe/oracle/journeys/client/run.py` (`ACTIONS`)
- Modify: `journeys/dbt/recipe/clients/scenarios/starburst-drivers.yml` (`trino-transaction`)
- Modify: `journeys/dbt/recipe/clients/python/client.py` (`begin`, `rollback`)
- Test: `journeys/dbt/recipe/oracle/tests/test_starburst_scenarios.py`, `journeys/dbt/recipe/oracle/tests/test_client_run.py`

**Interfaces:**
- Produces: the protocol actions `begin` and `rollback` (no `sql`). In `client.py`: `begin(driver, conn) -> conn` and `rollback(driver, conn) -> conn`, which raise the driver's own error. `main` turns that error into the action's result.

- [ ] **Step 1: Write the failing tests**

```python
# test_starburst_scenarios.py
def test_the_transaction_scenario_uses_the_drivers_transactions():
    steps = scenario("trino-transaction")["steps"]
    assert [s["cmd"][1] for s in steps] == ["execute", "begin", "execute", "rollback", "query"]
    assert steps[2].get("expect") == "error"                     # the write inside the transaction is refused
    assert not any("START TRANSACTION" in (s.get("sql") or "").upper() for s in steps)

# test_client_run.py
def test_begin_and_rollback_are_client_actions():
    acts = actions_from({"implementation": {"steps": [
        {"cmd": ["client", "begin", "b"]}, {"cmd": ["client", "rollback", "r"]}]}})
    assert [a["action"] for a in acts] == ["begin", "rollback"]
```

- [ ] **Step 2: Run them to see them fail**

Run: `docker compose -f journeys/dbt/compose.yml run --rm --no-deps oracle pytest -q tests/test_starburst_scenarios.py tests/test_client_run.py`
Expected: both fail, with `begin` rejected as "not a client step".

- [ ] **Step 3: Implement**
  - `ACTIONS` adds `begin` and `rollback`.
  - The scenario: `create` (`CREATE TABLE x (id integer)`), `begin`, `insert` (`INSERT INTO x VALUES (1)`, `expect: error`), `rollback`, `count` (`SELECT count(*) FROM x`). Cite the Trino and driver docs read on the day for each step's `quote`, `source` and `read`.
  - `client.py`, per driver:
    - trino: reconnect with `isolation_level=IsolationLevel.READ_COMMITTED`, then `conn.rollback()` and reconnect in autocommit.
    - adbc-trino: reconnect with `autocommit=False`, then `conn.rollback()` and reconnect with `autocommit=True`.
    - odbc-starburst: set `conn.autocommit = False`, then `conn.rollback()` and `conn.autocommit = True`.
- [ ] **Step 4: Run them to see them pass**

Run: the Step 2 command, then all three baseline files.
Expected: all pass.

- [ ] **Step 5: Check the expectations against live servers**

Run the trino-python toolchain with the scenario's actions against `starburst-local` and `trino-federated`.
Expected: `insert` fails with Trino's "Catalog only supports writes using autocommit", and `count` returns `0`.
- If `rollback` itself fails after the refused write, the same way on both servers, set `rollback` to `expect: error`. The step's `quote` must say why.
- Rerun the tests.

- [ ] **Step 6: Commit**

```bash
git add journeys/dbt/recipe/oracle/journeys/client/run.py journeys/dbt/recipe/clients/scenarios/starburst-drivers.yml journeys/dbt/recipe/clients/python/client.py journeys/dbt/recipe/oracle/tests/test_starburst_scenarios.py journeys/dbt/recipe/oracle/tests/test_client_run.py
git commit -m "trino-transaction: a write inside a driver's transaction is refused"
```

### Task 6: Go, JDBC and Node toolchains: transactions, hex, results as they finish

**Files:**
- Create: `journeys/dbt/recipe/clients/try-toolchain.sh`, which runs one toolchain image against a compose service with an in.json and prints its out.json
- Modify: `journeys/dbt/recipe/clients/go/main.go`, `journeys/dbt/recipe/clients/jdbc/Client.java`, `journeys/dbt/recipe/clients/nodejs/trino.js`, `journeys/dbt/recipe/clients/nodejs/client.js`, `journeys/dbt/recipe/clients/python/client.py`, `journeys/dbt/recipe/clients/dotnet/Client.cs`

**Interfaces:**
- Consumes: Task 5's `begin` and `rollback` actions.
- Produces: every toolchain rewrites its whole results file after each action, by writing a temp file in the out folder and renaming it. Task 3 depends on this.

- [ ] **Step 1: Write `try-toolchain.sh <image> <service> <in.json>`.** It starts the compose service if it's down, creates a fresh schema in its `lake` catalog, runs the image with the TRINO_* environment and the in.json mounted (read-only root, user 65532, as the worker runs it), prints out.json, and drops the schema.
- [ ] **Step 2: Implement, per toolchain**
  - Go: a package-level `*sql.Tx`. `begin` is `db.Begin()`, and its error is the result. `execute` and `query` use the transaction when one is open. `rollback` is `tx.Rollback()`, which clears it.
  - JDBC: `begin` is `conn.setAutoCommit(false)`. `rollback` is `conn.rollback()`, then `conn.setAutoCommit(true)`.
  - Node (trino.js): `begin` and `rollback` fail with `trino-client has no transactions`. `fetch` renders a `varbinary` column's base64 as lowercase hex.
  - Results after every action: Go, JDBC, Node (both files), Python and .NET.
- [ ] **Step 3: Build every image**

Run: `PLATFORM=linux/arm64 REGISTRY=localhost:5000 journeys/dbt/recipe/clients/build-images.sh /dev/null` with pushing turned off. Alternatively, run `docker buildx build` for each Dockerfile, as the script does.
Expected: every build passes its version check.

- [ ] **Step 4: Check them live**

Run `try-toolchain.sh` for each of the five Trino images, with `trino-transaction`'s and `trino-type-lattice`'s actions, against `starburst-local`.
Expected:
- Go and Node: `begin` fails with their own message.
- JDBC: `insert` is refused with Trino's message, and `count` is 0.
- Node's `varbinary` reads `deadbeef`.
- Killing a toolchain mid-run (`docker kill`) leaves an out.json holding the actions finished before it.
- [ ] **Step 5: Commit**

```bash
git add journeys/dbt/recipe/clients
git commit -m "clients: transactions through each driver, Node binary as hex, results written as each action finishes"
```

### Task 7: The cancel step and the slow loads

Both start from evidence, so each is a debugging task with a fixed acceptance check, under superpowers:systematic-debugging.

**Files:** whatever the evidence leads to, most likely `journeys/dbt/recipe/clients/python/client.py` (cancel), `journeys/dbt/recipe/clients/scenarios/starburst-drivers.yml` (`trino-count`) or `journeys/dbt/compose.yml` (trino-federated's lake catalog).

- [ ] **Step 1: Cancel.** Reproduce the Python reference's `ABANDONED_QUERY` on `trino-cancel` against `starburst-local` with `try-toolchain.sh`. Read Trino's query state for the run's query (`system.runtime.queries`). Fix the cause. If the fix is in the Python toolchain, also check the JDBC and Go cancel paths for the same pattern.
  - Acceptance: `trino-cancel` reads `cancelled` for Python, JDBC and Go, on both servers, three runs in a row.
- [ ] **Step 2: Slow loads.** Time `trino-count`'s steps against `trino-federated` and `starburst-local`. Find which step and catalog costs the 26 minutes.
  - Acceptance: `trino-count`'s reference build on `trino-federated` finishes in under 2 minutes, with the scenario's meaning unchanged.
- [ ] **Step 3: Commit each fix separately,** each with its acceptance check in the message.

### Task 8: The two checks: native ODBC and ODBC's query rewrite

**Files:**
- Modify: `journeys/dbt/recipe/clients/python/client.py`: `STARBURST_ODBC_OPTIONS`, appended to the ODBC connection string. It's empty by default.

- [ ] **Step 1: Add `STARBURST_ODBC_OPTIONS`,** and rebuild the starburst-odbc image.
- [ ] **Step 2: The rewrite check.** Run `trino-connect` with `STARBURST_ODBC_OPTIONS='UseNativeQuery=1'`, or the option Starburst's ODBC documentation names for sending queries as written, against `trino-federated`.
  - Record the result in the spec's findings. If it connects, the finding reads "fails with default settings". The matrix keeps the default settings.
- [ ] **Step 3: The native check.** On an amd64 machine with Docker, run `try-toolchain.sh` for starburst-odbc with `trino-type-lattice` and `trino-binds` against `starburst-local`.
  - Record whether they still exit 139.
  - If they pass natively, the spec says the odbc column needs an amd64 worker.
  - This step needs an amd64 host, which this Mac isn't. Hand it to the owner if none is at hand.
- [ ] **Step 4: Commit** the option and the spec's updated findings.

### Task 9: temper-platform learns the new actions, then the rerun

**Files (temper-platform, its own branch and PR from main):**
- Modify: `core/runners.py:30` adds `"begin"` and `"rollback"` to the client runner's actions.
- Test: `core/tests/unit/test_runs.py` (a client step with `begin` and `rollback` validates).

- [ ] **Step 1: In temper-platform, TDD the change.** Add the test, watch it fail on "connect, query, execute, cancel, concurrent", add the two names, then run `make test`. Push and open a PR.
- [ ] **Step 2: After both PRs merge, the rollout.** It needs the owner's go-ahead, because it changes production.
  1. Run `build-images.sh <temper-platform>/matrices/starburst-drivers.yml`. It rebuilds and pushes the six toolchain images and re-pins their digests. Commit that matrix file in a temper-platform PR.
  2. Build and push the oracle image, and restart the worker with its new `TEMPER_ORACLE_IMAGE` digest.
  3. Run `tp import clients …/starburst-drivers.yml`, then `tp matrix apply matrices/starburst-drivers.yml`.
  4. Run `tp run turbolytics/starburst-drivers`.
  - Expected:
    - no row where the reference build stops;
    - `trino-transaction`: Python, JDBC, Go and ADBC refuse the write (Trino error code 25), and Node stops at `begin`;
    - no "client wrote no results" except on a crash before the first action.
