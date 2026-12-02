# The compatibility report PDF, rendered by temper from page.json

Status: approved 2026-12-02.

## Why

A vendor gets the full report as a PDF. Today it's made in the private
results repository by `reportgen`, which has its own model (`model.py`,
`risk.py`) next to the one `oracle page` uses for the public page. Two models
can disagree, and the PDF's layout no longer matches the public page, which
was reworked into a data page for a founder or product lead.

Two decisions shape this (the user, 2026-12-02):

- **The PDF mirrors the public page:** results at a glance first, details easy
  to read for whoever wants them, then every issue.
- **compat-results holds no code.** The model, rendering and layout live in
  temper. compat-results holds only private results and the outputs temper
  generates from them (`page.json`, PDFs).

It also serves the YugabyteDB conversation. The vendor's issue tracker is a
stream of one-off reports, while the report is the full-system map, with the
tracker as one column of it.

## Goals

1. `oracle page` writes a private `page.json` for an unpublished report, from
   the same code that writes the public one.
2. temper renders the teaser and full PDFs from `page.json` alone, with the
   public page's section order.
3. The page shows causes (own, inherited from the base release) and tracker
   coverage (tracked, not tracked), computed by the pipeline.
4. `reportgen` leaves compat-results once temper's PDFs replace it.

## Non-goals

- Changing the public page's layout. The new cause and tracker panel appears
  on both, and nothing else on the site changes.
- New charts that need JavaScript. Bars are HTML and CSS, as on the site.
- Making the tracker links. They're proposed and approved into `review.yml`
  as today, and this design only counts and shows them.

## Anti-goals

- **Any computation in the renderer.** It lays out `page.json` and formats
  numbers, as the site does.
- **Any private result written into temper.** Every target writes only under
  the results checkout passed as `RESULTS`.
- **A withheld finding in any public file.** The private mode keeps withheld
  findings for the vendor's PDF, marked. The public mode strips them as now.

## Approaches considered

1. **Render the PDF from `page.json` (chosen).** One model, so the page and
   the PDF can't disagree. The private mode is a flag on the existing command.
2. **Print the public page with a headless browser.** You'd get the look for
   free, but it means building a site snapshot of a private report, which risks
   a leak. Collapsed sections print closed, and page breaks are hard to
   control.
3. **Restyle `reportgen` in place.** Fastest, but it keeps the second model and
   the code in the private repository.

## Design

### Private page.json

`oracle page SUBJECT REPORTS OUT --private`:

- doesn't require `status: published`;
- keeps withheld findings, each with `withheld: true` and its reason from
  `review.yml`;
- writes `page.json`, `findings.csv` and `buckets.json` to `OUT`, as the
  public mode does;
- refuses an `OUT` that isn't under the results mount (`/results`), so it
  can't write into temper.

The public mode is unchanged, including the leak scan.

### Causes and tracker coverage in page.json

Computed by `oracle page`, shown by both the site and the PDF:

- `causes`: confirmed issues by cause, `own` and `inherited` (from
  `inherit.json`, with the base release's name), plus `documented`;
- `tracker`: confirmed issues with a tracker link (`review.yml`
  `buckets.<id>.issue`) and without one, counted separately for the product's
  own issues.
- `expected`: a new `review.yml` key, `expected: {<bucket id>: <reason>}`, for
  differences that come from the product's setup rather than its behavior
  (preinstalled extensions, its own catalog objects, storage without TOAST).
  Each expected issue carries its reason, counts under `causes.expected`, and
  is listed under Expected differences instead of among the product's own.
  This is option A from 2026-12-02: marked per report, with no method change.
  Rules that cite the vendor's docs (documented.yml) remain the long-term fix.

### The renderer

A new package, `compat/postgres/recipe/pdf/`:

- `python -m pdf PAGE_DIR` reads `PAGE_DIR/page.json` and writes
  `teaser.pdf` and `report.pdf` beside it;
- the Dockerfile, pinned versions and fonts move from `reportgen`
  (WeasyPrint, Jinja2, Inter, Space Grotesk, JetBrains Mono, all OFL);
- `SOURCE_DATE_EPOCH=0`, so the same `page.json` renders the same bytes.

Layout, page for page:

| Page | Contents |
|---|---|
| 1. Results at a glance | the score, the scope strip, surface bars by area, what a difference means for an app, causes and tracker coverage |
| 2. Top findings | the teaser's picks, each with its impact, statement and both answers |
| 3+. Every finding | one table: feature, kind, outcome, impact, PostgreSQL and product answers, statements, confirmation, inherited, tracker link |
| Appendix | intermittent, documented, inherited, withheld (private only), not counted, scope, method and reproduction, review |

The teaser PDF is pages 1–2. The full PDF is everything.

### Make target

`make pdf-compat-report SUBJECT= RESULTS=` runs `oracle page --private` into
`RESULTS/postgres/reports/SUBJECT/private/`, then the renderer there. The
outputs stay in compat-results, which commits them.

### Retiring reportgen

When the temper PDFs carry everything the `reportgen` PDFs carry for
pg_duckdb, a compat-results PR removes `reportgen/`, its Compose service and
its `make pdf` target.

## Tests

- The private mode keeps withheld findings, marked. The public mode still
  strips them, and the leak scan still fails a leak.
- The private mode refuses an `OUT` outside `/results`.
- `causes` and `tracker` counts from a fixture: own, inherited, documented,
  tracked, not tracked.
- The renderer, from the golden fixture `page.json`: the text extracted with
  pypdf appears in section order, the teaser stops after the top findings,
  and two renders give identical bytes.
- The site renders `causes` and `tracker` (Go test, `temper.Covers`).

## Rollout

1. The private mode, `causes` and `tracker`, with tests.
2. The renderer and make target.
3. Render YugabyteDB's private PDF and compare it with pg_duckdb's
   `reportgen` PDF for missing content.
4. Retire `reportgen` in compat-results.

## Left to the builder

- Print CSS details: margins, page breaks, table density.
- Whether the renderer shares the site's colour tokens through a generated
  file or a copy kept in sync by a test.
