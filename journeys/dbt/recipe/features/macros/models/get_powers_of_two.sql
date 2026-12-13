-- dbt's get_powers_of_two fixture (dbt-tests-adapter @ f312a33): rows that differ
select 'actual' as compared, cast(actual as {{ dbt.type_string() }}) as actual, cast(expected as {{ dbt.type_string() }}) as expected
from (
select {{ get_powers_of_two(1) }} as actual, 1 as expected

union all

select {{ get_powers_of_two(4) }} as actual, 2 as expected

union all

select {{ get_powers_of_two(27) }} as actual, 5 as expected

union all

select {{ get_powers_of_two(256) }} as actual, 8 as expected

union all

select {{ get_powers_of_two(3125) }} as actual, 12 as expected

union all

select {{ get_powers_of_two(46656) }} as actual, 16 as expected

union all

select {{ get_powers_of_two(823543) }} as actual, 20 as expected
) as fixture
where not ({{ equals('actual', 'expected') }})
