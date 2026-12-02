# Compatibility method 1.2.1: findings inherited from the base PostgreSQL

Status: approved 2026-12-02 (short design).

## Why

YugabyteDB 2026.1.3.1 is PostgreSQL 15.12's query code on distributed
storage. Against PostgreSQL 17.12, a difference has one of three causes:

1. PostgreSQL changed between 15 and 17, and the product answers as 15 does;
2. a PostgreSQL 15.12 bug fixed later, which the product carries;
3. the product's own change or bug.

The report counts all three as the product's. A report to the vendor must show
only the third as theirs. Method 1.1 sorted these by hand, against the wrong
control (15.15). This makes it a computed check against the exact base.

## Design

- **A base subject.** `postgres15.base`: sides a and a2 are the PostgreSQL
  17.12 reference servers (`reference`, `reference_a2`), side b is stock
  `postgres:15.12@sha256:8f6fbd24…`. It runs only inside `oracle inherit`,
  never in the replay scenario, and gets no report or score.
- **Which products have one.** `compat/subjects.py` `BASES` maps a subject to
  its base: `yugabyte.release` → `postgres15.base` (PostgreSQL 15.12).
- **`oracle inherit SUBJECT REPORTS`.** For each issue group in
  `buckets.json`, it reruns the statement `confirm` would rerun, alone, on the
  base subject, and asks `confirm.reproduces` whether stock 15.12 failed the
  same way (the same kind and signature). It writes `REPORTS/inherit.json`:
  - `inherited`: 15.12 fails the same way;
  - `own`: 15.12 answers as PostgreSQL 17 does, or fails differently;
  - `unknown`: the check couldn't tell (PostgreSQL disagreed with itself, its
    answer changed, the setup failed). Unknown groups stay the product's.
- **Reports use it.** `oracle page` sets `inherited_from: "PostgreSQL 15.12"`
  on each inherited issue and lists it under Inherited, next to review.yml's
  hand-written upstream links. The site renders the field. `findings.csv`
  gets the column.
- **`make inherit-compat-postgres SUBJECT= RESULTS=`** starts the base's
  servers in their own Compose project, runs the check, and removes them.
- **Method 1.2.1.** It adds a classification and changes no existing outcome.
  The control's counts stay as recorded for 1.2.

## Approaches considered

- A full replay on 15.12, compared line by line: knock-on noise from earlier
  statements would mix in.
- A hand-written list: the 15.15 mistake again.
- Rerunning each group's statement alone on the base (chosen): the same check
  confirmation already trusts, on PostgreSQL's 50 ms databases.

## Tasks

1. `compat/inherit.py` with tests (fake runner, as `test_confirm.py` does):
   inherited, own, unknown, a subject without a base refused.
2. The base subject (`db.SUBJECTS`, `subjects.BASES`, the `pg15` service in
   `compose.yml`), the topology test skipping `.base`, and the make target.
3. `oracle page` and the site: `inherited_from`, the Inherited list, the CSV
   column, golden pages regenerated, pg_duckdb's snapshot unchanged.
4. `METHOD` 1.2.1. Then run it on YugabyteDB's 1.2 results (private).
