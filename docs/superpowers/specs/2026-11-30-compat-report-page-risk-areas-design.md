# Report page: risk areas first, and no logic on the site

Date: 2026-11-30. Status: draft for review. Amends
`2026-11-30-compat-confirm-and-public-reports-design.md`, Part 2.

## Intent

A list of issues isn't what's valuable on its own. What's valuable is the
analysis: where the issues are, and what they mean for someone running the
product. The report page leads with the risk areas: the four customer
outcomes, and where each one shows up. The issues stay important. They're
the evidence under each outcome, and they're what customers need to know,
so each one can be linked to from Findings and from the issues we file.

The site only displays. Every count, label, split and filter is computed by
the results pipeline, which writes one file the site renders.

## Decisions (the user's)

- The page reads like the teaser with more data: the risk areas lead.
- The full findings list comes second, after the analysis. Every confirmed
  issue stays on the page, ranked.
- Each issue has a stable link, so Findings and filed issues can point at it.
- The site has no logic. The pipeline generates everything the page shows.

## Approaches

| Approach | Trade-off |
|---|---|
| **A. The pipeline writes a page file and the site renders it (chosen)** | One place computes everything. The site's Go code shrinks to loading JSON into a template. The logic is tested in Python, beside the rest of the method. |
| B. Port the risk rollup to Go in the site | Faster for the page alone, but it puts logic on the site and copies the PDF's calculation into a second language. Ruled out by the decision above. |

## Design

### The pipeline: `oracle page`

```sh
oracle page <subject> <reports-dir> <out-dir>
make publish-compat-report SUBJECT=… RESULTS=…   # now runs oracle page
```

It reads `report.json`, `buckets.json`, `confirm.json` and `review.yml` and
refuses unless `review.yml` says `status: published`. It writes the
snapshot the site renders:

- `page.json`: everything the page shows, already counted, labelled,
  ordered and filtered (below).
- `findings.csv` and `buckets.json`: the downloads, with withheld findings
  removed.

Every rule `site -publish-report` enforces today moves here, with its tests:
required keys, unknown keys refused, unknown withheld or inherited ids
refused, withheld findings removed from every file (crash statements and
summary lines included), the decoded leak scan, and replacing the snapshot
whole. The Go publish code is deleted.

### page.json

- **Header:** product, version, report id, tested date, PostgreSQL version,
  method version and date, score, coverage, confirmed crashes, confirmed
  silent wrong answers.
- **What held up:** `held_up`, and each test application's match share.
- **Risk areas:** one row per outcome, in order: wrong or lost data, outages,
  migration blockers, app errors. Each row has:
  - its label and what it means
  - its issues and statements per column: each test application (Django,
    psycopg, pg_dump), then Other test SQL
  - each test application's share of its statements in this outcome
  - per column, the parts by type and the two largest causes
  - per column, whether type changes are most of its statements (the † mark)

  It counts confirmed issues only, the same ones the page lists, so every
  number in the grid matches the issues below it. Withheld findings aren't in
  the grid. The page states their count once, separately.
- **Biggest risks:** the teaser's picks from `review.yml`, each with its
  impact sentence, statements, columns and confirmation label.
- **Distribution:** for each outcome, its meaning, its counts, each test
  application's statements and share with the parts by type, the largest
  causes overall, and what each type means.
- **Summary:** the score lost by feature group, the top failing features,
  and the issues the score doesn't see, from `report.json`'s summary.
- **All findings:** every confirmed issue in rank order, grouped by
  outcome. Each issue has:
  - `anchor`: its bucket id, for example `d0e2a861a0`. It's stable across
    reruns, and the page's link is `#d0e2a861a0`.
  - its rank, type label, feature, statements, test-suite statements, and
    columns
  - the representative statement, PostgreSQL's answer and the product's
  - the confirmation label, the reproduce command, and the issue and
    inherited links
- **Then:** intermittent issues; documented; inherited; not counted (with
  counts); scope; pins; the review note; the discussion link; and the
  withheld count.

The risk rollup moves from the private `reportgen/risk.py` into the oracle
(`compat/risk.py`), with its tests.

### The site

Go loads `page.json` into structs that mirror it, and the template renders
them. It computes nothing: no counting, no filtering, no labels. The page
order is:

1. Header line and what held up.
2. **Where the risk is:** the outcome-by-column grid.
3. **Biggest risks:** the teaser's picks.
4. **How the risk is distributed:** one block per outcome.
5. **Where the score was lost** and **what the score doesn't see.**
6. **All findings,** second: the ranked list, grouped by outcome. Each
   issue is a compact row with its own anchor that opens to its statement,
   both answers and the reproduce command.
7. Intermittent, Documented, Inherited, Not counted, Scope, Method and
   reproduction, Review, and the small call to action.

The Case Studies card for a report (branch `site-case-study-types`) reads
its title and summary from `page.json` too.

## Non-goals

- Switching the private PDF to the oracle's rollup. That's a follow-up:
  until then, the PDF keeps its own copy of the calculation.
- Changing what counts as an issue, or the method.

## Anti-goals

- Any calculation in the site's Go code.
- A grid number that doesn't match the issues listed under it.

## Tests that prove it

- Oracle:
  - Every rule the Go publish tests check today, ported.
  - The grid's cells add up to the issues and statements listed under each
    outcome.
  - A withheld finding is in no cell, no section and no download.
  - Each issue's anchor is its bucket id.
  - With no confirmation, the page file says nothing is confirmed.
- Site:
  - The page renders `page.json`'s grid and sections, and each issue has its
    anchor.
  - The site package has no publish or counting code left. A test checks
    that the page's numbers come straight from `page.json`.

## Calls I made (for review)

- "Biggest risks" uses the teaser's picks, which are chosen by hand for
  clarity. The full list below stays complete and ranked, with nothing
  hand-picked. If you'd rather the highlights be computed, they can be the
  top-ranked confirmed issue in each outcome.
- The grid counts confirmed issues only, so it always matches the list
  under it.
- Withheld findings stay out of the grid, and the page states their count
  once. Counting them in a cell would hint at where they sit.
- Anchors are bucket ids rather than readable names. They never change, so
  links never break.
