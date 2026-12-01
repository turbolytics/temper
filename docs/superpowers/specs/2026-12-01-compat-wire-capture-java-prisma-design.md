# Compatibility method 1.2: wire capture, and the Java and Prisma stacks

Status: draft for approval, 2026-12-01.

## Why

The compatibility check weights every PostgreSQL feature by how often real
applications use it. Today those applications are three Python-or-tooling
test suites: Django, psycopg and pg_dump. Two large groups of production
PostgreSQL users are missing:

- **Java:** Spring Boot with Hibernate and the pgjdbc driver. This is probably
  the most widely deployed PostgreSQL stack in companies, so it's what a
  database vendor's paying customers most likely run.
- **TypeScript and Node:** Prisma, the most popular ORM in the most-used web
  technology.

Each ORM writes its own SQL: its own catalog queries to read a schema, its own
migration DDL, its own upsert and pagination forms. Without them, the score
says little about the products' biggest customer groups.

A second gap sits under the first. The check replays every captured statement
as SQL text. Real drivers use the extended protocol: prepared statements,
bound parameters, binary values. Bugs live there (pg_duckdb #892 and #227 are
two), and text replay can't find them. Fixing that is a separate, later
project. This one makes it possible without capturing again.

## Goals

1. Capture Hibernate ORM's and Prisma's test suites as application traffic,
   next to Django, psycopg and pg_dump.
2. Record every capture at the wire level, as complete connections in
   order, so a later protocol replay can use the recordings unchanged.
3. Give each corpus statement a replay type. This project implements `text`
   only. `protocol` joins later as a second type.
4. Release all of this as method 1.2, then rerun YugabyteDB on it.

## Non-goals

- **Protocol replay.** The recordings are stored, but nothing replays them
  yet. That's the next project, with its own design.
- **Rerunning pg_duckdb or Doltgres.** pg_duckdb stays on method 1.1, and its
  published page keeps citing 1.1. Doltgres stays paused.
- **The base-version layer** (a PostgreSQL 15.12 run that computes "inherited"
  findings). It's still open as a separate decision.
- **The queued scope changes** (server-administration functions out of scope,
  about 15 missing statements). They stay queued for their own change.
- **Flyway, Spring Data or other Java libraries.** Hibernate produces almost
  all of the SQL a Spring Boot app sends.

## Anti-goals

- **Changing what text replay does.** Text statements for the existing three
  apps must come out of the new capture the way they do today. If the proxy
  changes what an app sends, the capture is wrong.
- **One stack swamping the weights.** A large test suite must not decide the
  score just because it sends more statements (see Weights below).
- **Any public results.** The corpus files hold open-source test traffic and
  are public, as today. Results stay in the private results repository.

## How it works today

- `recipe/capture.sh APP` starts a PostgreSQL 17.12 server with
  `log_statement = all`, runs `apps/APP/run.sh` (the app's own test suite at a
  pinned release) against it, then runs `oracle weights file`.
- `compat/capture.py` parses the log, inlines bound parameters as the log
  quotes them, and writes:
  - `corpus/apps/APP.sql`: each statement shape once, in first-seen order;
  - `corpus/apps/APP.refs.json`: feature counts over the full traffic.
- `oracle weights` sums the per-app counts, divides by the largest, and
  writes `corpus/weights.json`, with a floor for unused features.
- `corpus.apps()` loads every `corpus/apps/*.sql` as file `app:APP`. The
  report's columns and the page's "seen in" lists come from these ids.
  `report.APP_NAMES` gives their display names.

## Approaches considered

1. **Text capture only (the existing path).** Quick, but nothing is saved for
   protocol replay, so adding it later means capturing everything again.
2. **Wire recording only, with text derived from it.** One source of truth,
   but Prisma and some pgjdbc paths send binary parameters. Turning those into
   SQL text means decoding every binary type ourselves, which the server
   already does in its log, and it risks changing the existing apps' text.
3. **One capture run, two outputs (chosen).** The server log feeds text replay
   exactly as today. A recording proxy saves the wire traffic beside it for
   protocol replay later.

The user chose wire-level capture with a replay type per statement, text now
and protocol later. Approach 3 is how that's built.

## Design

### The recording proxy

A new `recorder` service in `compose.yml`, in the `capture` profile, sits
between the app and the capture server:

```
app  ──►  recorder:5432  ──►  capture:5432 (log_statement = all)
```

- It relays bytes unchanged in both directions, and records every message
  per connection, in order.
- It answers `SSLRequest` and `GSSENCRequest` with `N`, so traffic stays
  readable. Every driver in scope falls back to plain TCP. This is the one
  thing the proxy changes, and the capture server's own settings don't use
  TLS today either.
- Authentication passes through untouched.
- The app container's `PGHOST` becomes `recorder`. Each `run.sh` that names
  a host directly changes to use `$PGHOST`.

**Recording format:** `corpus/apps/APP.wire.jsonl.gz`, one line per message:

| Field | Meaning |
|---|---|
| `c` | connection number, in accept order |
| `i` | message number within the connection |
| `d` | `F` for client to server, `B` for server to client |
| `t` | message type byte (`Q`, `P`, `B`, `E`, `S`, …), or `startup` |
| `b` | the message's bytes, base64, type byte and length included |

The first line is a header: app, version, PostgreSQL version, recorder
version, and the record count. Server messages are kept because a protocol
replay compares answers against them as a third witness, and because
statement descriptions (`ParameterDescription`, `RowDescription`) say how to
read the client's parameters.

**Size:** if one app's recording exceeds 50 MB compressed, it goes to the
private results repository, and the corpus keeps its sha256 and size in
`corpus/apps/APP.wire.json`. Builder's call where the line falls in
practice. Test-suite traffic is public either way.

### Replay type

Each corpus file gets a replay type, set when it loads:

- `corpus.File` gains `replay: str`, which is `"text"` for every file this
  project loads: regression tests, doc examples and the `.sql` app files.
- Each ledger line gets `"replay": "text"`, so a later protocol replay can
  write its own lines without old ledgers becoming ambiguous.
- The report, buckets and page treat a missing `replay` as `text`, so method
  1.1 ledgers still read correctly.

No `protocol` code path exists yet. The type is a field with one value, so
the next project adds the second value instead of reshaping the ledger.

### The Java stack: Hibernate ORM

`apps/hibernate/run.sh` runs a subset of Hibernate ORM's own test suite
against PostgreSQL through pgjdbc, at a pinned release tag:

- Use the latest Hibernate ORM release at build time, and the pgjdbc version
  that release tests with. Pin both in `run.sh`, as Django's script pins
  Django and psycopg.
- Choose the subset the way Django's was chosen: the suites that make SQL an
  application sends. That means HQL and criteria queries, mappings and
  associations, inheritance, batching, locking, identifier generation and
  sequences, JSON and array types, and schema export, update and validation.
  Leave out caching, bytecode enhancement, and other suites that don't
  change the SQL.
- Budget: the capture should finish in under two hours. Trim the subset to
  fit, and record what was left out in `run.sh`.
- The app image needs a JDK. Add it to `apps/Dockerfile`, or give each
  language its own Dockerfile. Builder's call.

### The Prisma stack

`apps/prisma/run.sh` runs Prisma's own tests against the `postgresql`
provider, at a pinned release:

- The client's functional tests, which cover the queries an app sends.
- The migrate and introspection tests (`prisma migrate`, `prisma db pull`),
  which cover the catalog queries and DDL.
- Record in `run.sh` which query engine and driver the pinned release uses
  (the Rust engine, or the TypeScript query compiler with a driver adapter
  such as `@prisma/adapter-pg`). Both are real production paths. Take the
  release's default and say which it is.
- The same two-hour budget applies.

### Display names

`report.APP_NAMES` gains `hibernate: "Hibernate ORM"` and
`prisma: "Prisma"`. Every sentence that names the test applications is built
from the list, as `suites_phrase` already does. The method page's skew note
(`site/compat.go` `Skew`, the template's "JDBC, node-postgres … come next"
line) changes to match, generated by the pipeline as the site rules require.

### Weights

Weights are summed counts today, so the app that sends the most statements
counts the most. Hibernate's suite could send several times Django's traffic.

**Proposal:** normalize each app's counts by that app's own total before
summing, so each stack counts once. A feature that every stack uses heavily
ranks first. One that only a single large suite uses doesn't swamp the rest.
This also changes the existing three apps' weights, which is acceptable
inside a method bump. **This is open for the user's decision** (see below).

### Method 1.2

- `METHOD`: version 1.2, with the date it's released.
- The control (`postgres.reference`) is rerun on the new corpus, and its
  counts are re-recorded in `METHOD`, as every bump does.
- The method page names the five applications and the replay type.

### Rollout

1. The proxy, the recording format and the replay field, with tests.
2. Re-capture Django, psycopg and pg_dump through the proxy (the parity
   check below), then capture Hibernate and Prisma.
3. Recompute the weights, bump `METHOD`, and rerun the control.
4. Rerun YugabyteDB end to end: replay, isolated checks, report, 10
   confirmation rounds.

## Parity check for the existing apps

The proxy must not change the existing three apps' traffic:

- **Transparency:** in each capture run, the number of `Query` and `Execute`
  messages the recorder saw matches the number of statements in the server's
  log.
- **Same outcomes:** each app's test summary (passed, failed, skipped) is the
  same with and without the proxy. Where a suite isn't deterministic, the
  allowed difference is stated in the PR with both summaries.
- **Same text:** the regenerated `django.sql`, `psycopg.sql` and `pgdump.sql`
  hold the same statement shapes as the committed files. Every difference is
  listed in the PR and explained, such as a timestamp in a statement.

## Tests

- **Recorder:** relays a session byte for byte, records both directions in
  order, refuses TLS with `N`, keeps connections apart, and writes a header
  whose count matches its lines.
- **Format:** a reader round-trips a recording, and rejects one whose header
  count or version doesn't match.
- **Replay type:** every loaded file is `text`, and every ledger line carries
  `replay: text`. A ledger line without the field reads as `text`.
- **Weights:** each app counts once under the new rule, if the user approves
  it, and a large app doesn't change another app's top features.
- **Names:** the report and page name all five suites, from data.
- Each test states what it proves with `temper.Covers`. New behavior gets a
  feature in `temper/features.yml` first.

## Left to the builder

- The proxy's language (Python in the oracle image fits, since the oracle is
  Python), and its process model.
- The exact Hibernate and Prisma test subsets within the two-hour budget.
- One app image or one per language.
- Where the 50 MB line falls for each recording.

## Open for the user

1. **Weights:** should each app count once (normalized per app), or keep
   summed counts?
