# PostgreSQL compatibility matrix

One PostgreSQL compatibility matrix that belongs to no vendor. The features
come from PostgreSQL itself, and every statement runs on PostgreSQL and on
the product being measured. The design is
[docs/superpowers/specs/2026-11-25-postgres-compat-design.md](../../docs/superpowers/specs/2026-11-25-postgres-compat-design.md).

This folder holds the method: the inventory generator, the corpus, the
comparison code and the subjects. It never holds results. Every run writes
its matrix, statuses, evidence and reports into a checkout of the private
results repository:

```sh
make compat-postgres RESULTS=../temper-platform/results        # rerun and write the results
make check-compat-postgres RESULTS=../temper-platform/results  # check the committed results
```

## Pieces

| Piece | Where |
|---|---|
| Reference | `reference`: PostgreSQL 17.12, matching `recipe/oracle/PG_TAG`. |
| Subjects | `pg_duckdb`: pg_duckdb 1.2.2 on PostgreSQL 17.12. Side b sets `duckdb.force_execution`. |
|  | `doltgres`: Doltgres 1.5.3, its own server, against two PostgreSQL 17.12 servers. The oracle times out its statements after 30 seconds, because Doltgres ignores `statement_timeout`. |
|  | `yugabyte`: YugabyteDB 2026.1.3.1, one yugabyted node on port 5433, against two PostgreSQL 17.12 servers. The oracle times out its statements after 120 seconds. |
|  | `pg_clickhouse`: pg_clickhouse 0.11.1 on PostgreSQL 17.11 with ClickHouse 26.10.2.103. pg_clickhouse only runs a query that reads a foreign table, so side b mirrors each table the corpus creates into ClickHouse behind a foreign table (`recipe/oracle/compat/mirror.py`). All three sides use its image, so the PostgreSQL minor version is the same on each. `pg_clickhouse.control` runs the image against itself with mirroring off. |
| Oracle | `recipe/oracle`: Python. `docker compose run --rm oracle pytest -q` runs its tests. |

## Outcomes

Every statement ends with one of 11 outcomes. Crashes and silent wrong answers are the most serious outcomes. A report lists them first, in that order.

### Lowers the score

| Outcome | Meaning |
|---|---|
| Crash | Your product's server process stopped. |
| Different answer | Both answered without an error, and the answers differ. This is a silent wrong answer. The outcome also covers mismatched errors: an error on one side only, unless it counts as refused, or two different error codes. |
| Different type | The same values, with a different column type. |
| Refused | Where PostgreSQL answered, your product returned SQLSTATE `0A000` (feature not supported), or an error whose message says not supported, unsupported or not implemented. |
| Documented | A difference your product's own documentation describes. The report shows these in their own column. |

### Counts as a pass

| Outcome | Meaning |
|---|---|
| Match | The same answer as PostgreSQL. |
| Different column name | The same types and values, with different column names, often a default such as `?column?`. The report lists these. |

### Removed before scoring

| Outcome | Meaning |
|---|---|
| Not claimed | Your product doesn't claim the feature, or handed the statement to PostgreSQL to run. See Claims on the [method page](https://temper.turbolytics.io/compatibility/method/#claims). |
| Blocked | An earlier difference prevents a fair test. Examples are an aborted transaction, a table only one side has, or a table an earlier statement changed differently on your product. A different answer becomes Blocked this last way only when it matches PostgreSQL run alone, with PostgreSQL's rows copied in, and an earlier statement it depends on is shown to differ. That statement counts instead. A write through a view counts as a write to the tables under it. A write can report the same result as PostgreSQL and still store different rows; the harness finds it by replaying the writes one at a time, and it counts as a different answer. |
| Row order | The same rows in a different order, where `ORDER BY` leaves ties. |
| Noise | PostgreSQL disagreed with itself. |

## Buckets and bug score

Every difference that counts lands in exactly one bucket. Wrong errors,
different types and refusals group by their signature (the error codes and a
normalized message, or the column types that differ), so one cause is one
bucket across every feature it touches. Crashes and silent wrong answers,
whose messages don't name a cause, group by signature and feature. They also group by statement type (`select`, `delete` and so on), and a query that reads only system catalogs groups apart. A
statement whose features all pass elsewhere takes its most specific feature
(function, then type, operator, syntax, command).

| Type | Rule | Severity |
|---|---|---|
| Crash | the server process stopped | 5 |
| Silent wrong answer | both sides answered without an error, and the values differ | 4 |
| Wrong error | one side errored (not a refusal), or the error codes differ | 3 |
| Different type | the same values with different column types | 2 |
| Refused | the product says it doesn't support the statement | 1 |

| Impact | Rule | Value |
|---|---|---|
| Test applications hit it | a statement in the bucket comes from a test application, or the feature's weight is at least 0.1 | 10 |
| Test applications use the feature | the feature's weight is above the 0.01 floor | 5 |
| No test application uses it | otherwise | 1 |

The test applications are the Django, psycopg and pg_dump test suites. Their
statements are the captured application traffic, and a feature's weight is its
share of that traffic. A report says which test suites hit an issue, never
"applications" in general: three test suites don't stand for every
application.

The bug score is severity × impact, from 1 to 50. Buckets rank by score, then
by statements from the test applications, then by statements. Each bucket says
whether the score sees it: the score asks whether each feature works at least
once, so a difference in a statement whose features all pass elsewhere
doesn't move it. The report opens with a summary of both: the score lost by
feature group, and the buckets the score doesn't see. `buckets.json` beside
the report lists every bucket with its statements.

## Confirmation

A finding is confirmed when it reproduces in every one of 10 rounds, each on
fresh servers. A round reruns every bucket once, the way the isolated check
runs a statement: a fresh database, its setup, PostgreSQL's rows copied in,
then the statement on PostgreSQL twice and on the product. It reproduces when
PostgreSQL agrees with itself and gives the answer it gave in the full run,
and the product fails the same way: the same type and the same signature. A
crash reproduces when the product's server stops again.

```sh
make confirm-compat-postgres SUBJECT=pg_duckdb.release RESULTS=../temper-platform/results
```

It writes `confirm.json` beside `report.json`: for each bucket, the rounds it
reproduced in, the rounds run, and why each miss missed.
A write proven to store other rows is confirmed the same way: each round replays the setup and the write, and the table must match PostgreSQL's before the write and differ after it.

| Rounds reproduced | Label |
|---|---|
| 10 of 10 | Confirmed 10/10 |
| 1 to 9 | Intermittent |
| 0 | Didn't reproduce alone |

A bucket of differences the isolated check couldn't verify isn't confirmed: PostgreSQL's own answer changed when run alone, so no rerun can reproduce it. The report lists those buckets under "Couldn't isolate", apart from the findings, and they still count in the score.

## Isolated checks

Pass 2 runs each different answer alone on fresh databases, with
PostgreSQL's rows copied in, and runs the whole pass twice. Each run deals
the statements to the server stacks one stack further on, so no statement
meets the same stack twice. A statement whose two runs decide differently is
unverified, and both verdicts stay in the ledger. Every unverified result
carries a reason code: `setup_failed`, `postgres_changed`, `copy_failed`,
`product_crashed`, `product_timeout`, `postgres_timeout`, `transient` or
`runs_disagree`. The report counts the knock-ons, the roots and the
unverified results by code.

A full disk or a PostgreSQL server that fails stops the run instead of
recording a result. Each stage that writes the ledger appends a line to
`provenance.jsonl` with the temper commit, the method version and the
ledger's sha256. The report refuses a ledger edited after its last stage and
names the stage to rerun.

`oracle confirm <subject> --bucket <id>` reruns one bucket and prints its
setup, its statement and both answers.
