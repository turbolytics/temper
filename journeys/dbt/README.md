# journeys/dbt

dbt onboarding journeys, a third Temper test path beside `compat/postgres`
(compatibility) and `correctness/clickhouse` (correctness).

A **journey** is one onboarding flow a new user follows, mined once from a
vendor's tutorial or a popular tool's quickstart and frozen into a committed
step list. Every step carries attribution: the command as the source prints it
(`quote`), the source URL, and the date read. The real `dbt` runs live against
the product, so the product's own catalog queries, transactions and plan
choices are exercised.

A **subject** is an engine in a particular deployment, driven by a particular
toolchain (`subjects/<engine>.<deployment>[.<toolchain>].yml`). A **report**
(`reports/<id>.yml`) is a named group of subjects; the same journeys publish as
one report per manifest.

This folder is the method only. Results — the per-run ledger and the generated
`page.json` — live in the private results repository:

```
make journeys-dbt RESULTS=../compat-results
make publish-journeys-report REPORT=dbt-postgres RESULTS=../compat-results
```

Design and plan:
- `docs/superpowers/specs/2026-12-03-journeys-design.md`
- `docs/superpowers/plans/2026-12-03-journeys-dbt-postgres.md`

## The oracle's own tests

```
cd recipe/oracle && ./oracle pytest -q
```
