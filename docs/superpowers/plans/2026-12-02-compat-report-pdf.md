# Compatibility report PDF Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** temper renders the vendor's teaser and full PDFs from `page.json` alone, mirroring the public data page, with a private `page.json` mode, computed causes and tracker coverage, and expected (setup) differences.

**Architecture:** `oracle page --private` writes `page.json` for an unpublished report into the results checkout. A new Python package, `compat/postgres/recipe/pdf`, lays `page.json` out for print with Jinja2 and WeasyPrint, and computes nothing. `make pdf-compat-report` chains the two. The site renders the new causes and tracker panel from the same fields.

**Tech Stack:** Python 3.12 (oracle; pdf with WeasyPrint 65.1, Jinja2 3.1.6, pypdf 5.4.0 for tests), Go (site), Docker Compose, Make.

**Spec:** `docs/superpowers/specs/2026-12-02-compat-report-pdf-design.md`

## Global Constraints

- The renderer computes nothing: every count, label and order comes from `page.json`. Formatting only (percent, commas, plurals).
- No private result is written into temper. `--private` refuses an `OUT` that isn't under `/results`.
- A withheld finding never reaches a public file. Public mode is unchanged and keeps its leak scan.
- Private mode keeps withheld findings, each with `withheld: true` and its reason.
- PDFs are deterministic: `SOURCE_DATE_EPOCH=0`, pinned base image and package versions.
- Fonts move from compat-results `reportgen/fonts/` (Inter, Space Grotesk, JetBrains Mono), with their OFL files.
- Layout: page 1 results at a glance, page 2 top findings, then every finding, then appendices. The teaser is pages 1–2.
- `review.yml` gains `expected: {<bucket id>: <reason>}`.
- Google technical writing style for all copy.

## Review Focus

1. **A report with no confirmed issues, no teaser picks or no inherit.json.** Every panel says "none" instead of failing. Pinned by `test_renders_an_empty_report` (Task 3).
2. **Long SQL and long answers in the findings table.** They wrap, rather than overflowing the page. Pinned by `test_long_sql_wraps_inside_the_page` (Task 3), which checks that no text extends past the page width in pypdf's extraction.
3. **A bucket that's both expected and withheld, or both expected and inherited.** It's counted once, and withheld wins. Pinned by `test_a_bucket_counts_under_one_cause` (Task 2).
4. **Private output into the wrong place.** `OUT` given as a relative path, or one that escapes `/results` with `..`, is refused. Pinned by `test_private_refuses_paths_outside_results` (Task 1).
5. **The public page after this change.** pg_duckdb's published snapshot still renders, though it has no `causes` or `tracker`. Pinned by the existing site tests and a check that `site/reports` is unchanged (Task 2).

---

### Task 1: Private page.json

**Files:**
- Modify: `compat/postgres/recipe/oracle/compat/page.py` (`_load_review`, `publish`, `main`, `_issue`)
- Test: `compat/postgres/recipe/oracle/tests/test_page.py`

**Interfaces:**
- Produces: `page.publish(src: Path, dst: Path, private: bool = False) -> None`; `oracle page SUBJECT REPORTS OUT --private`; issues carry `withheld: bool` and `withheld_why: str`; `page["withheld"]` lists withheld issues in private mode (empty in public).

- [ ] **Step 1: Write the failing tests.**
```python
def test_private_keeps_withheld_findings_marked(tmp_path):  # aaaa000003 present, withheld True, withheld_why from review.yml
def test_private_doesnt_need_status_published(tmp_path):     # status: private publishes privately, still refused publicly
def test_private_refuses_paths_outside_results(tmp_path):    # main([... "/tmp/x", "--private"]) and "/results/../x": SystemExit naming /results
def test_public_mode_still_strips_withheld(tmp_path):        # unchanged behavior, leak scan still raises on a planted term
```
- [ ] **Step 2: Run and watch them fail** (`cd compat/postgres && docker compose run --rm --no-deps -T oracle pytest -q tests/test_page.py`).
- [ ] **Step 3: Implement.** In private mode, `_load_review` skips the status check, `publish` skips `_strip_withheld` and the leak scan, and marks withheld issues. `main` resolves `OUT` and requires `Path(OUT).resolve()` to be under `/results`.
- [ ] **Step 4: Run the oracle suite.** Expected: all pass.
- [ ] **Step 5: Commit** with the message `compat: oracle page --private writes page.json for an unpublished report, withheld findings kept and marked`.

### Task 2: Causes, tracker coverage and expected differences

**Files:**
- Modify: `compat/postgres/recipe/oracle/compat/page.py` (`REVIEW_KEYS`, `build_page`, `_issue`)
- Modify: `site/report.go`, `site/templates/compat-report.html`, `temper/features.yml` (`site.compatibility_published`)
- Modify: golden fixtures under `compat/postgres/recipe/oracle/tests/fixtures/` (add `expected` to acmedb's `review.yml`)
- Test: `tests/test_page.py`, `site/report_test.go`

**Interfaces:**
- Produces in `page.json`: `causes: {"own": int, "inherited": int, "expected": int, "documented": int, "base": str}`, counted over confirmed issues; `tracker: {"tracked": int, "untracked": int, "own_tracked": int, "own_untracked": int}`; issue field `expected: str` (the reason, empty if none); `page["expected"]` lists expected issues.
- Precedence when a bucket qualifies twice: withheld, then expected, then inherited, then own.

- [ ] **Step 1: Write the failing tests.**
```python
def test_causes_count_confirmed_issues_by_cause():        # fixture: own, inherited (inherit.json), expected (review.yml)
def test_tracker_counts_links_overall_and_for_own():      # issue links from review.yml buckets.<id>.issue
def test_a_bucket_counts_under_one_cause():               # expected + inherited counts as expected; withheld counts nowhere public
def test_expected_issues_carry_their_reason_and_list():   # page["expected"] and issue["expected"]
```
```go
func TestCausesAndTrackerPanelRenders(t *testing.T)       // temper.Covers(t, "site.compatibility_published"): counts and labels appear
```
- [ ] **Step 2: Run and watch them fail.**
- [ ] **Step 3: Implement, then regenerate the golden pages with `oracle page`.** On the site, add a "Where the differences come from" panel after "What a difference means for your app": own, inherited from `causes.base`, expected and documented, then tracked versus not tracked. The site formats only. An old snapshot without `causes` hides the panel.
- [ ] **Step 4: Run the oracle suite, `go test ./...` and `make check-matrix`, and check that `git diff --exit-code origin/main -- site/reports/` prints nothing.**
- [ ] **Step 5: Commit** with the message `compat, site: page.json counts issues by cause and tracker coverage; review.yml marks expected differences`.

### Task 3: The PDF renderer

**Files:**
- Create: `compat/postgres/recipe/pdf/Dockerfile`, `requirements.txt` (moved from compat-results `reportgen`), `pdf/__init__.py`, `pdf/__main__.py`, `pdf/render.py`, `pdf/templates/report.html`, `pdf/templates/print.css`, `pdf/fonts/*` (copied with their OFL files), `tests/test_render.py`
- Modify: `compat/postgres/compose.yml` (a `pdf` service: build `recipe/pdf`, mounts `./recipe/pdf:/pdf` and the results)

**Interfaces:**
- Consumes: `page.json` from Tasks 1–2.
- Produces: `pdf.render(page: dict, mode: str) -> bytes`, where `mode` is `"teaser"` or `"full"`. `python -m pdf PAGE_DIR` writes `teaser.pdf` and `report.pdf` into `PAGE_DIR`.

- [ ] **Step 1: Write the failing tests** (in the pdf container, from the golden acmedb `page.json`).
```python
def test_full_report_sections_appear_in_order():   # "Results at a glance", "Top findings", "Every finding", "Inherited", "Method" in that order (pypdf text)
def test_teaser_stops_after_top_findings():         # teaser has "Top findings", not "Every finding"
def test_renders_the_same_bytes_twice():            # render(page, "full") == render(page, "full")
def test_withheld_section_only_in_a_private_page(): # a page with withheld issues shows "Withheld from public pages"; acmedb public page doesn't
def test_renders_an_empty_report():                 # no findings, no biggest, no causes: renders, says "None"
def test_long_sql_wraps_inside_the_page():          # a 2,000-character statement: every extracted line fits the page width
```
- [ ] **Step 2: Run and watch them fail** (`docker compose run --rm --no-deps -T pdf pytest -q tests`).
- [ ] **Step 3: Implement.** Jinja2 templates mirror `site/templates/compat-report.html`, section for section, with bars in HTML and CSS. The colour tokens are copied from `site/style.css`, and a test compares the two token blocks.
- [ ] **Step 4: Run the pdf tests.** Expected: all pass.
- [ ] **Step 5: Commit** with the message `compat: the report PDF, rendered from page.json by temper`.

### Task 4: The make target

**Files:**
- Modify: `Makefile` (`pdf-compat-report` and `.PHONY`)

- [ ] **Step 1: Add `make pdf-compat-report SUBJECT= RESULTS=`.** It runs `oracle page SUBJECT /results/reports/SUBJECT /results/reports/SUBJECT/private --private`, then `pdf` on that folder, so `teaser.pdf` and `report.pdf` land in `RESULTS/postgres/reports/SUBJECT/private/`.
- [ ] **Step 2: Run it for pg_duckdb.release against the results checkout.** Expected: two PDFs, and `git status` in temper shows nothing new.
- [ ] **Step 3: Run `make check-matrix`, then commit** with the message `compat: make pdf-compat-report renders a report's PDFs into the results checkout`. Open the PR.

### Task 5: YugabyteDB's PDF (private, after the PR merges)

- [ ] **Step 1:** Draft `postgres/reports/yugabyte.release/review.yml` with status `private`, the report id, held_up, teaser picks (no crash), impact sentences, `expected` from the 22 setup calls, and issue links from the 53 strong tracker calls. Show it to the user before rendering anything for sending.
- [ ] **Step 2:** Run `make pdf-compat-report SUBJECT=yugabyte.release RESULTS=…`. Commit the review file and PDFs on a compat-results branch, and open a private PR.

### Task 6: Retire reportgen

- [ ] **Step 1:** Compare pg_duckdb's temper PDF with its `reportgen` PDF. List any content `reportgen` had that the new one lacks, and add it to Task 3's templates if it matters.
- [ ] **Step 2:** In compat-results, remove `reportgen/`, its Compose service and the `make pdf` target. Open a PR.
