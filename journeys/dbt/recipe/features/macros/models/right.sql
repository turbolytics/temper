-- dbt's right fixture (dbt-tests-adapter @ f312a33): rows that differ
select 'actual' as compared, cast(actual as {{ dbt.type_string() }}) as actual, cast(expected as {{ dbt.type_string() }}) as expected
from (
with data as (

    select * from {{ ref('data_right') }}

)

select

    {{ right('string_text', 'length_expression') }} as actual,
    coalesce(output, '') as expected

from data
) as fixture
where not ({{ equals('actual', 'expected') }})
