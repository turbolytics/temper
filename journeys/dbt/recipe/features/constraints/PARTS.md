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
| `check enforced` | insert qty -1 against the model-level check `qty_positive` (`qty > 0`) | refused | ours |

Each insert must fail with an error that matches its pattern (`expect_error` in the
journey), so a failure for another reason, such as a lost connection, doesn't hold. The
five inserts need `contracts build`. When it doesn't hold, they're recorded as
"not run", because an insert into a table that was never built fails for the wrong
reason.

dbt's docs say most analytical platforms enforce `not null` but not the other
constraints, and some don't support them at all. A constraint the warehouse doesn't
enforce is a documented limit, not a bug. The page shows it that way.
