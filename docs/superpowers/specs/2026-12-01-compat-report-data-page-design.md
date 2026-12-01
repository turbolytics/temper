# Report page: a data page for a founder or product lead

Date: 2026-12-01. Status: draft for review. Amends
`2026-11-30-compat-report-page-risk-areas-design.md`.

## Intent

The published page reads as a wall of text and numbers. Its readers are a
technical founder or a product person. They aren't the engineers who fix
things, and engineers aren't searching for this page. These readers need to
see the full surface, how the product sits in it, and where the issues are
likely to be. The page tells that story in visualizations, not prose.

## Decisions (the user's)

- The order is: the scope, the surface, how the product sits in that
  surface, the buckets, the top findings, then all findings.
- It's a data page. Each step is a visualization, with one line of text at
  most.
- All findings is an inventory: one flat table a reader can search with
  Ctrl+F for a feature.
- The page reports what our tests ran. It doesn't draw or mention features
  we didn't test. One line states the scope, so nobody reads the score as
  a share of all of PostgreSQL.
- The approved look is the mockup of 2026-12-01 (panels below).
- The site has no logic. The pipeline computes every count, label and bar
  width.

## Approaches

| Approach | Trade-off |
|---|---|
| **A. HTML and CSS bars, widths from page.json (chosen)** | Static, fast, in the site's own style, and nothing to compute in the browser. The pipeline gives each bar its share. |
| B. A JavaScript chart library | Richer charts, but it adds a dependency and puts drawing logic in the browser, for four bar charts. |

## The page

1. **Headline.** The score, set large, and one sentence: the share of tested
   features that give PostgreSQL's answer, and the crash count.
2. **The scope.** A four-step strip: features in PostgreSQL 17, features in
   scope for the product, features our tests decided, features that match.
3. **How the product sits in that surface.** One bar per feature group
   (functions, syntax, operators, types). Green is match and red is differ.
   Bar lengths are to scale across groups. Each row shows its counts and
   how many issues sit in that group.
4. **What a difference means for your app.** One bar per outcome, in plain
   words: wrong data, silently; errors your app sees; SQL that won't run;
   outages. Each shows its issue count, and how many were seen in each test
   suite's SQL.
5. **Top findings.** The teaser's picks as cards: the outcome, one sentence,
   the statement count and the confirmation.
6. **All findings.** One flat table of every confirmed issue: feature, kind,
   outcome, what happens, PostgreSQL's answer, the product's answer,
   statements, where seen. Each row keeps its anchor, the bucket id.
7. **The fine print.** One compact strip below the findings. Each item opens
   on click: intermittent, documented, inherited, not counted, scope,
   method and reproduction, review. Then the small call to action and the
   maintainers' line, unchanged.

The distribution prose and the score-lost tables leave the page. The full
PDF keeps them.

## page.json additions (page_version 2)

- `scope`: the strip's four steps, each `{n, label}`. The first is the
  inventory's total. The others come from the report's coverage and verdict.
- `surface`: one row per scored feature group, largest first:
  `{key, label, match, differ, issues, match_share, differ_share}`. The
  shares are each count over the largest group's total, so bars are to scale.
- `buckets`: one row per outcome:
  `{key, label, meaning, issues, share, tone, seen: [{name, issues}]}`.
  `label` and `meaning` are the plain wording. `share` is the count over the
  largest outcome's. `tone` is the bar's colour class.
- Each issue gains `feature_name` (the part after the group), `kind` (the
  group, as a word) and `what` (its impact sentence, or its type label).
- `fine_print`: the strip's items, each with a title and its content.

`report.json` gains the per-group counts the surface needs (`groups`), and
the inventory's total. The plain wording lives in the pipeline
(`compat/risk.py`), the same on every report.

## Non-goals

- Method 1.2 (the server-administration scope rule, the 15 missing
  statements, and a rerun). It's the next piece of work, and it changes
  numbers, not the page.
- Showing statements the product handed back to PostgreSQL.
- Changing the PDF.

## Tests that prove it

- Oracle:
  - The scope's four steps equal the report's inventory total, claimed,
    tested and matching counts.
  - Each surface row's match and differ equal the verdict's counts for that
    group, and no row names an untested feature.
  - Bucket counts equal the findings listed per outcome.
  - The golden pages match the code.
- Site:
  - The panels come in the order above.
  - Every bar's width is the share page.json gives.
  - The findings table has one row per confirmed issue, each with its
    anchor and its feature name as text.
  - The site still refuses another page_version.

## Calls I made (for review)

- "In scope for the product" is the claimed count. Its label names what's
  in scope (functions, operators, types and query syntax), not what's out.
- The table shows each answer cut to one line. The full statement, both
  answers and the reproduce command stay in `findings.csv` and
  `buckets.json`, linked above the table.
- The fine print keeps every section the page has today, collapsed, so
  nothing is removed, only folded.
