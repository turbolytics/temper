# Knock-on Differences Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Tell root differences from knock-ons in the compatibility harness, so a statement that differs only because an earlier write diverged stops counting against the score.

**Architecture:** A parse-tree extractor lists what each statement reads and writes. During the in-order replay, a per-database graph marks objects that a non-matching write diverged and records candidate roots. After the replay, every `differs` statement runs again alone on fresh databases: its setup comes from the graph, the product gets PostgreSQL's rows for diverged tables, and the result decides knock-on, root or unverified.

**Tech Stack:** Python 3 in `compat/postgres/recipe/oracle` (pglast 7.25, psycopg 3), pytest against real PostgreSQL 17.12 servers from `compat/postgres/compose.yml`; Go site tests for the method version.

**Spec:** `docs/superpowers/specs/2026-11-29-compat-knock-ons-design.md`

## Global Constraints

- Only outcomes `differs` and `documented` (a `differs` that matched a documented rule) can become knock-ons; the spec runs the knock-on check before documented-rule matching. `refused`, `crash` and every other outcome keep their outcome.
- "Unknown means not diverged": when the extractor can't see what a statement touches, nothing is marked diverged.
- Unverified statements keep their in-order outcome and still count (decided 2026-11-29).
- A knock-on is ledger outcome `"drift"` with `reason` `"state diverged earlier: <object> at <file>:<line>"` (or `"matches when run alone"` when the graph names no root), plus `root` `{"file","line"}` and `via` `[names]`.
- Every ledger line gains `reads` and `writes` (sorted lists of schema-qualified names) and `akey` (see Task 3).
- A checked line gains `"isolated": {"result": "knock_on"|"root"|"unverified", "why": str, "setup": int, "copied": [str]}`.
- The existing Blocked rules in `replay.drift()` and the `tainted` flag stay and run first.
- Tests use synthetic SQL only. No product name, score or result goes into this repo.
- METHOD becomes version 1.1; control counts are re-recorded from the reference rerun (Task 7).
- Oracle tests follow the oracle's existing convention: plain pytest, no `temper.Covers` (Ruling: the oracle has no temper adapter today; adding one is out of scope).

## Running tests

From `compat/postgres`:

```bash
docker compose build oracle
docker compose up -d --wait reference reference_a2 reference_b
docker compose run --rm --no-deps oracle pytest -q tests/<file>.py
docker compose down   # at the end of a session
```

Tests that need no database (Tasks 1, 2, the pure parts of 4, 5) run the same way.

## Review Focus

1. Names under `SET search_path`, schema-qualified names and temporary tables (`pg_temp`): the same table must get the same name in reads and writes. Test in Task 1.
2. Writes hidden inside a query: `WITH x AS (INSERT … RETURNING *) SELECT …`, `SELECT nextval('s')`. Test in Task 1.
3. The product crashing or dropping its connection during an isolated run: the check must end unverified and the run must go on. Test in Task 4.
4. COPY … FROM in a setup (the regression fixtures load this way): the setup must replay it with its data. Test in Task 4.
5. Copying a table with many rows into the product (fixtures have 10,000): the copy must batch and finish. Test in Task 4 with 2,000 rows.

---

### Task 1: Read/write extractor

**Files:**
- Create: `compat/postgres/recipe/oracle/compat/access.py`
- Test: `compat/postgres/recipe/oracle/tests/test_access.py`

**Interfaces:**
- Produces:
  ```python
  @dataclass
  class Access:
      reads: set[str]        # relations and sequences read, schema-qualified ("public.t")
      writes: set[str]       # relations and sequences written
      creates: set[str]      # objects this statement creates, incl. "fn:public.f", "type:public.ty"
      drops: set[str]
      truncates: set[str]
      uses: set[str]         # "fn:…" and "type:…" names the statement calls or casts to
      view_sources: dict[str, set[str]]   # CREATE [MATERIALIZED] VIEW name -> relations it reads
      search_path: list[str] | None       # set by SET search_path, else None
      txn: tuple[str, str | None] | None  # ("begin"|"commit"|"rollback"|"savepoint"|"rollback_to"|"release", name)
      session: bool          # SET/RESET/DISCARD of a session setting
      known: bool            # False when the statement calls a user function, DO block, or anything whose effects the tree can't show

  def access(sql: str, search_path: list[str]) -> Access
  ```
  Default search path is `["public"]`; `pg_temp` names stay `pg_temp.<name>`. Unqualified relation names resolve to the first schema of the search path (Ruling: the harness can't see which schema holds a table without querying; first-schema resolution matches every corpus file we run, which create in the first schema).

- [ ] **Step 1: Write the failing tests** (one test per row; each asserts the named fields)

  | Test | SQL | Assert |
  |---|---|---|
  | `test_select_reads` | `SELECT a FROM t JOIN s.u ON true` | `reads == {"public.t","s.u"}`, `writes == set()` |
  | `test_insert_select` | `INSERT INTO t2 SELECT * FROM t` | `writes == {"public.t2"}`, `reads == {"public.t"}` |
  | `test_update_from` | `UPDATE t SET a=1 FROM u WHERE t.a=u.a` | `writes == {"public.t"}`, `"public.u" in reads` |
  | `test_cte_write` | `WITH x AS (INSERT INTO t VALUES (1) RETURNING *) SELECT * FROM x` | `writes == {"public.t"}` |
  | `test_ctas` | `CREATE TABLE t2 AS SELECT * FROM t` | `creates == {"public.t2"}`, `writes == {"public.t2"}`, `reads == {"public.t"}` |
  | `test_view` | `CREATE VIEW v AS SELECT * FROM t` | `creates == {"public.v"}`, `view_sources == {"public.v": {"public.t"}}` |
  | `test_drop_truncate` | `DROP TABLE t; ` and `TRUNCATE u` (two calls) | `drops == {"public.t"}`; `truncates == {"public.u"}`, `writes == {"public.u"}` |
  | `test_sequence` | `SELECT nextval('s')` | `writes == {"public.s"}` |
  | `test_serial_insert` | `INSERT INTO t DEFAULT VALUES` | `writes == {"public.t"}` (the default sequence is tracked by Task 2 through the table) |
  | `test_search_path` | `access("SELECT * FROM t", ["s", "public"])` and `access("SET search_path = s, public", ["public"])` | `reads == {"s.t"}`; `search_path == ["s","public"]`, `session is True` |
  | `test_temp_table` | `CREATE TEMP TABLE tt (a int)` | `creates == {"pg_temp.tt"}` |
  | `test_txn` | `BEGIN`, `SAVEPOINT p`, `ROLLBACK TO SAVEPOINT p`, `COMMIT` | `txn == ("begin", None)`, `("savepoint","p")`, `("rollback_to","p")`, `("commit", None)` |
  | `test_functions_and_types` | `CREATE FUNCTION f() RETURNS int LANGUAGE sql AS 'SELECT 1'`; `SELECT f(), 1::mytype` | `creates == {"fn:public.f"}`; `uses == {"fn:public.f","type:public.mytype"}`, `known is False` |
  | `test_builtin_call_is_known` | `SELECT length('x') FROM t` | `known is True`, `uses == set()` |
  | `test_unparsable` | `NOT SQL` | returns `Access` with all sets empty and `known is False` |

  A function is "built in" when its name is in the inventory's `sql.function` list or schema-qualified with `pg_catalog`; pass that set in with a module-level default loaded lazily from `/lattices` (Ruling: tests pass a small set explicitly via `access(sql, path, builtins={"length"})`; add that keyword).

- [ ] **Step 2: Run them to see them fail**

  Run: `docker compose run --rm --no-deps oracle pytest -q tests/test_access.py`
  Expected: FAIL, `ModuleNotFoundError: compat.access`

- [ ] **Step 3: Implement `access()`** with a `pglast.visitors.Visitor` over `pglast.parse_sql(sql)`, as `tag.py`'s `_Tagger` does. Map `RangeVar` in FROM/JOIN to reads; `InsertStmt.relation`, `UpdateStmt.relation`, `DeleteStmt.relation`, `MergeStmt.relation`, `CopyStmt` (FROM), `TruncateStmt`, `AlterTableStmt`, `IndexStmt.relation`, `RefreshMatViewStmt` to writes; `CreateStmt`, `CreateTableAsStmt`, `ViewStmt`, `CreateSeqStmt`, `CreateFunctionStmt`, `CompositeTypeStmt`/`CreateEnumStmt`/`CreateDomainStmt` to creates; `DropStmt` to drops; `nextval`/`setval` string arguments to sequence writes; `TransactionStmt` to `txn`; `VariableSetStmt` to `session` (and `search_path`).

- [ ] **Step 4: Run them to see them pass**

  Run: same command. Expected: all pass.

- [ ] **Step 5: Commit**

  ```bash
  git add compat/postgres/recipe/oracle/compat/access.py compat/postgres/recipe/oracle/tests/test_access.py
  git commit -m "compat: extract what each statement reads and writes"
  ```

### Task 2: Diverged-object graph

**Files:**
- Create: `compat/postgres/recipe/oracle/compat/graph.py`
- Test: `compat/postgres/recipe/oracle/tests/test_graph.py`

**Interfaces:**
- Consumes: `Access` from Task 1.
- Produces:
  ```python
  Root = dict  # {"file": str, "line": int}

  class Diverged:
      def touched(self, acc: Access) -> dict[str, Root]   # diverged objects among acc.reads|acc.writes, views expanded to sources
      def after(self, acc: Access, at: Root, outcome: str) -> None
      def objects(self) -> dict[str, Root]                # current map, for the isolated copy step
  ```
  `after()` rules, in order: record `view_sources`; apply `txn` (begin opens a frame, savepoint pushes a named frame, rollback/rollback_to restore the map saved at that frame, commit/release drop frames); if `outcome == "match"`: remove `creates | drops | truncates` from the map; if the statement wrote anything and either `outcome` is one of `differs, refused, documented, crash, timeout` or `touched(acc)` is non-empty: mark every name in `acc.writes | acc.creates` with the root (the first touched object's root when propagating, else `at`). `timeout` is passed when side b timed out.

- [ ] **Step 1: Write the failing tests** (pure, build `Access` by calling `access()`):
  - `test_differing_write_diverges`: after `INSERT INTO t …` with outcome `differs` at `("f",3)`, `touched(access("SELECT * FROM t"))` == `{"public.t": {"file":"f","line":3}}`.
  - `test_matching_write_does_not_diverge`: outcome `match` → `touched` empty.
  - `test_untouched_table`: diverged `t`, `touched(access("SELECT * FROM u"))` empty.
  - `test_propagation`: diverged `t` at line 3; `CREATE TABLE t2 AS SELECT * FROM t` with outcome `match` at line 5; `touched(SELECT … FROM t2)` == `{"public.t2": root line 3}`.
  - `test_view_expands`: diverged `t`; `CREATE VIEW v AS SELECT * FROM t` (match); `touched(SELECT * FROM v)` has `public.t`.
  - `test_recovery`: diverged `t`; `DROP TABLE t` (match), `CREATE TABLE t (a int)` (match); `touched(SELECT * FROM t)` empty.
  - `test_truncate_recovers`: diverged `t`; `TRUNCATE t` (match) → empty.
  - `test_rollback_undoes`: `BEGIN`; differing `INSERT INTO t`; `ROLLBACK` (match) → empty.
  - `test_rollback_to_savepoint`: `BEGIN`; differing write to `t`; `SAVEPOINT p`; differing write to `u`; `ROLLBACK TO SAVEPOINT p` → `t` diverged, `u` not.
  - `test_unknown_does_not_diverge`: `SELECT f()` (known False, writes empty) with outcome `differs` → map unchanged.

- [ ] **Step 2: Run to see them fail.** `pytest -q tests/test_graph.py` → `ModuleNotFoundError: compat.graph`.
- [ ] **Step 3: Implement `Diverged`** in `graph.py` as above.
- [ ] **Step 4: Run to see them pass.**
- [ ] **Step 5: Commit** `compat: track objects a non-matching write diverged`.

### Task 3: Record reads, writes and candidates during replay

**Files:**
- Modify: `compat/postgres/recipe/oracle/compat/replay.py` (`run()` around lines 423–455, `_one()` around 457–560)
- Test: `compat/postgres/recipe/oracle/tests/test_knock_ons.py`

**Interfaces:**
- Consumes: `access()`, `Diverged`.
- Produces in each ledger line: `reads`, `writes` (sorted lists), `akey` (`answer_key(a, is_ordered)`), and on a `differs` or `documented` line whose `touched()` is non-empty, `candidate: {"root": Root, "via": [sorted names]}`. Outcomes don't change in this task.
  ```python
  def answer_key(r: dict | None, is_ordered: bool) -> str | None
  ```
  sha256 (16 hex) of `json.dumps(_canon(_masked(r), is_ordered))`; for an error only the sqlstate counts, as in `_same()`. `None` when `r` is None.
- `run()` keeps one `Diverged` and one search path per database: the shared regression database keeps both across files (search path resets per file, since each file is a new session); a file with its own database starts fresh.

- [ ] **Step 1: Write the failing tests** with the planted-write helper below (side b's INSERT really stores different rows):

  ```python
  def plant(monkeypatch, original, replacement):
      real = replay.execute
      def rewritten(conn, stmt, side, **kw):
          if side == "b" and stmt.sql == original:
              kw["sql"] = replacement
          return real(conn, stmt, side, **kw)
      monkeypatch.setattr(replay, "execute", rewritten)
  ```

  - `test_candidate_points_at_the_write`: plant `INSERT INTO t VALUES (1),(2)` → `(1),(3)`; file `CREATE TABLE t(a int); INSERT INTO t VALUES (1),(2); SELECT a FROM t ORDER BY a;`. Last line: `outcome == "differs"`, `candidate == {"root": {"file": "t", "line": 1}, "via": ["public.t"]}`. (Line numbers come from `parse_file`; assert against the INSERT line's own `line` field.)
  - `test_untouched_read_has_no_candidate`: same plant, then `SELECT 1 FROM u` after `CREATE TABLE u(a int)`, with a lying `execute` on that SELECT as in `test_negative_control_planted_wrong_answer` → `"candidate" not in line`.
  - `test_shared_database_keeps_divergence`: two files with `shared_db=True`, the planted INSERT in the first, the differing SELECT in the second → the SELECT has a candidate.
  - `test_own_database_starts_clean`: the same two files with `shared_db=False` (the second file creates and fills its own `t` correctly, then a lying SELECT) → no candidate.
  - `test_lines_record_reads_writes_and_akey`: any file; every line has `reads`, `writes` lists and an `akey` string or None.
  - `test_reference_has_no_candidates`: the existing reference-against-itself file → no line has a candidate.

- [ ] **Step 2: Run to see them fail.** `pytest -q tests/test_knock_ons.py` → KeyError / assertion on `candidate`.
- [ ] **Step 3: Implement** in `run()`/`_one()`: compute `acc = access(stmt.sql, path)` before executing; after the outcome is decided, set `reads`, `writes`, `akey`; for `differs` and `documented`, attach `candidate` from `graph.touched(acc)`; then call `graph.after(acc, at, outcome_for_graph)` where `outcome_for_graph` is `"timeout"` when side b timed out, else the line's outcome; update `path` when `acc.search_path` is set.
- [ ] **Step 4: Run** the new file and `tests/test_replay.py`. Expected: all pass.
- [ ] **Step 5: Commit** `compat: record reads, writes and knock-on candidates in the ledger`.

### Task 4: Run each difference alone

**Files:**
- Create: `compat/postgres/recipe/oracle/compat/alone.py`
- Modify: `compat/postgres/recipe/oracle/compat/replay.py` (`run()` calls `alone.check()` after writing the ledger, unless `isolate=False`)
- Test: `compat/postgres/recipe/oracle/tests/test_alone.py`, more cases in `tests/test_knock_ons.py`

**Interfaces:**
- Consumes: ledger lines from Task 3, `CorpusFile`/`Stmt`, `replay._Sides`, `replay.execute`, `replay._same`, `replay.ordered`, `replay.answer_key`.
- Produces:
  ```python
  def setup_for(target: int, lines: list[dict], stmts: list[Stmt], shared: list[bool]) -> list[Stmt]
  def run_alone(subject: str, setup: list[Stmt], target: Stmt, copy: list[str], timeout_ms: int) -> dict
      # {"a": result|None, "a2": result|None, "b": result|None, "error": str|None, "copied": [names]}
  def decide(line: dict, alone: dict) -> dict      # the "isolated" record
  def check(subject: str, files: list, ledger: Path, timeout_ms: int) -> None   # rewrites outcomes.jsonl in place
  ```
  `setup_for`: walk back from `target` over earlier statements in the same database stream (all earlier `shared` statements for a shared-db file; earlier statements of its own file otherwise). Keep a `need` set, starting with the target's `reads | writes` plus the target's `uses`. Include a statement when its `writes | creates` meets `need` and its in-order `a.sqlstate` is None; then add its `reads | uses` to `need`, and remove its `creates` from `need` (earlier history of a created object is gone). Also include, from the target's own file, every earlier `session` statement, and the statements since the last unmatched `BEGIN`. Return them in original order.
  `run_alone`: fresh `_Sides(subject, "alone", timeout_ms)`; run each setup statement on a, a2, b; any error on any side, or a crash/timeout on b, sets `error`. Then for each name in `copy` that is a table: `SELECT *` on side a, `TRUNCATE` on b, insert a's rows on b in batches of 500 with `executemany`; for a sequence: `setval` on b to a's `last_value`. A copy error sets `error`. Then run the target on a, a2, b. Always drop the databases.
  `decide`: in this order: `error` → unverified (why = the error); `not _same(alone.a, alone.a2)` → unverified ("PostgreSQL disagreed with itself alone"); `answer_key(alone.a) != line.akey` → unverified ("PostgreSQL's answer changed alone"); `_same(alone.a, alone.b)` → knock_on; else root.
  `check`: for every line with `outcome` in `("differs", "documented")`: build the setup, `copy` = the line's `candidate.via` (empty if none), run, decide, set `line["isolated"]`; for `knock_on`, set `outcome = "drift"`, `root`/`via` from the candidate (when present) and the reason from Global Constraints.

- [ ] **Step 1: Write the failing tests.**
  Pure (`test_alone.py`, synthetic lines):
  - `test_setup_walks_back_to_writers`: lines for `CREATE TABLE t`, `CREATE TABLE u`, `INSERT INTO t`, `INSERT INTO u`, `SELECT FROM t` → setup is `[CREATE t, INSERT t]`.
  - `test_setup_stops_at_create`: `CREATE t; INSERT t; DROP t; CREATE t; INSERT t; SELECT t` → setup is the last `CREATE t; INSERT t`.
  - `test_setup_skips_statements_postgres_rejected`: an `INSERT INTO t` whose line has `a.sqlstate == "23505"` is left out.
  - `test_setup_keeps_session_and_open_transaction`: `SET search_path = public; BEGIN; INSERT INTO u …; SELECT FROM t` → includes the SET and the BEGIN and the INSERT into u.
  - `test_decide_table`: four synthetic `alone` dicts → `unverified` (error), `unverified` (a ≠ a2), `unverified` (akey changed), `knock_on`, `root`.
  Database (`test_knock_ons.py`):
  - `test_knock_on_confirmed_alone`: the planted INSERT from Task 3 and the differing SELECT → SELECT `outcome == "drift"`, `isolated.result == "knock_on"`, `isolated.copied == ["public.t"]`, `root` at the INSERT; the INSERT itself stays `differs` with `isolated.result == "root"`.
  - `test_root_confirmed_alone`: lying `execute` on the SELECT itself (no planted write) → stays `differs`, `isolated.result == "root"`.
  - `test_guard_function_read_is_unverified`: `CREATE TABLE t(a int); INSERT INTO t VALUES (1); CREATE FUNCTION f() RETURNS bigint LANGUAGE sql AS 'SELECT count(*) FROM t'; SELECT f();` with a lying `execute` on `SELECT f()` → the setup includes the CREATE FUNCTION but not the INSERT (the extractor can't see inside f), PostgreSQL's alone answer is 0 not 1 → `isolated.result == "unverified"`, outcome stays `differs`.
  - `test_crash_alone_is_unverified` (Review Focus 3): plant `execute` raising `psycopg.OperationalError` on side b for the target only when `kw.get("alone")` is set (pass `alone=True` from `run_alone`) → unverified, and later lines still processed.
  - `test_copy_from_in_setup` (Review Focus 4): `CREATE TABLE t(a int); COPY t FROM stdin;` with data `1\n2\n\.` then a lying `SELECT count(*) FROM t` → the setup includes the COPY with its data, PostgreSQL's alone answer is 2 → root.
  - `test_copy_many_rows` (Review Focus 5): planted `INSERT INTO t SELECT g FROM generate_series(1,2000) g` → `…(1,1999) g` on b, then a differing `SELECT count(*) FROM t` → knock_on.
  - `test_reference_stays_clean`: the reference against itself → no line has `isolated`, counts unchanged.

- [ ] **Step 2: Run to see them fail.** `pytest -q tests/test_alone.py tests/test_knock_ons.py` → `ModuleNotFoundError: compat.alone`.
- [ ] **Step 3: Implement `alone.py`** and the call from `replay.run()`; pass `alone=True` through `execute`'s `**kw` (execute ignores unknown keys today; keep it that way).
- [ ] **Step 4: Run** both files plus `tests/test_replay.py` and `tests/test_repro.py` (repro's slices call `replay.run`; pass `isolate=False` there so a repro shows the in-order answer). Expected: all pass.
- [ ] **Step 5: Commit** `compat: run each difference alone with PostgreSQL's inputs`.

### Task 5: Root causes in the report

**Files:**
- Modify: `compat/postgres/recipe/oracle/compat/report.py` (`render_report`, after the silent-wrong-answer section)
- Test: `compat/postgres/recipe/oracle/tests/test_report.py`

**Interfaces:**
- Consumes: ledger lines with `root`, `via`, `isolated`.
- Produces: a `## Root causes` section: a table of root statements (`file:line`, statement, its outcome, knock-ons, objects), most knock-ons first, at most `TOP` rows; then the sentence `"<n> differences were checked alone and could not be verified; they still count."` and up to `TOP` samples with `isolated.why`.

- [ ] **Step 1: Write the failing tests:** `test_root_causes_ranked` (three knock-ons with one root and one with another → the first root's row comes first with `3`), `test_unverified_counted` (two unverified lines → the sentence with `2` and both whys), `test_no_root_causes` (no knock-ons → `"None."` under the heading).
- [ ] **Step 2: Run to see them fail.**
- [ ] **Step 3: Implement.** Change the existing knock-on sentence to: `"{n} statements failed only as a knock-on of an earlier difference (an aborted transaction, an object one side lacks, or an object an earlier statement changed differently); they prove and blame nothing."`
- [ ] **Step 4: Run** `tests/test_report.py`. Expected: pass.
- [ ] **Step 5: Commit** `compat: report root causes and unverified differences`.

### Task 6: Method 1.1 text

**Files:**
- Modify: `compat/postgres/README.md` (Blocked row), `compat/postgres/METHOD` (version, date), `site/compat_test.go:203,217,227`

**Interfaces:**
- Produces: README Blocked row: `An earlier difference prevents a fair test. Examples are an aborted transaction, a table only one side has, or a table an earlier statement changed differently on your product. A difference counts as Blocked only when it matches PostgreSQL run alone with PostgreSQL's inputs.` METHOD `version: 1.1`, `date:` the day Task 7's reference run finishes.

- [ ] **Step 1: Update `site/compat_test.go`** to expect `Method version 1.1` and the new date; run `go test ./site/` → FAIL (METHOD still 1.0).
- [ ] **Step 2: Update METHOD and the README row.** Run `go test ./site/` → PASS.
- [ ] **Step 3: Run `make check-matrix`.** Expected: exit 0.
- [ ] **Step 4: Commit** `compat: method 1.1, knock-ons checked alone`.

### Task 7: Rerun and accept (private)

**Files:**
- Modify: `compat/postgres/METHOD` (`control_*` counts)
- Private: `compat-results` repo, on a feature branch with a PR (never `main` directly)

- [ ] **Step 1: Rerun the reference.** `temper run --level compat … scenarios run --scenario compat.replay --subject postgres.reference --build` (no clean step). Expected: 0 `differs`, no line with `isolated`. Record `control_statements`, `control_matched`, `control_noise` in METHOD; `go test ./site/` passes; commit `compat: control counts for method 1.1`.
- [ ] **Step 2: Rerun pg_duckdb.release, doltgres.release, yugabyte.release** the same way, one at a time, results into the private checkout.
- [ ] **Step 3: Before/after table** in the private repo (`postgres/method-1.1.md`): per subject, score, counts by outcome, knock-ons, unverified, and features whose verdict changed.
- [ ] **Step 4: Confirmed findings still count.** For every confirmed finding listed in the private repo's confirm notes, find its ledger line by statement text: outcome must not be `drift`. Any that turned into a knock-on stops the task: report it to the user before going on.
- [ ] **Step 5: Hand-check 50 random knock-ons** across subjects: each root plausibly causes its knock-on. Write the sample and verdicts into `method-1.1.md`.
- [ ] **Step 6: Open the private PR**, then push the temper branch and tell the user both PRs are ready.
