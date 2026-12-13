-- dbt's bool_or fixture (dbt-tests-adapter @ f312a33): rows that differ
select 'actual' as compared, cast(actual as {{ dbt.type_string() }}) as actual, cast(expected as {{ dbt.type_string() }}) as expected
from (
with data as (

    select * from {{ ref('data_bool_or') }}

),

data_output as (

    select * from {{ ref('data_bool_or_expected') }}

),

calculate as (

    select
        key_column,
        {{ bool_or('val1 = val2') }} as value
    from data
    group by key_column

)

select
    calculate.value as actual,
    data_output.value as expected
from calculate
left join data_output
on calculate.key_column = data_output.key_column
) as fixture
where not ({{ equals('actual', 'expected') }})
