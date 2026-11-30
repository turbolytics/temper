# Buckets and Bug Score Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Group every scored difference into a bucket with a type, an impact tier and a deterministic score, ranked, in `REPORT.md` and `buckets.json`.

**Architecture:** A pure module `buckets.py` reads ledger lines (method 1.1, after knock-ons) plus the verdicts and feature weights the report already loads, and returns ordered bucket dicts. `report.py` renders them and writes `buckets.json` beside `REPORT.md`. No replay, no database.

**Tech Stack:** Python 3 in `compat/postgres/recipe/oracle`, pytest (no database needed).

**Spec:** `docs/superpowers/specs/2026-11-29-compat-buckets-design.md`

## Global Constraints

- Start after PR #77 (method 1.1, knock-ons) merges: branch this work from `main` then, carrying this plan and spec over.
- Bucketed outcomes: `crash`, `differs`, `refused`, `documented`. Nothing else.
- Severity: crash 5, silent wrong answer 4, wrong error 3, different type 2, refused 1.
- Impact: 10 if any member's `file` starts with `app:` or the feature's weight is ≥ 0.1; 5 if the weight is > 0.01; else 1. A list-valued feature (undecided blame) uses its highest weight.
- Score = severity × impact. Order: score desc, application members desc, members desc, key asc.
- Every bucketed line lands in exactly one bucket; input order never changes the output.
- Results stay private: tests use synthetic lines only.
- Oracle tests are plain pytest, as in the rest of the oracle (ruling carried from the knock-ons plan).

## Running tests

From `compat/postgres`: `docker compose -p buckets run --rm --no-deps oracle pytest -q tests/test_buckets.py tests/test_report.py` (no servers needed).

## Review Focus

1. A line whose features are all proven elsewhere (no unproven member): it lands in a bucket named by its most specific member (function, type, operator, syntax, command), marked not scored. Test in Task 1.
2. Error messages that differ only in names or numbers (`relation "t1"` / `relation "t2"`, `at character 15` / `at character 22`): one signature. Test in Task 1.
3. A documented line whose underlying difference is a refusal: type refused, flagged documented. Test in Task 1.
4. Lines missing `isolated` (refusals, crashes, method 1.0 ledgers): representative falls back to the earliest. Test in Task 1.
5. An empty ledger, or one with nothing to bucket: the report says "None." and `buckets.json` has an empty list. Test in Task 2.

---

### Task 1: `buckets.py`

**Files:**
- Create: `compat/postgres/recipe/oracle/compat/buckets.py`
- Test: `compat/postgres/recipe/oracle/tests/test_buckets.py`

**Interfaces:**
- Produces:
  ```python
  SEVERITY = {"crash": 5, "silent": 4, "wrong_error": 3, "type": 2, "refused": 1}
  def kind(line: dict) -> str | None            # None for an outcome that isn't bucketed
  def normalize(message: str | None) -> str
  def signature(line: dict, k: str) -> str
  SPECIFIC = ("sql.function", "sql.type", "sql.operator", "sql.syntax", "sql.command")
  def feature(line: dict, passed: set) -> str   # the one unproven ref, "a|b|c" when several, else the most specific ref
  def scored(feat: str, failed: set) -> bool     # any part of feat is a failing feature
  def impact(members: list[dict], feat: str, weights: dict) -> int
  def build(lines: list[dict], passed: set, failed: set, weights: dict) -> list[dict]
  # each bucket: {"rank", "score", "severity", "impact", "type", "documented": bool, "feature", "scored": bool, "signature",
  #               "members": int, "app_members": int, "representative": {"file","line","sql"},
  #               "locations": ["file:line", ...]}
  ```
  `kind`: `crash` → crash; `refused` → refused; `differs`/`documented`: a documented line whose product side errored with SQLSTATE `0A000` or a message matching `replay.REFUSED` → refused; reason containing `different column types, same values` → type; either side errored, or the codes differ → wrong_error; else silent. `normalize`: replace double-quoted names with `"<name>"`, single-quoted strings with `'<s>'`, and numbers with `<n>`; collapse whitespace. `signature`: errors → `"<a sqlstate> / <b sqlstate>: <normalize(b error)>"`; silent → `"rows differ"`, `"row count differs"` or `"NULL on one side"` (from `nrows` and the kept rows); type → `"<a types> -> <b types>"`. The bucket key is `(type, documented, feature, signature)`. Representative: the member with the smallest `isolated.setup`, then the earliest ledger position; members without `isolated` sort as infinite setup.

- [ ] **Step 1: Write the failing tests** (`test_buckets.py`, synthetic lines built by a helper `L(outcome, a=..., b=..., reason=..., refs=..., file=..., line=..., rule=None, isolated=None)`):
  - `test_kind_rules`: one line per row of the type table in the spec, plus a non-bucketed `drift` line → `None`.
  - `test_documented_refusal_is_refused_and_flagged`: documented line with b `0A000` → `kind == "refused"`; its bucket has `documented is True`.
  - `test_messages_normalize`: `relation "t1" does not exist` and `relation "t2" does not exist` → same `normalize`; `at character 15` vs `at character 22` → same.
  - `test_feature_blame`: refs `["sql.function/abs"]` with `passed = set()` → `"sql.function/abs"`; refs `["x", "y"]` → `"x|y"`; refs `["sql.command/SELECT", "sql.function/power", "sql.syntax/typecast"]` all in `passed` → `"sql.function/power"`; refs `[]` → `"unattributed"` (the only case left).
  - `test_scored_follows_the_verdict`: feature in `failed` → True; `"a|b"` with `b` failed → True; a passing feature → False.
  - `test_impact_tiers`: weight 0.1 → 10; 0.0999 → 5; 0.0101 → 5; 0.01 → 1; weight 0.01 but a member with `file == "app:django"` → 10.
  - `test_score_and_order`: a refused bucket hit by `app:` (10) ranks above a silent bucket with weight 0.01 (4), and below a silent bucket with weight 0.05 (20); equal scores order by app members, then members, then key.
  - `test_every_line_in_exactly_one_bucket`: 50 mixed lines → the sum of `members` equals the count of bucketable lines, and every location appears once.
  - `test_input_order_does_not_matter`: `build(lines)` equals `build(reversed(lines))`.
  - `test_representative_prefers_smallest_setup`: members with `isolated.setup` 9, 2 and none → the setup-2 member; with no `isolated` anywhere → the earliest.

- [ ] **Step 2: Run to see them fail.** Expected: `ModuleNotFoundError: compat.buckets`.
- [ ] **Step 3: Implement `buckets.py`.**
- [ ] **Step 4: Run to see them pass.**
- [ ] **Step 5: Commit** `compat: bucket every difference with a deterministic score`.

### Task 2: Buckets in the report and `buckets.json`

**Files:**
- Modify: `compat/postgres/recipe/oracle/compat/report.py` (`render_report` after Root causes; `main` writes `buckets.json`)
- Test: `compat/postgres/recipe/oracle/tests/test_report.py`

**Interfaces:**
- Consumes: `buckets.build(outcomes, v.passed, set(v.failed), weights)`.
- Produces: a `## Buckets` section: one sentence ("Every difference that counts, grouped by cause and ranked by score: severity × impact. Severity: crash 5, silent wrong answer 4, wrong error 3, different type 2, refused 1. Impact: 10 when application traffic hits it, 5 when an application uses the feature, 1 otherwise."), then a table `| Rank | Score | Type | Impact | Feature | Signature | Members (apps) | Representative |`, at most `TOP` rows, then `"<n> buckets in all; buckets.json lists every one with its members."`. `main` writes `buckets.json` as `{"subject", "method_version", "buckets": [...]}` beside `REPORT.md`, with the method version read from `/METHOD` if present, else `null` (Ruling to record: the report container may not mount METHOD; check `compose.yml` and mount it read-only if not).

- [ ] **Step 1: Write the failing tests:** `test_buckets_section_ranked` (two buckets → rows in score order, the documented one marked `(documented)` in its Type cell); `test_buckets_none` (no bucketable lines → `None.` under the heading); `test_buckets_json_written` (call a new `write_buckets(path, subject, buckets, version)` → the file parses, has the keys, and an empty list when there are none).
- [ ] **Step 2: Run to see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `tests/test_buckets.py tests/test_report.py`. Expected: pass.
- [ ] **Step 5: Commit** `compat: buckets in REPORT.md and buckets.json`.

### Task 2b: The summary

**Files:**
- Modify: `compat/postgres/recipe/oracle/compat/report.py` (new `summary()`, `render_report` opens with `## Summary`)
- Test: `compat/postgres/recipe/oracle/tests/test_report.py`

**Interfaces:**
- Produces:
  ```python
  def summary(v, outcomes: list, weights: dict, all_refs: set, buckets: list) -> dict
  # {"score": float, "lost": float,                      # lost == 1 - score when anything is tested
  #  "lost_by_group": [{"group", "lost"}],                # group = ref before "/", lost desc then group
  #  "top_failing": [{"feature", "lost", "reason"}],      # ten, lost desc then feature
  #  "issues": {"buckets", "statements", "by_type": {type: {"buckets", "statements"}},
  #             "app_hit", "documented"},
  #  "unscored": {"buckets", "statements", "largest": [{"feature", "type", "signature", "statements"}]}}  # five
  ```
  Consumed by the report PDFs' `report.json` (compat-results plan Task 1) as its `summary` key.
- [ ] **Step 1: Failing tests:** `test_summary_lost_adds_up` (fixture with three failing features of known weights → `lost_by_group` sums to `1 - score`, ordered); `test_summary_counts_match_buckets` (`issues.statements` = sum of members; `by_type` sums to `issues`); `test_summary_unscored` (two not-scored buckets → counted, largest ordered by statements); `test_summary_section_first` (`## Summary` precedes `## Score`); `test_summary_empty` (no tested features → lost 0, empty lists).
- [ ] **Step 2: Run to see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `tests/test_buckets.py tests/test_report.py` → pass.
- [ ] **Step 5: Commit** `compat: a computed summary opens the report`.

### Task 3: Method text

**Files:**
- Modify: `compat/postgres/README.md` (a short "Buckets and bug score" section after Outcomes, with the two tables from the spec)

- [ ] **Step 1:** Add the section. Method version stays 1.1: buckets change no outcome, verdict or score (Ruling to record: METHOD's comment says to bump only when a result's meaning changes).
- [ ] **Step 2:** `go test ./site/` and `make check-matrix` pass.
- [ ] **Step 3: Commit** `compat: document buckets and the bug score`.

### Task 4: Buckets for each subject (private)

- [ ] **Step 1:** Run `oracle report` for pg_duckdb.release, doltgres.release and yugabyte.release on their method 1.1 ledgers, into the private results checkout, on a feature branch.
- [ ] **Step 2:** Check per subject: bucketed lines = sum of members; report the not-scored share (buckets and statements) to the user beside the scores.
- [ ] **Step 3:** Write the top 20 buckets per subject into the private `postgres/method-1.1.md`, beside the knock-on before/after table.
- [ ] **Step 4:** Open the private PR, push the temper branch, and tell the user both are ready.
