-- dbt's date_trunc fixture (dbt-tests-adapter @ f312a33): rows that differ
select 'actual' as compared, cast(actual as {{ dbt.type_string() }}) as actual, cast(expected as {{ dbt.type_string() }}) as expected
from (
with data as (

    select * from {{ ref('data_date_trunc') }}

)

select
    cast({{date_trunc('day', 'updated_at') }} as date) as actual,
    day as expected

from data

union all

select
    cast({{ date_trunc('month', 'updated_at') }} as date) as actual,
    month as expected

from data
) as fixture
where not ({{ equals('actual', 'expected') }})
