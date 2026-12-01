# Report Data Page Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The published report page becomes a data page: scope strip, surface bars, bucket bars, top findings and a searchable findings table, all drawn from numbers the pipeline computes.

**Architecture:** `oracle report` adds per-group counts and the inventory total to `report.json`. `oracle page` turns them into the scope steps, the surface rows and the bucket rows, each with its bar share and plain wording, and writes `page.json` at `page_version` 2. The site's structs and template change to draw them. Nothing is computed in Go.

**Tech Stack:** Python 3 (oracle, pytest), Go (html/template), CSS.

**Spec:** `docs/superpowers/specs/2026-12-01-compat-report-data-page-design.md`

## Global Constraints

- Branch `compat-data-page` from `main`. Push over HTTPS. Stop at the open PR.
- The site computes nothing. Bar widths are shares from `page.json`, formatted with `pct`.
- `page_version` is 2. The site refuses any other.
- The page never draws or names an untested feature.
- Plain wording, fixed in `compat/risk.py`:
  - data: "Wrong data, silently" / "The query succeeds and returns different values." (tone `bad`)
  - app: "Errors your app sees" / "A different error, or the same values in a different type." (tone `warn`)
  - blocker: "SQL that won't run" / "The product refuses the statement." (tone `warn`)
  - outage: "Outages" / "The server stops." (tone `bad`)
- Group labels: `sql.function` Functions, `sql.syntax` Syntax, `sql.operator` Operators, `sql.type` Types. Kinds: function, syntax, operator, type, command.
- Fixtures stay fictional (acmedb, zebradb). The golden pages are regenerated with `oracle page` and read before committing.
- Oracle tests: `cd compat/postgres && docker compose -p ot run --rm --no-deps oracle pytest -q`. Go: `go test ./...`. Before the PR: `make matrix`, `make check-matrix`.

## Review Focus

1. **A report.json written before this change** (no `groups`): `oracle page` refuses and says to rerun `oracle report`. Test in Task 2.
2. **A group with no tested feature:** it gets no surface row, and no division by zero. Test in Task 2.
3. **An outcome with zero issues** (outages): its bar has share 0 and still shows, with "0". Test in Task 2 and Task 3.
4. **An issue whose feature is `a|b`** (blame undecided): its kind and feature name come from the first part, and the table still shows a name to search for. Test in Task 2.
5. **A very long answer in the table:** cut to one line in page.json (120 characters, with an ellipsis), so a row never grows tall. Test in Task 2.

---

### Task 1: report.json carries the per-group counts

**Files:** Modify `compat/postgres/recipe/oracle/compat/report.py` (`report_data`, `main`); test `tests/test_report.py`.

**Interfaces:**
- Produces: `report_data(..., inventory_total: int | None = None)` adds
  `"groups": [{"key", "members", "match", "differ"}]` for each scored group with at least one member, in `SCORED` order (`match` = passed, `differ` = failed plus documented), and `"inventory_total"`.
  `main` passes the inventory's total member count.

- [ ] Write the failing test: `test_report_json_counts_each_group` asserts the groups for the summary fixture and `inventory_total == 7` when passed 7.
- [ ] Run it and watch it fail (`KeyError: 'groups'`).
- [ ] Implement, run the oracle suite, commit: `compat: report.json carries each feature group's match and differ counts`.

### Task 2: page.json for the data page

**Files:** Modify `compat/risk.py` (plain wording, group labels), `compat/page.py`; tests `tests/test_page.py`, `tests/test_risk.py`; regenerate `tests/fixtures/pages/`; add `groups` and `inventory_total` to the two fixture `report.json` files.

**Interfaces:**
- Consumes: Task 1's `groups` and `inventory_total`.
- Produces, in `page.json` (`page_version` 2):
  - `scope_steps: [{n, label}]`, four steps: `inventory_total` "features in PostgreSQL <major>"; `claimed` "in scope for <name>: functions, operators, types and query syntax"; `tested_features` "decided by our tests"; the sum of `match` "match PostgreSQL".
  - `surface: [{key, label, match, differ, issues, match_share, differ_share}]`, largest `match + differ` first; shares over the largest total; `issues` counts confirmed issues whose feature starts with the key.
  - `buckets: [{key, label, meaning, issues, share, tone, seen: [{name, issues}]}]` in the order data, app, blocker, outage; `share` over the largest count; `seen` lists the columns with at least one issue.
  - each issue gains `feature_name`, `kind`, `what` (impact, else type label), and `postgres_short` / `product_short` (one line, at most 120 characters, `…` when cut).
  - the existing keys stay (`findings`, `intermittent`, `documented`, `inherited`, `not_counted`, `scope`, `pins`, `review`, `discussion`, `card`, `risks`, `summary`, `biggest`).

- [ ] Write the failing tests: one per Review Focus line, plus `test_scope_steps_come_from_the_report`, `test_surface_rows_are_to_scale`, `test_buckets_match_the_findings_listed`.
- [ ] Run them and watch them fail.
- [ ] Implement; regenerate the golden pages; read them; run the suite; commit: `compat: page.json carries the scope, the surface and the buckets for the data page`.

### Task 3: the site draws the data page

**Files:** Modify `site/report.go` (structs, `pageVersion = 2`), `site/templates/compat-report.html` (rewrite), `site/style.css`, `site/report_test.go`, `temper/features.yml` (`site.compatibility_published` description).

**Interfaces:** Consumes Task 2's keys. Page order: headline; the scope; how the product sits in that surface; what a difference means for your app; top findings; all findings (one `<table>`, one `<tr id="<anchor>">` per confirmed issue); the fine print (`<details>` for intermittent, documented, inherited, not counted, scope, method and reproduction, review); the call to action and maintainers' line, unchanged.

- [ ] Write the failing tests: `TestDataPagePanelsComeInOrder`; `TestBarsUseThePipelinesShares` (every `style="width:` value on the page is a share from the golden page.json, formatted); `TestFindingsAreOneSearchableTable` (one row per confirmed issue, with its anchor and feature name as text); keep the version, call-to-action, review-note, downloads and naming tests.
- [ ] Run them and watch them fail.
- [ ] Implement; `go test ./...`; `make matrix`; `make check-matrix`; commit: `site: the report page is a data page`. Push and open the PR.

### Task 4: republish pg_duckdb (after the PR merges)

- [ ] In the private results: rerun `oracle report` (for `groups`), commit on a branch, PR.
- [ ] `make publish-compat-report SUBJECT=pg_duckdb.release RESULTS=…`; search the snapshot for the withheld ids and functions; build the site; open the publish PR.
