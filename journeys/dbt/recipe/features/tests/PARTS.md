# Tests and unit tests: parts

One `dbt build` runs every test. Each part is one named test, and it holds when the
test's final status is the one in `expected/statuses.yml`
(https://docs.getdbt.com/docs/build/data-tests, https://docs.getdbt.com/docs/build/unit-tests).

| Part | Test | Expected |
|---|---|---|
| `good_id_unique`, `good_id_not_null`, `good_status_accepted`, `good_customer_exists` | dbt's four generic tests on good data | pass |
| `good_amount_positive` | a singular test on good data | pass |
| `bad_id_unique`, `bad_id_not_null`, `bad_status_accepted`, `bad_customer_exists` | the same generic tests on planted bad data: a duplicate id, a NULL id, status `lost`, customer 9 | fail |
| `bad_amount_positive` | the singular test on bad data (amount -5) | fail |
| `doubles_amount` | a unit test whose expectation is right | pass |
| `catches_a_wrong_expectation` | a unit test whose expectation is wrong | fail |

Each unit test has its own model. When a unit test fails, dbt can skip another unit
test on the same model, depending on thread order, which made one run differ from the
next.

All parts are ours, on dbt's docs.
