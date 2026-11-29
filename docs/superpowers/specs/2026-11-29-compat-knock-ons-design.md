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
3. A statement that does not match, and that reads or writes a diverged
   object, ends as **Blocked**, with `root` (the root statement's file and
   line) and `via` (the diverged objects it touched) in its ledger line.
4. The root statement keeps its own outcome and counts as it does today.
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

## Non-goals

- Comparing table contents after writes (approach B below). Revisit after the
  rerun shows how much is left unexplained.
- Explaining root causes in prose (an LLM layer, reviewed, later).
- Buckets (layer 5), the base-version run (layer 4), the control gate
  (layer 0), the confirmation runner (layer 7), and the PDF.

## Anti-goals

- **Hiding a real bug.** A statement that touches no diverged object is never
  Blocked by this rule. Every finding confirmed on a previous run (kept in
  the private results repo) must still count after the change. If one turns
  into a knock-on, the change is wrong until shown otherwise.
- **Results in the public repo.** Tests use small synthetic SQL. The rerun's
  numbers stay in the private results repo.

## Approaches

- **A. Track objects from the parse tree (chosen 2026-11-29).** No extra
  queries and no slower runs; reproducible; gives the dependency graph
  directly. Misses divergence that a matching write leaves behind, such as an
  index that holds different entries.
- **B. Checksum touched tables after each write.** Catches hidden divergence
  and recovery. Costs queries after every write, probably 30–50% longer runs.
- **C. A, then B only for what A can't explain.** The likely next step if the
  rerun leaves many unexplained differences.

## Method change

The score moves, so this is a method change:

- `compat/postgres/METHOD`: version 1.1, with the date it lands. The control
  counts are re-recorded from the reference's rerun.
- `compat/postgres/README.md`: Blocked's meaning adds "or an object an
  earlier statement changed differently on your product".
- The method page shows the version from METHOD already; its text about
  Blocked links to the README.

## Ledger and report

- A knock-on's ledger line: `"outcome": "drift"`, `"reason": "state diverged
  earlier: <object> at <file>:<line>"`, `"root": {"file": …, "line": …}`,
  `"via": ["public.t", …]`.
- `report.py` adds a **Root causes** section after crashes and silent wrong
  answers: root statement, outcome, knock-on count, objects. The existing
  sentence counting knock-ons stays.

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
