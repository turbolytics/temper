# Confirmed Findings and Public Compatibility Reports Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Confirm every finding group 10 times on fresh servers, and publish a report page per product whose `review.yml` says `status: published`.

**Architecture:** Confirmation is a new oracle command, `oracle confirm`, that reruns each bucket's isolated check (`alone.run_alone`) once per round. A Makefile target runs 10 rounds, each on freshly created containers, then tallies `confirm.json` beside `report.json`. Publishing is a Go command in the site package. It copies a filtered snapshot of `report.json`, `buckets.json`, `confirm.json` and `review.yml` into `site/reports/postgres-17/<subject>/`, and the site renders one page per snapshot.

**Tech Stack:** Python 3 (oracle, psycopg, pytest), Go (site, `gopkg.in/yaml.v3`, html/template), Docker Compose, Make.

**Spec:** `docs/superpowers/specs/2026-11-30-compat-confirm-and-public-reports-design.md`

## Global Constraints

- Work on a branch from `main`, after the design PR (#84) merges: `compat-confirm-publish`. Push over HTTPS with `git -c credential.helper='!gh auth git-credential' push`. Stop at the open PR: merging is the user's.
- No results in the temper repository. Tests use fictional products, `acmedb` and `zebradb`, never a real one.
- A withheld bucket's id, statement, locations and reason never reach a file under `site/reports/`.
- `review.yml` can't set a number. Every count on the page comes from `report.json`, `buckets.json` or `confirm.json`.
- The call-to-action text is fixed in the template, and identical on every report:
  `Want this for your product? We run the same check privately on your versions and your customers' workloads, then rerun it on every release.` followed by a `Get in touch` link to the site's existing contact link (`.ReportRequest`), then the line `Maintainers: corrections welcome. Reply on <discussion> or open an issue.`
- Confirmation labels: 10 of 10 is `Confirmed 10/10`. 1 to 9 is `Intermittent, n/10`. 0 is `Didn't reproduce alone`.
- Ruling against the design's "Temper declarations" section: the compat project's `temper/features.yml` declares subjects only, and the oracle's pytest tests record no Temper coverage (as in #77 to #83). So confirmation gets no feature there. The site feature `site.compatibility_published` does get one (Task 4).
- `METHOD` doesn't change: confirmation adds evidence and changes no outcome or score.
- Page copy follows the site voice: plain sentences, active voice, no semicolons, each term defined before use.
- Oracle tests: `cd compat/postgres && docker compose run --rm oracle pytest -q` (a running stack works too: `docker compose -p <project> run --rm --no-deps oracle pytest -q`). Site and Go: `go test ./...`. Before the PR: `make matrix`, then commit `temper/status/` and `MATRIX.md`. `make check-matrix` must exit 0.

## Review Focus

1. **The ledger was rerun after `buckets.json` was written.** A bucket's stored position then points at a different statement. `oracle confirm` must refuse with the bucket id, not confirm the wrong statement. Test in Task 2.
2. **A round stops partway**, for example when Docker restarts. Rerunning that round finishes only the buckets it hasn't recorded. It never adds a second line for a bucket in the same round. Test in Task 2.
3. **`review.yml` names a withheld or inherited bucket that isn't in `buckets.json`.** Publishing fails and names the id. Test in Task 4.
4. **A product is published a second time** after a rerun drops a file or a bucket. The snapshot directory is replaced whole, so no stale file survives. Test in Task 4.
5. **A published report has no `confirm.json`, or no bucket is 10/10.** The page says "No finding is confirmed yet" and lists nothing as confirmed. Test in Task 5.

## File Structure

| File | Responsibility |
|---|---|
| `compat/postgres/recipe/oracle/compat/buckets.py` | Adds each bucket's ledger positions. |
| `compat/postgres/recipe/oracle/compat/confirm.py` (new) | One round, the tally and the single-bucket repro. |
| `compat/postgres/recipe/oracle/compat/__main__.py` | Registers `confirm`. |
| `compat/postgres/recipe/oracle/compat/subjects.py` | `services(subject)`, and `oracle subjects --services`. |
| `Makefile` | `confirm-compat-postgres` and `publish-compat-report`. |
| `compat/postgres/README.md` | A "Confirmation" section. |
| `temper/features.yml` | `site.compatibility_published`. |
| `site/report.go` (new) | Loads published snapshots into page data. |
| `site/publish.go` (new) | Writes a filtered snapshot. `-publish-report` flag in `site/main.go`. |
| `site/templates/compat-report.html` (new) | The report page. |
| `site/build.go`, `site/templates/compatibility.html` | One page per snapshot, and the list of published reports. |
| `site/compat_test.go`, `site/report_test.go`, `site/publish_test.go` | Tests. `site/testdata/reports/` holds the fixtures. |
| compat-results `reportgen/model.py` (private repo) | Accepts and checks the new `review.yml` keys. |

---

### Task 1: Buckets carry their ledger positions

**Files:**
- Modify: `compat/postgres/recipe/oracle/compat/buckets.py` (`build`)
- Test: `compat/postgres/recipe/oracle/tests/test_buckets.py`

**Interfaces:**
- Consumes: `build(lines, passed, failed, weights)`, where `lines` is the whole ledger in order, as `verdict.load_outcomes` returns it.
- Produces: every bucket gains `"positions": [int]` (the members' ledger indices, in member order), and `representative["n"]` (the representative's index). Bucket ids don't change.

- [ ] **Step 1: Write the failing tests**

```python
def test_buckets_record_ledger_positions():
    lines = [_line("f", 1, "match"), _line("f", 2, "differs"), _line("f", 2, "differs")]  # same file and line
    b = buckets.build(lines, set(), {"sql.function/x"}, {})[0]
    assert b["positions"] == [1, 2]
    assert b["representative"]["n"] in (1, 2)
    assert lines[b["representative"]["n"]]["sql"] == b["representative"]["sql"]

def test_positions_leave_bucket_ids_unchanged():
    lines = [_line("f", 1, "differs")]
    with_pos = buckets.build(lines, set(), {"sql.function/x"}, {})[0]
    assert with_pos["id"] == EXPECTED_ID  # paste the id that build gives before this change
```

Use the file's existing line helper, or add `_line(file, line, outcome)` returning a minimal differing line with `refs=["sql.function/x"]`. Give the two lines on `("f", 2)` different `sql`.

- [ ] **Step 2: Run them and watch them fail**

Run: `docker compose -p <stack> run --rm --no-deps oracle pytest -q tests/test_buckets.py -k positions`
Expected: FAIL with `KeyError: 'positions'`

- [ ] **Step 3: Implement in `build`**

Enumerate `lines` and carry each line's index next to it through the grouping. Keep the existing member sort, sort the positions with it, and set `representative["n"]` from the chosen representative.

- [ ] **Step 4: Run the oracle suite**

Run: `docker compose -p <stack> run --rm --no-deps oracle pytest -q`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add compat/postgres/recipe/oracle/compat/buckets.py compat/postgres/recipe/oracle/tests/test_buckets.py
git commit -m "compat: buckets record their members' ledger positions"
```

### Task 2: `oracle confirm`

**Files:**
- Create: `compat/postgres/recipe/oracle/compat/confirm.py`
- Modify: `compat/postgres/recipe/oracle/compat/__main__.py` (add `"confirm": "confirm"`)
- Test: `compat/postgres/recipe/oracle/tests/test_confirm.py`

**Interfaces:**
- Consumes:
  - `buckets.json` (Task 1).
  - `alone.run_alone(subject, setup, target, inputs, timeout_ms, sql=, roles=) -> dict`
  - `alone._setup_indices`, `alone._inputs` and `alone._index`, called as `alone.check` calls them.
  - `replay.compare(a, b, is_ordered, sql)`, `replay.answer_key`, `replay._same`, `replay._masked`.
  - `buckets.kind` and `buckets.signature`.
- Produces:
  - `pick(bucket: dict, lines: list) -> int`: `representative["n"]` when that line's `isolated.result` is `"root"`, else the first position whose line is root, else `representative["n"]`.
  - `reproduces(line: dict, bucket: dict, alone: dict) -> tuple[bool, str]`: returns `(True, "")`, or `(False, why)`.
  - `run_round(subject, ledger: Path, reports: Path, run=alone.run_alone) -> int`: the round number written.
  - `tally(subject, ledger: Path) -> dict`: `{id: {"confirmed", "runs", "statement", "misses"}}`.
  - CLI:
    - `oracle confirm <subject> --round [ledger] [reports]`: runs the next round. `reports` defaults to `/results/reports/<subject>`.
    - `oracle confirm <subject> --tally <reports-dir> [ledger]`: writes `<reports-dir>/confirm.json`.
    - `oracle confirm <subject> --bucket <id> [ledger] [reports]`: prints the setup, statement and both answers. Exits 1 when the bucket reproduces, 0 when it doesn't.
  - Round files: `ledger/<subject>/confirm/round-<n>.jsonl`, one line per bucket: `{"id", "n", "reproduced": bool, "why": str}`.

Rules `reproduces` applies, in order. The why strings are fixed:
1. `alone["error"]` is set. For a `crash` bucket, an error starting with `the product's connection dropped` counts as reproduced. Any other error is a miss, and the error text is the why.
2. a doesn't match a2 (`replay._same(_masked(a), _masked(a2), ordered)`): `PostgreSQL disagreed with itself`.
3. `answer_key(a, ordered) != line["akey"]`: `PostgreSQL's answer changed`.
4. Make `outcome, reason = replay.compare(a, b, ordered, sql)`. Build `{"outcome": outcome, "reason": reason, "a": a, "b": b}`. If `kind` differs from `bucket["type"]`, or `signature` differs from `bucket["signature"]`: `the product failed differently: <signature>`.
5. Otherwise it reproduced.

- [ ] **Step 1: Write the failing tests** (no database: pass a fake `run`)

```python
def test_a_bucket_that_reproduces_every_round_is_ten_of_ten(tmp_path): ...
    # write a ledger and buckets.json with one silent bucket. The fake run returns
    # a = a2 = the ledger's answer and b = a different row. Run 10 rounds, then tally.
    assert tally("s", ledger)[bid] == {"confirmed": 10, "runs": 10, "statement": "f:2", "misses": []}

def test_a_different_failure_is_a_miss(tmp_path): ...
    # the fake run makes b an error, so kind becomes wrong_error and doesn't match silent
    ok, why = reproduces(line, bucket, alone)
    assert not ok and why.startswith("the product failed differently: ")

def test_a_crash_bucket_reproduces_when_the_connection_drops(): ...
    assert reproduces(line, crash_bucket, {"error": "the product's connection dropped: server closed"}) == (True, "")

def test_postgres_changing_its_answer_is_a_miss(): ...
    assert reproduces(line, bucket, alone_with_other_a)[1] == "PostgreSQL's answer changed"

def test_pick_prefers_a_root_member(): ...
    assert pick(bucket_whose_rep_is_unverified, lines) == first_root_position

def test_a_stopped_round_resumes_without_doubling(tmp_path): ...
    # a fake run that raises after the first bucket, then a second call
    lines = (ledger / "s" / "confirm" / "round-1.jsonl").read_text().splitlines()
    assert sorted(json.loads(l)["id"] for l in lines) == sorted(all_ids)  # each id once

def test_a_bucket_whose_position_moved_is_refused(tmp_path): ...
    # buckets.json's representative sql differs from ledger[n]["sql"]
    with pytest.raises(SystemExit, match=bid): run_round("s", ledger, reports, run=fake)
```

- [ ] **Step 2: Run them and watch them fail**

Run: `docker compose -p <stack> run --rm --no-deps oracle pytest -q tests/test_confirm.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'compat.confirm'`

- [ ] **Step 3: Implement `compat/confirm.py`**

`run_round` loads the ledger and the corpus statements as `alone.check` does. A round is "the next one" when the highest-numbered round file covers every bucket. Otherwise it resumes that file. It appends one line per bucket and flushes after each, so a stop loses at most one bucket. Before running anything, it checks every bucket: `lines[n]["file"]`, `lines[n]["line"]` and `lines[n]["sql"]` must equal the representative's. Otherwise it exits with `buckets.json is older than the ledger: bucket <id>`. `tally` counts `reproduced` per id across round files, and records each miss as `{"round": n, "why": why}`.

- [ ] **Step 4: Run the oracle suite**

Run: `docker compose -p <stack> run --rm --no-deps oracle pytest -q`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add compat/postgres/recipe/oracle/compat/confirm.py compat/postgres/recipe/oracle/compat/__main__.py compat/postgres/recipe/oracle/tests/test_confirm.py
git commit -m "compat: oracle confirm reruns each bucket's isolated check and tallies confirm.json"
```

### Task 3: Ten rounds on fresh servers

**Files:**
- Modify: `compat/postgres/recipe/oracle/compat/subjects.py` (`services`, and `--services` in `main`)
- Modify: `Makefile` (target `confirm-compat-postgres`, add it to `.PHONY`)
- Modify: `compat/postgres/README.md` (new "Confirmation" section, after "Buckets and bug score")
- Test: `compat/postgres/recipe/oracle/tests/test_subjects.py`

**Interfaces:**
- Consumes: the subject-to-services map the generated scenario already prints (`compat.yml`'s `subjects:` block).
- Produces:
  - `services(subject: str) -> list[str]`, for example `["reference", "pg_duckdb_a", "pg_duckdb_a2", "pg_duckdb"]` for `pg_duckdb.release`.
  - `oracle subjects --services <subject>` prints them, space-separated.

Ruling against the design: the design named a temper scenario, `compat.confirm`. A temper scenario must decide what it covers, and confirmation decides no feature or lattice member. So the rounds run through Docker Compose directly. Each round still gets fresh servers.

- [ ] **Step 1: Write the failing test**

```python
def test_services_match_the_scenario():
    from compat.subjects import services, scenario
    assert services("pg_duckdb.release") == ["reference", "pg_duckdb_a", "pg_duckdb_a2", "pg_duckdb"]
    for s in SUBJECTS:
        assert all(name in scenario(INV) for name in services(s))
```

- [ ] **Step 2: Run it and watch it fail**

Run: `docker compose -p <stack> run --rm --no-deps oracle pytest -q tests/test_subjects.py -k services`
Expected: FAIL with `ImportError: cannot import name 'services'`

- [ ] **Step 3: Implement `services`**, and make `scenario()` print its `subjects:` map from `services`, so both have one source.

- [ ] **Step 4: Add the Makefile target**

```make
# Confirm every bucket: ROUNDS rounds, each on freshly created servers.
#   make confirm-compat-postgres SUBJECT=pg_duckdb.release RESULTS=../compat-results
ROUNDS ?= 10
confirm-compat-postgres:
	@test -n "$(RESULTS)" -a -n "$(SUBJECT)" || { echo "set SUBJECT and RESULTS"; exit 2; }
	set -e; svc=$$(docker compose -f $(COMPAT)/compose.yml run --rm --no-deps oracle subjects --services $(SUBJECT)); \
	for r in $$(seq 1 $(ROUNDS)); do \
		docker compose -p compat-confirm -f $(COMPAT)/compose.yml up -d --wait --force-recreate --renew-anon-volumes $$svc; \
		COMPAT_LEDGER=$(abspath $(RESULTS))/postgres/ledger docker compose -p compat-confirm -f $(COMPAT)/compose.yml run --rm \
			-v $(abspath $(RESULTS))/postgres:/results oracle confirm $(SUBJECT) --round; \
		docker compose -p compat-confirm -f $(COMPAT)/compose.yml down -v; \
	done; \
	COMPAT_LEDGER=$(abspath $(RESULTS))/postgres/ledger docker compose -f $(COMPAT)/compose.yml run --rm --no-deps \
		-v $(abspath $(RESULTS))/postgres:/results oracle confirm $(SUBJECT) --tally /results/reports/$(SUBJECT)
```

If `--wait` isn't supported because a service lacks a health check, wait the way `compat.replay`'s `up` step does. Record the choice as a ruling.

- [ ] **Step 5: Smoke test with 2 rounds on the reference subject**

Run: `make confirm-compat-postgres SUBJECT=postgres.reference RESULTS=<scratch results checkout> ROUNDS=2`
Expected: two round files. A `confirm.json` where every bucket is 0/2, or `{}` when the reference has no buckets. PostgreSQL against itself reproduces nothing.

- [ ] **Step 6: Write the README section.** Cover what a round does, the three labels and the command. Then commit:

```bash
git add Makefile compat/postgres/README.md compat/postgres/recipe/oracle/compat/subjects.py compat/postgres/recipe/oracle/tests/test_subjects.py compat/postgres/temper/scenarios/compat.yml
git commit -m "compat: confirm-compat-postgres runs ten rounds on fresh servers"
```

### Task 4: Publishing a snapshot

**Files:**
- Modify: `temper/features.yml` (add `site.compatibility_published`, `requires: [unit]`, described as: "Publishes a product's compatibility report: a snapshot of its four inputs, with withheld findings removed, and a page built from it.")
- Create: `site/report.go`, `site/publish.go`
- Modify: `site/main.go` (flag `-publish-report <src> -out <dst>`)
- Test: `site/publish_test.go`. Fixtures in `site/testdata/reports/postgres-17/acmedb.release/` and `site/testdata/reports/postgres-17/zebradb.release/`, each a publish *source* (`status: published`, with one `withheld` and one `inherited` bucket) with a `report.json`, `buckets.json`, `confirm.json` and `review.yml`, shaped like the oracle's output and using fictional numbers.

**Interfaces:**
- Produces:
  - `type review struct` with yaml fields for every key: the existing `name`, `version`, `report_id`, `status`, `tested`, `teaser`, `buckets`, `corrections`, plus `held_up string`, `withheld map[string]string`, `inherited map[string]string`, `review struct{Shared, Where string}` and `discussion string`. A snapshot's `review.yml` instead holds `withheld_count int` and no `withheld`.
  - `publish(src, dst string) error`.
  - `loadSnapshot(dir string) (pubReport, error)`.
  - `type pubReport struct`: everything the page needs, with buckets already split into `Confirmed`, `Intermittent` and `NotReproduced`, in rank order.

`publish` rules:
1. Fail unless `status` is `published`.
2. Fail unless `held_up`, `review.shared`, `review.where` and `discussion` are set.
3. Fail when a `withheld` or `inherited` id isn't in `buckets.json`, naming the id.
4. Remove withheld buckets from `buckets.json`. Remove their `issue`/`impact` notes and teaser entries from `review.yml`, and their entries from `confirm.json`. Write `withheld_count` in place of `withheld`.
5. Write to a temporary directory next to `dst`, then replace `dst` whole.
6. After writing, scan every snapshot file for each withheld id, representative statement, location and reason. Fail when any appears.

- [ ] **Step 1: Write the failing tests**

```go
func TestPublishRefusesAnUnpublishedReport(t *testing.T)    // status: private -> error containing "status"
func TestPublishRemovesWithheldFindingsEverywhere(t *testing.T) // grep every dst file: no id, sql, location or reason
func TestPublishNamesAnUnknownWithheldID(t *testing.T)       // error contains the id
func TestPublishReplacesTheSnapshotWhole(t *testing.T)       // a stale file in dst is gone afterwards
func TestPublishRequiresTheReviewNote(t *testing.T)          // missing review.shared -> error
```

Each calls `temper.Covers(t, "site.compatibility_published")`.

- [ ] **Step 2: Run them and watch them fail**

Run: `go test ./site/ -run Publish`
Expected: FAIL, `undefined: publish`

- [ ] **Step 3: Implement `site/report.go` types and `site/publish.go`**, then wire the flag in `site/main.go`.

- [ ] **Step 4: Run the site tests**

Run: `go test ./site/`
Expected: ok

- [ ] **Step 5: Commit**

```bash
git add temper/features.yml site/report.go site/publish.go site/main.go site/publish_test.go site/testdata
git commit -m "site: publish a compatibility report snapshot with withheld findings removed"
```

### Task 5: The report page

**Files:**
- Create: `site/templates/compat-report.html`
- Modify: `site/build.go` (one page per directory under `site/reports/postgres-17/`), `site/templates/compatibility.html` (the list of published reports, shown only when there's at least one)
- Modify: `site/compat_test.go` (`TestCompatibilityPagesNameNoSystem`)
- Modify: `Makefile` (target `publish-compat-report`, add it to `.PHONY`)
- Test: `site/report_test.go`

**Interfaces:**
- Consumes: `loadSnapshot` and `pubReport` (Task 4).
- Produces:
  - Pages at `compatibility/postgres-17/<name>-<version>/index.html`, where `name` and `version` come from `review.yml`.
  - `Options.Reports string`: the snapshot root. It defaults to `site/reports` under `Root`, and tests point it at a temporary directory into which they first `publish` both fixtures, so the pages are always built from real snapshots.

Section order and contents are the spec's "The page, top to bottom", items 1 to 8. Fixed copy:
- Cards for the top 25 confirmed findings, then a compact table: rank, outcome, feature, statements, issue.
- Empty findings: `No finding is confirmed yet.`
- Withheld: `<n> finding(s) withheld until the maintainers have handled them.` Shown only when n > 0.
- Review note: `Shared with the maintainers on <shared> in <where>.` plus ` Their corrections are included.` only when `corrections` isn't empty.
- Each finding's reproduce command: `oracle confirm <subject> --bucket <id>`.
- Downloads: link the snapshot's `buckets.json`, and write a `findings.csv` (rank, id, type, outcome, feature, statements, test-suite statements, confirmed, issue, inherited) beside the page.

- [ ] **Step 1: Write the failing tests**

```go
func TestReportListsEveryConfirmedFindingInRankOrder(t *testing.T) // ranks on the page == confirmed ranks from the fixture, sorted
func TestIntermittentFindingsOnlyInTheirSection(t *testing.T)
func TestReportCountsMatchItsInputs(t *testing.T)               // score, coverage, crashes, silent (confirmed and total)
func TestCallToActionIsTheSameOnEveryReport(t *testing.T)       // acmedb's and zebradb's CTA blocks are byte-identical
func TestReviewNoteMentionsCorrectionsOnlyWhenThereAreSome(t *testing.T)
func TestReportWithNothingConfirmedSaysSo(t *testing.T)         // fixture copy with confirm.json removed
func TestCompatibilityIndexListsPublishedReports(t *testing.T)
```

Change `TestCompatibilityPagesNameNoSystem`: the method and inventory pages name no product. The index may name exactly the products with a snapshot. Use the real `site/reports`, which is empty until a publish, so the forbidden list still applies in full.

- [ ] **Step 2: Run them and watch them fail**

Run: `go test ./site/ -run 'Report|CallToAction|Review|Compatibility'`
Expected: FAIL, the pages don't exist

- [ ] **Step 3: Implement the template and the build wiring**, following the existing compat templates' structure and classes. Add the Makefile target:

```make
# Publish one product's report: needs status: published in its review.yml.
#   make publish-compat-report SUBJECT=pg_duckdb.release RESULTS=../compat-results
publish-compat-report:
	@test -n "$(RESULTS)" -a -n "$(SUBJECT)" || { echo "set SUBJECT and RESULTS"; exit 2; }
	go run ./site -publish-report $(abspath $(RESULTS))/postgres/reports/$(SUBJECT) -out site/reports/postgres-17/$(SUBJECT)
```

- [ ] **Step 4: Run everything**

Run: `go test ./... && make matrix && make check-matrix`
Expected: ok. The matrix shows `site.compatibility_published` covered and 0 failing.

- [ ] **Step 5: Commit, push, open the PR**

```bash
git add site Makefile temper/status MATRIX.md
git commit -m "site: a page per published compatibility report"
git -c credential.helper='!gh auth git-credential' push -u https://github.com/turbolytics/temper.git compat-confirm-publish
```

Open the PR against `main`. The body must contain no product results. Stop there.

### Task 6: The PDF reads the new keys (private repo)

**Files:**
- Modify: compat-results `reportgen/model.py` (`OPTIONAL`, and checks in `load`)
- Test: compat-results `reportgen/tests/test_model.py`

**Interfaces:**
- Produces: `review.yml` with `held_up`, `withheld`, `inherited`, `review` and `discussion` loads without error. A `withheld` or `inherited` id missing from `buckets.json` raises `ReviewError` naming it. `Finding` gains `inherited: str | None`. The PDF's evidence card shows `Inherited: <url>` when it's set. The private PDF still shows withheld findings, because it goes to the vendor.

- [ ] **Step 1: Write the failing tests**

```python
def test_new_review_keys_load(fixture_dir): ...      # adds all five keys; load() succeeds
def test_unknown_inherited_id_fails(fixture_dir): ...
    with pytest.raises(ReviewError, match="nope"): load(fixture_dir)
def test_inherited_finding_shows_its_link(fixture_dir): ...  # flat(render(..., "full")) contains "Inherited: https://..."
```

- [ ] **Step 2: Run them and watch them fail**

Run: `docker compose run --rm reportgen pytest -q reportgen/tests -k "review_keys or inherited"`
Expected: FAIL, `review.yml can't set held_up`

- [ ] **Step 3: Implement it**, then run `make pdf-test` (all pass) and re-render pg_duckdb (`make pdf SUBJECT=pg_duckdb.release`). The teaser must stay 1 page.

- [ ] **Step 4: Commit and push** to a branch from compat-results `main`, or to `pdf-reports` if PR #1 is still open. Check the PR's state first.

```bash
git commit -am "reportgen: read held_up, withheld, inherited, review and discussion from review.yml"
```
