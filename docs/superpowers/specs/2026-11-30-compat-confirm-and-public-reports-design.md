# Confirmed findings and public compatibility reports

Date: 2026-11-30. Status: draft for review.

## Intent

A compatibility report is useful when readers can trust it. For an
open-source product, we publish the complete picture: every confirmed
finding, ranked by how much it affects users, with nothing hand-picked. We
also show what held up and what we set aside as expected. Being thorough and
fair is what makes the report persuasive. A pushy call to action would make it
read as marketing, and undercut the independence it depends on.

Two pieces are missing:

1. **Confirmation (layer 7).** A finding is confirmed when it reproduces on
   every one of 10 runs on fresh servers. Today no finding group carries that
   proof, so reports say "not yet confirmed".
2. **A public report page.** The site has the method and the PostgreSQL
   inventory, but no page for a product's results. Results live only in the
   private results repository.

This design adds both. The page depends on confirmation, because it lists
only confirmed finding groups.

## Goals

- `confirm.json` for a subject: each finding group (bucket) confirmed n out
  of 10 on fresh servers, computed by the harness.
- A command that reproduces any one bucket from scratch: its setup, its
  statement and both answers.
- A public page per published report, built from the same inputs as the
  PDFs: `report.json`, `buckets.json`, `confirm.json` and `review.yml`.
- Nothing about a subject reaches the public repository until its
  `review.yml` says `status: published`.

## Non-goals

- Pages for other subjects. The same machinery serves them later.
- Running confirmation in parallel.
- Capturing more test applications.
- Changing how row-order differences count (a possible method 1.2).

## Anti-goals

- A withheld finding, such as a security issue, reaching the public
  repository in any file, not only on the page.
- A number on the page that a person typed. Every count comes from the
  harness.
- A page that reads as marketing: no banner and no commercial angle tied to
  the vendor.

## Approaches

### Confirmation

| Approach | Trade-off |
|---|---|
| **A. Rerun each bucket's isolated check, one round per set of fresh servers (chosen)** | Each round brings up new containers, then runs every bucket once from a fresh database with its setup and PostgreSQL's inputs. 10 rounds cost 10 server start-ups plus buckets × 10 isolated runs. It reuses the isolated check from method 1.1. |
| B. Rerun on a fresh database, on one long-lived server | Cheaper, but it doesn't meet "fresh servers". A server left in a bad state would confirm or hide a finding. |
| C. Rerun the whole corpus 10 times | Proves the most, but costs 10 full runs (hours each), and most statements aren't findings. |

### Public page

| Approach | Trade-off |
|---|---|
| **A. The Go site renders it from a published snapshot of the four inputs (chosen)** | It's one more site page in the site's own style, and the site tests check it. Publishing copies a filtered snapshot into the public repository. |
| B. reportgen renders HTML in the private repository and we copy the HTML | It reuses the PDF templates, but they're private and styled for print. The site couldn't test the page. |
| C. Publish the PDF only | Least work, but a PDF isn't linkable section by section, and search engines index it poorly. |

## Part 1: Confirmation

### Running it

```sh
make confirm-compat-postgres SUBJECT=pg_duckdb.release RESULTS=../compat-results
```

The target runs a new scenario, `compat.confirm`, `ROUNDS` times (default
10). Each scenario run builds fresh containers for PostgreSQL and the subject,
runs one round, and tears them down. One round is:

```sh
oracle confirm <subject> --round <n>
```

It writes `ledger/<subject>/confirm/round-<n>.jsonl`, one line per bucket.
After the last round, `oracle confirm <subject> --tally` writes
`confirm.json` next to `report.json`. A round that stops partway resumes, as
`oracle isolate` does.

### What one bucket's check does

1. Pick the statement: the bucket's representative. If the isolated check
   didn't mark the representative as root, take the first member it did.
2. Run it alone, as the isolated check does: a fresh database on each side,
   the statement's setup closure, PostgreSQL's rows copied in, then the
   statement on PostgreSQL twice (sides a and a2) and on the subject once
   (side b).
3. It **reproduces** when all three hold:
   - PostgreSQL agrees with itself (a matches a2).
   - PostgreSQL gives the ledger's answer (the answer key matches `akey`).
   - The subject still differs in the same way: the same bucket type and the
     same signature. A different failure is a different bug, so it doesn't
     count.
4. A crash counts as reproduced when the subject's server stops again. The
   round waits for the server to come back, as the isolated check's reset
   does, then carries on.

### confirm.json

```json
{"<bucket id>": {"confirmed": 10, "runs": 10, "statement": "regress:horology:184",
                 "misses": []}}
```

`misses` records each round that didn't reproduce, and why, for example
"PostgreSQL's answer changed". The PDF model already reads `confirmed` and
`runs`.

| Result | Label | Where it goes |
|---|---|---|
| 10 of 10 | Confirmed 10/10 | The ranked findings |
| 1 to 9 of 10 | Intermittent, n/10 | Its own section |
| 0 of 10 | Didn't reproduce alone | Not counted, with a count |

### Reproducing one bucket

```sh
oracle confirm <subject> --bucket <id>
```

It prints the setup, the statement, and PostgreSQL's and the subject's
answers. It exits 1 when the bucket reproduces and 0 when it doesn't. This is
the reproduce command on each finding.

## Part 2: The public report page

### Where it lives

- URL: `/compatibility/postgres-17/<subject>-<version>/`, for example
  `/compatibility/postgres-17/pg_duckdb-1.2.2/`.
- Inputs: a published snapshot in the temper repository,
  `site/reports/postgres-17/<subject>/`, holding `report.json`,
  `buckets.json`, `confirm.json` and `review.yml`.
- `/compatibility/` lists every published report.

### Publishing

```sh
make publish-compat-report SUBJECT=pg_duckdb.release RESULTS=../compat-results
```

The target:

1. Refuses unless `review.yml` says `status: published`.
2. Copies the four inputs into the snapshot, leaving out every withheld
   bucket: its entry, its statements and its locations. The snapshot's
   `review.yml` keeps only the number of withheld buckets, never their ids or
   reasons.
3. Fails if a withheld bucket's id, statement, location or reason appears
   anywhere in the snapshot.

The snapshot then goes through a normal pull request. Merging it publishes
the page.

### review.yml additions

`review.yml` still can't set a number. It gains these keys:

| Key | Meaning |
|---|---|
| `held_up` | One or two plain sentences on what held up, as in the Feldera case study. Required to publish. |
| `withheld` | `{bucket id: reason}`. Security findings stay off the page, and out of the public repository, until the maintainers have handled them. The page shows only a count, such as "1 finding withheld until the maintainers have handled it". |
| `inherited` | `{bucket id: upstream issue URL}`. Bugs that live in a dependency, for example DuckDB. |
| `review` | `shared` (a date) and `where` (a URL): when and where the report was shared with the maintainers. |
| `discussion` | The URL where maintainers can reply. |

The existing `issue`, `impact`, `teaser` and `corrections` keys stay.

### The page, top to bottom

1. **Headline:** the score, coverage, crashes, and silent wrong answers
   (confirmed and total), the product version and the test date. All of them
   come from `report.json` and `confirm.json`.
2. **What held up:** the `held_up` sentences. Beside them are the computed
   facts: how many tested features pass, and each test suite's match rate.
3. **Findings:** every bucket confirmed 10/10 and not withheld, in bucket
   rank order (score, then statements from the test suites, then
   statements). Nothing is hand-picked. Each finding shows:
   - its rank, outcome and type
   - its statement count, and how many came from the test suites
   - the representative statement, with PostgreSQL's and the product's answers
   - the reproduce command
   - its issue link, when `review.yml` gives one
   - an "inherited from" link, when `review.yml` gives one

   The top 25 show as cards, and the rest as a compact table. The full list
   downloads as CSV and JSON. Intermittent findings follow, in their own
   section.
4. **Documented, inherited and not counted:** three sections, each with
   counts.
   - Documented: buckets the product's own docs describe.
   - Inherited: buckets marked `inherited`. They stay in the ranked list too,
     because users still hit them.
   - Not counted: knock-ons, noise, row order, not claimed, blocked,
     unverified and didn't reproduce alone, from `report.json` and
     `confirm.json`.
5. **Scope:** what was in and out, citing the product's own docs, from
   `report.json` (`scope.yml`).
6. **Method and reproduction:** a link to the method page, the method
   version, pinned images with digests, and the commands that reproduce the
   whole run and its confirmation.
7. **Review note:** "Shared with the maintainers on <date> in <where>." When
   `corrections` has entries, it adds "Their corrections are included."
8. **Call to action:** one small box at the end, not a banner. The text is the
   same on every report:

   > **Want this for your product?** We run the same check privately on your
   > versions and your customers' workloads, then rerun it on every release.
   > [Get in touch]

   "Get in touch" opens the site's existing contact link. Under it, one line for maintainers: "Maintainers: corrections welcome.
   Reply on <discussion> or open an issue."

### Left out

- Withheld findings. The page shows only their count.
- Private correspondence with the maintainers. `review.yml` has no key for
  it.
- Any commercial angle tied to the vendor. The call-to-action text lives in
  the template, not in `review.yml`, and a test checks that it's the same on
  every report.

### The naming rule

The generic pages (`/compatibility/`, the method page and the inventory)
still name no product, with one exception: the list of published reports on
`/compatibility/` names exactly the products that have a published snapshot.
Report pages name their own product. The site test changes to allow exactly
this.

## Temper declarations

As this repository requires, the new behavior gets features in
`temper/features.yml` before the code: one for confirmation in the compat
oracle, and one for the published report pages in the site. Every new test
says which feature it covers.

## Tests that prove it

- Confirmation:
  - A bucket that reproduces every round is 10/10.
  - A bucket whose product answer changes to a different signature is a miss.
  - A crash bucket counts as reproduced when the server stops.
  - Rounds resume after an interruption.
- Publishing:
  - It refuses a subject that isn't `status: published`.
  - A withheld bucket's id, statement, locations and reason don't appear in
    any snapshot file.
- Page:
  - Every confirmed, non-withheld bucket appears, in rank order.
  - Intermittent buckets appear only in their section.
  - Every count matches the inputs.
  - The call to action is identical across two fixture subjects.
  - The review note says "corrections are included" only when there are
    corrections.
  - The generic pages name no product.

## Left to the builder

- The page's styling, within the site's existing templates.
- Where the cards stop and the compact table starts. The design says 25, so
  move it if the page reads better with another number.
- How `oracle confirm --bucket` formats a long setup.

## Calls I made (for review)

- Inherited buckets stay in the score and in the ranked list, with a label.
  They're real bugs that users of the product hit, even though the fix
  belongs upstream.
- "Didn't reproduce alone" buckets leave the findings and go under "not
  counted". If they turn out to be harness artifacts, the report stays honest.
- The `held_up` text is written by hand, because "held up" is a judgment. The
  computed numbers sit beside it, so the text can't overstate them.
