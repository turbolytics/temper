# Compatibility method 1.3: an observed dependency graph

**Status: parked (2026-12-02).** Method 1.3 ships the four deterministic fixes in
`2026-12-02-compat-method-1-3-fixes-design.md` instead. We revisit this design
only if unverified lines stay high after fix A there.

This design is part of method 1.3, beside
`2026-12-01-compat-deterministic-parallel-pass2-design.md`. That design makes
pass 2 deterministic and parallel. This one changes what pass 2 knows: which
earlier statements a difference depends on. Both ship in 1.3, and YugabyteDB
is rerun once on the result.

## Why

Pass 2 runs each difference alone, with only the setup it needs and with
PostgreSQL's inputs copied in. It decides "knock-on" or "root" only when it
knows the setup. Today that knowledge comes from parsing each statement
(`access.py`), and the parser sees only names written in the SQL.

Hand checks of YugabyteDB's teaser candidates found three ways this goes
wrong:

- **A write through a view is recorded against the view.** `insert into
  insertconflictv ...` writes the table under the view, but the ledger says it
  writes `insertconflictv`. A later `select * from insertconflict` then gets a
  setup without that insert. PostgreSQL's isolated answer changes, and the
  line comes out unverified. Unverified lines keep counting. One of them became
  the example of a 115-member "silent wrong answer" group (b4fbb71f78), and
  confirmation reran a different statement (app:pgdump:89).
- **A write that returns the right answer can still store the wrong rows.** A
  writable CTE into a temporary table returns the right `RETURNING` rows on
  YugabyteDB but doesn't keep them. Confirmation compares answers only, so
  group 50063ea9dd confirmed 0 of 10. The symptom group, d102f34701, confirmed
  10 of 10.
- **Generic signatures mix unrelated statements.** A silent wrong answer's
  signature is "rows differ", so group c76d3c2e1b holds a catalog query and a
  `DELETE` that loses data.

Static parsing can't fix the first one in general. Views, rules, triggers,
foreign-key cascades, functions and `DO` blocks all reach objects the SQL
doesn't name. Each would need its own special case, and the list never ends.
PostgreSQL already knows what each statement touched. The method should ask
it.

The value to a vendor is the full-system view: one complete, grouped,
reproducible map instead of ad hoc issues. A wrong example on a big group
undermines that map. This is a precondition for shipping YugabyteDB's report.

## Goals

- Record, for every statement, what it actually read, wrote and defined on
  PostgreSQL, observed rather than parsed.
- Build pass 2's setup and its copied inputs from those observations.
- Know nothing about views, rules or triggers in advance. A new mechanism in
  PostgreSQL needs no new code.
- Keep pass 1's verdicts unchanged. The observation must not change any answer
  that is compared.
- Fix the three failures above: writes through views and triggers, write-roots
  confirmed by answer only, and mixed generic groups.
- Keep the graph and the pass-2 walk independent of PostgreSQL, so the same
  model works for other systems later.

## Non-goals

- An observer for any system other than PostgreSQL. The seam is defined, and
  nothing else is built.
- Column-level dependencies. Table-level is enough to choose a setup.
- Replacing the parser. It still supplies session settings, transaction
  boundaries and the names a statement uses.
- Protocol-level replay. It stays parked.

## Anti-goals

- **Observation that changes the answers being compared.** An event trigger
  on side a would appear in `pg_dump` output and in catalog queries, and turn
  matches into differences. That would be worse than today.
- **A graph that invents knock-ons.** When the observation is missing, the
  line falls back to today's parse, which can miss a knock-on but never
  invents one. A missing observation never makes a line a knock-on.
- **Hand-written rules per object type.** If the design needs a list of
  "views do X, triggers do Y", it has failed.

## How it works today

- `access.py` parses each statement with pglast. It returns reads, writes,
  creates, drops, truncates, uses, view sources, the search path, the
  transaction step and whether the statement is a session setting. Anything it
  can't see, such as a function body, sets `known = False`.
- `replay.py` `_record` writes `reads`, `writes`, `creates`, `uses`,
  `session` and `txn` into each ledger line, and feeds `graph.py`.
- `graph.py` `Diverged` tracks, for one database, which objects a
  non-matching write diverged, and names a candidate root for a later
  difference that touches one. It expands a view to its sources from the
  parsed `view_sources`.
- `alone.py` `_setup_indices` walks backward from the target. It keeps every
  earlier statement that wrote or created an object the target, or an already
  kept statement, reads, writes or uses. `_inputs` lists the tables to copy
  from PostgreSQL, following a view's or a `CREATE TABLE AS`'s sources.
- `buckets.py` groups lines by kind, documented flag, feature (for some kinds)
  and signature. `confirm.py` reruns one statement per group 10 times and
  compares answers.

## Approaches considered

1. **Extend the parser.** Resolve views against their definitions, and add
   rules, triggers and cascades one at a time. Cheap at first, and every
   mechanism needs new code. It can't see inside functions or `DO` blocks.
   Rejected: it needs a priori knowledge of every mechanism.
2. **Observe on side a.** Put the event trigger and the counter queries on the
   PostgreSQL server that pass 1 compares against. No new server, but the
   event trigger shows up in `pg_dump` and catalog answers. Rejected: it
   changes compared answers.
3. **Observe on a fourth server (chosen).** A PostgreSQL server, "o", the same
   image as side a, replays the same stream with the observer installed. Its
   answers are never compared with the product. They're checked against side
   a's, so an observation stands only when o behaved like a. Costs one more
   container and a few small queries per statement on a fast server.

## Design

### The observer server

Each subject's compose services gain `observer`, the same image and settings
as `reference`. The replay opens a fourth session on it for each file, in the
same database layout as side a, and runs every statement there right after
side a.

Event triggers belong to one database, so the observer is installed in o's
`template1` at startup, and every database the replay creates inherits it.
o runs with `track_functions = all` and `stats_fetch_consistency = none`, so
each counter read sees current values instead of a cached snapshot.

For each statement, the replay compares o's answer with a's, using the
existing `compare`. If they differ, or o errors where a didn't, the line's
observation is `null`, and its reason is `observer_differs`. Pass 2 then
falls back to the parsed fields for that line. Statements that list event
triggers, including `pg_dump`'s catalog queries, differ on o by design and
take this fallback.

### What it observes

Three sources, all inside PostgreSQL, none of them specific to an object
type:

- **Definitions.** Two event triggers, on `ddl_command_end` and `sql_drop`,
  report each created, altered or dropped object through `RAISE NOTICE`, and
  the client collects the notices. Nothing is written to a table. Each
  definition carries its identity (`pg_event_trigger_ddl_commands()`
  `object_identity` and `object_type`) and the relations it is attached to,
  from `pg_depend` at creation time. A trigger, a rule, a policy or a column
  default is attached to its table this way. The trigger function sets
  `client_min_messages = notice` for itself, so a test's own setting can't
  hide the notices.
- **Table contents.** Before and after each statement, the observer reads the
  per-table counters: `n_tup_ins`, `n_tup_upd`, `n_tup_del` and `seq_scan +
  idx_scan`. Outside a transaction it calls `pg_stat_force_next_flush()` and
  reads `pg_stat_user_tables`. Inside an explicit transaction it reads
  `pg_stat_xact_user_tables`. A table whose write counters moved was written.
  A table whose scan counters moved was read. Temporary tables are included.
- **Sequences and functions.** `pg_sequences.last_value` before and after
  shows sequence writes. With `track_functions = all` on o,
  `pg_stat_user_functions` shows which user functions ran.

The parser still supplies what counters can't show:

- the names a statement uses (a view it selects from, a type, a function it
  calls by name), which becomes `uses` of that definition;
- `TRUNCATE`, which moves no tuple counters and fires no event trigger;
- session settings and transaction steps.

Rules for edge cases:

- **A failed statement writes nothing.** Its observation has reads only.
- **An aborted transaction.** Queries fail until rollback, so the observer
  skips lines between the error and the `ROLLBACK`, and records them as
  observing nothing. They changed nothing.
- **A rollback.** The counters keep rolled-back writes. The graph handles
  rollback the way `graph.py` does now: it saves versions at `BEGIN` and each
  `SAVEPOINT`, and restores them on `ROLLBACK` or `ROLLBACK TO`.
- **The observer's own queries** read only catalog views, so they move no user
  table counters.

### The ledger line

Each line gains `observed`, beside today's parsed fields:

```json
"observed": {
  "reads":   [{"obj": "table public.insertconflict", "v": 1}],
  "writes":  [{"obj": "table public.insertconflict", "from": 0, "to": 1}],
  "defines": [{"obj": "view public.insertconflictv", "v": 1,
               "attached": ["table public.insertconflict"]}],
  "uses":    [{"obj": "view public.insertconflictv", "v": 1}]
}
```

`observed` is `null` when o differed from a. `v` is a version: a counter per
object and per aspect (definition or contents), bumped by each statement that
writes or defines it. Versions are assigned in the replay, per database, the
same way `Diverged` tracks state today.

### The state-provenance graph

- **Nodes:** statements, and object versions. Each object has two version
  chains: its definition and its contents.
- **Edges:** each joins one statement and one object version.
  - `defines`: the statement made this definition version.
  - `uses`: the statement relied on this definition version.
  - `writes`: the statement turned contents version n into n + 1.
  - `reads`: the statement read this contents version.
- **A view, rule or trigger is a node, not an edge.** "View → table" is a
  path: a statement uses the view's definition and writes the table's
  contents. A statement that writes a table also uses every definition
  attached to that table.

The graph lives in a new module, `provenance.py`. It takes a sequence of
`Effects` records and knows nothing about PostgreSQL:

```python
@dataclass
class Effects:
    reads: list     # [(obj, version)]
    writes: list    # [(obj, from_version, to_version)]
    defines: list   # [(obj, version, attached)]
    uses: list      # [(obj, version)]
```

### Pass 1 changes

- `replay.py` runs each statement on o after side a, collects its effects,
  assigns versions and writes `observed`.
- `graph.py` reads the observed writes and reads when a line has them, and the
  parsed ones otherwise. It no longer needs `view_sources`, since reading a
  view shows up as reads of its tables.

### Pass 2 changes

- **Setup.** `_setup_indices` walks the graph backward from the target. For
  each object version the target reads or uses, it keeps the statement that
  produced it, then that statement's own inputs, until nothing new is needed.
  It adds the definitions attached to every table a kept statement writes.
  Session settings and the open transaction are kept as today. A line with
  `observed: null` contributes its parsed fields instead.
- **Inputs.** `_inputs` copies every table the target observably read. A view
  or a function needs no expansion, because its tables appear as reads.
- **Reason codes.** Two codes join the 1.3 list: `observer_differs`, when the
  target's own observation is missing, and `setup_unobserved`, when a kept
  setup statement's is. Both still run the check, on the parsed fallback.

### Fix B: a group holds roots, and its example is what confirmation reran

- Groups are built from root lines only.
- Unverified lines are grouped by the same key into separate groups, marked
  unverified. They still count in the score, as today. The report lists them
  apart from the confirmed issues.
- A group's representative, its displayed example and the statement
  confirmation reruns are the same line. `buckets.py` chooses it, and
  `confirm.py` reruns exactly that line.

### Fix C: a finer key for generic signatures

For kinds whose signature doesn't name a cause (silent wrong answers and
crashes), the group key adds two parts:

- the statement's shape: pglast's fingerprint, which ignores constants;
- the sorted tables it observably read, with schema names and numeric
  suffixes normalized, so the same test's tables group together.

A catalog query and a `DELETE` then land in different groups.

### Fix D: confirm a write-root by the rows it stored

When a group's statement observably writes, each confirmation round also
reads back every table it wrote, on both sides, right after it runs, and
compares the rows with the existing `compare`. The round reproduces when the
answer or the stored rows differ. The group records which one differed.

### The seam for other systems

Pass 1 needs three things from a system: a reference to run against, an
observer that turns one operation into `Effects`, and a reset between checks.
The graph, the backward walk and the grouping don't change. Examples, none
built now:

| System | Observer |
|---|---|
| ClickHouse | `system.query_log`: `tables`, `written_rows`, `read_rows` per query |
| Kafka | produced and fetched offsets per topic-partition |
| Object store | the access log: keys read and written per request |

### Cost

o adds about two catalog queries and one counter flush per statement, on
PostgreSQL. For 63,310 statements at about 1 ms each, that's a few minutes
on a pass 1 that takes hours on YugabyteDB. The builder measures it on the
control run and records the number.

## Tests

Each is a fixture through the real replay against PostgreSQL, unless noted.

- **The view case:** the six `insert_conflict` statements from line 297. s3's
  `observed` writes `insertconflict` 0 → 1 and uses `insertconflictv`. With s2
  refused on a stub product, s4's setup is s1, s2 and s3, and its inputs copy
  `insertconflict`.
- **A trigger:** an `INSERT` into t1 whose trigger writes t2. A later read of
  t2 gets a setup with the `CREATE FUNCTION`, the `CREATE TRIGGER` and the
  `INSERT`.
- **A rule:** a `DO INSTEAD` rule redirects an insert. The redirected table is
  the observed write.
- **A cascade:** a foreign-key `ON DELETE CASCADE`. The child table is the
  observed write.
- **A rollback:** a write inside `BEGIN ... ROLLBACK`. A later read reads the
  version from before `BEGIN`, and its setup excludes the rolled-back write.
- **Fresh counters:** an `INSERT` observed immediately, in autocommit and
  inside a transaction, shows its write.
- **A failed statement** records no writes.
- **An aborted transaction** records nothing until its rollback.
- **Observer disagreement:** o and a give different answers. The line's
  `observed` is `null`, and its setup uses the parsed fields.
- **Pass 1 is unchanged:** the control subject's `outcomes.jsonl` verdicts
  with the observer match those without it. This includes the `pg_dump` app
  and the `event_trigger` regression file.
- **provenance.py** has unit tests with no database: versions, rollback
  frames, and the backward walk.
- **Fix B:** a group with roots and unverified members becomes two groups, and
  its representative is the line `confirm.pick` returns.
- **Fix C:** a catalog query and a `DELETE` with the same "rows differ"
  signature land in different groups.
- **Fix D:** a writable CTE into a temporary table whose rows a stub product
  drops reproduces, with `stored rows differ`.

## Rollout

1. Build `provenance.py`, then the observer and the `observed` field.
2. Rerun the control, postgres.reference, and check that pass 1's verdicts
   don't change.
3. Build the pass-2 changes and fixes B, C and D, with the parallel pass 2
   from the companion design.
4. Bump to 1.3.
5. Rerun YugabyteDB. Accept the run when:
   - group b4fbb71f78's statements come out knock-on or root, not unverified,
     and its example is the statement confirmation reruns;
   - the writable-CTE root confirms 10 of 10 by stored rows;
   - c76d3c2e1b's catalog query and `DELETE` are in different groups.
6. Report the change in knock-on, root and unverified counts against 1.2.

## Left to the builder

- How notices are tagged so the client can tell observer notices from a
  test's own.
- How a numeric suffix is normalized in fix C's table names.
- Whether `observed` versions are stored as integers or as the line number of
  the producing statement, as long as the walk gets the same answer.

## My calls, for review

- **A fourth server, not side a2.** a2 is the noise control. Putting the
  observer on it would make a2 differ from a on catalog queries, and noise
  would hide real results.
- **Fall back to the parse, never guess.** A missing observation uses today's
  fields, and the reason code says so.
- **One implementation of the seam.** `Effects` and `provenance.py` are
  generic. Only the PostgreSQL observer is built.
- **Unverified lines still count in the score.** Fix B changes where they're
  shown, not whether they count.
