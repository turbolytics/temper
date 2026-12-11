# dbt on Snowflake Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The journeys runner runs a platform cell on Snowflake with dbt v1, dbt 2.0.18 and dbt 2.1.0b1, so the platform can run the dbt-on-Snowflake matrix.

**Architecture:** Snowflake becomes a fourth kind of place a run lives in `runner_io.LocalRunnerIO` (beside PostgreSQL, DuckDB and ClickHouse): a database per run, created and dropped through snowflake-connector-python, a dbt-snowflake profile that names its credentials by environment variable, and a table reader that resolves Snowflake's identifier case. The runner image gains dbt-snowflake for dbt v1, a dbt 2.0.18 environment, and dbt v2's Snowflake driver for 2.0.18 and 2.1.0b1. `cli_cell.subject_from` already passes a hosted component's `host_env` and `secret_env`, so it doesn't change.

**Tech Stack:** Python 3.12, pytest, snowflake-connector-python (brought by dbt-snowflake 1.12.6), Docker.

**Spec:** `docs/superpowers/specs/2026-12-11-dbt-on-snowflake-design.md`

## Global Constraints

- dbt v1: dbt-core 1.12.8 with dbt-snowflake 1.12.6. dbt v2: 2.0.18 in `/opt/dbt2018`, 2.1.0b1 in `/opt/dbt21`. `/opt/dbt2` stays 2.0.12 for the ClickHouse matrices.
- The account identifier comes from the subject's `host_env` (`SNOWFLAKE_ACCOUNT`) and the token from its `secret_env` (`SNOWFLAKE_PASSWORD`). Neither value is written to a profile, a spec, a log or the repository: profiles name them with `{{ env_var('…') }}`.
- `user`, `role` and `warehouse` come from the component's `connect` (`TEMPER_SVC`, `TEMPER_ROLE`, `TEMPER_WH` in the local platform; never committed).
- Each run and each reference build gets its own database, dropped after the run and after the cell.
- New behavior gets its feature in `journeys/dbt/temper/features.yml` first.
- Oracle tests run in the oracle container: `docker compose -f journeys/dbt/compose.yml run --rm --no-deps oracle pytest -q`. Main has 8 known failures there (scratchpad `oracle-main.log`): compare against them, don't add to them.

## Review Focus

1. dbt v1 names a relation `J_AB12.PUBLIC.CUSTOMERS` and dbt v2 may name it `"j_ab12"."public"."customers"`: both must be the same table, or every dbt v2 cell reads "different". Pinned in Task 3.
2. Elementary builds into `PUBLIC_ELEMENTARY`, beside `PUBLIC`: its tables must key as `public_elementary.<table>` on both sides. Pinned in Task 3.
3. A run that stops midway must still drop its database, and so must the reference build. Pinned in Task 4.
4. The account identifier or token must never reach a profile or a log. Pinned in Task 2 (profile) and covered for logs by the existing `_secrets`, which redacts `host_env` and `secret_env` values.
5. A Snowflake `NUMBER(38,0)` and a `NUMBER(10,2)` must not both read as one type, or a scale change slips through. Pinned in Task 3.

---

### Task 1: Declare the features

**Files:**
- Modify: `journeys/dbt/temper/features.yml`

- [ ] **Step 1: Add `subject.snowflake`** after `subject.clickhouse_dbt2`: "Snowflake through dbt v1 (dbt-core 1.12.8 + dbt-snowflake 1.12.6), dbt 2.0.18 and dbt 2.1.0b1, for the dbt-on-Snowflake matrix. The account identifier is read from the component's host_env and a programmatic access token from its secret_env, both by name, and never written to a profile, log or ledger. Each run and each reference build creates its own database and drops it after the run and the cell. Tables are read with snowflake-connector-python, identifiers matched without regard to case, and Snowflake's column types mapped to the comparison's."
- [ ] **Step 2: Extend `runner.dbt_by_version`'s description** to name the three dbt v2 environments: 2.0.12 (`/opt/dbt2`), 2.0.18 (`/opt/dbt2018`) and 2.1.0b1 (`/opt/dbt21`), each with the ClickHouse and Snowflake drivers it downloads.
- [ ] **Step 3: Commit** `journeys/dbt/temper/features.yml`: "journeys: declare the Snowflake subject and dbt 2.0.18".

### Task 2: A Snowflake run's profile and database

**Files:**
- Modify: `journeys/dbt/recipe/oracle/journeys/runner_io.py` (`profile_yaml`, a new `_sf_cp`, `_sf_conn`, `LocalRunnerIO._loc`, `_start`)
- Test: `journeys/dbt/recipe/oracle/tests/test_runner_io.py`

**Interfaces:**
- Produces: `_sf_cp(subj) -> dict` with keys `account`, `account_env`, `user`, `role`, `warehouse`, `password`, `password_env`; `_sf_conn(cp, database: Optional[str] = None)` returning a snowflake-connector connection; `_loc` returns `{"kind": "sf", "cp": cp, "database": run.upper(), "schema": "PUBLIC", "shared": False}` for `adapter == "dbt-snowflake"`.

- [ ] **Step 1: Write the failing tests**

```python
def test_snowflake_profile_names_the_account_and_token_by_environment_variable():
    import yaml
    from journeys.runner_io import profile_yaml
    p = yaml.safe_load(profile_yaml("jaffle_shop", "dbt-snowflake", threads=4, account="acme-x1",
                                    account_env="SNOWFLAKE_ACCOUNT", user="TEMPER_SVC", role="TEMPER_ROLE",
                                    warehouse="TEMPER_WH", password="tok", password_env="SNOWFLAKE_PASSWORD",
                                    database="J_1", schema="PUBLIC"))
    assert p["jaffle_shop"]["outputs"]["subject"] == {
        "type": "snowflake", "account": "{{ env_var('SNOWFLAKE_ACCOUNT') }}", "user": "TEMPER_SVC",
        "password": "{{ env_var('SNOWFLAKE_PASSWORD') }}", "role": "TEMPER_ROLE", "warehouse": "TEMPER_WH",
        "database": "J_1", "schema": "PUBLIC", "threads": 4}


def test_a_snowflake_subject_reads_its_account_and_token_from_the_environment(monkeypatch):
    from journeys.runner_io import _sf_cp
    from journeys.subjects import Subject
    monkeypatch.setenv("SNOWFLAKE_ACCOUNT", "acme-x1")
    monkeypatch.setenv("SNOWFLAKE_PASSWORD", "tok")
    s = Subject(id="sf", adapter="dbt-snowflake", label="sf",
                connect={"via": "hosted", "host_env": "SNOWFLAKE_ACCOUNT", "secret_env": "SNOWFLAKE_PASSWORD",
                         "user": "TEMPER_SVC", "role": "TEMPER_ROLE", "warehouse": "TEMPER_WH"})
    cp = _sf_cp(s)
    assert (cp["account"], cp["password"], cp["role"], cp["warehouse"]) == ("acme-x1", "tok", "TEMPER_ROLE", "TEMPER_WH")


def test_a_snowflake_run_creates_its_own_database_and_writes_a_profile(monkeypatch, tmp_path):
    # Fake _sf_conn: record SQL. _start(subject, "j_1") runs CREATE DATABASE "J_1" and writes
    # profiles.yml whose output has database J_1, schema PUBLIC and no account or token value.
    ...
```

The third test follows `test_a_hosted_database_per_run_is_dropped_after_the_run_and_the_cell`: monkeypatch `runner_io._sf_conn` with a fake whose `cursor().execute` records SQL, write a `dbt_project.yml` with `profile: p` into `tmp_path`, call `io._start(sf, "j_1")`, then assert the recorded SQL is `['CREATE DATABASE "J_1"']` and that `profiles.yml` contains neither `acme-x1` nor `tok`.

- [ ] **Step 2: Run them to see them fail**

Run: `docker compose -f journeys/dbt/compose.yml run --rm --no-deps oracle pytest -q tests/test_runner_io.py -k snowflake`
Expected: FAIL (`dbt-snowflake` falls through to the postgres profile; `_sf_cp` doesn't exist).

- [ ] **Step 3: Implement**

`profile_yaml`'s `dbt-snowflake` branch writes the eight keys in the test's order; `account` and `password` are `{{ env_var(name) }}` when their `*_env` is set, else the value. `_sf_cp` follows `_ch_cp`: `account` from `os.environ[host_env]`, `password` from `os.environ[secret_env]`. `_sf_conn` calls `snowflake.connector.connect(account=…, user=…, password=…, role=…, warehouse=…, database=…, login_timeout=60)`. `_start`'s `sf` branch runs `CREATE DATABASE "<RUN>"` (upper case) through `_sf_conn(cp)` and writes the profile with `database=<RUN>`, `schema="PUBLIC"`.

- [ ] **Step 4: Run them to see them pass**

Same command. Expected: the three pass.

- [ ] **Step 5: Commit** runner_io.py and the tests: "journeys runner: a Snowflake run's profile and database".

### Task 3: Reading Snowflake tables

**Files:**
- Modify: `journeys/dbt/recipe/oracle/journeys/runner_io.py` (`canonical_key`, `_record_built`, a new `sf_type`, `_table`)
- Test: `journeys/dbt/recipe/oracle/tests/test_runner_io.py`

**Interfaces:**
- Produces: `canonical_key(rel: str, target_schema: str, fold_case: bool = False) -> str`; `sf_type(type_name: str, scale: Optional[int]) -> str`.

- [ ] **Step 1: Write the failing tests**

```python
def test_snowflake_relations_name_the_same_table_in_any_case():
    from journeys.runner_io import canonical_key
    assert canonical_key("PUBLIC.CUSTOMERS", "PUBLIC", fold_case=True) == "public.customers"
    assert canonical_key("public.customers", "PUBLIC", fold_case=True) == "public.customers"
    assert canonical_key("PUBLIC_ELEMENTARY.DBT_MODELS", "PUBLIC", fold_case=True) == "public_elementary.dbt_models"


@pytest.mark.parametrize("name,scale,want", [
    ("FIXED", 0, "bigint"), ("FIXED", 2, "numeric"), ("REAL", None, "double precision"), ("TEXT", None, "text"),
    ("DATE", None, "date"), ("TIMESTAMP_NTZ", None, "timestamp"), ("TIMESTAMP_LTZ", None, "timestamptz"),
    ("TIMESTAMP_TZ", None, "timestamptz"), ("BOOLEAN", None, "boolean"), ("TIME", None, "time"),
    ("VARIANT", None, "variant")])
def test_snowflake_types_as_the_comparison_names_them(name, scale, want):
    from journeys.runner_io import sf_type
    assert sf_type(name, scale) == want
```

Also: `canonical_key` without `fold_case` keeps its current results (the existing `test_canonical_key_names_a_model_independent_of_its_run_schema` stays green).

- [ ] **Step 2: Run them to see them fail**

Run: `docker compose -f journeys/dbt/compose.yml run --rm --no-deps oracle pytest -q tests/test_runner_io.py -k "snowflake or canonical"`
Expected: FAIL (`fold_case` and `sf_type` don't exist).

- [ ] **Step 3: Implement**

`canonical_key` with `fold_case` lower-cases the relation and the target schema before mapping. `_record_built` passes `fold_case=True` when the run's `_loc` kind is `sf`. `sf_type` maps by `snowflake.connector.constants.FIELD_ID_TO_NAME` names, as the test lists; an unknown name returns `name.lower()`. `_table`'s `sf` branch: connect with `database=<RUN>`, look up the exact schema and table names in `INFORMATION_SCHEMA.TABLES` where `UPPER(TABLE_SCHEMA)` and `UPPER(TABLE_NAME)` match the relation's upper-cased parts, quote the exact names, `SELECT *`, and build `Table(columns, types, rows)` with `sf_type(FIELD_ID_TO_NAME[d.type_code], d.scale)` and `str(v)` values, as the pg branch does.

- [ ] **Step 4: Run them to see them pass**

Same command. Expected: PASS, and the existing canonical-key test still passes.

- [ ] **Step 5: Commit**: "journeys runner: read Snowflake tables in any identifier case".

### Task 4: Version and teardown

**Files:**
- Modify: `journeys/dbt/recipe/oracle/journeys/runner_io.py` (`_version`, `_drop_schemas`)
- Test: `journeys/dbt/recipe/oracle/tests/test_runner_io.py`

- [ ] **Step 1: Write the failing test** `test_a_snowflake_database_per_run_is_dropped_after_the_run_and_the_cell`: with `_sf_conn` faked as in Task 2 and `teardown={"drop_database": True}`, set `io._db, io._ref_db = "j_1", "ref_1"`, call `io.end_run(sf)` then `io.teardown()`, and assert the SQL is `['DROP DATABASE IF EXISTS "J_1"', 'DROP DATABASE IF EXISTS "REF_1"']`.
- [ ] **Step 2: Run it to see it fail.** Expected: FAIL (the sf kind falls through to the pg branch).
- [ ] **Step 3: Implement** `_drop_schemas`'s `sf` branch (`DROP DATABASE IF EXISTS "<RUN>"`), and `_version`'s: `"Snowflake " + SELECT CURRENT_VERSION()`.
- [ ] **Step 4: Run all of `tests/test_runner_io.py`.** Expected: every test passes.
- [ ] **Step 5: Commit**: "journeys runner: drop a Snowflake run's database; record Snowflake's version".

### Task 5: The runner image

**Files:**
- Modify: `journeys/dbt/recipe/runner/Dockerfile`

- [ ] **Step 1: Add** `pip install "dbt-snowflake==1.12.6"` beside the other dbt v1 adapters; a `/opt/dbt2018` environment with `dbt==2.0.18`; and, for `/opt/dbt2018` and `/opt/dbt21`, a `dbt debug` against a placeholder Snowflake profile with `XDG_CACHE_HOME=/opt/<env>-drivers`, then a `find … -name 'libadbc_driver_snowflake*'` check that fails the build when no driver was saved. `/opt/dbt2018` also saves the ClickHouse driver, as `/opt/dbt2` does.
- [ ] **Step 2: Build it.** Run: `docker build -t journeys-sf-runner:latest journeys/dbt/recipe/runner` (from `journeys/dbt`, as compose builds it). Expected: success; `docker run --rm journeys-sf-runner:latest sh -c '/opt/dbt2018/bin/dbt --version; ls /opt/dbt2018-drivers /opt/dbt21-drivers'` shows 2.0.18 and a Snowflake driver in each folder.
- [ ] **Step 3: Commit**: "journeys runner image: dbt-snowflake, dbt 2.0.18, dbt v2's Snowflake driver".

### Task 6: One live cell, then the PR

- [ ] **Step 1: Run one cell on Snowflake.** Write a spec for `upgrade-incremental` (bindings: dbt 2.0.18 with `bin` `{"1": "dbt", "2.0.18": "/opt/dbt2018/bin/dbt", "2.1": "/opt/dbt21/bin/dbt"}`, warehouse `snowflake` with `host_env` `SNOWFLAKE_ACCOUNT`, `secret_env` `["SNOWFLAKE_PASSWORD"]`, `fresh` `{"new_database": true}`, `teardown` `{"drop_database": true}`; reference bindings with dbt 1.12.8; settings `{"autofix": "true"}`). Run `oracle cell` in the image with `--env-file ~/.config/temper/snowflake.env`. Expected: a ledger row whose verdict is completed and every table equal, and no `J_`/`REF_` database left (`SHOW DATABASES LIKE 'J\\_%'` and `'REF\\_%'` return nothing).
- [ ] **Step 2: Check no credential leaked:** grep the logs and ledger for the account identifier and the token values (read from the env file in a script, never printed). Expected: none.
- [ ] **Step 3: Full checks.** Oracle tests compared with `oracle-main.log` (no new failures); `make check-matrix` exits 0.
- [ ] **Step 4: Push and open the PR** (HTTPS with the gh credential helper). Body: what changed, the live cell's result, and that no Snowflake result is published.

After the PR merges (operations, not code): add `"2.0.18": "/opt/dbt2018/bin/dbt"` to the dbt component's `bin` (without it a 2.0.18 cell falls back to `"2"`, dbt 2.0.12; the ledger's `dbt_version` shows which ran), create the `snowflake` component, a `2.0.18` dbt track and the `dbt-snowflake` matrix in the local platform (product dbt, variants dbt v1 reference, dbt 2.0.18 and dbt 2.1.0b1 with `autofix: true`, target snowflake, the five upgrade scenarios, K=2, not publishable); run it; write the private words and PDF.
