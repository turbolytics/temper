# dbt Feature-Compatibility Matrix Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A 77-cell matrix (11 rows × 7 warehouses, k = 2) of dbt 1.x's features, published as a private PDF (all 77 cells) and a public page (the 55 Docker cells) from one run.

**Architecture:** temper gains two warehouses (Trino, Spark), two oracle capabilities (parts that report separately, and a committed expected-rows answer key) and six feature-check dbt projects run as journeys. temper-platform gains an implementation-level answer key, part counts in the matrix report, and a public export that leaves out hosted columns. One platform matrix runs it all.

**Tech Stack:** Python 3.12 (oracle, Django platform), dbt-core 1.12.8, Docker, Go (site templates only render).

**Spec:** `docs/superpowers/specs/2026-12-13-dbt-warehouse-matrix-design.md`

## Global Constraints

- dbt-core 1.12.8 for every column. Pins: `dbt-trino==1.12.0`, `dbt-spark[PyHive]==1.11.1` (new), and the runner's existing pins for the other five adapters.
- Images pinned by digest: `trinodb/trino:484`, `apache/spark:3.5.10-java17` (base of our Spark image), plus the existing Postgres, ClickHouse images. Record each digest when first pulled.
- Hosted results (Redshift, Snowflake) never reach public output by any path. Snowflake credentials come from `~/.config/temper/snowflake.env` by name, never printed.
- Cells run on an internal network: nothing downloads at container start.
- Every new behavior: its feature in the repo's `features.yml` first, then a test that fails first. Tests state coverage with `temper.Covers`; no skips.
- temper: `make check-matrix` exits 0 before each PR (and `make check-journeys-dbt` for journeys/dbt changes). temper-platform: `make test` before each push.
- Page words: no Temper terms, each term defined before use, vendor claims sourced, Google technical-writing style, no semicolons.
- Git: one PR per repo per deliverable, based on main, never stacked. Push over HTTPS with `-c credential.helper='!gh auth git-credential'`. The user merges.
- No logic in the site: the pipeline generates every label and count.

## Review Focus

1. **A dbt run that fails before writing `run_results.json`** (bad profile, unreachable warehouse) under `keep_going`: it must stop the cell, not count as "every part failed". Test in Task 3.
2. **A part that errors on the warehouse and also has expected rows**: the cell shows the dbt error message for that part, not "not built on this database". Test in Task 3.
3. **Case and schema in expected-table keys**: Snowflake folds names to upper case and every run has its own schema. Expected tables must match under `canonical_key`. Test in Task 4.
4. **An expected CSV value that is empty versus NULL**: an empty field means empty string only when quoted (`""`). An unquoted empty field is NULL. Test in Task 4.
5. **A words file that names a hosted column in a finding** while exporting the public page: the export refuses. Test in Task 13.

---

## Part 1: temper (journeys/dbt)

Branch `dbt-warehouse-matrix` in `.worktrees/dbt-warehouse-matrix`. All paths are under `journeys/dbt/`.

### Task 1: Trino and Spark services (spike, then pin)

**Files:**
- Create: `recipe/trino/catalog/lake.properties`, `recipe/spark/Dockerfile`, `recipe/spark/spark-defaults.conf`
- Modify: `compose.yml` (services `trino_local`, `spark_local`)
- Modify: the spec's "Left to the builder" items 3 and 4, which become "Decided"

- [ ] **Step 1: Trino on one container.** Try Delta Lake first, then Iceberg, each with `hive.metastore=file` and the native local file system (`fs.native-local.enabled=true`, `local.location=/data`). For each, run in `trino` CLI: `CREATE SCHEMA lake.s`, `CREATE TABLE lake.s.t AS SELECT 1 id, 'a' v`, `MERGE INTO lake.s.t ...`, `UPDATE`, `DELETE`, `CREATE VIEW`.
  Expected: one connector passes all six. Use it. If neither does, stop and add Task 15 (companion containers) before Task 2.
- [ ] **Step 2: Spark image.** `FROM apache/spark:3.5.10-java17@sha256:<digest>`. Download the Delta jars (`delta-spark_2.12` and `delta-storage` at the Delta release for Spark 3.5) at build time, checked by SHA-256. Start the Thrift Server with Delta's SQL extension and catalog, and the Derby metastore on local disk.
  Expected: `beeline -u jdbc:hive2://localhost:10000 -e "CREATE TABLE t USING delta AS SELECT 1 id; MERGE INTO t USING (SELECT 1 id) s ON t.id=s.id WHEN MATCHED THEN DELETE"` succeeds with the network cut (`--network none` after build).
- [ ] **Step 3: Compose services.** `trino_local` and `spark_local` with healthchecks (Trino: `trino --execute 'SELECT 1'`, Spark: `beeline ... -e 'SELECT 1'`), images by digest. The Spark image is built locally and referenced by its image ID on the worker. Pushing it to a registry is an outward action: ask first.
- [ ] **Step 4: Update the spec's items 3 and 4 to what was decided, and commit.**

```bash
git add compose.yml recipe/trino recipe/spark ../../docs/superpowers/specs/2026-12-13-dbt-warehouse-matrix-design.md
git commit -m "journeys/dbt: Trino and Spark services for the warehouse matrix"
```

### Task 2: Trino and Spark subjects in the runner

**Files:**
- Modify: `temper/features.yml` (add `subject.trino_local`, `subject.spark_local`)
- Modify: `recipe/runner/Dockerfile` (pins from Global Constraints)
- Modify: `recipe/oracle/journeys/runner_io.py` (`profile_yaml`, `_loc`, `_table`, `_version`, `_drop_schemas`, new `trino_type`, `spark_type`)
- Create: `subjects/trino.local.yml`, `subjects/spark.local.yml`, `reports/dbt-warehouses.yml`
- Test: `recipe/oracle/tests/test_runner_io.py`

**Interfaces:**
- Produces: `profile_yaml(name, "dbt-trino", threads, host, port, user, catalog, schema)` and `profile_yaml(name, "dbt-spark", threads, host, port, schema)` (method `thrift`). `trino_type(t: str) -> str` and `spark_type(t: str) -> str` map to the comparison's names (`int`, `bigint`, `numeric`, `double precision`, `real`, `text`, `date`, `timestamp`, `timestamptz`, `boolean`). Subject ids `trino.local`, `spark.local`.

- [ ] **Step 1: Add both features, then write failing tests.**

```python
def test_trino_profile_names_the_catalog_and_schema():
    y = yaml.safe_load(profile_yaml("p", "dbt-trino", 4, host="trino_local", port=8080, user="temper",
                                    catalog="lake", schema="j_1"))
    assert y["p"]["outputs"]["subject"] == {"type": "trino", "method": "none", "host": "trino_local", "port": 8080,
                                            "user": "temper", "database": "lake", "schema": "j_1", "threads": 4}

def test_spark_profile_uses_thrift():
    y = yaml.safe_load(profile_yaml("p", "dbt-spark", 4, host="spark_local", port=10000, schema="j_1"))
    assert y["p"]["outputs"]["subject"] == {"type": "spark", "method": "thrift", "host": "spark_local",
                                            "port": 10000, "schema": "j_1", "threads": 4}

@pytest.mark.parametrize("raw,name", [("integer", "int"), ("bigint", "bigint"), ("decimal(38,0)", "numeric"),
    ("double", "double precision"), ("varchar", "text"), ("varchar(10)", "text"), ("timestamp(6)", "timestamp"),
    ("timestamp(6) with time zone", "timestamptz"), ("date", "date"), ("boolean", "boolean")])
def test_trino_types(raw, name): assert trino_type(raw) == name

@pytest.mark.parametrize("raw,name", [("int", "int"), ("bigint", "bigint"), ("decimal(38,0)", "numeric"),
    ("double", "double precision"), ("string", "text"), ("timestamp", "timestamptz"),
    ("timestamp_ntz", "timestamp"), ("date", "date"), ("boolean", "boolean")])
def test_spark_types(raw, name): assert spark_type(raw) == name
```

Spark's `timestamp` is session-local, so it maps to `timestamptz`.

- [ ] **Step 2: Run them.** `cd recipe/oracle && ./oracle pytest -q tests/test_runner_io.py` → FAIL (`trino_type` not defined).
- [ ] **Step 3: Implement.** A fresh run gets its own schema (`j_<id>`), dropped at the end, as for a shared database. Trino tables are read with the `trino` client, Spark tables with PyHive. `_version` reads `SELECT version()` on Trino and `SELECT version()` on Spark.
- [ ] **Step 4: Run the tests** → PASS. Then rebuild the runner and run the first-project journey on both: `make journeys-dbt REPORT=dbt-warehouses RESULTS=<scratch dir>` with the report naming `postgres.local`, `trino.local`, `spark.local` and `first-project` only.
  Expected: both complete, with the same tables as Postgres (types may differ, values match).
- [ ] **Step 5: `make check-journeys-dbt`, commit.**

### Task 3: Parts that report separately

**Files:**
- Modify: `temper/features.yml` (add `journeys.parts`)
- Modify: `recipe/oracle/journeys/load.py` (`Step.keep_going: bool = False`, `Step.part: Optional[str] = None`, `Step.expect: Optional[str] = None`, one of `"succeeds"`, `"fails"`)
- Modify: `recipe/oracle/journeys/run.py`, `recipe/oracle/journeys/runner_io.py`
- Test: `recipe/oracle/tests/test_load.py`, `test_run.py`, `test_runner_io.py`

**Interfaces:**
- Produces: `node_results(run_results: dict, target_schema: str, fold_case: bool) -> Dict[str, dict]`, keyed by `canonical_key`, each `{"status": "success"|"error"|"pass"|"fail"|"skipped", "message": str | None}`. `StepExec.nodes: Dict[str, dict]`. `RunResult.outputs` gains entries `"part:<name>"` for step-level parts (and, from Task 4, `"test:<node name>"` for test nodes), each `{"equal": bool, "difference": str | None, "rule": None}`.
- Rules:
  - A `keep_going` step that exits non-zero **with** a fresh `run_results.json` is `passed`: its node errors are recorded, and the journey continues.
  - A `keep_going` step with no `run_results.json` is `stopped`, as today.
  - A step with `part` and `expect` never stops the journey. Its outcome becomes the part's result: it holds when the exit code matches `expect`.
  - In `compare_outputs`, a table missing because its node errored gets `"difference": "dbt error: <first line of message>"`.

- [ ] **Step 1: Add the feature, then write failing tests.**

```python
def test_keep_going_step_with_node_errors_continues():  # test_run.py, with the fake IO the file already uses
    # step 0: keep_going, exit 1, nodes {"s.m_ok": success, "s.m_bad": error "Strategy merge is not supported"}
    # step 1: exit 0
    assert result.ending == "completed"
    assert result.outputs["s.m_bad"]["difference"] == "dbt error: Strategy merge is not supported"

def test_keep_going_step_without_run_results_stops():
    # step 0: keep_going, exit 1, nodes None (no run_results.json)
    assert result.ending == "stopped at step 1"

def test_part_step_holds_when_exit_matches_expect():
    # step: part="not null enforced", expect="fails", exit 1
    assert result.outputs["part:not null enforced"] == {"equal": True, "difference": None, "rule": None}

def test_part_step_that_succeeds_when_it_should_fail_differs():
    # same step, exit 0
    assert result.outputs["part:not null enforced"]["equal"] is False
    assert result.outputs["part:not null enforced"]["difference"] == "expected the command to fail, and it succeeded"
```

- [ ] **Step 2: Run them** → FAIL (`Step` has no `keep_going`).
- [ ] **Step 3: Implement** the fields, `node_results`, and the rules above. `load.py` rejects `expect` without `part`, and any value other than `succeeds` or `fails`.
- [ ] **Step 4: Run all oracle tests** (`./oracle pytest -q`) → PASS.
- [ ] **Step 5: `make check-journeys-dbt`, commit.**

### Task 4: The expected-rows answer key

**Files:**
- Modify: `temper/features.yml` (add `journeys.expected_answer_key`)
- Modify: `recipe/oracle/journeys/load.py` (`Journey.answer_key: str = "reference"`, also `"expected"`)
- Create: `recipe/oracle/journeys/expected.py`
- Modify: `recipe/oracle/journeys/cli_cell.py` (`journey_from` reads `impl.get("answer_key")`), `cli_run.py`
- Test: `recipe/oracle/tests/test_expected.py`, `test_cli_cell.py`

**Interfaces:**
- Produces: `expected_tables(project_dir: str) -> Dict[str, dict]`, the shape `load_reference_snapshot` takes, keyed by the model name (`canonical_key` with the schema removed). It reads `expected/<model>.csv` and `expected/types.yml` (`<model>: {<column>: <comparison type name>}`). `expected_statuses(project_dir: str) -> Dict[str, str]` reads `expected/statuses.yml`.
- When a journey's `answer_key` is `expected`, `oracle cell` and `oracle run` call `io.load_reference_snapshot(expected_tables(project))`, build no reference, and set `reference_ending = "expected rows"`.

- [ ] **Step 1: Add the feature, then write failing tests.**

```python
def test_expected_tables_read_csv_with_types(tmp_path):
    # expected/datediff.csv: "a,b\n366,x\n"; expected/types.yml: {datediff: {a: int, b: text}}
    assert expected_tables(str(tmp_path)) == {"datediff": {"columns": ["a", "b"], "types": {"a": "int", "b": "text"},
                                                           "rows": [{"a": "366", "b": "x"}]}}

def test_unquoted_empty_field_is_null_and_quoted_is_empty_string(tmp_path):
    # expected/e.csv: 'a,b\n,""\n'
    assert expected_tables(str(tmp_path))["e"]["rows"] == [{"a": "None", "b": ""}]

def test_expected_keys_match_any_run_schema_and_case():
    assert canonical_key("J_ABC.DATEDIFF", "J_ABC", fold_case=True) == "datediff"

def test_cell_with_expected_answer_key_builds_no_reference():  # test_cli_cell.py, fake IO
    assert io.built_reference is False and io.snapshot_keys == {"datediff"}

def test_test_nodes_compare_with_expected_statuses():  # test_run.py
    # expected statuses {"test:unique_orders_id": "fail"}, node status "pass"
    assert result.outputs["test:unique_orders_id"]["difference"] == "expected fail, got pass"
```

`"None"` is how `_table` writes a NULL (`str(None)`), so expected NULLs must match it.

- [ ] **Step 2: Run them** → FAIL (`expected_tables` not defined).
- [ ] **Step 3: Implement.** A type missing from `types.yml` is an error naming the model and column. The comparison already flags type differences without failing on them.
- [ ] **Step 4: Run all oracle tests** → PASS.
- [ ] **Step 5: `make check-journeys-dbt`, commit, and open the temper PR for Tasks 1–4.** Title: "journeys/dbt: Trino and Spark subjects, parts and expected-rows answer key".

### Tasks 5–10: The six feature checks

Each check is one dbt project and one journey. Every task follows the same steps, so the steps are listed once, after the table.

**Files for check `<c>`:**
- Create: `recipe/features/<c>/` (a dbt project: `dbt_project.yml` with profile `features`, `models/`, `seeds/`, `expected/`, `PARTS.md`)
- Create: `journeys/feature-<c>.yml` (`answer_key: expected`, steps with `quote`, `source`, `read`, `does`)
- Modify: `recipe/runner/Dockerfile` (`COPY recipe/features /projects/features`), once, in Task 5
- Modify: `temper/features.yml` (add `journeys.feature_<c>`)
- Modify: `reports/dbt-warehouses.yml` (add the journey)

`PARTS.md` lists every part, one line each: its model or step, what it checks, and its source. The source is the `dbt-tests-adapter` case it ports (file path and class at a pinned dbt-adapters commit), or "ours".

| Task | Check `<c>` | Parts and steps |
|---|---|---|
| 5 | `types` | Type lattice. Seed `lattice.csv` with `column_types` per type, and one model per type: smallint, int, bigint at their minimum and maximum, numeric(38,0) maximum, numeric(38,37), double maximum, infinity, -infinity and NaN, real, text with Unicode (`é`, `日本`, an emoji), empty string, boolean, date year 1 and 9999, pre-1970 timestamp with 9 fraction digits, timestamptz `2024-03-10 02:30:00 -05:00`, and NULL in each. Steps: `dbt seed`, `dbt build` (keep_going). Start from the values in `recipe/clients/scenarios/snowflake-drivers.yml`'s lattice. |
| 6 | `macros` | One model per cross-database macro in dbt's docs (`docs.getdbt.com/reference/dbt-jinja-functions/cross-database-macros`, read on the day): `any_value`, `array_append`, `array_concat`, `array_construct`, `bool_or`, `cast`, `cast_bool_to_text`, `concat`, `date`, `dateadd`, `datediff`, `date_trunc`, `escape_single_quotes`, `except`, `hash`, `intersect`, `last_day`, `length`, `listagg`, `position`, `replace`, `right`, `safe_cast`, `split_part`, `string_literal`, plus the type macros (`type_string`, `type_int` and the rest). Inputs and expected rows from `dbt-tests-adapter`'s `utils` cases. Steps: `dbt seed`, `dbt build` (keep_going). |
| 7 | `incremental` | One model per strategy: append, merge, delete+insert, insert_overwrite, microbatch. Steps: `dbt seed`, `dbt run` (keep_going), `dbt seed --vars '{batch: 2}'` (adds new and changed rows through a second seed selected by the var), `dbt run` (keep_going). Each model's expected table equals a full refresh on batch 2. |
| 8 | `snapshots` | Snapshots `by_timestamp`, `by_check_cols`, `with_hard_deletes` (`hard_deletes: invalidate`). Steps: `dbt seed`, `dbt snapshot` (keep_going), change the source (second seed, as in Task 7), `dbt snapshot` (keep_going). Expected rows leave out `dbt_valid_from`, `dbt_valid_to` and `dbt_updated_at` values, comparing a view that keeps their order and nullness only (`models/<snapshot>_shape.sql`). |
| 9 | `constraints` | A contracted model `contracted` (`contract: {enforced: true}`) with not_null, unique, primary_key, foreign_key and check constraints. Steps: `dbt build` (keep_going), then one `dbt run-operation insert_violation --args '{constraint: <c>}'` per constraint, each `part: "<c> enforced"`, `expect: fails`. A warehouse that documents not enforcing one gets a documented-limit finding in the words, not a code change. |
| 10 | `tests` | Generic tests (unique, not_null, accepted_values, relationships), a singular test, and a unit test, on a model built from good data. Steps: `dbt build` (keep_going) on good data, then `dbt build --vars '{bad: true}'` (keep_going) on planted bad data. `expected/statuses.yml` gives each test's status for each step. |

**Steps for each of Tasks 5–10:**
- [ ] **Step 1: Add the check's feature to `temper/features.yml`.**
- [ ] **Step 2: Write the project, its `expected/` rows by hand, and `PARTS.md`.** Values come from the source case or from the definition of the type or macro, never from running a warehouse.
- [ ] **Step 3: Run it on Postgres and DuckDB:** `make journeys-dbt REPORT=dbt-warehouses RESULTS=<scratch dir>` limited to this journey.
  Expected: every part holds on Postgres. A Postgres difference means the expected rows are wrong or Postgres is: check the source by hand and record which in `PARTS.md`.
- [ ] **Step 4: Run it on the other five columns and read every difference.** For each, decide: a real adapter difference (keep it), a documented limit (note its doc link in `PARTS.md` for the words), or our harness (fix the project). No difference is left unexplained.
- [ ] **Step 5: `make check-journeys-dbt`, commit.** Open one temper PR for Tasks 5–10 after Task 10 (based on main once the Tasks 1–4 PR merges, never stacked on it).

---

## Part 2: temper-platform

Branch per task group from main, in a worktree under the scratchpad (`tp-warehouse-matrix`).

### Task 11: An implementation's answer key, and the new subjects

**Files:**
- Modify: `temper/features.yml` (`platform.expected_answer_key`)
- Modify: `core/models.py` (`Implementation.answer_key = CharField(max_length=16, default="reference", choices=[("reference", "reference"), ("expected", "expected")])`, part of the fingerprint)
- Create: `core/migrations/<next>_implementation_answer_key.py`
- Modify: `core/runs.py` (`build_specs`: no reference bindings when `answer_key == "expected"`, and `implementation["answer_key"]` in the spec), `core/runners.py` (`fingerprint` includes `answer_key`)
- Modify: `core/management/commands/import_dbt_journeys.py` (read the journey's `answer_key`, add `"trino.local": ("trino", "Trino")` and `"spark.local": ("spark", "Apache Spark")` to `SUBJECT_COMPONENT`)
- Test: `core/tests/unit/test_runs.py`, `core/tests/integration/test_import_dbt_journeys.py`

- [ ] **Step 1: Add the feature, then write failing tests.**

```python
def test_an_expected_answer_key_cell_has_no_reference_build():
    specs, _ = build_specs(cells, cells, {("feature-macros", "dbt"): {**impl, "answer_key": "expected"}}, comps, 2)
    assert specs[0]["reference_bindings"] == [] and reference_spec(specs[0]) is None
    assert specs[0]["implementation"]["answer_key"] == "expected"

def test_changing_the_answer_key_is_a_new_revision():  # integration
    impl.answer_key = "expected"; impl.save()
    assert impl.revision == 2 and not impl.approved

def test_import_reads_the_answer_key_and_maps_trino_and_spark():  # integration, fixture journeys dir
    assert Implementation.objects.get(scenario__slug="feature-macros").answer_key == "expected"
    assert Component.objects.filter(slug__in=["trino", "spark"]).count() == 2
```

- [ ] **Step 2: Run** `make test-unit test-integration` → FAIL.
- [ ] **Step 3: Implement.** The serializer and admin expose `answer_key`.
- [ ] **Step 4: `make test`** → PASS. Commit.

### Task 12: Part counts in the matrix report

**Files:**
- Modify: `temper/features.yml` (`site.matrix_report` text: a feature-check cell shows parts held)
- Modify: `core/matrix_report.py` (new `part_summary(outputs: Dict[str, dict]) -> dict`), `core/management/commands/export_matrix_report.py` (reads each different cell's latest ledger `outputs` into `details[cell]["parts"]`)
- Test: `core/tests/unit/test_matrix_report.py`

**Interfaces:**
- Produces: `part_summary(outputs) -> {"held": int, "total": int, "differing": [(name, difference)]}`, sorted by name. A words scenario with `"parts": true` gets the cell label `"<held> of <total>"` and the title `"<where>: <name>: <difference> · <name>: <difference>"`, at most five parts, then `" · and N more"`.

- [ ] **Step 1: Write failing tests.**

```python
def test_part_summary_counts_and_names_the_differing_parts():
    s = part_summary({"datediff": {"equal": False, "difference": "row 1: 365 vs 366"}, "hash": {"equal": True}})
    assert s == {"held": 1, "total": 2, "differing": [("datediff", "row 1: 365 vs 366")]}

def test_a_parts_scenario_labels_its_different_cell_with_parts_held():
    page = build_report(grid, {cell: {"parts": part_summary(outputs)}}, words_with_parts_row)
    c = page["grids"][0]["rows"][0]["cells"][1]
    assert c["label"] == "1 of 2" and "datediff: row 1: 365 vs 366" in c["title"]
```

The title is page text, so it joins parts with " · ", not semicolons.

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: `make test`** → PASS. Commit.

### Task 13: The public export leaves out hosted columns

**Files:**
- Modify: `temper/features.yml` (`site.matrix_report_public`)
- Modify: `core/matrix_report.py` (`public_grid(grid: dict, hosted: Set[str]) -> dict`), `core/management/commands/export_matrix_report.py` (`--public`: hosted variants are those whose component kind is `hosted`)
- Test: `core/tests/unit/test_matrix_report.py`

- [ ] **Step 1: Write failing tests.**

```python
def test_public_grid_drops_hosted_columns():
    assert [c["variant"] for c in public_grid(grid, {"redshift", "snowflake"})["columns"]] == \
        ["postgres", "duckdb", "clickhouse", "trino", "spark"]

def test_public_export_refuses_words_that_name_a_hosted_column():
    with pytest.raises(ReportError, match="snowflake"):
        build_report(public_grid(grid, {"snowflake"}), {}, words_with_a_snowflake_finding)

def test_public_page_counts_only_public_cells():
    assert build_report(public_grid(grid, hosted), {}, words)["counts"]["columns"] == 5
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** A finding whose `cells` or `variants` name a dropped column is the refusal. **Step 4: `make test`** → PASS. Commit, and open one platform PR for Tasks 11–13.

### Task 14: Run it, check it, publish it

**Files:**
- Create (scratchpad, not committed): `warehouses_setup.py`, run with `manage.py shell <`, issuing its token in memory as `drivers_uc_setup.py` does
- Create: `site/matrices/dbt-warehouses/words.json` (public) and a private words file in the scratchpad
- Create: `site/matrices/dbt-warehouses/page.json` (generated)

- [ ] **Step 1: Import and set up.** `manage.py import_dbt_journeys --journeys-dir <temper>/journeys/dbt`. Then: components `trino` and `spark` with tracks mapped to their digests, product `dbt-warehouses` (role `warehouse`), seven variants (`postgres` is the reference), matrix `dbt-warehouses`, k = 2, one target `dbt-v1` (component `dbt`, track `v1`, role `dbt`), the 11 scenarios in the spec's order. Approve each implementation after reading its steps.
  Expected: `plan` shows 77 cells and no skipped cells.
- [ ] **Step 2: Run.** Start the run and the worker with Snowflake and Redshift secrets from their env files, by name.
  Expected: 154 cell executions plus the reference builds of the five project rows, all finished.
- [ ] **Step 3: Check every cell that isn't "same" against its evidence,** as in Tasks 5–10 Step 4. Record documented limits as findings with state `documented` and a link, and real differences as findings with their repro query.
- [ ] **Step 4: Words and outputs.** The public words say the hosted warehouses are in a private report. Private: export with the private words, print with `drivers_print.sh`'s approach to a PDF (all 77 cells). Public: `export_matrix_report ... --public --words site/matrices/dbt-warehouses/words.json`.
  Expected: the public page has 5 columns and 55 cells, and `grep -i -E 'snowflake|redshift' page.json` finds nothing.
- [ ] **Step 5: `make test`, then open the platform PR with the public page.** The PDF stays private and goes to the user, not the repo.

### Task 15 (only if Task 1 Step 1 finds no single-container Trino): Companion containers

**Files:**
- Modify: `core/docker_executor.py` (`service_containers` adds each entry of a component's `connect.service.companions`, each with its own image by digest, alias and healthcheck, started before the component)
- Test: `core/tests/unit/test_docker_executor.py`

- [ ] **Step 1: Failing test.** A component with two companions yields three containers, companions first, each aliased as named.
- [ ] **Step 2: Run → FAIL. Step 3: Implement. Step 4: `make test` → PASS. Commit** in the Tasks 11–13 PR. Then Task 1 uses Trino on Iceberg with MinIO and a Postgres catalog.
