# Cross-database macros: parts

Each part is one of dbt's own adapter test cases for a cross-database macro
(dbt-labs/dbt-adapters `dbt-tests-adapter/src/dbt/tests/adapter/utils`, commit
f312a3377d17926ddfccdd15d351fe3a990c3d5a), copied unchanged by `port_fixtures.py`: the
case's seeds and model, and its `assert_equal` check turned into a table of the rows
where the macro's result differs from the case's expected value. The expected table is
empty, so a part holds when no row differs, and a wrong value shows as the row itself.

Parts: any_value, bool_or, cast, cast_bool_to_text, concat, date, date_spine,
date_trunc, dateadd, datediff, escape_single_quotes, generate_series,
get_intervals_between, get_powers_of_two, hash, last_day, length, listagg, position,
replace, right, safe_cast, split_part, string_literal.

Not ported: array_append, array_concat, array_construct, except and intersect. dbt's
test classes compare those in Python, not with `assert_equal`.

`escape_single_quotes` has a version per string-literal dialect. Spark gets the
backslash one, as dbt-spark's own suite does. Every other warehouse gets the quote one.

## What each warehouse did (run of 2026-12-13, checked by hand)

Every adapter runs these base cases in its own repository's tests, and many skip or
rewrite some of them. That is the comparison this check makes: dbt's base case,
unmodified, on every warehouse. Each failing part below says what the adapter's own
suite does with that case.

- **PostgreSQL 17.12:** all 24 held.
- **DuckDB:** 22 of 24. `date_spine` and `get_intervals_between` fail: the cases pass
  date strings where DuckDB needs typed dates. dbt-duckdb's suite marks both
  `@pytest.mark.skip` (duckdb/dbt-duckdb, tests/functional/adapter/utils/test_utils.py).
- **Spark 3.5:** 22 of 24.
  - `listagg` ignores its `order by`. dbt-spark's macro warns "order_by_clause is not
    supported for listagg on Spark/Databricks" and joins the values in the order Spark
    collects them, which differed between two runs (1_|_p_|_a, then a_|_1_|_p, for
    1_|_a_|_p). dbt-spark's suite replaces the case's model
    (dbt-spark/tests/functional/adapter/utils/test_utils.py, `TestListagg.models`).
  - `get_intervals_between` fails, and dbt-spark's suite doesn't run it.
- **Trino 484:** 20 of 24.
  - `datediff` stops at "Unsupported datepart for macro datediff in Trino:
    'microsecond'". dbt-trino raises this itself, and its suite replaces the case's
    seeds and model.
  - `date`, `date_spine` and `get_intervals_between` fail on Trino's date parsing and
    typing, and dbt-trino's suite runs none of the three.
- **ClickHouse 26.11:** 13 of 24.
  - `datediff`, `split_part`, `replace` and `listagg` fail on the base case.
    dbt-clickhouse's suite rewrites each one's model or seeds
    (ClickHouse/dbt-clickhouse, tests/integration/adapter/utils).
  - `bool_or`, `cast_bool_to_text`, `date`, `date_spine`, `generate_series` and
    `get_intervals_between` fail, and dbt-clickhouse's suite has no test for them.
  - `dateadd` and `last_day` read 1970-01-01 where the case expects NULL. ClickHouse
    seed columns aren't nullable, so an empty CSV value loads as the type's default.
    dbt-clickhouse's suite runs `last_day` with the base seeds. Why it passes there is
    open (to confirm: a test-profile setting such as nullable seed columns).
