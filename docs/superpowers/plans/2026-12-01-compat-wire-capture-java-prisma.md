# Compatibility method 1.2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Record every application capture at the wire level, tag every corpus statement with a replay type (`text` only for now), add Hibernate ORM and Prisma as captured test suites, weight each app once, and release it all as method 1.2, then rerun YugabyteDB.

**Architecture:** A stdlib-only asyncio recording proxy (`oracle record`) runs as a `recorder` service in the `capture` profile between the app and the logging PostgreSQL server. The server log still feeds text replay unchanged, and the proxy writes `corpus/apps/APP.wire.jsonl.gz` beside it. The pipeline writes `corpus/apps.json` (names, versions, shares, the weights sentence), and the site only renders it.

**Tech Stack:** Python 3 (oracle, asyncio, pytest in the oracle container), Go (site), Docker Compose, shell (`recipe/capture.sh`, `apps/*/run.sh`), JDK + Gradle (Hibernate), Node + pnpm (Prisma).

**Spec:** `docs/superpowers/specs/2026-12-01-compat-wire-capture-java-prisma-design.md`

## Global Constraints

- Text replay must not change: the existing three apps' text comes from the server log exactly as today.
- The proxy relays bytes unchanged. Its only intervention: answer `SSLRequest` and `GSSENCRequest` with `N`.
- Recording file: `corpus/apps/APP.wire.jsonl.gz`, header line first (app, version, PostgreSQL version, recorder version, record count), then one line per message with fields `c`, `i`, `d` (`F` or `B`), `t` (type byte or `startup`), `b` (base64 bytes, type byte and length included).
- A recording over 50 MB compressed stays out of git: `corpus/apps/APP.wire.json` holds its sha256 and size, and the file goes to the private results repository.
- Replay type: `"text"` on every corpus file and every ledger line. A ledger line without `replay` reads as `"text"`.
- Display names: `hibernate` → `Hibernate ORM`, `prisma` → `Prisma`, next to `django` → `Django`, `psycopg` → `psycopg`, `pgdump` → `pg_dump`.
- Weights: each app counts once (approved 2026-12-01).
- Capture budget: under two hours per new app. What's left out is listed in its `run.sh`.
- `METHOD`: version `1.2`, with its release date and re-recorded control counts.
- After 1.2, only YugabyteDB is rerun. pg_duckdb stays on method 1.1, and its published snapshot must not change.
- The site computes nothing: names, shares and sentences come from files the pipeline writes.
- Results stay private. Corpus files (open-source test traffic) are public, as today.
- Google technical writing style in every comment, docstring, page string and PR body.

## Review Focus

1. **Message framing across TCP reads.** Several messages in one read, or one message split across reads, must still record as whole messages in order. Pinned by `test_recorder_frames_split_and_batched_messages` (Task 1).
2. **A connection that drops mid-message.** The other connections keep relaying, and the file still finalizes with a correct count. Pinned by `test_recorder_survives_a_dropped_connection` (Task 1).
3. **Cancel requests.** psycopg's tests send `CancelRequest` on a fresh connection. It must relay, and record as `t: "cancel"`. Pinned by `test_recorder_relays_cancel_requests` (Task 1).
4. **Shutdown with connections open.** `docker compose stop` sends SIGTERM mid-suite. The header must still be written, with a count that matches the lines. Pinned by `test_recorder_finalizes_on_stop` (Task 1).
5. **Method 1.1 data still reads the same.** Old ledgers without `replay`, and pg_duckdb's published snapshot, must come out byte-identical. Pinned by `test_ledger_line_without_replay_is_text` (Task 2) and the existing golden page test, plus a byte check of `site/reports/` in Task 9.

---

### Task 1: The recording proxy and its reader

**Files:**
- Create: `compat/postgres/recipe/oracle/compat/recorder.py`
- Create: `compat/postgres/recipe/oracle/compat/wire.py`
- Modify: `compat/postgres/recipe/oracle/oracle` (add the `record` command)
- Test: `compat/postgres/recipe/oracle/tests/test_recorder.py`, `compat/postgres/recipe/oracle/tests/test_wire.py`

**Interfaces:**
- Produces: `wire.WIRE_VERSION = 1`; `wire.read(path: Path) -> tuple[dict, list[dict]]` (header, records), raising `ValueError` when the header count or version doesn't match; `wire.write(path: Path, header: dict, records: Iterable[dict]) -> None` (gzip, header first).
- Produces: `recorder.serve(listen: tuple[str, int], upstream: tuple[str, int], out: Path, header: dict) -> asyncio.Server`, and `recorder.Recorder.close() -> None`, which finalizes `out` through `wire.write`.
- Produces: `oracle record LISTEN UPSTREAM OUT APP VERSION`, which runs until SIGTERM, then finalizes.

- [ ] **Step 1: Write the failing tests.** Use a fake upstream: an asyncio server that answers each client message with a fixed backend message (`Z` ReadyForQuery). Use a client built from raw protocol bytes, not a driver.

```python
def test_recorder_relays_bytes_unchanged(tmp_path):        # client sees upstream's bytes exactly; upstream sees the client's
def test_recorder_records_both_directions_in_order(tmp_path):  # records: startup F, Z B, Q F, Z B; i = 0..3; d and t as sent
def test_recorder_answers_tls_requests_with_n(tmp_path):    # SSLRequest (80877103) and GSSENCRequest (80877104) get b"N"; upstream never sees them
def test_recorder_keeps_connections_apart(tmp_path):        # two concurrent clients: c = 0 and 1 by accept order; each c's i runs 0..n without gaps
def test_recorder_frames_split_and_batched_messages(tmp_path):  # 1-byte writes and one batched write give the same records
def test_recorder_survives_a_dropped_connection(tmp_path):  # client 0 closes mid-message; client 1 completes; file finalizes
def test_recorder_relays_cancel_requests(tmp_path):         # CancelRequest (80877102) reaches upstream; recorded with t == "cancel"
def test_recorder_finalizes_on_stop(tmp_path):              # close() with a connection open: header count == len(records)

def test_wire_round_trips(tmp_path):                         # write then read gives the same header and records
def test_wire_rejects_a_wrong_count(tmp_path):               # header count 5, 4 records: ValueError mentioning the count
def test_wire_rejects_another_version(tmp_path):             # header version 2: ValueError naming WIRE_VERSION
```

- [ ] **Step 2: Run them and watch them fail.**
Run: `cd compat/postgres && docker compose run --rm --no-deps -T oracle pytest -q tests/test_recorder.py tests/test_wire.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'compat.recorder'`.

- [ ] **Step 3: Implement `wire.py`, then `recorder.py`.** Use the standard library only. The first client message has no type byte (int32 length, then int32 code). Frame everything else as type byte plus int32 length. One writer task appends records to a temporary JSONL file, so concurrent connections never interleave partial lines. `close()` writes the final gzip file with the header first, then deletes the temporary file. Wire `oracle record` to SIGTERM so it calls `close()`.

- [ ] **Step 4: Run them and watch them pass.** Use the same command. Expected: 11 passed.

- [ ] **Step 5: Commit.**
```bash
git add compat/postgres/recipe/oracle/compat/recorder.py compat/postgres/recipe/oracle/compat/wire.py compat/postgres/recipe/oracle/oracle compat/postgres/recipe/oracle/tests/test_recorder.py compat/postgres/recipe/oracle/tests/test_wire.py
git commit -m "compat: a recording proxy saves each capture's wire traffic, connection by connection"
```

### Task 2: The replay type

**Files:**
- Modify: `compat/postgres/recipe/oracle/compat/corpus.py` (`Stmt`, `CorpusFile`, `parse_file`)
- Modify: `compat/postgres/recipe/oracle/compat/replay.py:561` (`_one` line dict)
- Test: `compat/postgres/recipe/oracle/tests/test_corpus.py`, `compat/postgres/recipe/oracle/tests/test_replay.py`

**Interfaces:**
- Produces: `corpus.TEXT = "text"`; `Stmt.replay: str = TEXT`; `CorpusFile.replay: str = TEXT`, copied to each statement by `parse_file`; `corpus.replay_type(line: dict) -> str`, which returns `line.get("replay") or TEXT`.
- Produces: every ledger line from `replay._one` carries `"replay": stmt.replay`.

- [ ] **Step 1: Write the failing tests.**
```python
def test_every_loaded_file_is_text():            # regression, docs and app files: file.replay == stmt.replay == "text"
def test_ledger_lines_carry_the_replay_type():   # a replay of a one-statement file writes "replay": "text"
def test_ledger_line_without_replay_is_text():   # corpus.replay_type({"outcome": "match"}) == "text"
```
- [ ] **Step 2: Run them and watch them fail.**
Run: `cd compat/postgres && docker compose run --rm -T oracle pytest -q tests/test_corpus.py tests/test_replay.py`
Expected: FAIL with `AttributeError` on `replay`.
- [ ] **Step 3: Add the fields and the helper.**
- [ ] **Step 4: Run the whole oracle suite.**
Run: `cd compat/postgres && docker compose run --rm -T oracle pytest -q`
Expected: all pass, including `test_golden_pages_match_the_code` (page.json doesn't carry `replay`).
- [ ] **Step 5: Commit** with the message `compat: every corpus statement and ledger line says its replay type, text for now`.

### Task 3: Capture goes through the recorder

**Files:**
- Modify: `compat/postgres/compose.yml` (a `recorder` service; `app` gets `PGHOST: recorder`)
- Modify: `compat/postgres/recipe/capture.sh`
- Modify: `compat/postgres/apps/django/run.sh` (`HOST` from `$PGHOST`), `compat/postgres/apps/psycopg/run.sh` (`host=$PGHOST`), `compat/postgres/apps/pgdump/run.sh` if it names a host
- Modify: `compat/postgres/recipe/oracle/compat/capture.py` (`transparency`, the `oracle weights check` command)
- Test: `compat/postgres/recipe/oracle/tests/test_capture.py`

**Interfaces:**
- Consumes: `wire.read`, `oracle record` (Task 1).
- Produces: `capture.transparency(records: list[dict], log: str) -> tuple[int, int]`, which returns the count of `Q` plus `E` client messages and the count of `from_log(log)` statements. `oracle weights check APP` prints both counts and exits 1 when they differ.
- Produces: `recipe/capture.sh APP` leaves `corpus/apps/APP.sql`, `APP.refs.json`, and `APP.wire.jsonl.gz` (or `APP.wire.json` past 50 MB), and prints the transparency counts.

- [ ] **Step 1: Write the failing tests.**
```python
def test_transparency_counts_simple_and_extended_queries():  # records with 2 Q and 3 E, a log with 5 statements -> (5, 5)
def test_transparency_reports_a_gap():                       # 4 messages, a log with 5 statements -> (4, 5)
```
- [ ] **Step 2: Run them and watch them fail** (`ImportError: transparency`).
- [ ] **Step 3: Implement `transparency` and `oracle weights check`. Add the compose service and update `capture.sh`.** The `recorder` service uses the oracle image, the `capture` profile, `depends_on: capture (healthy)`, `./corpus:/corpus`, and `command: [record, "0.0.0.0:5432", "capture:5432", "/corpus/.capture/APP.wire.jsonl.gz", …]`. `capture.sh` starts the recorder with the app's name and version, then runs the app. It stops the recorder with `docker compose stop` (SIGTERM), moves the recording into `corpus/apps/`, and runs `oracle weights check`. Past 50 MB, `capture.sh` writes `APP.wire.json` (sha256, bytes) and leaves the recording in `corpus/.capture/` with a message to copy it to the results repository.
- [ ] **Step 4: Run the oracle suite** (all pass). Then smoke-test: run `recipe/capture.sh pgdump`, the shortest app. Expected: `pgdump.wire.jsonl.gz` exists, `wire.read` accepts it, and the transparency counts match, or each difference is explained in the commit message.
- [ ] **Step 5: Commit** with the message `compat: every capture runs through the recorder and checks that it changed nothing`.

### Task 4: Each app counts once in the weights

**Files:**
- Modify: `compat/postgres/recipe/oracle/compat/capture.py:96` (`weights_from_counts`)
- Modify: the spec's Weights section, to name the divisor below
- Test: `compat/postgres/recipe/oracle/tests/test_capture.py`

**Interfaces:**
- Produces: `weights_from_counts(per_app: list[dict], inventory: dict) -> dict`, unchanged in signature. Each app's counts are divided by that app's largest count, the results are summed across apps and divided by their maximum, and `FLOOR` stays the floor for unused members.

- [ ] **Step 1: Write the failing tests.**
```python
def test_each_app_counts_once():                 # app A {SELECT: 1000, abs: 10}, app B {SELECT: 1, round: 1}: w[round] > w[abs]
def test_a_large_app_does_not_bury_a_small_ones_top_feature():  # B's top feature keeps weight >= 0.5
```
Keep `test_weights_normalised_with_floor` as it is: with one app, the result is unchanged.
- [ ] **Step 2: Run them and watch them fail** (`w[round] <= w[abs]`).
- [ ] **Step 3: Implement the rule.**
- [ ] **Step 4: Run the oracle suite.** Expected: all pass.
- [ ] **Step 5: Commit** with the message `compat: each test application counts once in the feature weights`.

### Task 5: The pipeline names the apps, and the site renders them

**Files:**
- Create: `compat/postgres/recipe/oracle/compat/apps.py`
- Modify: `compat/postgres/recipe/oracle/compat/report.py:182` (`APP_NAMES` imports from `apps.py`)
- Modify: `compat/postgres/recipe/oracle/compat/capture.py` (`main` also writes `corpus/apps.json`)
- Modify: `site/compat.go` (read `corpus/apps.json`; delete `skew`, `AppNames` and the header regexes), `site/templates/compat-method.html:114`, `site/compat_test.go`
- Modify: `temper/features.yml` (`site.compatibility` says the app list and the weights sentence come from `corpus/apps.json`)
- Test: `compat/postgres/recipe/oracle/tests/test_capture.py`, `site/compat_test.go`

**Interfaces:**
- Produces: `apps.NAMES = {"django": "Django", "psycopg": "psycopg", "pgdump": "pg_dump", "hibernate": "Hibernate ORM", "prisma": "Prisma"}`.
- Produces: `capture.apps_file(corpus: Path) -> dict`, which `oracle weights` writes to `corpus/apps.json`: `{"apps": [{"id", "name", "version", "statements", "share"}], "names": str, "weights_note": str}`. Apps are listed most statements first. `share` is a string such as `"64.1%"`. `names` reads like `"Django, psycopg and pg_dump"`. `weights_note` reads: `"Each of the {n} test applications counts once in the feature weights, however many statements it sent."`
- Produces: the site's `inventory.Apps`, `inventory.AppNames` (a string field now) and `inventory.WeightsNote`, all read from `apps.json`.

- [ ] **Step 1: Write the failing tests.**
```python
def test_apps_file_lists_apps_most_statements_first(tmp_path):  # names, versions and shares from the .sql headers
def test_apps_file_names_and_weights_note(tmp_path):           # "Django, psycopg and pg_dump"; "Each of the 3 test applications counts once …"
def test_display_names_cover_the_new_stacks():                 # apps.NAMES["hibernate"] == "Hibernate ORM"; ["prisma"] == "Prisma"
```
```go
func TestMethodPageNamesAppsFromAppsFile(t *testing.T)  // temper.Covers(t, "site.compatibility"): a fixture apps.json's names and weights_note appear; "JDBC, node-postgres" doesn't
```
- [ ] **Step 2: Run them and watch them fail.**
Run: `cd compat/postgres && docker compose run --rm --no-deps -T oracle pytest -q tests/test_capture.py` and `go test ./site/`
Expected: FAIL (`apps_file` missing; the site test doesn't find the note).
- [ ] **Step 3: Implement the changes.** Run `oracle weights` once to write `corpus/apps.json` for today's three apps. The template's limits line becomes `{{.WeightsNote}}`. Rename or replace `TestMethodPageVersionRulesAndSkew`, since the skew line is gone.
- [ ] **Step 4: Run the oracle suite, `go test ./...` and `make check-matrix`.** Expected: all pass, with the matrix showing 0 failing.
- [ ] **Step 5: Commit** with the message `compat, site: the pipeline names the test applications and the weights rule; the site renders them`.

### Task 6: The Hibernate ORM capture app

**Files:**
- Create: `compat/postgres/apps/hibernate/run.sh`
- Modify: `compat/postgres/apps/Dockerfile`, or create per-language Dockerfiles (builder's call; update `compose.yml` to match)

**Interfaces:**
- Consumes: `PGHOST=recorder` (Task 3). The last line of `run.sh` stdout is `hibernate <version>`, which `capture.sh` reads as the version.

- [ ] **Step 1: Write `run.sh`.** Clone Hibernate ORM at its latest release tag, with the pgjdbc version that release tests with. Pin both at the top of the script. Run its PostgreSQL test profile pointed at `$PGHOST`, restricted to these suites: HQL and criteria queries, mappings and associations, inheritance, batching, locking, identifier generation and sequences, JSON and array types, and schema export, update and validation. A comment lists what's left out and why. Don't fail the script on test failures (`|| true`), as Django's script doesn't.
- [ ] **Step 2: Run `recipe/capture.sh hibernate`.** Expected: it finishes in under two hours. It writes `hibernate.sql`, `hibernate.refs.json` and the wire recording, and the transparency counts match. Trim the suite list until it fits the budget.
- [ ] **Step 3: Commit** `run.sh`, the Dockerfile change and the three corpus files, with the message `compat: Hibernate ORM's PostgreSQL tests join the captured applications`. Put the statement count, the distinct count, the test summary and the capture time in the message.

### Task 7: The Prisma capture app

**Files:**
- Create: `compat/postgres/apps/prisma/run.sh` (plus a Dockerfile change if Task 6 split them)

**Interfaces:** same as Task 6, with the version line `prisma <version>`.

- [ ] **Step 1: Write `run.sh`.** Clone `prisma/prisma` at its latest release tag. Run the client's functional tests for the `postgresql` provider, plus the migrate and introspection tests (`prisma migrate`, `prisma db pull`), against `$PGHOST`. A comment names the query engine and driver the release uses by default (the Rust engine, or the TypeScript query compiler with a driver adapter), and lists what's left out.
- [ ] **Step 2: Run `recipe/capture.sh prisma`.** Expected: the same outputs and budget as Task 6.
- [ ] **Step 3: Commit** with the message `compat: Prisma's PostgreSQL tests join the captured applications`, including the counts, the summary, the time and the engine.

### Task 8: Re-capture the existing apps (the parity check)

**Files:**
- Modify: `compat/postgres/corpus/apps/{django,psycopg,pgdump}.{sql,refs.json}`, plus new `.wire.jsonl.gz` files
- Modify: `compat/postgres/corpus/weights.json`, `compat/postgres/corpus/apps.json`

- [ ] **Step 1: Capture each existing app twice:** once through the recorder, and once straight to the capture server (point `PGHOST` at `capture` for that run only). Save both test summaries.
- [ ] **Step 2: Compare.** The test summaries match. The transparency counts match. The regenerated `.sql` files hold the same statement shapes as the committed ones: diff the shape lists with `capture.distinct`. List every difference in the commit message with its cause. A difference the proxy causes is a bug: fix it in Task 1's code, with a test, before going on.
- [ ] **Step 3: Recompute the weights.** Run `docker compose run --rm -T oracle weights`. Expected: `weights.json` and `apps.json` now cover all five apps.
- [ ] **Step 4: Run the oracle suite, `go test ./...` and `make check-matrix`.** Expected: all pass.
- [ ] **Step 5: Commit** with the message `compat: all five applications captured through the recorder; weights count each once`.

### Task 9: Method 1.2 and the control

**Files:**
- Modify: `compat/postgres/METHOD` (`version: 1.2`, `date`, `control_statements`, `control_matched`, `control_noise`)
- Modify: `site/templates/compat-method.html` (one sentence: every statement is replayed as SQL text, and the wire recordings are kept for a protocol replay later)

- [ ] **Step 1: Rerun the control** into the private results checkout, on this branch:
`COMPAT_LEDGER=$R/postgres/ledger go run ./cmd/temper --root compat/postgres run --out $R/postgres --level compat -- go run ./cmd/temper --root compat/postgres scenarios run --scenario compat.replay --subject postgres.reference --build`
Expected: every line `match` or `noise`, with zero other outcomes.
- [ ] **Step 2: Write the counts and the date into `METHOD`, and add the method page sentence.**
- [ ] **Step 3: Check that pg_duckdb's snapshot didn't change.** Run `git diff --exit-code site/reports/`. Expected: no output. Then run `go test ./...` and `make check-matrix`.
- [ ] **Step 4: Commit** with the message `compat: method 1.2`. Open the PR (title: `compat: method 1.2, wire capture and the Hibernate and Prisma stacks`). The body lists the parity results, the five apps' counts, the control counts, and no results.

### Task 10: Rerun YugabyteDB (after the PR merges)

**Files:** none in temper. Results go to the private `compat-results` branch `yugabyte-method-1.2`.

- [ ] **Step 1:** Point `scratchpad/yb12/run.sh` at a detached worktree of the merged main, then run it in the background: replay with isolated checks, any leftover isolated checks, `oracle report`, then 10 confirmation rounds.
- [ ] **Step 2:** Watch for stage changes and errors. When it finishes, check that `confirm.json` exists and that every bucket has at least 10 runs.
- [ ] **Step 3:** Commit the ledger, the report and the confirmations to `yugabyte-method-1.2`, and open a private PR. Report the score, the groups and the confirmed counts to the user. Nothing is public.
