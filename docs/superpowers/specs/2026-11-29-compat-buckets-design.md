# Buckets and a deterministic bug score

Date: 2026-11-29. Status: draft for review. Builds on method 1.1
(`docs/superpowers/specs/2026-11-29-compat-knock-ons-design.md`, PR #77).

## Why

After knock-ons are removed, a product still has hundreds to thousands of
root differences. A vendor doesn't buy a count; they pay to know where their
product breaks for real users, with proof. That needs every difference
accounted for, grouped into causes, and ranked by what it does to the
applications people run, and every one of those steps must be code, so the
same ledger always gives the same groups in the same order.

This is layer 5 of the layered method: computed, like layers 0 to 6. Which
confirmed findings to file upstream, and which to lead a report with, stays
a human choice; the ranking it chooses from does not.

## Goals

1. Put every scored difference in exactly one **bucket**. Nothing is left
   unsorted.
2. Give each bucket a **type**, an **impact tier** and a **score**, from
   fixed rules published in the method.
3. Rank buckets by score. Ties break the same way every time.
4. Keep, for each bucket, a representative statement and every member's
   ledger location, so layer 7 can confirm the representative 10 out of 10.
5. Write the buckets into `REPORT.md` and into a `buckets.json` beside it,
   for the PDF later.

## Non-goals

- Confirmation runs (layer 7), the base-version run (layer 4), issue links
  and impact prose (reviewed layers), the PDF.
- Changing the headline score. The score stays the weighted share of tested
  features that pass; buckets explain it, they don't replace it.

## What gets bucketed

Every ledger line whose outcome lowers the score or sits in its own column:
`crash`, `differs`, `refused` and `documented`. Knock-ons (`drift`), noise,
row order, matches, name-only differences and statements not claimed are
not bucketed.

## Type and severity

The type comes from the ledger line alone:

| Type | Rule | Severity |
|---|---|---|
| Crash | outcome `crash` | 5 |
| Silent wrong answer | `differs`, both sides answered without an error, and the values differ | 4 |
| Wrong error | `differs`, and one side errored (not a refusal) or the error codes differ | 3 |
| Different type | `differs` with the same values and different column types | 2 |
| Refused | outcome `refused` | 1 |

A `documented` line gets the type its difference would have had, and is
flagged documented: it is ranked like any other bucket and shown in its own
column, as documented differences already are.

The weights were chosen on 2026-11-29 (option A: a weighted score, so a
refusal that breaks a common application operation can outrank a rare wrong
answer). They are part of the method and change only with its version.

## Bucket key

A bucket is the set of lines that share all of:

- **type**;
- **feature**: the inventory member the verdict blames for the line (the one
  unproven member in its statement); a line whose blame is undecided uses
  the sorted list of its unproven members. A line whose members all pass in
  other statements has no blame: it takes its most specific member, in the
  order function, type, operator, syntax, command (then the others by name),
  so every bucket names a feature (amended 2026-11-30);
- **signature**:
  - errors: PostgreSQL's SQLSTATE, the product's SQLSTATE, and the product's
    message with numbers, quoted strings and identifiers replaced by
    placeholders;
  - silent wrong answers: the answer shape (same row count with different
    values, different row count, NULL on one side only);
  - different types: PostgreSQL's column types against the product's.

**Hybrid key (decided 2026-11-30).** Wrong errors, different types and
refusals group by type and signature alone: their signature names the cause
(an error code and message, a type pair), so one cause is one bucket across
every feature it touches. Crashes and silent wrong answers keep the feature
in the key: "server closed the connection" and "rows differ" don't name a
cause. A bucket lists every feature (`features`); its `feature` is the one
most of its statements blame, ties by name; it is scored when any of its
features fails, and its impact is the highest of its features'. A type
signature names only the columns whose types differ, each pair once.

## Impact and score

Impact uses the three captured applications (Django, psycopg, pg_dump):

| Impact tier | Rule | Value |
|---|---|---|
| Applications hit it | any member statement comes from application traffic (`app:` files), or the feature's weight is at least 0.1 | 10 |
| Applications use the feature | the feature's weight is above the 0.01 floor | 5 |
| No application uses it | otherwise | 1 |

`corpus/weights.json` gives each feature's use relative to the most used
(`SELECT` is 1.0); 0.01 is the floor for a feature no application uses.
Today 14 features are at or above 0.1 and 55 are above the floor. The tiers
and their values are my call, to be reviewed: they make the weighted score
behave as option A intends (a refusal applications hit, 1 × 10 = 10, ranks
above a silent wrong answer nothing uses, 4 × 1 = 4, and below one an
application's feature uses, 4 × 5 = 20). A raw weight in the formula would
barely move the score, since almost every weight is 0.01.

**Score = severity × impact**, from 1 to 50.

**Order**: score, then the number of member statements from application
traffic, then the number of member statements, then the bucket key as text.
Every step is descending except the key.

## Counted in the score

Each bucket says whether the score sees it: **scored** when its feature (or
any member of an undecided list) is a failing feature in the verdict, else
**not scored**. A not-scored bucket is a difference in a statement whose
every feature passes elsewhere; the score, which asks whether each feature
works at least once, misses it. The buckets report it rather than stop on
it (amended 2026-11-30: replaces the plan's stop-at-5%-unattributed check).

## Summary

The report opens with a computed summary (amended 2026-11-30), written to
`REPORT.md` and, by the report PDFs' work, to `report.json`:

- the score, and the score lost: the failing features' weight share, by
  feature group (the part of the member before `/`), and the ten failing
  features that cost the most;
- the buckets: count and member statements by type; how many application
  traffic hits; how many are documented;
- what the score doesn't see: the not-scored buckets and their statements,
  and the five largest by statements.

## Representative

The bucket's representative is its member with the fewest setup statements
in its isolated check (the smallest repro), then the earliest in the ledger.
Refusals and crashes aren't checked alone, so for them it is the earliest.
Layer 7 will confirm representatives 10 out of 10.

## Output

- `REPORT.md` gains a **Buckets** section after Root causes: rank, score,
  type, impact tier, feature, signature, members (corpus and application),
  representative's location, and its reproduce command.
- `buckets.json` beside `REPORT.md`: the same rows plus every member's
  `file:line`, `scored`, and the method version.
- `REPORT.md` opens with the **Summary** section above.

## Tests

Pure tests in `recipe/oracle/tests/test_buckets.py`, on synthetic ledger
lines: each type rule; message normalization (`relation "t1" does not
exist` and `relation "t2" does not exist` share a signature); a documented
line keeps its underlying type; the impact tiers at the 0.1 and 0.01 edges
and for an `app:` member; the score and the tie-break order; every input
line lands in exactly one bucket; the same input in a different order gives
the same buckets in the same order; a line whose members all pass takes its
most specific member; `scored` follows the verdict; the summary's lost
score adds up to 1 − score, and its counts match the buckets.

## Left to the builder

- Module name (`buckets.py` beside `report.py`) and the normalization
  regexes.
- How `REPORT.md` lays out long signatures.
