-- dbt's position fixture (dbt-tests-adapter @ f312a33): rows that differ
select 'actual' as compared, cast(actual as {{ dbt.type_string() }}) as got, cast(expected as {{ dbt.type_string() }}) as want
from (
with data as (

    select * from {{ ref('data_position') }}

)

select

    {{ position('substring_text', 'string_text') }} as actual,
    result as expected

from data
) as fixture
where not ({{ equals('actual', 'expected') }})
