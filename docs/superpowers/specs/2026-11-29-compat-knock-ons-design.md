# Knock-on differences: tracking diverged objects

Date: 2026-11-29. Status: draft for review.

## Why

A compatibility report's numbers must come from code, and every number must
blame the statement that caused it. Today one wrong write can produce many
"different answer" outcomes: a product writes slightly different rows into a
table, and every later read of that table differs too. Each of those reads
counts as a silent wrong answer, lowers the score, and blames the feature the
read happened to use. The real defect is the one write.

The harness already removes some knock-ons as **Blocked** (`drift` in the
ledger): an aborted transaction, or an object error on one side only. It
misses a read that succeeds on both sides but returns different rows because
an earlier write diverged. It also forgets state between files that share the
regression database: `sides.tainted` resets per file, but the database does
not.

This is layer 6 of the layered method agreed on 2026-11-29:

| Layer | What | Decided by |
|---|---|---|
| 0 | PostgreSQL against PostgreSQL finds no differences | code |
| 1 | Drop statements where the two PostgreSQL servers disagree (noise) | code |
| 2 | Compare the product with PostgreSQL: one outcome per statement | code |
| 3 | Scope and documented differences | rules drafted from the vendor's docs, reviewed, applied by code |
| 4 | Inherited from the product's base PostgreSQL release | code (later) |
| 5 | Buckets of differences | code (later) |
| **6** | **Knock-ons: which differences an earlier one caused** | **code (this design)** |
| 7 | Confirmation, 10 out of 10 on fresh servers | code runs it (later) |
| 8–9 | Links to tracker issues, impact text | reviewed proposals |

The rule across layers: layers 0 to 6 decide every count and the score, and
rerun to the same answer. Reviewed layers add committed data and never change
a count.

## Goals

1. For every statement, extract from the parse tree the objects it **writes**
   and the objects it **reads**: tables, views, materialized views and
   sequences, schema-qualified by the search path in effect.
2. Keep a map of **diverged objects** for each database, with the statement
   that diverged each one. The shared regression database keeps its map across
   files; a file with its own database starts empty.
3. **Run each difference alone.** After the in-order run, every statement
   that ended as a different answer or a different type runs again on fresh
   databases, on all three servers, with only the setup it needs. That run,
   not the graph, decides whether it is a knock-on (see "Checking each
   difference alone").
4. A knock-on, confirmed by the isolated run, ends as **Blocked**, with `root` (the root statement's file and
   line, when the graph names one) and `via` (the diverged objects it
   touched) in its ledger line. A root difference keeps its outcome and
   counts as it does today, marked as confirmed alone.
5. The report lists **root causes**: each root statement with its outcome and
   how many knock-ons it caused, most first.
6. Knock-ons stay out of the score, as Blocked statements are today.

## How objects diverge, propagate and recover

- **Diverge.** A statement that writes an object diverges it when its outcome
  is different answer, different type, refused, documented, crash or a
  timeout on the product's side. Writes include INSERT, UPDATE, DELETE, MERGE,
  COPY FROM, TRUNCATE, ALTER TABLE, CREATE INDEX, REFRESH MATERIALIZED VIEW,
  and `nextval`/`setval` on a sequence (including a serial column's default
  sequence during INSERT).
- **Propagate.** A write that reads a diverged object diverges its targets,
  even when its own output matches: `INSERT … SELECT`, `CREATE TABLE AS`,
  `UPDATE … FROM`, `SELECT INTO`. The new divergence keeps the original root.
- **Views.** `CREATE VIEW` and `CREATE MATERIALIZED VIEW` record their source
  objects. Reading a view reads its sources.
- **Recover.** An object stops being diverged when a statement that matches
  on both sides replaces its contents outright: DROP, CREATE (a new object
  under that name), or TRUNCATE.
- **Unknown means not diverged.** When the parser can't tell what a statement
  touches (a function body, a trigger, a foreign-key cascade, a rule, dynamic
  SQL in a DO block), the harness assumes nothing diverged. It can miss a
  knock-on, so a few knock-ons may still count; it never hides a real
  difference by guessing.

- **Which outcomes can become knock-ons** (my call). Only different answer
  and different type. A refusal says the feature is unsupported, and a crash
  is a crash, whatever the data; both keep their outcome. The knock-on check
  runs before documented-rule matching.
- **Transactions** (my call). A divergence made inside an explicit
  transaction block is undone when both sides roll it back, and divergences
  made since a savepoint are undone by a matching ROLLBACK TO SAVEPOINT.
  Keeping them would block later statements for no reason, which is the
  direction that hides bugs.
- **A root with many knock-ons is a finding in itself** (my call). One
  diverged shared table, such as a regression fixture loaded in test_setup,
  can block every later read of it. That is correct, since those reads can't
  be tested fairly, but the report must show it: Root causes ranks such a
  statement first, with its knock-on count.

The existing Blocked rules (aborted transaction, object errors, the tainted
flag after a refused state change) stay as they are, and run first.

## Checking each difference alone

The graph is an inference from the SQL. Running the statement alone, with
PostgreSQL's inputs, measures it, so a parser mistake can neither hide a bug
nor invent a knock-on.

- **Which statements.** Every statement whose in-order outcome is `differs`,
  after the existing Blocked rules. That is a few thousand at most, not the
  whole corpus.
- **Its setup.** Walking back from the statement, the earlier statements in
  the same database that created or wrote an object it depends on: the
  objects it reads or writes, the functions and types it uses, and,
  recursively, what those statements read and use. A CREATE of an object ends
  the walk for that object, since earlier history is gone. Statements that
  errored on PostgreSQL in the in-order run are left out, since they changed
  nothing there. Add the session's SET statements from the statement's file,
  and the earlier statements of its open transaction block, if it is inside
  one. The setup keeps the original order, and only pulls in the shared
  fixtures (such as `tenk1`) the statement needs. The ledger records each
  statement's reads and writes, so a setup can be rebuilt from the ledger and
  the corpus alone.
- **PostgreSQL's inputs.** Replaying the setup on the product repeats the
  product's mistakes: a knock-on's root write is in its setup by
  construction. So after the setup runs on all three servers, every table
  the statement reads that the graph marks as diverged is overwritten on the
  product with PostgreSQL's rows (`TRUNCATE`, then plain `INSERT`s of the
  rows read from side a), and every diverged sequence gets PostgreSQL's value
  with `setval`. Then the statement runs on all three servers.
- **The decision:**

  | Check | Result |
  |---|---|
  | PostgreSQL's isolated answer differs from its in-order answer, a setup statement or the copy fails, or the two PostgreSQL servers disagree | **Unverified:** keep the in-order outcome; it still counts. |
  | The product matches PostgreSQL | **Knock-on:** Blocked, with the graph's root if it has one, else "matches when run alone". |
  | The product still differs | **Root difference:** keeps its outcome, marked confirmed alone. |

  The first row is the guard. An isolated match only counts when
  PostgreSQL's isolated answer reproduces its in-order answer, so a setup
  that leaves a table empty can't make a bug look like a match. Unverified
  statements keep counting, so the score can only be too harsh, never
  flattering (decided 2026-11-29). The report lists them as possible
  knock-ons, unverified.
- **The runner is reused.** Layer 7 runs the same isolated check 10 times to
  confirm a finding.
- **Cost.** One fresh database per checked statement and side, plus its
  setup. It grows with the number of differences, so a very compatible
  product costs little extra and a poor one costs more.

## Non-goals

- Comparing table contents after writes (approach B below). Revisit after the
  rerun shows how much is left unexplained.
- Explaining root causes in prose (an LLM layer, reviewed, later).
- Buckets (layer 5), the base-version run (layer 4), the control gate
  (layer 0), and the PDF. The isolated runner built here is what layer 7
  will repeat 10 times; the repetition and its report come later.

## Anti-goals

- **Hiding a real bug.** A statement becomes a knock-on only when it matches
  run alone, under a setup that reproduces PostgreSQL's in-order answer.
  Every finding confirmed on a previous run (kept in the private results
  repo) must still count after the change. If one turns into a knock-on, the
  change is wrong until shown otherwise.
- **Results in the public repo.** Tests use small synthetic SQL. The rerun's
  numbers stay in the private results repo.

## Approaches

- **A. Track objects from the parse tree.** No extra
  queries and no slower runs; reproducible; gives the dependency graph
  directly. Misses divergence that a matching write leaves behind, such as an
  index that holds different entries.
- **B. Checksum touched tables after each write.** Catches hidden divergence
  and recovery. Costs queries after every write, probably 30–50% longer runs.
- **C. A, then B only for what A can't explain.**
- **D. A, plus running each difference alone (chosen 2026-11-29).** The graph
  names roots and builds each setup; the isolated run decides. Costs a few
  thousand small reruns instead of the whole corpus, and gives layer 7 its
  runner. Replaying every statement alone (about 52,000 fresh databases) was
  rejected: much slower, and it loses bugs that only show up in a sequence.

## Method change

The score moves, so this is a method change:

- `compat/postgres/METHOD`: version 1.1, with the date it lands. The control
  counts are re-recorded from the reference's rerun.
- `compat/postgres/README.md`: Blocked's meaning adds "or an object an
  earlier statement changed differently on your product".
- The method page shows the version from METHOD already; its text about
  Blocked links to the README.

## Ledger and report

- Every ledger line gains `reads` and `writes` (schema-qualified names).
- A checked statement gains `"isolated": {"result": "knock_on" | "root" |
  "unverified", "why": <text>, "setup": <statement count>, "copied": [<tables
  and sequences>]}`.
- A knock-on's ledger line: `"outcome": "drift"`, `"reason": "state diverged
  earlier: <object> at <file>:<line>"`, `"root": {"file": …, "line": …}`,
  `"via": ["public.t", …]`.
- `report.py` adds a **Root causes** section after crashes and silent wrong
  answers: root statement, outcome, knock-on count, objects. It also counts
  the unverified statements, with samples. The existing sentence counting
  knock-ons stays.

## Tests

In `recipe/oracle/tests`, against real PostgreSQL as today, with a planted
product difference (the existing `lying` pattern in `test_replay.py`):

- A planted different write to `t`, then `SELECT … FROM t` that differs: the
  SELECT is Blocked with `root` at the write and `via` `["public.t"]`.
- The same planted write, then a different `SELECT` from an untouched table
  `u` that differs: it stays a different answer.
- Propagation: diverged `t`, then `CREATE TABLE t2 AS SELECT … FROM t` that
  matches, then a differing read of `t2`: Blocked, root at the original write.
- Views: diverged `t`, a view over `t`, a differing read of the view: Blocked.
- Recovery: diverged `t`, `DROP TABLE t; CREATE TABLE t …` matching, then a
  differing read: a different answer again.
- Across files: two files sharing the regression database; a divergence in
  the first blocks a differing read in the second. Two files with their own
  databases do not share it.
- Unknown: a differing statement that calls a user function reading `t`
  (diverged) stays a different answer.
- Isolated check, knock-on: rewrite the INSERT into `t` on the product's
  side only, so its stored rows really differ, then a differing SELECT from
  `t`. With PostgreSQL's rows copied in, the SELECT matches: Blocked.
- Isolated check, root: plant a different answer on the SELECT itself. Run
  alone it still differs: it keeps its outcome, marked confirmed alone.
- Isolated check, guard: a SELECT whose setup the extractor can't see (it
  reads `t` through a function). PostgreSQL's isolated answer differs from
  its in-order one: unverified, outcome kept.
- Isolated check, copy: the product's INSERT into `t` is rewritten to store
  different rows; the copy step gives it PostgreSQL's rows, and the SELECT
  matches: Blocked, root at the INSERT.
- Unit tests for the read/write extractor on each statement form listed
  above, including search_path and schema-qualified names.
- The reference run against itself still has zero differences, and no
  statement is Blocked by this rule.

## Acceptance (private)

Rerun every subject. In the private results repo, record for each: the score,
the counts by outcome, and the features that changed verdict, before and
after. Check that every previously confirmed finding still counts. Hand-check
50 random new knock-ons: each `root` should plausibly cause its knock-on.

## Left to the builder

- How the extractor walks pglast's tree, and its module name (a sibling of
  `tag.py` is the natural place).
- How search_path is tracked (SET search_path statements; the default is
  `"$user", public`).
- Report formatting.
