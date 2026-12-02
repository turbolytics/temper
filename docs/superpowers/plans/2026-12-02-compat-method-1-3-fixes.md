# Compat Method 1.3 Fixes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix four ways the compatibility pipeline misgroups or misisolates differences: writes through views, mixed root and unverified groups, generic groups that mix unrelated statements, and write-roots confirmed by their answer.

**Architecture:** Fix A expands a view write into its source relations in pass 1, so every consumer of the ledger's `writes` field benefits. Fixes B and C change the bucket key in `buckets.py`, and fix B adds a "Couldn't isolate" list to `page.json`, the site and the PDF. Fix D records the table a write-root was proven on, and confirmation replays that proof.

**Tech Stack:** Python 3 (oracle, pglast, psycopg, pytest in the oracle container), Go (site), Jinja and WeasyPrint (PDF), Docker Compose.

**Spec:** `docs/superpowers/specs/2026-12-02-compat-method-1-3-fixes-design.md`

## Global Constraints

- Start from `main` after temper #106 (the report PDF) merges. Task 3 edits files #106 adds. Branch `compat-method-1-3-fixes`, PR against `main`. Never push to `main`. The user merges in GitHub.
- Deterministic only: no new server, no runtime observation, nothing timing-dependent.
- A bucket with no unverified lines keeps its id. Crash and silent buckets change ids under fix C, and that's expected.
- Unverified lines still count in the score. Fix B changes where they're shown, never whether they count.
- `METHOD` is not bumped here. The bump to 1.3 and the control rerun happen once, in the parallel pass 2 plan's last task. No subject is rerun before that.
- pg_duckdb stays on method 1.1. Its published snapshot under `site/reports/` must not change.
- Withheld findings never reach a public file, including the new `unverified` list.
- The site computes nothing: every string and count it shows comes from `page.json`.
- Google technical writing style in every comment, docstring, page string, README line and PR body.
- Oracle tests: `cd compat/postgres && docker compose run --rm -T oracle pytest -q <files>`. Add `--no-deps` for tests that need no database.

## Review Focus

1. **`CREATE OR REPLACE VIEW` mid-file.** A later write through the view expands to the new sources, not the old ones. Pinned by `test_replaced_view_expands_to_new_sources` (Task 1).
2. **A view that names itself or forms a cycle** (`CREATE RECURSIVE VIEW`). Expansion must stop. Pinned by `test_recursive_view_expansion_terminates` (Task 1).
3. **Confirmation rounds with unverified buckets skipped.** A round must count as complete when every non-unverified bucket has a row. Pinned by `test_round_completes_without_unverified_buckets` (Task 2).
4. **A withheld unverified bucket.** It must not reach a published page. Pinned by `test_publish_strips_withheld_unverified` (Task 3).
5. **Stored-row confirmation that can't tell.** When PostgreSQL fails a setup statement, the round must say so and not reproduce. Pinned by `test_stored_confirmation_cant_tell` (Task 5).

---

### Task 1: Fix A, a write through a view writes the view's tables

**Files:**
- Modify: `compat/postgres/recipe/oracle/compat/access.py` (the `Access` dataclass, and the view branch near `acc.view_sources[name] = ...`)
- Modify: `compat/postgres/recipe/oracle/compat/replay.py` (`_Db`, `_Db.new_session`, `_record`)
- Modify: `compat/postgres/README.md` (the Blocked row)
- Test: `compat/postgres/recipe/oracle/tests/test_access.py`, `compat/postgres/recipe/oracle/tests/test_knock_ons.py`

**Interfaces:**
- Produces: `Access.views: dict[str, set[str]]`, set only by `CREATE [OR REPLACE] [RECURSIVE] VIEW`, never by a materialized view. `_Db.views: dict[str, set[str]]`. Ledger `writes` now lists a written view and every relation under it, transitively, sorted.

- [ ] **Step 1: Write the failing tests**

In `test_access.py`:

```python
def test_create_view_records_its_sources_as_a_plain_view():
    acc = access("CREATE VIEW v AS SELECT * FROM t", ["public"])
    assert acc.views == {"public.v": {"public.t"}}

def test_matview_is_not_a_plain_view():
    acc = access("CREATE MATERIALIZED VIEW m AS SELECT * FROM t", ["public"])
    assert acc.views == {}
```

In `test_knock_ons.py`, using the existing `plant`, `outcomes` and `by_sql` helpers and `replay.run(S, [f], tmp_path, isolate=False)`:

```python
def test_insert_through_a_view_writes_its_table(tmp_path):
    # sql: CREATE TABLE t(a int); CREATE VIEW v AS SELECT * FROM t; INSERT INTO v VALUES (1);
    assert by_sql(lines, "INSERT INTO v VALUES (1)")["writes"] == ["public.t", "public.v"]

def test_nested_view_write_reaches_the_table(tmp_path):
    # v2 over v1 over t: INSERT INTO v2 writes public.t, public.v1, public.v2

def test_dropped_view_stops_expanding(tmp_path):
    # CREATE VIEW v over t, DROP VIEW v, CREATE TABLE v(a int), INSERT INTO v: writes == ["public.v"]

def test_replaced_view_expands_to_new_sources(tmp_path):
    # v over t, then CREATE OR REPLACE VIEW v over u (same columns): INSERT INTO v writes public.u and public.v, not public.t

def test_recursive_view_expansion_terminates(tmp_path):
    # CREATE RECURSIVE VIEW r(n) AS VALUES (1) UNION ALL SELECT n+1 FROM r WHERE n < 3;
    # then UPDATE r SET n = 0 (PostgreSQL refuses it): the replay finishes, and that line's writes include public.r

def test_view_refused_on_the_product_makes_the_read_a_knock_on(tmp_path, monkeypatch):
    # The insert_conflict case, isolate=True. Plant on side b:
    # "create view insertconflictv as select * from insertconflict with cascaded check option"
    #   -> "select 1/0" (it fails, so the view never exists on b).
    # Statements: create table insertconflict (f1 int primary key, f2 text); the view;
    # insert into insertconflictv values (1,'foo') on conflict (f1) do update set f2 = excluded.f2;
    # select * from insertconflict;
    sel = by_sql(lines, "select * from insertconflict")
    assert sel["outcome"] == "drift"
    assert sel["isolated"]["result"] == "knock_on"
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd compat/postgres && docker compose run --rm -T oracle pytest -q tests/test_access.py tests/test_knock_ons.py -k "view"`
Expected: FAIL. `Access` has no attribute `views`, and the writes list only the view.

- [ ] **Step 3: Implement**

- In `access.py`, add `views: dict = field(default_factory=dict)` to `Access`. In the view branch, set `acc.views[name] = set(acc.reads)` only when `isinstance(stmt, ast.ViewStmt)`. Keep `view_sources` as it is.
- In `replay.py`:
  - add `self.views = {}` to `_Db.__init__`;
  - make `new_session` drop keys starting with `pg_temp.`;
  - in `_record`, before anything reads `acc.writes`:
    - remove `acc.drops` from `state.views`;
    - apply `acc.views` (a replace overwrites);
    - replace `acc.writes` with its closure through `state.views`, keeping a visited set so a cycle stops.
  - The expanded set goes to both the ledger and `state.graph.after`.
- In the README's Blocked row, add one sentence: a write through a view counts as a write to the tables under it.

- [ ] **Step 4: Run them to verify they pass**

Run: `cd compat/postgres && docker compose run --rm -T oracle pytest -q tests/test_access.py tests/test_knock_ons.py tests/test_alone.py tests/test_graph.py`
Expected: PASS, including every existing test.

- [ ] **Step 5: Commit**

```bash
git add compat/postgres/recipe/oracle/compat/access.py compat/postgres/recipe/oracle/compat/replay.py compat/postgres/README.md compat/postgres/recipe/oracle/tests/test_access.py compat/postgres/recipe/oracle/tests/test_knock_ons.py
git commit -m "compat: a write through a view writes the tables under it"
```

### Task 2: Fix B in the pipeline, groups of one kind, and the example is what's confirmed

**Files:**
- Modify: `compat/postgres/recipe/oracle/compat/buckets.py` (`build`)
- Modify: `compat/postgres/recipe/oracle/compat/confirm.py` (`pick`, `run_round`, `complete_rounds`)
- Test: `compat/postgres/recipe/oracle/tests/test_buckets.py`, `compat/postgres/recipe/oracle/tests/test_confirm.py`

**Interfaces:**
- Produces: every bucket has `"unverified": bool`. `confirm.pick(bucket, lines) -> int` returns `bucket["representative"]["n"]`. `confirm.confirmable(bs: list) -> list` returns the buckets whose `unverified` is false.

- [ ] **Step 1: Write the failing tests**

```python
# test_buckets.py
def test_unverified_lines_group_apart_from_roots():
    # two lines, same kind, feature and signature; one isolated root, one isolated unverified
    bs = buckets.build(lines, passed, failed, {})
    assert sorted(b["unverified"] for b in bs) == [False, True]

def test_a_bucket_without_unverified_lines_keeps_its_id():
    # the expected id is sha256 of the 1.2 key "\x1f".join([k, str(documented), feat-or-"", sig]), first 10 hex digits
    assert bs[0]["id"] == hashlib.sha256(old_key.encode()).hexdigest()[:10]

# test_confirm.py
def test_pick_is_the_representative():
    assert confirm.pick(bucket, lines) == bucket["representative"]["n"]

def test_unverified_buckets_are_not_confirmed():
    # run_round with a fake run: the fake is never called for the unverified bucket's statement

def test_round_completes_without_unverified_buckets():
    # one verified and one unverified bucket; after one run_round, complete_rounds(...) == 1
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd compat/postgres && docker compose run --rm --no-deps -T oracle pytest -q tests/test_buckets.py tests/test_confirm.py`
Expected: FAIL. Buckets have no `unverified` key, and `pick` falls back to another member.

- [ ] **Step 3: Implement**

- In `build`:
  - compute `unverified = (line.get("isolated") or {}).get("result") == "unverified"`;
  - add it to the group key;
  - add `"unverified": unverified` to the bucket;
  - append `"\x1funverified"` to `_key` only when it's true.
- `pick` returns the representative.
- Add `confirmable`, and use it in `run_round` and `complete_rounds` in place of `bs`, so the round's id set and its loop both skip unverified buckets.

- [ ] **Step 4: Run them to verify they pass**

Run: `cd compat/postgres && docker compose run --rm --no-deps -T oracle pytest -q tests/test_buckets.py tests/test_confirm.py tests/test_report.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add compat/postgres/recipe/oracle/compat/buckets.py compat/postgres/recipe/oracle/compat/confirm.py compat/postgres/recipe/oracle/tests/test_buckets.py compat/postgres/recipe/oracle/tests/test_confirm.py
git commit -m "compat: unverified differences group apart, and a bucket's example is the statement confirmed"
```

### Task 3: Fix B in the report, a "Couldn't isolate" list

**Files:**
- Modify: `compat/postgres/recipe/oracle/compat/page.py` (`build_page`, `_strip_withheld`, the leak scan's issue list near line 420)
- Modify: `site/report.go` (the page struct beside `Intermittent`), `site/templates/compat-report.html` (beside the Intermittent `<details>`)
- Modify: `compat/postgres/recipe/pdf/pdf/templates/report.html` (the appendix, after Intermittent)
- Modify: `compat/postgres/README.md` (the confirmation section)
- Modify: the golden fixture page under `compat/postgres/recipe/oracle/tests/fixtures/pages/` and its site and PDF copies, regenerated by the existing golden tests' update path
- Test: `compat/postgres/recipe/oracle/tests/test_page.py`, `site/report_test.go`, `compat/postgres/recipe/pdf/tests/test_render.py`

**Interfaces:**
- Consumes: `bucket["unverified"]` (Task 2).
- Produces: `page["unverified"]: list` of issues built by `_issue(...)` with `confirmation` set to `"Couldn't isolate"`. Always present, empty when none.

- [ ] **Step 1: Write the failing tests**

```python
# test_page.py
def test_unverified_buckets_are_listed_apart():
    # one confirmed root bucket, one unverified bucket
    assert [i["anchor"] for i in page["unverified"]] == [unverified_id]
    assert all(i["anchor"] != unverified_id for g in page["findings"] for i in g["issues"])
    assert page["unverified"][0]["confirmation"] == "Couldn't isolate"

def test_publish_strips_withheld_unverified():
    # review.yml withholds the unverified bucket: the published page.json has no trace of its id or SQL
```

```go
// site/report_test.go
func TestReportListsUnverifiedApart(t *testing.T) // the page renders "Couldn't isolate · 1" and the feature name; with an empty list, no such section
```

```python
# test_render.py
def test_unverified_section_only_when_present(page):
    assert "Couldn't isolate" not in text(render.render(page, "full"))
    # with one unverified issue added: the section and its feature name appear
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd compat/postgres && docker compose run --rm --no-deps -T oracle pytest -q tests/test_page.py`, then `go test ./site/`, then `docker compose --profile pdf run --rm -T pdf pytest -q`
Expected: FAIL. There's no `unverified` key and no section.

- [ ] **Step 3: Implement**

- In `build_page`, exclude unverified buckets from `confirmed` and `intermittent`, and add `"unverified"`.
- In `_strip_withheld`, filter `page["unverified"]` the same way as the findings. Add the list to the leak scan's issues.
- Site and PDF: a section after Intermittent, rendered only when the list isn't empty, with this text:
  - heading: "Couldn't isolate · N";
  - body: "These differences couldn't be run alone with the setup they need, so they weren't confirmed. They still count in the score.";
  - each item: feature name, what, statements.
- Add a matching paragraph to the README's confirmation section.
- Regenerate the golden fixtures and check that `site/reports/` is byte-identical: `git diff --stat site/reports/` prints nothing.

- [ ] **Step 4: Run them to verify they pass**

Run: the three commands from step 2, plus `cd compat/postgres && docker compose run --rm --no-deps -T oracle pytest -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add compat/postgres site
git commit -m "compat, site: list the differences that couldn't be isolated apart from the findings"
```

### Task 4: Fix C, the statement shape in the generic key

**Files:**
- Modify: `compat/postgres/recipe/oracle/compat/buckets.py` (new `shape`, and the key in `build`)
- Modify: `compat/postgres/README.md` (the Buckets paragraph)
- Test: `compat/postgres/recipe/oracle/tests/test_buckets.py`

**Interfaces:**
- Produces: `buckets.shape(line: dict) -> str`. Crash and silent buckets carry `"shape"`.

- [ ] **Step 1: Write the failing tests**

```python
def test_shape():
    assert buckets.shape({"sql": "DELETE FROM t", "reads": ["public.t"]}) == "delete"
    assert buckets.shape({"sql": "SELECT relname FROM pg_class", "reads": ["pg_catalog.pg_class"]}) == "select/catalog"
    assert buckets.shape({"sql": "SELECT * FROM t", "reads": ["public.t"]}) == "select"
    assert buckets.shape({"sql": "SELEC oops", "reads": []}) == "unparsed"

def test_catalog_query_and_delete_never_share_a_silent_bucket():
    # same feature, both "rows differ": two buckets
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd compat/postgres && docker compose run --rm --no-deps -T oracle pytest -q tests/test_buckets.py`
Expected: FAIL. `shape` isn't defined.

- [ ] **Step 3: Implement**

`shape` takes the first statement's node class name from `pglast.parse_sql`, drops the `Stmt` suffix and lowercases it. It adds `/catalog` when `reads` isn't empty and every read's schema is `pg_catalog` or `information_schema`, or its name starts with `pg_`. For `BY_FEATURE` kinds, the key and `_key` include the shape after the feature. Add one README sentence: crashes and silent wrong answers also group by statement type, and catalog queries group apart.

- [ ] **Step 4: Run them to verify they pass, then measure**

Run: `cd compat/postgres && docker compose run --rm --no-deps -T oracle pytest -q tests/test_buckets.py tests/test_report.py`
Expected: PASS.

Then measure on YugabyteDB's 1.2 results. Run this at the commit before this task, and again after it. RESULTS is the private results checkout.

```sh
cd compat/postgres && docker compose run --rm --no-deps -T --entrypoint sh -v $RESULTS/postgres:/results:ro oracle -c \
  "oracle report yugabyte.release /tmp/r >/dev/null && python -c 'import json,collections;print(collections.Counter(b[\"type\"] for b in json.load(open(\"/tmp/r/buckets.json\"))[\"buckets\"]))'"
```

Expected: the crash and silent counts grow. If either more than doubles, stop and report the numbers to the user before committing. Otherwise put both counts in the PR body.

- [ ] **Step 5: Commit**

```bash
git add compat/postgres/recipe/oracle/compat/buckets.py compat/postgres/README.md compat/postgres/recipe/oracle/tests/test_buckets.py
git commit -m "compat: crashes and silent wrong answers also group by statement type"
```

### Task 5: Fix D, confirm a write-root by its stored rows

**Files:**
- Modify: `compat/postgres/recipe/oracle/compat/alone.py` (`_count_write`)
- Modify: `compat/postgres/recipe/oracle/compat/confirm.py` (`_once`, `run_round`, `reproduce`)
- Modify: `compat/postgres/README.md` (the confirmation section)
- Test: `compat/postgres/recipe/oracle/tests/test_confirm.py`, `compat/postgres/recipe/oracle/tests/test_knock_ons.py`

**Interfaces:**
- Consumes: `alone._stores_other_rows(subject, setup: list, table: str, timeout_ms) -> bool | None`.
- Produces: a line proven by stored rows has `isolated["stored"] = table`. `_once(..., stored=alone._stores_other_rows)` returns the same tuple as today. For a stored line, `out` is `{"stored": {"before": bool | None, "after": bool | None}}`.

- [ ] **Step 1: Write the failing tests**

```python
# test_confirm.py, with a fake `stored` that answers by how many statements it got
def test_stored_confirmation_reproduces():          # before False, after True -> (True, "")
def test_stored_confirmation_same_rows():           # after False -> (False, "the product stored the same rows")
def test_stored_confirmation_already_differed():    # before True -> (False, "the table already differed before the write")
def test_stored_confirmation_cant_tell():           # before or after None -> (False, "couldn't compare the stored rows")
```

```python
# test_knock_ons.py, real servers, isolate=True
def test_dropped_cte_rows_are_proven_and_confirmed(tmp_path, monkeypatch):
    # create temp table t(a int);
    # with x as (insert into t values (1) returning a) select a from x;   -- on b planted as: select 1 as a
    # select a from t;
    cte = by_sql(lines, "with x as (insert into t values (1) returning a) select a from x")
    assert cte["isolated"]["stored"] == "pg_temp.t"
    # then confirm._once on that line's bucket reproduces
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd compat/postgres && docker compose run --rm -T oracle pytest -q tests/test_confirm.py tests/test_knock_ons.py -k stored_or_cte`
Expected: FAIL. `_once` has no `stored` parameter, and the line has no `stored`.

- [ ] **Step 3: Implement**

- `_count_write` adds `"stored": table` to the isolated record.
- In `_once`, when the line's isolated record has `stored`:
  - call `stored` twice, with the setup and then with the setup plus the statement;
  - decide with the four messages the tests pin;
  - skip `run` and `reproduces`.
- `run_round` and `reproduce` pass `stored` through.
- In `reproduce`, print `-- stored rows: before <before>, after <after>` in place of the answers.
- Add one README sentence: a write proven by its stored rows is confirmed the same way.

- [ ] **Step 4: Run them to verify they pass**

Run: `cd compat/postgres && docker compose run --rm -T oracle pytest -q`
Expected: PASS, the whole oracle suite.

- [ ] **Step 5: Commit**

```bash
git add compat/postgres/recipe/oracle/compat/alone.py compat/postgres/recipe/oracle/compat/confirm.py compat/postgres/README.md compat/postgres/recipe/oracle/tests/test_confirm.py compat/postgres/recipe/oracle/tests/test_knock_ons.py
git commit -m "compat: confirm a write that stored other rows by its stored rows"
```

### Task 6: Whole-branch check and PR

**Files:** none new.

- [ ] **Step 1: Run every suite**

Run: `cd compat/postgres && docker compose run --rm -T oracle pytest -q`, `go test ./...`, `docker compose -f compat/postgres/compose.yml --profile pdf run --rm -T pdf pytest -q`, `make check-compat-postgres`
Expected: all pass. `git diff --stat main -- site/reports/` prints nothing.

- [ ] **Step 2: Push and open the PR**

Push over HTTPS with the gh credential helper. Open the PR against `main`. Its body lists:
- the four fixes;
- Task 4's bucket counts;
- that `METHOD` isn't bumped yet, and why.

Stop at the open PR, and ask the user to merge it in GitHub.
