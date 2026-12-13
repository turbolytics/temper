-- dbt's generate_series fixture (dbt-tests-adapter @ f312a33): rows that differ
select 'generated_number' as compared, cast(generated_number as {{ dbt.type_string() }}) as actual, cast(expected as {{ dbt.type_string() }}) as expected
from (
with generated_numbers as (
    {{ dbt.generate_series(10) }}
), expected_numbers as (
    select 1 as expected
    union all
    select 2 as expected
    union all
    select 3 as expected
    union all
    select 4 as expected
    union all
    select 5 as expected
    union all
    select 6 as expected
    union all
    select 7 as expected
    union all
    select 8 as expected
    union all
    select 9 as expected
    union all
    select 10 as expected
), joined as (
    select
        generated_numbers.generated_number,
        expected_numbers.expected
    from generated_numbers
    left join expected_numbers on generated_numbers.generated_number = expected_numbers.expected
)

SELECT * from joined
) as fixture
where not ({{ equals('generated_number', 'expected') }})
