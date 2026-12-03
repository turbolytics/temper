# Compat Parallel Pass 2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make pass 2 parallel, deterministic and auditable. It runs on N server stacks in two runs that must agree, every unverified result carries a reason code, infrastructure failures stop the run, and every ledger records the stages that wrote it. Then bump to method 1.3 and rerun the control.

**Architecture:**
- **Part A** (`oracle isolate --shard K/N --run R`) runs each candidate alone and writes its raw verdict to a shard file. It takes databases from a warm pool and never touches the ledger.
- **Part B** (`oracle isolate --merge --runs R`) walks the ledger in order, applies agreement, finds causes with today's code, and writes the ledger once.
- **Host scripts** start a Compose project per shard, recycle it every `RECYCLE` checks, and run confirmation rounds in parallel.
- **The `compat.replay` scenario** calls the isolate script as a host step between the replay and the verdict checks.

**Tech Stack:** Python 3 (oracle: psycopg, threads, pytest in the oracle container), POSIX shell (host scripts), GNU Make, Docker Compose.

**Spec:** `docs/superpowers/specs/2026-12-01-compat-deterministic-parallel-pass2-design.md`. Read its "Amendments (2026-12-02)" section: it overrides the body where they differ.

## Global Constraints

- Start from `main` (after #107). Branch `compat-parallel-pass2`, PR against `main`. Never push to `main`. The user merges in GitHub.
- **Same result at any shard count:** N = 1 and N = 3 give byte-identical `outcomes.jsonl`, given the same raw verdicts.
- **Today's rules:** what a knock-on, a root and a cause are doesn't change. Part B runs today's cause code (`_cause`, `_culprit`, `_count_write`, `_blame`).
- **Fresh databases:** no database is used by two checks.
- **Pool sizes:** 2 warm databases per stack, 2 creator threads and 1 dropper thread.
- **Run offsets:** run R deals line `i` to shard `(i + R - 1) % N`.
- **Reason codes:** `setup_failed`, `postgres_changed`, `copy_failed`, `product_crashed`, `product_timeout`, `postgres_timeout`, `transient`, `runs_disagree`.
- **Infrastructure messages** (case-insensitive): `insufficient disk`, `no space left on device`. A PostgreSQL side that can't connect is infrastructure too.
- **Disk floor:** `DISK_MIN_GB` defaults to 20. Each stage refuses to start below it.
- **`RECYCLE`** defaults to 500 checks. **`STACKS`** defaults to 1. **`RUNS`** defaults to 2. **`ROUNDS`** defaults to 10.
- **Shard Compose projects:** `compat-isolate-K`. Merge: `compat-isolate-merge`. Confirmation: `compat-confirm-K`.
- **Provenance line:** `{"stage", "commit", "method", "at", "sha256"}`, with `commit` from the `TEMPER_COMMIT` environment variable (`unknown` when unset).
- No hand edits or one-off scripts on any ledger.
- pg_duckdb stays on method 1.1. `site/reports/` must not change.
- Google technical writing style in every comment, docstring, README line, script message and PR body.
- Oracle tests: `cd compat/postgres && docker compose run --rm -T oracle pytest -q <files>`. Add `--no-deps` when no database is needed.

## Review Focus

1. **A shard stopped mid-write.** The cut last line is ignored on resume, and that check runs again. Pinned by `test_shard_ignores_a_cut_last_line` (Task 4).
2. **PostgreSQL itself failing mid-check.** The shard stops with exit 4 and writes no verdict for that line. Pinned by `test_postgres_failure_stops_the_shard` (Task 4).
3. **Shard files from another pass 1.** Part B refuses them and names the shard file. Pinned by `test_merge_refuses_shards_from_another_pass1` (Task 5).
4. **The product restarting after a crash while the pool refills.** `take` gives up after the reconnect window with a `transient` unverified, never hangs. Pinned by `test_take_gives_up_with_transient` (Task 3).
5. **Two confirmation rounds started at once with the same number.** Exactly one of them runs. Pinned by `test_round_n_takes_a_lock` (Task 7).

---

### Task 1: Measure whether YugabyteDB creates two databases at once

**Files:**
- Modify: `docs/superpowers/specs/2026-12-01-compat-deterministic-parallel-pass2-design.md` (the pool section)

No code. The result sets the expected speedup. The pool's design doesn't change either way.

- [ ] **Step 1: Measure**

Run against a fresh YugabyteDB:

```sh
cd compat/postgres && docker compose -p compat-measure up -d --wait yugabyte
```

Then time the `CREATE DATABASE` statements from an oracle container:
- 3 trials of two creates, one after the other;
- 3 trials of two creates at once, from two threads with their own connections.

Afterwards run `docker compose -p compat-measure down --volumes`.

- [ ] **Step 2: Record it**

Write the six timings and the verdict ("concurrent" or "serialized") into the pool section under "The rollout's first step measures…". If serialized, replace the estimate sentence's figures with the 3.5-second one.

- [ ] **Step 3: Commit**

```bash
git add docs/superpowers/specs/2026-12-01-compat-deterministic-parallel-pass2-design.md
git commit -m "docs: YugabyteDB creates databases <concurrently|one at a time> (measured)"
```

### Task 2: Reason codes and infrastructure failures

**Files:**
- Modify: `compat/postgres/recipe/oracle/compat/alone.py` (`_Unverified`, `_run`, `_copy`, `_copy_inputs`, `_reset`, `run_alone`, `decide`)
- Test: `compat/postgres/recipe/oracle/tests/test_alone.py`

**Interfaces:**
- Produces:
  - `alone._Unverified(code: str, message: str)`;
  - `alone.InfrastructureError(Exception)`;
  - `alone.infrastructure(text: str | None) -> bool`;
  - `run_alone` output gains `"code"` next to `"error"`;
  - `decide(...)` records gain `"code"` when the result is `unverified`.

- [ ] **Step 1: Write the failing tests**

```python
def test_infrastructure_messages():
    assert infrastructure("Write to tablet abc rejected. Node xyz has insufficient disk space")
    assert infrastructure("could not extend file: No space left on device")
    assert not infrastructure("relation \"t\" does not exist")
    assert not infrastructure(None)

@pytest.mark.parametrize("alone_out, code", [
    ({"error": "x", "code": "setup_failed"}, "setup_failed"),
    ({"error": "x", "code": "copy_failed"}, "copy_failed"),
    ({"error": "x", "code": "product_crashed"}, "product_crashed"),
    ({"error": "x", "code": "product_timeout"}, "product_timeout"),
    ({"error": "x", "code": "postgres_timeout"}, "postgres_timeout"),
    ({"error": "x", "code": "transient"}, "transient"),
])
def test_decide_carries_the_code(alone_out, code):
    assert decide(IN_ORDER, dict(alone_out, a=R1, a2=R1, b=R1))["code"] == code

def test_postgres_changing_its_answer_is_postgres_changed():
    # a2 differs from a, or a's key differs from the ledger's: code "postgres_changed"
```

Add one integration test in `test_knock_ons.py`. It plants, on side b, an error result whose text is "Node n has insufficient disk", and asserts `run_alone` raises `InfrastructureError`.

- [ ] **Step 2: Run them to verify they fail**

Run: `cd compat/postgres && docker compose run --rm -T oracle pytest -q tests/test_alone.py tests/test_knock_ons.py -k "infrastructure or code or postgres_changing"`
Expected: FAIL, because `infrastructure` isn't defined.

- [ ] **Step 3: Implement**

- Give every `_Unverified` raise its code:

  | Raised by | Code |
  |---|---|
  | setup failed on PostgreSQL | `setup_failed` |
  | the copy, the lookup, or the switch back to the harness's user | `copy_failed` |
  | the product's connection dropped | `product_crashed` |
  | a timeout on side b | `product_timeout` |
  | a timeout on side a or a2 | `postgres_timeout` |
  | `_reset` giving up | `transient` |

- `_run` raises `InfrastructureError` when a result's error text matches. So does `_copy_inputs` for an error it catches.
- A PostgreSQL side's `OperationalError` keeps propagating, and Task 4 treats it as infrastructure.
- `run_alone` puts `e.code` into `out["code"]`.
- `decide` copies `alone["code"]` for an error, and uses `postgres_changed` for both PostgreSQL checks.

- [ ] **Step 4: Run them to verify they pass**

Run: `cd compat/postgres && docker compose run --rm -T oracle pytest -q tests/test_alone.py tests/test_knock_ons.py tests/test_confirm.py tests/test_inherit.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add compat/postgres/recipe/oracle/compat/alone.py compat/postgres/recipe/oracle/tests/test_alone.py compat/postgres/recipe/oracle/tests/test_knock_ons.py
git commit -m "compat: unverified checks carry a reason code, and infrastructure errors stop the check"
```

### Task 3: The pool of fresh databases

**Files:**
- Create: `compat/postgres/recipe/oracle/compat/pool.py`
- Modify: `compat/postgres/recipe/oracle/compat/alone.py` (`run_alone`)
- Test: `compat/postgres/recipe/oracle/tests/test_pool.py`

**Interfaces:**
- Produces:
  - `pool.Pool(subject: str, size: int = 2, creators: int = 2, create=None)`, with `take() -> str`, `done(name: str) -> None` and `close() -> None`. `take` returns the name suffix `_Sides` uses; the database on each side is `f"{db.base_db(subject, side)}_{name}"`. `create(subject, name)` defaults to dropping and creating the database on sides a, a2 and b, and tests replace it.
  - `run_alone(..., pool: Pool | None = None)`. With a pool it takes a database instead of resetting `alone`, and hands it back when done.

- [ ] **Step 1: Write the failing tests** (real `postgres.reference` servers unless noted)

```python
def test_take_gives_an_empty_database_on_every_side():
    # with Pool(S) as p: name = p.take(); each side's database exists and has no user tables

def test_no_name_is_handed_out_twice():
    # 6 takes with done() between them: 6 distinct names

def test_close_drops_every_pool_database():
    # after close(), pg_database on each side has no name starting with the pool's prefix

def test_take_gives_up_with_transient():   # no database: create always raises psycopg.OperationalError
    # with replay.reconnect_wait_s patched to 1: take() raises alone._Unverified, and its code is "transient"

def test_run_alone_with_a_pool_matches_without():
    # the same setup and target give the same a, a2, b answers with and without a pool
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd compat/postgres && docker compose run --rm -T oracle pytest -q tests/test_pool.py`
Expected: FAIL, because there's no module `compat.pool`.

- [ ] **Step 3: Implement**

- Names are `pool_<pid>_<n>`. A creator drops a stale name before creating it.
- The pool holds two queues: `ready`, bounded at `size`, and `used`.
- `creators` threads fill `ready`. One dropper thread drains `used`.
- When creating fails, a creator retries for `replay.reconnect_wait_s(subject)` seconds. Then it puts a failure marker on `ready`, and `take` raises `_Unverified("transient", ...)` for it.
- An infrastructure message (Task 2) raises `InfrastructureError` from `take`.
- `Pool` is a context manager whose exit calls `close`.
- `run_alone` with a pool skips `_reset` and calls `pool.done(name)` in its `finally`. It still calls `_drop_roles`, because roles are server-wide.
- Leave `_stores_other_rows` on its own `alone` database.

- [ ] **Step 4: Run them to verify they pass**

Run: `cd compat/postgres && docker compose run --rm -T oracle pytest -q tests/test_pool.py tests/test_alone.py tests/test_knock_ons.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add compat/postgres/recipe/oracle/compat/pool.py compat/postgres/recipe/oracle/compat/alone.py compat/postgres/recipe/oracle/tests/test_pool.py
git commit -m "compat: a pool of fresh databases for the isolated checks"
```

### Task 4: Part A, raw verdicts in shards

**Files:**
- Modify: `compat/postgres/recipe/oracle/compat/alone.py` (new functions, `main`)
- Test: `compat/postgres/recipe/oracle/tests/test_isolate.py`

**Interfaces:**
- Consumes: `InfrastructureError` and codes (Task 2), `Pool` (Task 3).
- Produces:
  - `alone.pass1(ledger: Path, subject: str) -> Path`: `outcomes.pass1.jsonl` when it exists, else `outcomes.jsonl`.
  - `alone.candidates(lines: list) -> list[int]`: indices whose outcome is in `CHECKED` and that have no `isolated`.
  - `alone.shard_of(i: int, run: int, of: int) -> int`, which is `(i + run - 1) % of`.
  - `alone.isolate_shard(subject, files, ledger, shard: int, of: int, run: int, limit: int | None = None, pool=None, timeout_ms=30000) -> int`. It returns how many of the shard's candidates are left.
  - Shard file `ledger/SUBJECT/isolate/run-R.shard-K.jsonl`. Its first line is `{"header": {"subject", "run", "shard", "of", "pass1_sha256"}}`, then one line per check: `{"i": int, "rec": <decide record>}`.
  - CLI: `oracle isolate SUBJECT --shard K/N --run R [--limit L]`. Exit 0 when the shard is done, 3 when stopped at the limit with candidates left, 4 on an infrastructure error.

- [ ] **Step 1: Write the failing tests** (a fake `run_alone`, except where noted)

```python
def test_shards_partition_the_candidates():      # every candidate in exactly one shard of 3, for run 1 and run 2
def test_run_two_deals_differently():            # shard_of(i, 2, 3) == shard_of(i + 1, 1, 3) for i in range(9)
def test_shard_resumes_without_rechecking():     # limit=1, then run again: each index checked once, file has both
def test_shard_ignores_a_cut_last_line():        # append '{"i": 5, "re' to the file: index 5 runs again
def test_infrastructure_error_writes_no_verdict(): # fake raises InfrastructureError on index 3: exit 4, no line for 3
def test_postgres_failure_stops_the_shard():     # fake raises psycopg.OperationalError: exit 4, no verdict for it
def test_shard_never_writes_the_ledger():        # outcomes.jsonl bytes unchanged after a shard
def test_header_names_pass1():                   # header pass1_sha256 == sha256 of the pass-1 file
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd compat/postgres && docker compose run --rm --no-deps -T oracle pytest -q tests/test_isolate.py`
Expected: FAIL, because `candidates` isn't defined.

- [ ] **Step 3: Implement**

- Each check computes its setup and inputs exactly as `check` does today: `_setup_indices`, `_inputs`, and the roles the setup creates. It runs `run_alone` and stores `decide(line, alone)`.
- The shard file is flushed after every line.
- The CLI builds a `Pool` unless `POOL=0` is set, and closes it on exit.

- [ ] **Step 4: Run them to verify they pass**

Run: `cd compat/postgres && docker compose run --rm --no-deps -T oracle pytest -q tests/test_isolate.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add compat/postgres/recipe/oracle/compat/alone.py compat/postgres/recipe/oracle/tests/test_isolate.py
git commit -m "compat: pass 2 part A, raw verdicts in resumable shards"
```

### Task 5: Part B, ordered causes, agreement, and provenance

**Files:**
- Create: `compat/postgres/recipe/oracle/compat/provenance.py`
- Modify: `compat/postgres/recipe/oracle/compat/alone.py` (`check`, new `merge`, `main`), `compat/postgres/recipe/oracle/compat/replay.py` (`run`, `main`), `compat/postgres/compose.yml` (oracle `environment`)
- Test: `compat/postgres/recipe/oracle/tests/test_isolate.py`, `compat/postgres/recipe/oracle/tests/test_provenance.py`

**Interfaces:**
- Consumes: the shard files (Task 4).
- Produces:
  - `provenance.record(ledger: Path, subject: str, stage: str) -> None`;
  - `provenance.verify(ledger: Path, subject: str) -> dict | None`. It returns the last line, returns `None` when there's no file, and raises `SystemExit` naming the stage to rerun on a mismatch.
  - `alone.merge(subject, files, ledger, runs: int, timeout_ms=30000) -> dict`, which returns the counts by result.
  - `alone.check(subject, files, ledger, timeout_ms=30000, runs: int = 1)`, which runs part A with one shard for each run, then `merge`.
  - CLI: `oracle isolate SUBJECT --merge --runs R`.
  - `replay.main` runs pass 1 only, so `run(..., isolate=False)`.
  - Each `isolated` record gains `"runs": [raw per run]`. Disagreement gives `result` `unverified`, `code` `runs_disagree`, and `why` "the runs decided differently: <raw1>, <raw2>".

- [ ] **Step 1: Write the failing tests**

```python
def test_same_result_at_any_shard_count():
    # one ledger with planted roots, knock-ons and a chained cause; synthetic shard files holding the same
    # records dealt over N=1 and over N=3: merge gives byte-identical outcomes.jsonl

def test_order_dependent_cause_ignores_finishing_order():
    # line 9's cause chains through line 5, itself a knock-on: same root whichever shard file is written first

def test_runs_agree_and_disagree():
    # same raw in both runs: that verdict, runs == [raw, raw]; different: unverified, runs_disagree, both kept

def test_merge_refuses_a_missing_verdict():        # a candidate missing from run 2: SystemExit naming the index
def test_merge_refuses_shards_from_another_pass1(): # header sha differs: SystemExit naming the shard file
def test_merge_keeps_pass1_and_reruns():            # outcomes.pass1.jsonl written once; a second merge gives the same bytes
def test_check_wrapper_matches_today():            # the existing knock-on integration tests pass through check(runs=1)

# test_provenance.py
def test_record_appends_stage_commit_method_and_sha():
def test_verify_refuses_an_edited_ledger():        # edit one byte after record: SystemExit names the stage
def test_verify_without_a_file_is_none():
def test_replay_and_merge_record_their_stage():    # stages == ["replay", "isolate"], sha matches each file
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd compat/postgres && docker compose run --rm -T oracle pytest -q tests/test_isolate.py tests/test_provenance.py`
Expected: FAIL, because `merge` isn't defined.

- [ ] **Step 3: Implement**

- Move the body of `check`'s loop into `_settle(i, rec, lines, idx, pos, memo, subject, stmts, timeout_ms)`, unchanged. `merge` and `check` both call it.
- `merge` does this, in order:
  1. checks pass 1's sha against the last provenance line whose stage is `replay`, when there is one;
  2. loads every shard file, and refuses a header whose `pass1_sha256` differs;
  3. builds `{(run, i): rec}` and refuses a missing pair;
  4. copies `outcomes.jsonl` to `outcomes.pass1.jsonl` when that file doesn't exist;
  5. walks the candidates in order, applying agreement and then `_settle`;
  6. writes `outcomes.jsonl` once, through a temporary file and a rename;
  7. records the stage `isolate`.
- `provenance.record` reads the method from `/METHOD`'s `version:` line.
- Add `TEMPER_COMMIT: ${TEMPER_COMMIT:-unknown}` to the oracle service's environment.
- `replay.run` records the stage `replay` after pass 1.

- [ ] **Step 4: Run them to verify they pass**

Run: `cd compat/postgres && docker compose run --rm -T oracle pytest -q`
Expected: PASS, the whole oracle suite.

- [ ] **Step 5: Commit**

```bash
git add compat/postgres/recipe/oracle/compat compat/postgres/compose.yml compat/postgres/recipe/oracle/tests
git commit -m "compat: pass 2 part B, ordered causes, two runs that must agree, and ledger provenance"
```

### Task 6: The report counts the isolated results and checks provenance

**Files:**
- Modify: `compat/postgres/recipe/oracle/compat/report.py` (`report_data`, `_root_causes`, `main`)
- Modify: `compat/postgres/README.md` (the Blocked row and a new "Isolated checks" paragraph)
- Test: `compat/postgres/recipe/oracle/tests/test_report.py`

**Interfaces:**
- Consumes: `isolated.code` and `isolated.runs` (Tasks 2 and 5), and `provenance.verify` (Task 5).
- Produces: `report.json` gains:
  - `"isolated": {"knock_on": int, "root": int, "unverified": int, "unverified_by": {code: int}, "agreement": {"same": int, "candidates": int}}`;
  - `"provenance": <last provenance line or null>`.

  The REPORT.md root-causes section lists the same counts, with the unverified ones by code.

- [ ] **Step 1: Write the failing tests**

```python
def test_report_counts_isolated_results_by_code():
    # outcomes with 2 knock-ons, 1 root, 3 unverified (2 setup_failed, 1 runs_disagree); agreement 5 of 6
    assert data["isolated"] == {"knock_on": 2, "root": 1, "unverified": 3,
                                "unverified_by": {"runs_disagree": 1, "setup_failed": 2},
                                "agreement": {"same": 5, "candidates": 6}}

def test_report_refuses_an_edited_ledger():   # a provenance mismatch: oracle report exits with the stage's name
def test_report_without_provenance_warns():   # no file: report.json provenance is null, and stderr says so
```

Count a knock-on from `isolated.result == "knock_on"`, even when its outcome became `drift`.

- [ ] **Step 2: Run them to verify they fail**

Run: `cd compat/postgres && docker compose run --rm --no-deps -T oracle pytest -q tests/test_report.py`
Expected: FAIL, because `report.json` has no key `isolated`.

- [ ] **Step 3: Implement it, and add the README paragraph**

The README paragraph covers the two runs, the reason codes, and that a ledger edited outside the pipeline is refused.

- [ ] **Step 4: Run them to verify they pass**

Run: `cd compat/postgres && docker compose run --rm --no-deps -T oracle pytest -q tests/test_report.py tests/test_page.py`
Expected: PASS. `git status --short site/reports` prints nothing.

- [ ] **Step 5: Commit**

```bash
git add compat/postgres/recipe/oracle/compat/report.py compat/postgres/README.md compat/postgres/recipe/oracle/tests/test_report.py
git commit -m "compat: the report counts knock-ons, roots and unverified results by reason, and refuses an edited ledger"
```

### Task 7: Confirmation rounds by number, with the pool

**Files:**
- Modify: `compat/postgres/recipe/oracle/compat/confirm.py` (`run_round`, `main`, new `missing`)
- Test: `compat/postgres/recipe/oracle/tests/test_confirm.py`

**Interfaces:**
- Consumes: `Pool` (Task 3).
- Produces:
  - `run_round(subject, ledger, reports, run=..., files=None, stored=..., number: int | None = None, pool=None) -> int`. With `number`, it runs that round: it resumes an incomplete one and refuses a complete one. It takes a lock file, `confirm/round-N.lock`, created with exclusive create and removed at the end.
  - `missing(subject, ledger, reports, rounds: int) -> list[int]`.
  - CLI: `oracle confirm SUBJECT --round N` and `oracle confirm SUBJECT --missing ROUNDS`. `--round` without N keeps today's behavior.

- [ ] **Step 1: Write the failing tests**

```python
def test_round_n_runs_that_round():               # number=3 on an empty ledger dir writes round-3.jsonl only
def test_round_n_refuses_a_complete_round():      # SystemExit "round 3 is complete"
def test_round_n_resumes_an_incomplete_round():   # a round-3 file with one of two buckets: only the other runs
def test_round_n_takes_a_lock():                  # an existing round-3.lock: SystemExit "round 3 is running"
def test_missing_lists_incomplete_rounds():       # rounds 1 and 3 complete, ROUNDS=4: [2, 4]
def test_the_pool_reaches_run_alone():            # run_round(pool=p): the fake run gets pool=p
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd compat/postgres && docker compose run --rm --no-deps -T oracle pytest -q tests/test_confirm.py`
Expected: FAIL, because `run_round` doesn't take `number`.

- [ ] **Step 3: Implement**

- Pass the pool with `functools.partial(run, pool=pool)` only when it's set, so the test fakes keep their signature.
- The CLI builds a `Pool` unless `POOL=0` is set.

- [ ] **Step 4: Run them to verify they pass**

Run: `cd compat/postgres && docker compose run --rm --no-deps -T oracle pytest -q tests/test_confirm.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add compat/postgres/recipe/oracle/compat/confirm.py compat/postgres/recipe/oracle/tests/test_confirm.py
git commit -m "compat: confirmation rounds by number, with a pool of fresh databases"
```

### Task 8: Host scripts, the scenario and the make targets

**Files:**
- Create: `compat/postgres/recipe/lib.sh`, `compat/postgres/recipe/isolate.sh`, `compat/postgres/recipe/confirm.sh`
- Modify: `compat/postgres/recipe/oracle/compat/subjects.py` (`scenario`), regenerated `compat/postgres/temper/scenarios/compat.yml`
- Modify: `Makefile` (`compat-postgres`, new `isolate-compat-postgres`, `confirm-compat-postgres`)
- Test: `compat/postgres/recipe/oracle/tests/test_subjects.py`, plus the run in step 4

**Interfaces:**
- Consumes: the CLIs from Tasks 4, 5 and 7, and `oracle subjects --services`.
- Produces:
  - `recipe/isolate.sh SUBJECT` reads `COMPAT_LEDGER`, `STACKS`, `RUNS`, `RECYCLE`, `DISK_MIN_GB` and `TEMPER_COMMIT` from the environment. It exits non-zero when a shard fails.
  - `recipe/confirm.sh SUBJECT` reads `RESULTS`, `STACKS` and `ROUNDS`.
  - `lib.sh` defines `need_disk GB`. It reads free space with `df -Pk /` in a one-shot oracle container, and exits with "need N GB of free Docker disk, have M" below the floor.

- [ ] **Step 1: Write the failing test**

```python
def test_scenario_runs_pass2_between_replay_and_checks():
    events = yaml.safe_load(subjects.scenario(inv))[0]["events"]
    kinds = [next(iter(e)) for e in events]
    assert kinds[:4] == ["up", "run", "down", "host"]
    assert events[3]["host"] == ["sh", "recipe/isolate.sh", "{subject}"]
    assert all(k == "check" for k in kinds[4:])
```

`down` lists every subject's side-a, side-a2 and side-b services, without `reference`. The oracle uses `reference` to name types.

- [ ] **Step 2: Run it to verify it fails**

Run: `cd compat/postgres && docker compose run --rm --no-deps -T oracle pytest -q tests/test_subjects.py`
Expected: FAIL.

- [ ] **Step 3: Implement**

`isolate.sh`:
- `cd` to `compat/postgres` from its own path, build the oracle image once (`docker compose build oracle`), then call `need_disk`.
- For each run from 1 to `RUNS`, start one background loop per shard K, in project `compat-isolate-K`. Each loop does this:
  1. `up -d --wait --force-recreate --renew-anon-volumes <services>`;
  2. `run --rm --no-deps -T oracle isolate SUBJECT --shard K/STACKS --run R --limit RECYCLE`;
  3. on exit 3, go back to step 1;
  4. on exit 0, stop;
  5. on any other exit, record a failure.

  Each loop runs `down --volumes` when it ends. Wait for all of them.
- After any failure, exit 1 and name the shard and its log.
- Then, in project `compat-isolate-merge`, start the services and run `oracle isolate SUBJECT --merge --runs RUNS`, then `down --volumes`.

`confirm.sh`:
- Build the oracle image once, call `need_disk`, then loop until `--missing ROUNDS` prints nothing.
- Each pass starts up to `STACKS` missing rounds at once. Round K of the batch runs in project `compat-confirm-K`, on recreated containers, with `confirm --round N`, then `down --volumes`.
- Then `--tally`.

`Makefile`:
- `compat-postgres` exports `TEMPER_COMMIT := $(shell git rev-parse HEAD)`, `STACKS ?= 1`, `RUNS ?= 2` and `RECYCLE ?= 500`.
- `isolate-compat-postgres SUBJECT= RESULTS=` runs `isolate.sh`, then `oracle report`.
- `confirm-compat-postgres` calls `confirm.sh`.

Regenerate the scenario file with `docker compose run --rm --no-deps -T -v $PWD/temper:/out oracle subjects /out/subjects /out/scenarios`.

- [ ] **Step 4: Verify the plumbing on the control**

Run: `make check-compat-postgres`. Expected: exit 0.

Then run the scenario for `postgres.reference` alone, with `STACKS=2 RUNS=2`, into a scratch results checkout:

```sh
make compat-postgres RESULTS=<scratch> COMPAT_SUBJECTS=postgres.reference STACKS=2
```

Expected:
- exit 0;
- `isolate/run-1.shard-0.jsonl`, `isolate/run-1.shard-1.jsonl`, `isolate/run-2.shard-0.jsonl` and `isolate/run-2.shard-1.jsonl` exist;
- `provenance.jsonl` lists `replay`, then `isolate`;
- `report.json` has `isolated` and a `provenance` line.

Then rerun the merge with `STACKS=1` shard files made from the same records, and check that `outcomes.jsonl` is byte-identical. Put that check in the PR body.

- [ ] **Step 5: Commit**

```bash
git add compat/postgres/recipe/lib.sh compat/postgres/recipe/isolate.sh compat/postgres/recipe/confirm.sh compat/postgres/recipe/oracle/compat/subjects.py compat/postgres/temper/scenarios/compat.yml compat/postgres/recipe/oracle/tests/test_subjects.py Makefile
git commit -m "compat: pass 2 and confirmation run on parallel stacks, recycled on a schedule"
```

### Task 9: Method 1.3 and the control rerun

**Files:**
- Modify: `compat/postgres/METHOD`, `compat/postgres/README.md` (where it names the method version, if it does)

- [ ] **Step 1: Bump**

Set `version: 1.3`, with today's date as `date:`.

- [ ] **Step 2: Rerun the control**

Run: `make compat-postgres RESULTS=<scratch> COMPAT_SUBJECTS=postgres.reference STACKS=2`
Expected: exit 0. Record `control_statements`, `control_matched` and `control_noise` from its `oracle replay` summary in `METHOD`. Compare them with 1.2.1's values (63310, 63120, 190). Any change in `control_statements` or `control_matched` stops the task: report it to the user.

- [ ] **Step 3: Run every suite**

Run: `cd compat/postgres && docker compose run --rm -T oracle pytest -q`, `go test ./...`, `make check-compat-postgres`
Expected: all pass. `git status --short site/reports` prints nothing.

- [ ] **Step 4: Commit, push and open the PR**

```bash
git add compat/postgres/METHOD compat/postgres/README.md
git commit -m "compat: method 1.3, a parallel, deterministic second pass"
```

Push over HTTPS with the gh credential helper. Open the PR against `main`. Its body lists:
- the parts and the amendments;
- Task 1's measurement;
- Task 8's identical-bytes check;
- the control counts.

Stop at the open PR, and ask the user to merge it in GitHub.
