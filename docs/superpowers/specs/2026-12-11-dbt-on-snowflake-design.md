# dbt on Snowflake: the onboarding matrix

Approved in conversation on 2026-12-11.

## Why

The ClickHouse play found that stable dbt v2 can't connect to ClickHouse 26.9 and
later, before ClickHouse Cloud customers hit it. We run the same play on Snowflake
to answer dbt Labs' and Snowflake's question: does a Snowflake project keep
working when its team moves from dbt v1 to dbt v2? The report goes to Snowflake as
a private PDF. Separately, we research how many Snowflake customers use dbt, to make
the case for a partnership.

## What we build

One grid. The product is dbt: its variants are the columns, dbt v1 (the
reference), dbt 2.0.18 (the current stable release) and dbt 2.1.0b1 (the 2.1
beta). The target is Snowflake. The rows are the five ClickHouse projects in their
upgrade form: dbt v1 runs each project as written, and both dbt v2 columns run
dbt-autofix first (the variants carry `autofix: true`). Each dbt v2 cell is
coloured by comparison with dbt v1's cell in the same row.

## Approaches

- **Columns are dbt versions, one Snowflake grid (chosen).** It answers the
  upgrade question directly and needs no new platform layout: the platform
  already supports a product's variants as columns with a reference variant.
- **Columns are Snowflake's behavior change bundles.** This would show whether
  Snowflake's next bundle breaks dbt, like ClickHouse 26.9. It needs
  `ACCOUNTADMIN` to switch an account-wide bundle per column. Deferred: it can
  come later as a second Snowflake target.
- **Snowflake Postgres as a second column.** Dropped: dbt v2 (2.0.18 and
  2.1.0b1) refuses the postgres adapter unless `DBT_ALLOW_EXPERIMENTAL_ADAPTERS`
  is set, so every cell would stop at `dbt debug`.

## Decisions

- dbt 2.0.18, not 2.0.12, because a new user installs the current release. The
  runner keeps 2.0.12 for the ClickHouse matrices.
- Authentication: a programmatic access token for the service user `TEMPER_SVC`
  (role `TEMPER_ROLE`, warehouse `TEMPER_WH`, X-Small, 60-second auto-suspend),
  passed as dbt's password. The 2026-12-11 spike showed it works with
  snowflake-connector-python, dbt v1 (dbt-snowflake 1.12.6), dbt 2.0.18 and dbt
  2.1.0b1.
- Isolation: each run and each reference build creates its own database and
  drops it afterwards. `TEMPER_ROLE` has `CREATE DATABASE`.
- Credentials stay out of the repository, the specs, the profiles and the logs.
  The account identifier is the component's `host_env` (`SNOWFLAKE_ACCOUNT`) and
  the token its `secret_env` (`SNOWFLAKE_PASSWORD`). The runner reads both by
  name and redacts both from logs.
- Repeats: 2 per cell, as on ClickHouse Cloud, to keep credits down.
- Privacy: Snowflake is a hosted service, so the matrix is not publishable and
  the results are shared only as a private PDF.

## Left to the builder

- Reading Snowflake tables: identifier case (unquoted names are stored in upper
  case, and dbt v1 and v2 may name relations differently) and the mapping of
  Snowflake column types to the comparison's type names.
- Downloading dbt v2's Snowflake driver into the runner image for 2.0.18 and
  2.1.0b1.
