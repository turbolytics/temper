# Cross-database macros: parts

Each part is one of dbt's own adapter test cases for a cross-database macro
(dbt-labs/dbt-adapters `dbt-tests-adapter/src/dbt/tests/adapter/utils`, commit
f312a3377d17926ddfccdd15d351fe3a990c3d5a), copied unchanged by `port_fixtures.py`: the
case's seeds and model, and its `assert_equal` check turned into a table of the rows
where the macro's result differs from the case's expected value, as `got` and `want`. The
expected table is empty, so a part holds when no row differs, and a wrong value shows as the row itself.

Parts: 20 macros from dbt's cross-database macros page (any_value, bool_or, cast,
cast_bool_to_text, concat, date, date_trunc, dateadd, datediff, escape_single_quotes, hash,
last_day, length, listagg, position, replace, right, safe_cast, split_part, string_literal)
and 4 utility macros the same suite tests (date_spine, generate_series,
get_intervals_between, get_powers_of_two).

The one class-level setting among these cases, `BaseDateAdd.project_config_update`, is
carried as `seeds/data_dateadd.yml`.

Not ported: array_append, array_concat, array_construct, except and intersect. dbt's
test classes compare those in Python, not with `assert_equal`.

`escape_single_quotes` has a version per string-literal dialect. Spark gets the
backslash one, as dbt-spark's own suite does. Every other warehouse gets the quote one.
