# Journeys (dbt, Postgres-compatible report) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the `journeys/dbt/` test path and publish the Postgres-compatible dbt-onboarding report (5 journeys × 4 subjects), reusing the compat results→page→site pipeline.

**Architecture:** A self-contained Temper project `journeys/dbt/` beside `compat/postgres/`. A Python oracle (`python -m journeys <cmd>`) brings a subject up with docker compose, runs each journey's committed steps live with real dbt K times on fresh state, records a per-step/per-run ledger to the private compat-results repo, then a `page` command folds the ledger + a hand-written `review.yml` + a report manifest into one `page.json` per report. The Go site renders that `page.json` the way `site/report.go` renders a compat report; it computes nothing.

**Tech Stack:** Python 3 (oracle, mirrors `compat/postgres/recipe/oracle/compat`), Docker Compose, dbt-core 1.x + adapters, Go `html/template` (site), Temper (`temper.yml`, `features.yml`, `temper.Covers`).

**Spec:** `docs/superpowers/specs/2026-12-03-journeys-design.md` (read it alongside this plan)

## Global Constraints

- New behavior gets a feature in `journeys/dbt/temper/features.yml` **before** the code; every Go test states what it proves with `temper.Covers`; `make matrix` and `make check-matrix` exit 0 before finishing. (AGENTS.md)
- No logic on the site. The pipeline writes every count, label, order and verdict into `page.json`; the Go site only renders. A computed value in a template is a defect. ([[feedback-no-logic-on-site]])
- Results are private. The method lives in `journeys/dbt/`; the ledger and generated outputs live only in the compat-results repo. No ledger edits outside the pipeline. ([[feedback-results-repo-has-no-code]], [[feedback-no-ledger-edits-outside-pipeline]])
- Attribution is required: every journey step carries `quote`, `source`, `read`. A step missing any of the three fails the loader.
- Determinism: product image digests, dbt-core/adapter versions, project commits and seed data are pinned. The only non-deterministic input is the one-time mining, frozen into the committed journey file.
- Default `K = 5` repeats per journey × subject, each on fresh state.
- PostgreSQL 17 is the Postgres-compatible report's row-level answer key; a journey that does not complete on PostgreSQL is **invalid** (broken journey), never a product finding.
- Credentialed-subject secrets are git-ignored, mode 600, and never written to the ledger, logs or `page.json`. (Not exercised by this plan's four subjects, but the redaction code path is.)
- Prose follows [[feedback-google-tech-writing]] and [[feedback-no-temper-jargon-in-prose]]; vendor-facing copy never counts what is not tracked ([[feedback-compat-pages-for-executives]]).

## Review Focus

- **Server crash mid-run (YugabyteDB #34630):** `dbt run` drops connections and the backend segfaults. The runner must record the step as `stopped` with a crash count and let the journey end `stopped at <phase>`, never hang or mislabel it `passed`. → Task 6.
- **Wrong result with exit 0 (pg_duckdb #1098):** a step exits 0 but a compared table differs from PostgreSQL. The step is `wrong result` and the journey **continues**; it does not stop. → Task 3.
- **Connect refused is a finding, not an error (dbt 2 vs postgres adapter):** when the connect phase fails, every later step is `not reached` and the cell is a valid "onboarding blocked" result, not a pipeline failure. → Task 3.
- **Normalization never hides a real difference (anti-goal):** a table difference that no named rule covers is a `wrong result`, and the rule or the raw difference is named in the output. → Task 4.
- **A deliberately-empty cell is declared:** a journey not run on a subject renders as an exemption with a reason, never a blank or a false `passed`. → Task 7 + Task 8.

---

### Task 1: Project scaffold and the journey loader

**Files:**
- Create: `journeys/dbt/temper.yml`, `journeys/dbt/METHOD`, `journeys/dbt/README.md`, `journeys/dbt/.gitignore`
- Create: `journeys/dbt/recipe/oracle/oracle` (the `sh` shim), `recipe/oracle/journeys/__init__.py`, `recipe/oracle/journeys/__main__.py`, `recipe/oracle/journeys/load.py`
- Test: `journeys/dbt/recipe/oracle/tests/test_load.py`

**Interfaces:**
- Produces: `load.load_journey(path: str) -> Journey`, where `Journey` has `.id: str`, `.source: str`, `.commit: str`, `.phases: list[Phase]`; `Phase` has `.id: str`, `.steps: list[Step]`; `Step` has `.cmd: list[str]`, `.quote: str`, `.source: str`, `.read: str`, `.answer_key: list[str] | None`.
- Produces: `load.AttributionError` raised when a step lacks `quote`, `source` or `read`.
- Produces: the `__main__` dispatch table mapping command names to modules (`run`, `page`, `pytest`), mirroring `compat/recipe/oracle/compat/__main__.py`.

- [ ] **Step 1: Write the failing tests** in `test_load.py`:
  - `test_loads_phases_and_steps_in_order`: a fixture journey with phases `connect, load, build` loads with phases and steps in file order.
  - `test_step_without_quote_is_rejected`: a step missing `quote` raises `AttributionError`; same for missing `source` and missing `read`.
  - `test_answer_key_optional`: a step with no `answer_key` loads with `answer_key is None`; one with `answer_key: [customers, orders]` loads the list.
- [ ] **Step 2: Run the tests, verify they fail** — `cd journeys/dbt/recipe/oracle && ./oracle pytest -q tests/test_load.py` → FAIL (module/attr missing).
- [ ] **Step 3: Implement `load.py`** with the dataclasses and `load_journey`, raising `AttributionError` for any missing attribution field. Follow the `compat` oracle's style (stdlib + PyYAML as in `recipe/oracle/requirements.txt`).
- [ ] **Step 4: Scaffold the project** — `temper.yml` with one level `journeys` (description: each committed journey runs with real dbt against PostgreSQL and each subject, K times, and the outcomes are recorded); `METHOD` = `1.0.0`; the `oracle` shim exactly like compat's (`pytest` passthrough, else `python -m journeys`); `__main__.py` dispatch.
- [ ] **Step 5: Run the tests, verify they pass** — same command → PASS.
- [ ] **Step 6: Commit** — `git add journeys/dbt && git commit -m "feat(journeys): project scaffold and journey loader with attribution"`

---

### Task 2: Subject and report-manifest loaders

**Files:**
- Create: `recipe/oracle/journeys/subjects.py`, `recipe/oracle/journeys/reports.py`
- Create: the four subject files `journeys/dbt/subjects/{postgres.local,pg_duckdb,pg_clickhouse,yugabyte}.yml` and `journeys/dbt/reports/dbt-postgres.yml`
- Test: `recipe/oracle/tests/test_subjects.py`, `recipe/oracle/tests/test_reports.py`

**Interfaces:**
- Produces: `subjects.load_subject(path) -> Subject` with `.id`, `.adapter`, `.connect: dict`, `.fresh: dict`, `.teardown: dict | None`, `.label: str`.
- Produces: `reports.load_report(path) -> Report` with `.id`, `.title`, `.answer_key: str | None`, `.subjects: list[str]`.
- Consumes: nothing from other tasks.

- [ ] **Step 1: Write failing tests:**
  - `test_subject_reads_connect_and_fresh`: `postgres.local.yml` loads `adapter == "dbt-postgres"`, `connect["via"] == "compose"`, `fresh["new_database"] is True`.
  - `test_subject_id_is_compound`: `pg_duckdb` loads `id == "pg_duckdb"`; the id is taken from the file, not the path.
  - `test_report_lists_subjects_and_answer_key`: `dbt-postgres.yml` loads `answer_key == "postgres.local"` and `subjects == [postgres.local, pg_duckdb, pg_clickhouse, yugabyte]`.
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement `subjects.py` and `reports.py`;** write the four subject YAMLs and `dbt-postgres.yml` per the spec's "Subjects" and "Reports" sections (`postgres.local` = baseline/answer key; `pg_duckdb` sets `duckdb.force_execution`; `pg_clickhouse` loads data into ClickHouse in setup; `yugabyte` single yugabyted node). Reuse image digests from `compat/postgres/compose.yml` where the same product appears.
- [ ] **Step 4: Run, verify pass.**
- [ ] **Step 5: Commit** — `feat(journeys): subject and report-manifest loaders`.

---

### Task 3: Per-run step outcome (pure verdict)

**Files:**
- Create: `recipe/oracle/journeys/verdict.py`
- Test: `recipe/oracle/tests/test_verdict.py`

**Interfaces:**
- Consumes: `Step` (Task 1).
- Produces: `verdict.step_outcome(exit_code: int, comparison: Comparison | None) -> str` returning one of `"passed"`, `"wrong result"`, `"stopped"`. `Comparison` has `.equal: bool`.
- Produces: `verdict.journey_outcome(step_outcomes: list[str]) -> JourneyResult` with `.ending: str` (`"completed"`, `"completed with wrong results"`, or `"stopped at step N"`) and `.steps: list[str]` where steps after a `stopped` are `"not reached"`.

- [ ] **Step 1: Write failing tests:**
  - `test_exit_zero_no_key_is_passed`.
  - `test_exit_zero_unequal_is_wrong_result`: exit 0 + `comparison.equal is False` → `"wrong result"`.
  - `test_wrong_result_does_not_stop`: a step list `[passed, wrong result, passed]` ends `"completed with wrong results"` and no step is `not reached`.
  - `test_nonzero_exit_is_stopped`: exit 2 → `"stopped"`.
  - `test_stop_marks_later_not_reached`: `[passed, stopped, <pending>, <pending>]` → ending `"stopped at step 2"`, later steps `"not reached"`.
  - `test_connect_refused_is_stopped_at_step_1`: first step exits non-zero → `"stopped at step 1"`, all later `not reached` (the dbt-2-refuses-adapter shape).
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement `verdict.py`** as pure functions — no wall-clock, no randomness.
- [ ] **Step 4: Run, verify pass.**
- [ ] **Step 5: Commit** — `feat(journeys): pure per-run and per-journey verdict`.

---

### Task 4: Normalization rules and the answer-key comparison

**Files:**
- Create: `recipe/oracle/journeys/normalize.py`, `recipe/oracle/journeys/compare.py`
- Test: `recipe/oracle/tests/test_normalize.py`, `recipe/oracle/tests/test_compare.py`

**Interfaces:**
- Consumes: nothing from other tasks (operates on table rows as `list[dict]` and column type maps).
- Produces: `compare.compare_tables(product: Table, reference: Table, rules: list[str]) -> Comparison` with `.equal: bool`, `.rule_applied: str | None`, `.difference: str | None` (a human description when unequal). `Table` carries rows and a column→type map.
- Produces named rules in `normalize.py`: `type_alias`, `numeric_scale`, `row_order`.

- [ ] **Step 1: Write failing tests:**
  - `test_numeric_scale_equal`: `1040` vs `1040.0000` equal under `numeric_scale`.
  - `test_type_alias_timestamp`: equal timestamptz vs timestamp values equal under `type_alias`.
  - `test_row_order_multiset`: same rows in different order equal under `row_order` when no explicit order.
  - `test_uncovered_difference_is_unequal`: `64.65 - 3.65 = 61.00000000000001` vs `61.00` with only the three rules → `equal is False`, `rule_applied is None`, and `difference` names the row (the pg_duckdb #1098 shape; the anti-goal guard — nothing is silently normalized).
  - `test_rule_applied_is_named`: when a rule makes two tables equal, `rule_applied` is that rule's name.
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement `normalize.py` (each rule a named, documented function) and `compare.py`.** A difference no rule covers returns unequal with a named `difference`.
- [ ] **Step 4: Run, verify pass.**
- [ ] **Step 5: Commit** — `feat(journeys): normalization rules and answer-key comparison`.

---

### Task 5: The runner — run a journey K times against a subject, write the ledger

**Files:**
- Create: `recipe/oracle/journeys/run.py`, `recipe/oracle/journeys/runner_io.py` (docker compose up/down, dbt invocation, table fetch)
- Create: `journeys/dbt/compose.yml`, `journeys/dbt/recipe/runner/Dockerfile` (dbt-core 1.12.8 + adapters + the project at a pinned commit)
- Test: `recipe/oracle/tests/test_run.py`

**Interfaces:**
- Consumes: `load.Journey` (T1), `subjects.Subject` (T2), `verdict.step_outcome`/`journey_outcome` (T3), `compare.compare_tables` (T4).
- Produces: `run.run_cell(journey: Journey, subject: Subject, reference: Subject, k: int, io: RunnerIO) -> CellResult`. `CellResult` has `.runs: list[RunResult]`; `RunResult` has `.step_outcomes`, `.ending`, `.crash_count: int`, `.evidence: dict` (log refs, backtrace ref). `RunnerIO` is the injected seam that actually talks to Docker/dbt (so tests fake it).
- Produces: `run.write_ledger(cell: CellResult, path: str)` writing `runs.jsonl` (one line per run).

- [ ] **Step 1: Write failing tests with a fake `RunnerIO`** (no real Docker):
  - `test_runs_k_times_fresh_state`: K=5 calls `io.fresh()` 5 times and produces 5 runs.
  - `test_crash_recorded_not_raised`: a fake `io` whose `dbt run` returns non-zero + a dropped-connection signal records `stopped` with `crash_count >= 1` and ends the journey; later steps `not reached`; no exception escapes.
  - `test_wrong_result_continues`: a fake `io` returning exit 0 but an unequal answer-key table records `wrong result` and runs the remaining steps.
  - `test_ledger_roundtrips`: `write_ledger` then re-read yields the same per-step outcomes and crash counts.
  - `test_secret_not_in_ledger`: a subject with `connect.via == env` and a fake secret value never writes that value into `runs.jsonl` or evidence (redaction path).
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement `run.py` (pure orchestration over `RunnerIO`) and `runner_io.py` (the real Docker/dbt/table-fetch seam).** Name the Compose project per subject so it never collides with another session's containers, and tear down what it starts (spec Constraints). Write `compose.yml` and the runner `Dockerfile` pinning dbt-core 1.12.8 + adapters and the projects by commit.
- [ ] **Step 4: Run the unit tests, verify they pass.** (Live Docker is exercised in Task 9's end-to-end run, not here.)
- [ ] **Step 5: Commit** — `feat(journeys): K-repeat runner over an injected Docker/dbt seam`.

---

### Task 6: The `run` command and live smoke on one proven cell

**Files:**
- Modify: `recipe/oracle/journeys/__main__.py` (wire `run`)
- Create: `recipe/oracle/journeys/cli_run.py` (argv → load journey+subject, call `run.run_cell`, write ledger under `$JOURNEYS_LEDGER`)
- Test: `recipe/oracle/tests/test_cli_run.py`

**Interfaces:**
- Consumes: Task 5's `run_cell`/`write_ledger`.
- Produces: the CLI contract `oracle run --journey <id> --subject <id> --reference postgres.local --k <n> --out <dir>` writing `<dir>/ledger/<journey>.<subject>/runs.jsonl`.

- [ ] **Step 1: Write a failing test** `test_cli_run_writes_ledger_path`: invoking `cli_run.main([...])` with a fake `RunnerIO` injected writes the ledger at `<out>/ledger/<journey>.<subject>/runs.jsonl`.
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement `cli_run.py` and wire `run` into `__main__`.**
- [ ] **Step 4: Run the unit test, verify pass.**
- [ ] **Step 5: Live smoke (manual, recorded in the task):** build the runner image and run one proven cell against real Docker — `first-project` × `postgres.local`, K=1 — and confirm it completes; then `observability` × `yugabyte`, K=1, and confirm it records `stopped` with a crash count (the #34630 reproduction). Do not start K=5 reruns without the user's go-ahead ([[project-journeys-test-path]]). Capture the commands and outcomes in the commit message.
- [ ] **Step 6: Commit** — `feat(journeys): run command, live-smoked on postgres.local and yugabyte`.

---

### Task 7: The `page` command — ledger + review.yml + manifest → page.json

**Files:**
- Create: `recipe/oracle/journeys/page.py`
- Modify: `recipe/oracle/journeys/__main__.py` (wire `page`)
- Test: `recipe/oracle/tests/test_page.py` + a committed ledger fixture under `tests/fixtures/`

**Interfaces:**
- Consumes: the ledger (T5/T6), `reports.load_report` (T2), a hand-written `review.yml`.
- Produces: `oracle page --report dbt-postgres --results <dir> --out <site-dir>` writing one `page.json`. Define `PAGE_VERSION` (the page.json format string the site checks).
- Produces: `page.json` shape — top-level keys: `page_version`, `report_id`, `title`, `answer_key`, `journeys` (rows), `subjects` (columns, with `label`), `matrix` (cell = `{journey, subject, aggregate, distribution, exempt_reason?}`), `findings` (each with the phase/step, evidence refs, and the vendor issue it maps to), `review`, `method`, `summary`.

- [ ] **Step 1: Write failing tests against a committed ledger fixture:**
  - `test_aggregate_distribution`: a cell with 4 `stopped` + 1 `passed` runs renders `aggregate == "stopped"` and `distribution == {"stopped": 4, "passed": 1}` (the "crashed 4 of 5" shape).
  - `test_exempt_cell_has_reason`: a `(journey, subject)` not in the ledger but declared not-applicable renders `exempt_reason` set and no false `passed`.
  - `test_finding_links_issue`: a `wrong result` / `stopped` cell whose `review.yml` names an issue carries that issue in `findings`.
  - `test_invalid_when_postgres_incomplete`: if `postgres.local` did not complete a journey, that journey is marked `invalid` and emits no product finding for it.
  - `test_summary_counts_from_data`: the "N of 5 journeys break" line is computed in `page.py` and stored, not left to the site.
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement `page.py`** reading the manifest, the shared ledger and `review.yml`. The sparse grid comes from each journey's declared applicability; a non-applicable cell is emitted with its exemption reason (spec "Reports").
- [ ] **Step 4: Run, verify pass.**
- [ ] **Step 5: Commit** — `feat(journeys): page command folds ledger, review and manifest into page.json`.

---

### Task 8: Site rendering — three levels, fed entirely by page.json

**Files:**
- Create: `site/journeys.go`, `site/journeys_test.go`
- Create: `site/templates/journeys-report.html` (L1 matrix + L2 cell + L3 step; follow `compat-report.html`)
- Modify: `site/main.go`/`site/build.go` (register the journeys report route + nav), `site/journeys/<report-id>/page.json` (published input dir)
- Test: `site/journeys_test.go` with a golden `page.json` fixture

**Interfaces:**
- Consumes: `page.json` (T7), via a `journeysPage` struct with `pageVersion` checked against T7's `PAGE_VERSION`.
- Produces: a rendered report page; no computed values.

- [ ] **Step 1: Write failing Go tests** (each with `temper.Covers`):
  - `TestJourneysMatrixRendersDistribution`: a cell with `distribution {stopped:4,passed:1}` renders "stopped at Build (4/5)" exactly as `page.json` carries it.
  - `TestJourneysExemptCellRendersReason`: an exempt cell renders its reason, not a blank and not "passed".
  - `TestJourneysStepShowsAttribution`: L3 shows the quoted command, the source link and the date read.
  - `TestJourneysSiteComputesNothing`: a rejected page.json version (wrong `page_version`) is refused, proving the site reads the format it renders (mirror `report_test.go`).
- [ ] **Step 2: Run, verify fail** — `go test ./site/ -run TestJourneys`.
- [ ] **Step 3: Implement `journeys.go` + the template**, following `report.go`/`compat-report.html`. Register the route and a nav entry.
- [ ] **Step 4: Run, verify pass;** then `go run ./site` and eyeball the page locally.
- [ ] **Step 5: Commit** — `feat(site): render the dbt-postgres journeys report from page.json`.

---

### Task 9: Features, Makefile, end-to-end run, matrix

**Files:**
- Create: `journeys/dbt/temper/features.yml`, `journeys/dbt/temper/invariants.yml` (if the project level needs one)
- Modify: `Makefile` (add `journeys-dbt` and `publish-journeys-report`, mirroring `compat-postgres`/`publish-compat-report`)
- Modify: `MATRIX.md`, `temper/status/` (regenerated)

**Interfaces:**
- Consumes: everything above.
- Produces: `make journeys-dbt RESULTS=../compat-results` (runs all cells) and `make publish-journeys-report REPORT=dbt-postgres RESULTS=../compat-results` (writes `site/journeys/dbt-postgres/page.json`).

- [ ] **Step 1: Write `features.yml`** with `journeys.*` features named before their code is referenced: the loader + attribution rule, the subject/report loaders, the pure verdict and outcomes, the normalization rules, the K-repeat distribution, the answer-key comparison, the page builder, and `site.journeys` for the three UI levels. Each oracle test file and each Go test states the feature it proves with `temper.Covers`.
- [ ] **Step 2: Add the Makefile targets** following the compat pattern (per-subject Compose project, ledger under `$(RESULTS)`, oracle run in the container). `publish-journeys-report` runs `oracle page --report` and writes into `site/journeys/<report>/`.
- [ ] **Step 3: Full run (with the user's go-ahead):** `make journeys-dbt RESULTS=../compat-results` for the four subjects × available journeys at K=5. Confirm the YugabyteDB cell shows the crash distribution and the pg_duckdb cell shows the wrong-result. Do not start this long rerun without the go-ahead.
- [ ] **Step 4: Write `review.yml`** in compat-results: the narrative and the two issue mappings (#34630, #1098), attribution confirmed.
- [ ] **Step 5: Publish** — `make publish-journeys-report REPORT=dbt-postgres RESULTS=../compat-results`.
- [ ] **Step 6: `make matrix` and `make check-matrix`** — verify `check-matrix` exits 0; commit `temper/status/` and `MATRIX.md`.
- [ ] **Step 7: Commit** — `feat(journeys): features, Makefile targets, matrix; publish dbt-postgres report`.

---

### Task 10: Mine journeys 4 and 5 (research step, attributed)

**Files:**
- Create: `journeys/dbt/journeys/incremental.yml`, `journeys/dbt/journeys/snapshots.yml`
- Test: covered by Task 1's loader tests (attribution enforced) + a smoke run

**Interfaces:**
- Consumes: the loader (T1) and runner (T5/T6).

- [ ] **Step 1:** From dbt's official incremental-models and snapshots docs, transcribe the exact commands into step lists, each step with `quote`, `source` (the doc URL), and `read` (today's date). Pin the project commit.
- [ ] **Step 2:** Confirm both journeys complete on `postgres.local` (so they are valid), K=1 smoke.
- [ ] **Step 3: Commit** — `feat(journeys): add incremental-models and snapshots journeys, attributed`.
- [ ] **Step 4:** Re-run Task 9 Step 3/5 to include them in the published report (with the go-ahead).

---

## Self-Review

**1. Spec coverage.** Intent/two-reports → T2 (manifest) + T7 (page) + T8 (site). Attribution → T1. Product-as-SUT live runs → T5/T6. Determinism + K-repeats → T5. Answer key + normalization + anti-goal → T4. Step outcomes + endings → T3. Sparse grid + exemptions → T7/T8. Results model → T6/T7. Three-level UI → T8. Features/tests/matrix → T9. Five journeys (mining 4–5) → T10. Warehouse report is explicitly out of scope (a later second plan per the spec's rollout step 7). Covered.

**2. Step scan.** Each code step gives a signature + file; bodies appear only for the data shapes (page.json keys) the site contract fixes. Test steps give names + assertions with the spec's exact values (`1040`/`1040.0000`, `61.00000000000001`, `{stopped:4,passed:1}`). No "handle edge cases" lines.

**3. Type consistency.** `Comparison` is produced in T4 and consumed by `verdict.step_outcome` in T3 (T3 depends on T4's type — build order: T4 before the integration, but T3's unit tests use a local stub `Comparison` with `.equal`; the real type lands in T4 and matches). `CellResult`/`RunResult` defined in T5, consumed by T6 (`cli_run`) and T7 (`page`). `PAGE_VERSION` defined in T7, checked in T8. Names consistent.

**4. Review Focus.** Crash-mid-run → T6 `test_crash_recorded_not_raised`. Wrong-result-continues → T3 `test_wrong_result_does_not_stop` + T5 `test_wrong_result_continues`. Connect-refused-is-a-finding → T3 `test_connect_refused_is_stopped_at_step_1`. Normalization-hides-nothing → T4 `test_uncovered_difference_is_unequal`. Exempt-cell-declared → T7 `test_exempt_cell_has_reason` + T8 `TestJourneysExemptCellRendersReason`. All five pinned.

**5. Proportion.** The plan is shorter than the design doc and carries decisions (file layout, signatures, the page.json contract, the five guard tests), not program text. Good.

> One ordering note for the executor: T3's unit tests stub a minimal `Comparison` (just `.equal`); T4 defines the real `Comparison`. If you prefer, build T4 before T3 — they are otherwise independent.
