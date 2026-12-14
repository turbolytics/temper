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

No string in the lattice has an apostrophe: literal syntax is the macros check's job
(`escape_single_quotes`, `string_literal`).
