# Contracts and constraints: parts

Two contracted models (`parent` and `contracted`) declare each column's type and
constraints, written in the warehouse's own type names. Every part is one command
whose success or failure is the result
(https://docs.getdbt.com/reference/resource-properties/constraints).

| Part | Command | Holds when | Source |
|---|---|---|---|
| `contracts build` | `dbt run --select parent contracted` | it succeeds | ours, on dbt's [contract docs](https://docs.getdbt.com/reference/resource-configs/contract) |
| `a mismatched contract is refused` | `dbt run --select bad_contract`, whose SQL returns text for an integer column | dbt refuses it | ours, on dbt's contract docs |
| `not_null enforced` | insert a NULL name | the warehouse refuses the row | ours |
| `unique enforced` | insert a duplicate code | refused | ours |
| `primary_key enforced` | insert a duplicate id | refused | ours |
| `foreign_key enforced` | insert a parent_id with no parent | refused | ours |
| `check enforced` | insert qty -1 against `qty > 0` | refused | ours |

The five inserts need `contracts build`. When it doesn't hold, they're recorded as
"not run", because an insert into a table that was never built fails for the wrong
reason.

dbt's docs say most analytical platforms enforce `not null` but not the other
constraints, and some don't support them at all. A constraint the warehouse doesn't
enforce is a documented limit, not a bug. The page shows it that way.

## What each warehouse did (run of 2026-12-13, checked by hand)

- **PostgreSQL 17.12 and DuckDB:** all 7 held. Both enforce every constraint.
- **Trino 484 (Iceberg):** 3 of 7. Contracts build, a mismatched contract is refused,
  and not null is enforced. Unique, primary key, foreign key and check aren't.
- **ClickHouse 26.11 (dbt-clickhouse 1.10.4):** 2 of 7.
  - Contracts build and a mismatched contract is refused.
  - dbt-clickhouse drops every column-level constraint, with a warning: "The constraint
    type column is not supported by clickhouse, and will be ignored". ClickHouse itself
    enforces CHECK constraints: a manual insert of qty -1 into a table with
    `CONSTRAINT c CHECK qty > 0` is refused.
  - A NULL inserted into the NOT NULL `name` column is stored as an empty string, not
    refused. ClickHouse's `insert_null_as_default` is on by default. Checked by hand:
    `insert ... values (1, null)` stores `''`.
- **Spark 3.5.3 with Delta 3.3.2:** 1 of 7. The contracts don't build: "Cannot change
  nullable column to non-nullable: id". dbt-spark builds the table and then adds NOT
  NULL, and open-source Delta refuses to make an existing column NOT NULL. A mismatched
  contract is refused. The five inserts weren't run.
