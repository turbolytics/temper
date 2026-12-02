# Compatibility method 1.3: a deterministic, parallel second pass

Status: draft for approval, 2026-12-01.

## Why

A compatibility run has three stages:

1. **Pass 1, in order:** every statement runs once on PostgreSQL and on the
   product, and differences are recorded.
2. **Pass 2, isolated:** each difference runs again on fresh databases with
   only the setup it depends on, after the product's inputs are overwritten
   with PostgreSQL's. Matching now means a knock-on, and still differing
   means a root issue.
3. **Confirmation:** one statement from each issue group runs in 10 rounds,
   each on freshly created servers.

Two problems came out of the YugabyteDB runs.

- **Pass 2 and confirmation are slow.** Both run one check at a time
  against one server stack. A YugabyteDB stack needs about 5 GB, and Docker
  has 8 GB, so one stack is all that fits. A full YugabyteDB run takes 6–10
  hours, most of it in pass 2 and confirmation.
- **Pass 2 isn't provably deterministic.** Its rules are code, but:
  - nothing stops a ledger from being edited outside the pipeline. During
    method 1.1, one-off scripts relabeled existing ledgers after rule fixes
    instead of rerunning, and `make` alone can't reproduce those ledgers;
  - a verdict can hinge on timing (a statement near the timeout) or on a
    transient error (YugabyteDB's "expired transaction"), and nothing
    measures how often a rerun would decide differently;
  - "unverified" is one bucket, with its reasons left in free text.

## Goals

1. Pass 2 and confirmation run in parallel across N server stacks, with
   results identical to a one-stack run.
2. Pass 2 runs twice, and a difference whose verdict differs between the two
   runs is unverified, with that reason.
3. Every ledger records each pipeline stage that wrote it. The report refuses
   a ledger changed after its last recorded stage.
4. The report counts knock-ons, roots and unverified results, and counts the
   unverified ones by reason.

## Non-goals

- **Parallel pass 1.** Order is the point of pass 1, and it takes 30–60
  minutes.
- **Running on another machine.** This change makes N stacks possible on any
  Docker host. Moving to a larger host is a separate decision.
- **Changing what a knock-on or a root means.** The rules stay as they are.
  Only their execution and their bookkeeping change.

## Anti-goals

- **Results that depend on the shard count.** N = 1 and N = 4 must produce
  byte-identical ledgers, given the same raw outcomes.
- **Editing a ledger by hand** or by a one-off script. A rule fix means a
  rerun of the stage it changes.

## How it works today

- `replay.run(..., isolate=True)` runs pass 1, then `alone.check` in the same
  process.
- `alone.check` walks the ledger in order. For each `differs` or `documented`
  line without an `isolated` field, it:
  1. runs it alone (`run_alone`, against the database `alone` on the
     subject's servers);
  2. decides `knock_on`, `root` or `unverified` (`decide`);
  3. for a knock-on, finds its cause (`_cause`), which reads the outcomes of
     earlier lines, already relabeled to `drift` if they were knock-ons
     themselves, and may replay writes to prove a table differs (`_culprit`,
     cached in `memo`);
  4. updates the line, and sometimes an earlier line: `_count_write` turns a
     write proven to store other rows into a counted `differs`.

  It saves every 50 checks, and a stopped run resumes.
- `oracle confirm --round` takes the next round number, and the
  `confirm-compat-postgres` make target runs rounds one after another, each
  on recreated containers.

Step 3 is why pass 2 can't simply be split into shards: a knock-on's root
depends on earlier verdicts, so with shards the result would depend on which
shard finished first.

## Approaches considered

1. **Shard the whole check.** Simple, but roots would depend on finishing
   order. That breaks goal 1.
2. **Split pass 2 into a parallel part and an ordered part (chosen).** The
   expensive part, running each difference alone and deciding its raw
   verdict, depends only on that line and its setup, so it runs in parallel.
   The cheap part, finding causes and updating earlier lines, runs afterwards,
   in order, in one process. It gives exactly the same result as today's
   single walk.
3. **A work queue shared by the stacks.** Balances load better than fixed
   shards, but needs a coordinator and makes reruns harder to reason about.
   Fixed shards with resumable files are enough.

## Design

### Pass 2, part A: raw verdicts, in parallel

`oracle isolate SUBJECT --shard K/N --run R` checks every candidate line
whose ledger index `i` satisfies `i % N == K`, and writes
`ledger/SUBJECT/isolate/run-R.shard-K.jsonl`, one line per check:

```json
{"i": 812, "alone": {...run_alone output...}, "raw": "knock_on" | "root" | "unverified", "why": "..."}
```

- It doesn't touch `outcomes.jsonl`.
- It resumes: an index already in its file is skipped.
- Each shard runs against its own server stack, in its own Compose project
  (`compat-isolate-K`). Services are reached by container name inside that
  project's network, so stacks never share a port or a database.
- `_culprit`'s write replays are not part of part A. They belong to cause
  finding (part B).

### A pool of fresh databases

Every check starts on a database nobody has used, so nothing from an earlier
check can leak in. Today each check drops and recreates its database. That
takes about 50 ms on PostgreSQL and 4–11 seconds on YugabyteDB (measured
2026-12-01), which is most of a YugabyteDB check's time.

Each stack keeps a pool instead (the user's design, 2026-12-01):

- **2 warm databases per stack,** so 2 stacks have 4 ready in total.
- **2 creator threads per stack** refill both slots at the same time, so a
  new database arrives about every 1.75 seconds against about 1.5 seconds per
  check. Refilled one at a time, the pool would empty after two checks.
- **1 dropper thread** removes used databases in the background.
- A check takes a warm database, uses it once, and hands it to the dropper.
  No database is ever used twice, so results don't change.

The rollout's first step measures whether YugabyteDB creates two databases
concurrently. If it serializes them, a check costs about 3.5 seconds however
deep the pool is, and the estimates below use that figure.

**Measured (2026-12-02), on a fresh YugabyteDB 2026.1.3.1 server: serialized,
and the pool slows YugabyteDB down.**

- Two creates, one after the other: 0.71, 0.79 and 0.78 seconds.
- Two creates at once, from two connections: in 3 of 5 trials one of them
  failed with a wrong error ("Keyspace 'q0_1' already exists", or "Restart
  read required"), and its database didn't exist afterwards. Each failed
  create succeeded when run again alone. When both succeeded, the pair took
  2.43 and 1.94 seconds.
- A plain DDL workload (240 statements) took 25.2 seconds alone and 197.7
  seconds while another connection created and dropped databases. Nearly
  every create in that loop failed with the same wrong error. The workload
  had no errors.
- 25 check-like units (a fresh database, then CREATE TABLE, INSERT, SELECT
  and CREATE INDEX): 111.5 seconds when each drops and creates its own
  database, as today; 363.4 seconds with the pool and 2 creators; 163.2
  seconds with the pool and 1 creator. None had an error.

On YugabyteDB, background creates and drops compete with the check's own
DDL, so the pool is off by default for that subject (`pool: False`; `POOL=1`
turns it on). The speedup comes from the shards and from recycling: a fresh
server creates a database in about 0.4 seconds, against 4 to 11 seconds on
the server pass 2 had used for 8 hours. The pool stays on for the other
subjects, where a create takes about 50 ms and nothing measured says it
interferes.

Estimated confirmation of about 500 groups, 10 rounds: about 11.5 hours today,
about 1.2–1.5 hours with the pool and 2 stacks if creates run concurrently,
about 2.6 hours if they don't.

### Pass 2, part B: causes, in order

`oracle isolate SUBJECT --merge` reads every `run-*.shard-*.jsonl`, then
walks the ledger in index order exactly as `alone.check` does today. It uses
the stored raw verdicts instead of running each line alone, and it calls
`_cause` and `_culprit` as now. `_culprit` replays writes against one stack,
with its cache. It writes `outcomes.jsonl` once.

Part B refuses to start unless every candidate line has a raw verdict from
every run.

### Two runs, and agreement

Part A runs twice (`--run 1`, `--run 2`), each on freshly created stacks.
The second run deals lines to shards with a different offset
(`(i + 1) % N == K`), so no line meets the same stack state twice.

- Both runs agree: that verdict stands.
- They disagree: the line is `unverified`, with the reason `runs disagree`,
  and both raw verdicts are kept in the line's `isolated` field.

The report shows the agreement: how many candidates got the same verdict in
both runs.

### Unverified reasons

`decide` and `run_alone` set a reason code next to the free-text `why`:

| Code | Meaning |
|---|---|
| `setup_failed` | a setup statement failed on PostgreSQL |
| `postgres_changed` | PostgreSQL's isolated answer differs from its in-order one |
| `copy_failed` | copying PostgreSQL's inputs to the product failed |
| `product_crashed` | the product crashed |
| `product_timeout` | the product timed out |
| `transient` | transient errors outlasted the retries |
| `runs_disagree` | the two runs decided differently |

The report counts knock-ons, roots, unverified, and unverified by code.

### Infrastructure failures stop the run

Some errors say nothing about the product: the host is out of disk, or a
server stack can't start. On 2026-12-01, YugabyteDB ran out of disk during
pass 2 ("Write to tablet … rejected. Node … has insufficient disk"), and
1,474 checks were recorded as unverified before anyone noticed.

- Part A stops with an error, without writing a verdict, when it meets an
  infrastructure error. A list of known messages (insufficient disk, no space
  left on device, a container that can't start) decides, and a test pins each
  one.
- The make targets check free Docker disk before each stage, and refuse to
  start below a stated minimum (20 GB for a YugabyteDB stack).
- A stopped shard resumes after the fix, from the verdicts it already wrote.
- **Stacks are recycled on a schedule.** Each check drops and recreates the
  `alone` database, and YugabyteDB doesn't reclaim that space quickly: in
  the 2026-12-01 run its container grew about 3 GB every 30 minutes. A shard
  recreates its stack every `RECYCLE` checks (default 500), after saving its
  verdicts. That changes no result, because every check starts from a fresh
  database. Recycling also makes checks faster: on 2026-12-02, a check on a
  freshly started YugabyteDB took about 2.5 seconds (confirmation round 1:
  657 checks in 29 minutes), against about 8 seconds on the stack pass 2 had
  used for 8 hours. YugabyteDB's `CREATE DATABASE` slows as dropped databases
  accumulate.

### Provenance

Each stage that writes `ledger/SUBJECT/outcomes.jsonl` (the replay, pass 2
part B) appends one line to `ledger/SUBJECT/provenance.jsonl`:

```json
{"stage": "replay" | "isolate", "commit": "<temper commit>", "method": "1.3", "at": "<UTC time>", "sha256": "<of outcomes.jsonl after the stage>"}
```

`oracle report` refuses a ledger whose sha256 doesn't match the last
provenance line, and says which stage to rerun. The commit comes from the
oracle image's build argument, or from `git rev-parse HEAD` when the source
is mounted.

### Confirmation, in parallel

- `oracle confirm SUBJECT --round N` takes an explicit round number and
  refuses one that already exists.
- The `confirm-compat-postgres` target starts up to `STACKS` rounds at a
  time, each in its own Compose project (`compat-confirm-K`) on recreated
  containers, until `ROUNDS` rounds exist.
- The fingerprint check is unchanged: rounds still tie to their
  `buckets.json` and ledger.

### Make targets

- `make compat-postgres` runs pass 1 only (`replay` gets `--no-isolate`, or
  `isolate=False` becomes the scenario's default).
- `make isolate-compat-postgres SUBJECT= RESULTS= STACKS=1 RUNS=2` runs part
  A for each run, all shards at once, then part B.
- `make confirm-compat-postgres SUBJECT= RESULTS= STACKS=1 ROUNDS=10`.

`STACKS` defaults to 1. About 5 GB per YugabyteDB stack: 24 GB of Docker
memory fits 4.

### Method 1.3

Disagreement now makes a line unverified, so results can change: that's a
method bump. `METHOD` goes to 1.3, and the control is rerun, as every bump
requires.

## Tests

- **Same result at any shard count:** a fixture ledger gives byte-identical
  `outcomes.jsonl` with STACKS = 1 and STACKS = 3, given the same stored raw
  verdicts.
- **Order-dependent causes:** a fixture where line 9's cause chains through
  line 5, which is itself a knock-on, gives the same root whether shard 0 or
  shard 1 finishes first.
- **Agreement:** the same raw verdict from both runs stands. Different
  verdicts give `unverified` with `runs_disagree`, keeping both.
- **Part B refuses** to start with a candidate missing a raw verdict.
- **Resume:** a shard file with some indices skips them, and finishes the
  rest.
- **Provenance:** a ledger edited after its last stage makes `oracle report`
  fail and name the stage to rerun.
- **Reason codes:** each unverified path sets its code, and the report counts
  them.
- **Confirmation:** `--round N` refuses an existing round. Two rounds started
  together produce two files.

## Rollout

1. Measure whether YugabyteDB creates two databases concurrently.
2. Build and test the database pool, parts A and B, agreement, reason codes and provenance.
3. Parallel confirmation.
4. Bump to 1.3 and rerun the control.
5. Raise Docker memory (about 12 GB for 2 stacks), then rerun YugabyteDB with STACKS = 2.

## Left to the builder

- How part A's file format stores `run_alone`'s output, as long as part B
  needs nothing else.
- Whether `alone.check` stays as a thin wrapper (part A with one shard, then
  part B) for the tests that call it.
- How the make target waits for parallel shards and reports a failed one.

## Open for the user

1. **Two runs of pass 2 every time?** It doubles pass 2's cost, which parallel
   stacks pay back. The alternative is a second run of only the lines the
   first run marked knock-on or root, which is cheaper but leaves unverified
   lines unchecked. I recommend two full runs.
2. **Method 1.3 now?** Bumping keeps the rule that results cite the method
   that made them. YugabyteDB's run tonight is on 1.2. Its next run would be
   on 1.3.

## Amendments (2026-12-02, with the plan)

The user answered both open questions: two full runs of pass 2, and method
1.3. Fixes A–D (`2026-12-02-compat-method-1-3-fixes-design.md`, temper #107)
also ship in 1.3. Writing the plan surfaced these changes:

1. **Pass 2 stays inside `compat.replay`, as a host step.** The scenario's
   verdict checks count every `differs` line as a failure, so they must run
   after pass 2 removes the knock-ons. The scenario becomes: start the
   subject, `oracle replay` (pass 1 only), stop the subject's servers, a
   `host:` step that runs `recipe/isolate.sh SUBJECT` (parallel part A on
   `STACKS` stacks, `RUNS` runs, then part B), then the checks. `make
   compat-postgres` still does everything. `make isolate-compat-postgres`
   reruns pass 2 alone on an existing pass-1 ledger, and the report
   recomputes its verdicts from the ledger.
2. **A shard line stores `decide`'s record, not the whole `run_alone`
   output.** Part B needs only the record (result, reason, code, setup size,
   copied tables), and the raw answers can hold 100,000 rows.
3. **Part B keeps pass 1's ledger.** Before writing, it copies
   `outcomes.jsonl` to `outcomes.pass1.jsonl` once. Part A and a rerun of
   part B read that file, so a rule fix reruns part B without rerunning pass
   1. Each shard file starts with a header naming pass 1's sha256, and part
   B refuses shard files from another pass 1.
4. **One more reason code, `postgres_timeout`,** for a timeout on a
   PostgreSQL side. The table above has no code for it.
5. **A ledger without `provenance.jsonl`** (method 1.2 or older) still
   reports, with `provenance: null` in `report.json` and a warning. Only a
   mismatch refuses.
6. **`oracle confirm SUBJECT --missing ROUNDS`** prints the round numbers
   not yet complete, so the make target knows which rounds to start.
   `--round N` resumes an incomplete round N and refuses a complete one.
