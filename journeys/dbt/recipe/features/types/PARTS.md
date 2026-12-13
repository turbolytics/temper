# Types at their edges: parts

One table per type, built with `dbt build`. Each value is compared with the value in
`expected/`, which comes from the type's definition, not from any warehouse. Numbers
compare numerically (floats to 12 significant digits) and timestamps as UTC instants.
A warehouse that stores a different type is flagged, never failed for it.

Values are read through Python, so a timestamp's fraction stops at microseconds. The
lattice uses at most 6 fraction digits for that reason.

| Part | What it checks | Source |
|---|---|---|
| `t_smallint` | smallint at -32768 and 32767 | ours |
| `t_int` | `dbt.type_int()` at its edges | ours, on dbt's [type macros](https://docs.getdbt.com/reference/dbt-jinja-functions/cross-database-macros#data-type-functions) |
| `t_bigint` | `dbt.type_bigint()` at its edges | ours, on dbt's type macros |
| `t_decimal_38_0` | decimal(38,0) at its edges, and 2^53 + 1 | ours |
| `t_decimal_38_37` | decimal(38,37): 37 digits after the point | ours |
| `t_float` | `dbt.type_float()` at the largest and smallest normal doubles, 0.1 and a 17-digit value | ours, on dbt's type macros |
| `t_float_special` | `dbt.type_float()`'s Infinity, -Infinity and NaN | ours |
| `t_string` | `dbt.type_string()` with Unicode (é, 日本語, an emoji) and the empty string | ours |
| `t_boolean` | `dbt.type_boolean()` true and false | ours |
| `t_date` | date at year 1, 9999-12-31, 1969-12-31 and a leap day | ours |
| `t_timestamp` | `dbt.type_timestamp()` at 1969-12-31 23:59:59.999999, year 1 and 9999-12-31 23:59:59.999999 | ours |
| `t_timestamptz` | a time with an offset (2024-03-10 02:30:00-05:00) in the warehouse's own type (`macros/lattice.sql`) | ours |
| `t_nulls` | NULL cast to every type above | ours |

Literal syntax (an apostrophe in a string) is the macros check's job
(`escape_single_quotes`, `string_literal`), not this one's: Spark joins `'it''s'` into
`its` because its string literals escape with a backslash.

## What each warehouse did (run of 2026-12-13, checked by hand)

- **PostgreSQL 17.12:** every part held.
- **`dbt.type_float()` is 4 bytes on DuckDB, Spark and ClickHouse.** dbt's default
  macro returns each adapter's `float`. That is a double on PostgreSQL and Trino, and a
  4-byte float on the other three. So the largest double becomes Infinity, the
  smallest normal double becomes 0, and 0.1 keeps 7 digits.
- **Trino: `dbt.type_timestamp()` is `timestamp`, which Trino makes `timestamp(3)`.**
  Casting to it rounds to milliseconds, so 9999-12-31 23:59:59.999999 becomes
  +10000-01-01 00:00:00.000 and 1969-12-31 23:59:59.999999 becomes 1970-01-01.
  Checked by hand: `typeof(cast('...' as timestamp))` is `timestamp(3)`.
- **ClickHouse: dates and times before 1970 become 1970-01-01.** `date` is ClickHouse's
  `Date` (1970 to 2149) and `dbt.type_timestamp()` is `DateTime` (seconds, from 1970).
  ClickHouse documents both ranges: https://clickhouse.com/docs/sql-reference/data-types/date
  and https://clickhouse.com/docs/sql-reference/data-types/datetime
- **ClickHouse: a NULL cast to any of these types fails the model.** "Cannot convert
  NULL to a non-nullable type": ClickHouse types aren't nullable unless declared
  `Nullable(...)`, and dbt's type macros don't declare it.
  https://clickhouse.com/docs/sql-reference/data-types/nullable
