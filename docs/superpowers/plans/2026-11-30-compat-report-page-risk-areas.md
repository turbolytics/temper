# Report Page: Risk Areas First Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The report page reads like the teaser with more data (risk areas first, the findings list second), and the site renders a `page.json` the pipeline writes, with no logic of its own.

**Architecture:** A new oracle command, `oracle page`, reads a report's four inputs, applies every publishing rule, computes the risk rollup and writes `page.json` plus the downloads. The site's Go code shrinks to loading `page.json` into structs that mirror it and rendering a template. A golden `page.json`, which the oracle tests regenerate and compare, is the fixture the site tests read.

**Tech Stack:** Python 3 (oracle, pytest, PyYAML), Go (html/template, encoding/json), Make, Docker Compose.

**Spec:** `docs/superpowers/specs/2026-11-30-compat-report-page-risk-areas-design.md` (amends `2026-11-30-compat-confirm-and-public-reports-design.md`)

## Global Constraints

- Branch `compat-risk-areas` from `main`. Push over HTTPS with `git -c credential.helper='!gh auth git-credential' push`. Stop at the open PR: merging is the user's.
- The site computes nothing: no counting, filtering, splitting, labels or ordering. Go may format a value for display (`pct`, `commas`, `plural`) and copy files. Everything else comes from `page.json`.
- `page.json` carries `"page_version": 1`. The site refuses any other version.
- Confirmed means `runs >= 10` and `confirmed == runs`. Labels:
  - `Confirmed n/n`
  - `Intermittent, k/n`
  - `Didn't reproduce alone` (0 of 10 or more)
  - `Not yet confirmed (k/n so far)` (fewer than 10 runs)
  - `Not yet confirmed` (no runs)
- The risk grid and the findings list count confirmed issues only. Withheld issues are in neither. The page states the withheld count once.
- Outcome keys, labels and meanings, and the type texts, are copied verbatim from `reportgen/risk.py` (`OUTCOMES`, `TYPE_TEXT`, `TYPE_ORDER`). The "Other test SQL" column keeps that name.
- Issue anchors are bucket ids.
- No results in the temper repository. Fixtures use the fictional `acmedb` and `zebradb`.
- Oracle tests: `cd compat/postgres && docker compose -p ot run --rm --no-deps oracle pytest -q`. Go: `go test ./...`. Before the PR: `make matrix` and `make check-matrix` exit 0. Run them when Docker isn't busy, because the integration level's fault scenarios time out under load.

## Review Focus

1. **A teaser pick that's withheld or unconfirmed.** A withheld pick never appears in "Biggest risks". An unconfirmed pick appears with its real label, not as confirmed. Test in Task 2.
2. **An issue whose statements span several columns.** It counts once in each column it touches. Each column's issue count equals the number of listed confirmed issues with a statement in that column. Test in Task 2.
3. **A test application with 0 matching statements** (pg_dump shows 0%) versus one with no statement count. The first share is `0.0`, the second `null`, which renders as "—". Test in Task 2.
4. **A page.json from another pipeline version.** The site refuses it by name instead of rendering blanks. Test in Task 4.
5. **The golden fixture drifting from the code.** The oracle test regenerates it and fails on any difference, so the site never tests against a stale shape. Test in Task 3.

## File Structure

| File | Responsibility |
|---|---|
| `compat/postgres/recipe/oracle/compat/risk.py` (new) | Outcomes, type texts, columns, and the risk rollup. |
| `compat/postgres/recipe/oracle/compat/page.py` (new) | `build_page`, the pure page.json builder. `publish` writes and checks a snapshot. `main` is `oracle page`. |
| `compat/postgres/recipe/oracle/compat/__main__.py` | Registers `page`. |
| `compat/postgres/recipe/oracle/tests/test_risk.py`, `tests/test_page.py` (new) | Tests. |
| `compat/postgres/recipe/oracle/tests/fixtures/reports/{acmedb,zebradb}.release/` | Publish sources, moved from `site/testdata/`. |
| `compat/postgres/recipe/oracle/tests/fixtures/pages/postgres-17/{acmedb,zebradb}.release/` | The golden snapshots: `page.json`, `findings.csv` and `buckets.json`. |
| `Makefile` | `publish-compat-report` runs `oracle page`. |
| `site/report.go` (rewritten) | Structs mirroring page.json, and `loadReports`. |
| `site/publish.go`, `site/publish_test.go` | Deleted. |
| `site/main.go` | The `-publish-report` flag is removed. |
| `site/build.go` | Loads snapshots, writes report pages, copies the downloads, and builds case-study cards from `page.json`'s `card`. |
| `site/templates/compat-report.html` (rewritten), `site/templates/case-studies.html` | The page in teaser-first order, and typed cards. |
| `site/report_test.go` (rewritten), `site/compat_test.go` | Tests read the golden snapshots. |
| `temper/features.yml` | Updated descriptions for `site.compatibility_published` and `site.case_studies`. |

---

### Task 1: The risk rollup in the oracle

**Files:**
- Create: `compat/postgres/recipe/oracle/compat/risk.py`
- Test: `compat/postgres/recipe/oracle/tests/test_risk.py`

**Interfaces:**
- Produces:
  - `OUTCOMES`, `TYPE_TEXT`, `TYPE_ORDER` and `OTHER = "Other test SQL"`, copied verbatim from the private `reportgen/risk.py` shown in the spec's source.
  - `outcome(bucket_type: str) -> str`: `"data"`, `"outage"`, `"blocker"` or `"app"`.
  - `columns(locations: list[str], app_ids: list[str]) -> dict[str, int]`: statements per column. A location `app:django:12` counts toward `app:django`, and any other location toward `OTHER`.
  - `cause_label(bucket: dict) -> str`: for a type change, its signature with ` -> ` replaced by ` returned as `. Otherwise `f"{feature}: {TYPE_TEXT[type][0].lower()}"`.
  - `rollup(issues: list[dict], apps: list[dict]) -> list[dict]`. `issues` are bucket dicts, each carrying its `columns` dict. `apps` are report.json's apps (`id`, `name`, `statements`). It returns one row per outcome, in `OUTCOMES` order:
    `{"key", "label", "meaning", "issues": int, "statements": int, "cells": [cell, …], "shares": [float|None, …]}`.
    - `cells` follows the column order: the apps in report.json order, then `OTHER`. Each cell is `{"issues", "statements", "mostly_type": bool, "parts": [{"type", "label", "statements"}], "largest": [{"label", "statements"}]}`.
    - `parts` lists types in `TYPE_ORDER`, nonzero only. `largest` holds the two largest causes by statements, with ties broken by rank.
    - `shares` follows the app order. It's a cell's statements over the app's `statements`, or `None` when the app has no count.

- [ ] **Step 1: Write the failing tests**

```python
def test_columns_split_locations_by_test_application():
    assert risk.columns(["app:django:1", "app:django:2", "regress:x:3"], ["app:django"]) == {"app:django": 2, "Other test SQL": 1}

def test_rollup_cells_match_the_issues_in_each_column():
    rows = risk.rollup([issue("silent", {"app:django": 3, "Other test SQL": 1}, rank=1),
                        issue("silent", {"Other test SQL": 2}, rank=2)], APPS)
    data = rows[0]
    assert (data["key"], data["issues"], data["statements"]) == ("data", 2, 6)
    assert [(c["issues"], c["statements"]) for c in data["cells"]] == [(1, 3), (2, 3)]

def test_rollup_marks_cells_that_are_mostly_type_changes(): ...
def test_shares_are_none_without_a_statement_count():
    rows = risk.rollup([...], [{"id": "app:x", "name": "X", "statements": 0}])
    assert rows[0]["shares"] == [None]
def test_outcome_rows_come_in_outcome_order():
    assert [r["key"] for r in risk.rollup([], APPS)] == ["data", "outage", "blocker", "app"]
```

`issue(type, columns, rank)` is a test helper that returns a minimal bucket dict.

- [ ] **Step 2: Run them and watch them fail**

Run: `docker compose -p ot run --rm --no-deps oracle pytest -q tests/test_risk.py`
Expected: FAIL, `ModuleNotFoundError: No module named 'compat.risk'`

- [ ] **Step 3: Implement `compat/risk.py`.** The rollup follows `reportgen/risk.py`'s `rollup`, with dicts in place of the `Risk` dataclass and lists aligned to the column order in place of dicts keyed by column.

- [ ] **Step 4: Run the oracle suite.** Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add compat/postgres/recipe/oracle/compat/risk.py compat/postgres/recipe/oracle/tests/test_risk.py
git commit -m "compat: the risk rollup by customer outcome and test application, in the oracle"
```

### Task 2: `build_page`, the pure page.json builder

**Files:**
- Create: `compat/postgres/recipe/oracle/compat/page.py` (`build_page` and helpers only)
- Test: `compat/postgres/recipe/oracle/tests/test_page.py`
- Move: `site/testdata/reports/postgres-17/{acmedb,zebradb}.release/` → `compat/postgres/recipe/oracle/tests/fixtures/reports/`

**Interfaces:**
- Consumes: `risk.*` (Task 1).
- Produces:
  - `confirmation(entry: dict | None) -> tuple[str, bool]`: the label and whether it's confirmed, per Global Constraints.
  - `build_page(report: dict, buckets: list[dict], confirm: dict, review: dict) -> dict`. `review` is already validated, and `buckets` already has withheld buckets removed (Task 3 does both). It returns the page.json dict:
    - **Identity:**
      - `"page_version": 1`
      - `subject`, `name`, `version`, `slug` (`f"{name}-{version}"`), `report_id`, `tested`, `postgres_version`
      - `method: {version, date}`
    - **Header:**
      - `header: {score, coverage, tested_features, claimed, crashes, silent, withheld}`
      - `crashes` and `silent` count confirmed issues. `withheld` comes from `review["withheld_count"]`.
    - **Top of the page:**
      - `held_up`
      - `apps: [{name, share}]`
      - `columns: [{id, name}]`
      - `risks`: `risk.rollup` over confirmed issues
    - **Analysis:**
      - `biggest: [issue]`: the teaser picks, in `review` order, each with its real confirmation label
      - `types: [{type, label, meaning, severity}]` for the types present, in `TYPE_ORDER`
      - `summary`: report.json's `summary`, unchanged
    - **Findings:**
      - `findings: [{key, label, issues: [issue]}]`: confirmed issues by outcome, each in rank order
      - `intermittent`, `documented` and `inherited`: lists of issues
    - **Tail:**
      - `not_counted: [{label, n}]`: Knock-ons (`counts.drift`), Noise, Row order, Not claimed (`counts.postgres_executed`), Didn't reproduce alone
      - `scope`, `pins`
      - `review: {shared, where, corrected: bool}`
      - `discussion`
      - `card: {type: "Compatibility", title: f"{name} {version} against PostgreSQL {postgres_version}", summary: held_up}`
  - An issue is `{anchor (the bucket id), rank, type, type_label, outcome, outcome_label, feature, statements, suite_statements, columns: [names], sql, postgres, product, confirmation, repro: f"oracle confirm {subject} --bucket {id}", issue, inherited, impact}`.

- [ ] **Step 1: Write the failing tests** (against the moved acmedb fixture, with its withheld bucket removed by a helper)

```python
def test_grid_counts_only_confirmed_issues():
    p = page_for("acmedb.release")
    listed = {i["anchor"] for g in p["findings"] for i in g["issues"]}
    assert listed == {"aaaa000001", "aaaa000002", "aaaa000004"}  # 5 intermittent, 6 unreproduced, 3 withheld
    assert sum(r["issues"] for r in p["risks"]) == 3

def test_each_column_counts_the_listed_issues_that_touch_it(): ...  # Review Focus 2
def test_a_withheld_teaser_pick_is_not_a_biggest_risk():            # Review Focus 1
    assert [i["anchor"] for i in page_for("acmedb.release")["biggest"]] == ["aaaa000002"]
def test_an_unconfirmed_teaser_pick_keeps_its_real_label(): ...    # pick aaaa000005 → "Intermittent, 6/10"
def test_zero_share_and_missing_share_differ(): ...                # Review Focus 3
def test_confirmation_labels():
    assert page.confirmation({"confirmed": 10, "runs": 10}) == ("Confirmed 10/10", True)
    assert page.confirmation({"confirmed": 2, "runs": 2}) == ("Not yet confirmed (2/2 so far)", False)
    assert page.confirmation({"confirmed": 0, "runs": 10}) == ("Didn't reproduce alone", False)
    assert page.confirmation({"confirmed": 6, "runs": 10}) == ("Intermittent, 6/10", False)
    assert page.confirmation(None) == ("Not yet confirmed", False)
def test_anchors_are_bucket_ids(): ...
def test_nothing_confirmed_lists_nothing(): ...                    # confirm = {}
```

- [ ] **Step 2: Run them and watch them fail.** Expected: `ModuleNotFoundError: No module named 'compat.page'`.
- [ ] **Step 3: Implement `build_page` and `confirmation`** in `compat/page.py`.
- [ ] **Step 4: Run the oracle suite.** Expected: all pass.
- [ ] **Step 5: Commit**

```bash
git add compat/postgres/recipe/oracle site/testdata
git commit -m "compat: build_page computes everything the report page shows"
```

### Task 3: `oracle page` publishes a snapshot

**Files:**
- Modify: `compat/postgres/recipe/oracle/compat/page.py` (add `publish`, `main`)
- Modify: `compat/postgres/recipe/oracle/compat/__main__.py` (`"page": "page"`)
- Modify: `Makefile` (`publish-compat-report`)
- Create: `compat/postgres/recipe/oracle/tests/fixtures/pages/postgres-17/{acmedb,zebradb}.release/` (golden)
- Test: `compat/postgres/recipe/oracle/tests/test_page.py`

**Interfaces:**
- Consumes: `build_page` (Task 2).
- Produces:
  - `publish(src: Path, dst: Path) -> None`. It writes `dst/page.json`, `dst/findings.csv` and `dst/buckets.json`, or raises `SystemExit` naming the problem.
  - `oracle page <subject> <reports-dir> <out-dir>` calls `publish(<reports-dir>, <out-dir>)`. The subject must equal report.json's `subject`.
  - The `publish-compat-report` target runs it via `docker compose run --rm --no-deps -v $(abspath $(RESULTS))/postgres:/results -v $(CURDIR)/site/reports:/site-reports oracle page $(SUBJECT) /results/reports/$(SUBJECT) /site-reports/postgres-17/$(SUBJECT)`.

The rules move from `site/publish.go` as they stand on `main` (after #88). Each Go publish test becomes a Python test with the same assertion:
- refuses unless status is published
- requires `held_up`, `review.shared`, `review.where` and `discussion`
- refuses unknown review keys
- names an unknown withheld or inherited id
- removes withheld buckets from every file: crash statements at withheld locations, summary lines by feature, type and signature or by any blamed feature, notes, teaser entries, confirm entries
- runs the decoded leak scan over every string, keys included, with shared locations, features and signatures excepted as today
- writes to a temporary directory beside dst and swaps it in, restoring the old one on failure
- refuses to replace a directory holding anything but the three snapshot files

`findings.csv` has the header `rank,id,type,outcome,feature,statements,test_suite_statements,confirmed,issue,inherited` and lists every non-withheld bucket. `page.json` is written with `json.dumps(…, indent=1, sort_keys=True)`, so the golden comparison is byte-stable.

- [ ] **Step 1: Write the failing tests:** the ported publish tests, plus:

```python
def test_golden_pages_match_the_code(tmp_path):   # Review Focus 5
    for name in ("acmedb.release", "zebradb.release"):
        page.publish(FIXTURES / "reports" / name, tmp_path / name)
        for f in ("page.json", "findings.csv", "buckets.json"):
            assert (tmp_path / name / f).read_bytes() == (FIXTURES / "pages/postgres-17" / name / f).read_bytes(), f
```

- [ ] **Step 2: Run them and watch them fail.**
- [ ] **Step 3: Implement `publish` and `main`, and register the command.** Generate the golden files once with `oracle page`, and read them before committing: no withheld text, and every count matches the fixture. Update the Makefile target.
- [ ] **Step 4: Run the oracle suite.** Expected: all pass.
- [ ] **Step 5: Commit**

```bash
git add Makefile compat/postgres/recipe/oracle
git commit -m "compat: oracle page writes a report's public snapshot, with every publishing rule"
```

### Task 4: The site renders page.json and nothing else

**Files:**
- Delete: `site/publish.go`, `site/publish_test.go`
- Rewrite: `site/report.go`, `site/templates/compat-report.html`, `site/report_test.go`
- Modify: `site/main.go` (remove `-publish-report`), `site/build.go`, `site/compat_test.go`, `temper/features.yml` (`site.compatibility_published`: "Renders each published compatibility report from the page.json the results pipeline writes, risk areas first and the findings list second. The site computes nothing.")

**Interfaces:**
- Consumes: the golden snapshots (Task 3), read from `../compat/postgres/recipe/oracle/tests/fixtures/pages`.
- Produces:
  - `type pageData struct` mirroring page.json's keys (Task 2), with json tags.
  - `loadReports(dir string) ([]pageData, error)`: reads `dir/postgres-17/*/page.json`. It refuses `page_version != 1` with an error naming the file and the version, and it refuses two snapshots with one slug.
  - `Options.Reports` stays. The page lives at `compatibility/postgres-17/<slug>/`. Build copies the snapshot's `findings.csv` and `buckets.json` beside the page, byte for byte.

Page order (the spec's "The site"):
1. Header line and held up.
2. **Where the risk is** (grid, with the † note).
3. **Biggest risks.**
4. **How the risk is distributed.**
5. **Where the score was lost** and **What the score doesn't see.**
6. **All findings**, grouped by outcome. Each issue is `<details id="{{anchor}}">` with a one-line summary: rank, outcome, feature, statements, confirmation. It opens to the statement, both answers, the reproduce command and the links.
7. Intermittent, Documented, Inherited, Not counted, Scope, Method and reproduction, Review, then the call-to-action box and the maintainers line. Their copy is unchanged from today's template.

- [ ] **Step 1: Write the failing tests** (`temper.Covers(t, "site.compatibility_published")`)

```go
func TestPageSectionsComeInTeaserOrder(t *testing.T)     // index of "Where the risk is" < "Biggest risks" < "How the risk is distributed" < "All findings"
func TestGridShowsPageJSONsCells(t *testing.T)            // every cell's issues and statements from the golden page.json appears in the grid, in order
func TestEveryListedIssueHasItsAnchor(t *testing.T)       // id="aaaa000001", "aaaa000002", "aaaa000004"; no "aaaa000003"
func TestAnotherPageVersionIsRefused(t *testing.T)        // page_version 2 → loadReports error naming "page_version"
func TestCallToActionIsTheSameOnEveryReport(t *testing.T) // kept
func TestReviewNoteMentionsCorrectionsOnlyWhenThereAreSome(t *testing.T) // kept
func TestDownloadsAreCopiedBesideThePage(t *testing.T)    // byte-equal to the snapshot's files
func TestSiteHasNoPublishingCode(t *testing.T)            // site/publish.go doesn't exist; no "-publish-report" in site/main.go
```

`TestTwoSnapshotsWithOnePageFail` and the generic-pages naming tests stay, rewritten to the golden snapshots.

- [ ] **Step 2: Run them and watch them fail.**
- [ ] **Step 3: Implement.** Delete the Go publish code, rewrite `report.go` as structs plus `loadReports`, and rewrite the template.
- [ ] **Step 4: Run `go test ./...`, then `make matrix` and `make check-matrix`.** Expected: ok, and 0 failing.
- [ ] **Step 5: Commit**

```bash
git add site temper Makefile MATRIX.md
git commit -m "site: render each report from page.json, risk areas first; the site computes nothing"
```

### Task 5: Typed case-study cards from page.json

**Files:**
- Modify: `site/build.go`, `site/templates/case-studies.html`, `site/style.css`, `site/report_test.go`, `temper/features.yml`
- Source: commit `36a1fc1` on branch `site-case-study-types` (cherry-pick, then adapt)

**Interfaces:**
- Consumes: `pageData.Card` (Task 4).
- Produces: `studyCards(studies []caseStudy, reports []pageData) []studyCard`. A report card copies `Card.Type`, `Card.Title` and `Card.Summary`, and links to `../compatibility/postgres-17/<slug>/`, with the link text "Read the report". It computes nothing.

- [ ] **Step 1: Cherry-pick `36a1fc1`.** Change its compatibility card to read `Card` instead of building the title and summary in Go.
- [ ] **Step 2: Run its two tests.** `TestCaseStudyCardsShowTheirType` keeps passing. Change `TestPublishedReportsAreCompatibilityCaseStudies` to expect the golden page's `card.title`, and watch it fail before the change.
- [ ] **Step 3: Run `go test ./...` and `make check-matrix`.**
- [ ] **Step 4: Commit, push and open the PR.** The body holds no product results. Delete the local `site-case-study-types` branch once its commit is in.

```bash
git commit -am "site: case study cards say their type; report cards come from page.json"
git -c credential.helper='!gh auth git-credential' push -u https://github.com/turbolytics/temper.git compat-risk-areas
```
