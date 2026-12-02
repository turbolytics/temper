# Compatibility method 1.3: four fixes to grouping and isolation

Method 1.3 has two parts. This design is the second. The first is
`2026-12-01-compat-deterministic-parallel-pass2-design.md`, which makes pass 2
deterministic and parallel. These four fixes come from hand checks of
YugabyteDB's teaser candidates. They keep the method deterministic: every
fix works from the parse and the ledger, and none needs a new server or new
runtime observation.

The observed dependency graph
(`2026-12-02-compat-observed-dependency-graph-design.md`) is parked. We
revisit it only if unverified lines stay high after fix A. The YugabyteDB
rerun on 1.3 gives the number.

## Why

YugabyteDB's 1.2 run checked 3,856 differences alone: 2,398 roots, 122
knock-ons and 1,336 unverified. 809 of the unverified say PostgreSQL's answer
changed when run alone, so the setup missed a statement. 600 statements write
through a view, and the ledger records those writes against the view only.

An unverified line still counts, so this gap makes the report pessimistic, not
wrong. The harm a vendor sees is narrower:

- A group mixed roots and unverified lines. Its displayed example was
  unverified, and confirmation reran a different member (b4fbb71f78).
- A write that returns the right answer but stores the wrong rows was
  confirmed by its answer, so it confirmed 0 of 10 (50063ea9dd).
- A generic "rows differ" group held a catalog query and a `DELETE` that loses
  data (c76d3c2e1b).

## Goals

- Fewer unverified lines from writes through views.
- Every group is one kind of evidence: roots, or unverified lines, never both.
- A group's example is the statement confirmation reruns.
- A catalog query and a data-changing statement never share a generic group.
- A write-root is confirmed the way it was proven: by the rows it stored.

## Non-goals

- Triggers, rules, functions and `DO` blocks. Writes through them stay
  unrecorded, and their readers stay unverified.
- Runtime observation of any kind.
- Changing what counts in the score.

## Approaches

1. **Observe what PostgreSQL touched** (the parked design). Covers every
   mechanism, and adds a server, event triggers, timing-sensitive counters and
   versioned rollback. Rejected for 1.3: too much machinery for a gap that
   never makes a result wrong.
2. **Fix the four failures from the parse and the ledger (chosen).** Small
   changes in four modules. Leaves triggers and rules unverified, which is
   conservative and honest.

## Design

### Fix A: a write through a view writes the view's tables

The parser already records each view's source relations at `CREATE VIEW`.
Pass 1 keeps a map of plain views (not materialized views) per database. A
statement that writes a view also writes, transitively, the relations under
it. The ledger's `writes` field lists both the view and its relations. `DROP
VIEW` removes the view from the map, and `CREATE OR REPLACE VIEW` replaces its
sources. A temporary view leaves the map when its session ends.

Every consumer of `writes` benefits with no change of its own: pass 1's
knock-on candidates, pass 2's setup walk, its proof that a write stored other
rows, and fix D.

A view with an `INSTEAD` rule writes somewhere else. The expansion then adds
setup that isn't needed. Extra setup can only make a line unverified, never a
knock-on.

### Fix B: a group holds roots, and its example is what confirmation reruns

- A line whose isolated result is `unverified` groups apart from the others.
  The bucket key gains the flag, and the bucket records `"unverified": true`.
  A bucket without unverified lines keeps its id.
- The representative is the line confirmation reruns. `confirm.pick` returns
  the representative and nothing else.
- Confirmation skips unverified buckets. They can't reproduce alone, since
  PostgreSQL's isolated answer already changed.
- `page.json` gains `unverified`: those buckets, as issues. The site and the
  PDF list them in a section of their own, "Couldn't isolate", saying they
  still count in the score. They never appear among the findings.

### Fix C: a statement shape in the generic key

For crashes and silent wrong answers, whose signatures don't name a cause, the
bucket key gains the statement's shape: its parse node type (`select`,
`insert`, `update`, `delete`, `merge` and so on), with `/catalog` added when
every relation it reads is a system catalog. A statement that doesn't parse
has the shape `unparsed`.

Statement type, not a full fingerprint: a fingerprint would give every query
its own group and multiply confirmation's cost.

### Fix D: confirm a write-root by its stored rows

Pass 2 already proves that a write stores other rows: it replays the setup up
to the write and compares the table on both sides. The proof now records the
table in the line's isolated result, as `stored`.

Confirmation reruns such a line the same way. A round reproduces when the
table matches after the setup alone and differs after the setup and the
write. It records "the product stored the same rows" or "the table already
differed before the write" otherwise.

### Method 1.3

These fixes change results, so they ship under 1.3 with the parallel pass 2.
`METHOD` is bumped once, when both are in, and the control is rerun then. No
subject is rerun before that.

## Tests

- Fix A: an `INSERT` into a view writes the view and its table. A nested view
  writes all three. A materialized view doesn't expand. A dropped view stops
  expanding. The `insert_conflict` case, with the view refused on side b,
  makes the later `SELECT` a knock-on.
- Fix B: a bucket of roots and unverified lines splits in two. A bucket
  without unverified lines keeps its id. `pick` returns the representative.
  Confirmation skips an unverified bucket. `page.json` lists it under
  `unverified`, and the site and the PDF show it.
- Fix C: a catalog `SELECT` and a `DELETE` with the same signature and feature
  land in different buckets.
- Fix D: a writable CTE whose rows the product drops is proven by stored rows
  and confirms in every round.

## Left to the builder

- How the view map is stored in pass 1's per-database state.
- The exact wording of the "Couldn't isolate" section, in Google technical
  writing style.
