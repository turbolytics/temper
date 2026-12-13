-- dbt's get_intervals_between fixture (dbt-tests-adapter @ f312a33): rows that differ
select 'intervals' as compared, cast(intervals as {{ dbt.type_string() }}) as actual, cast(expected as {{ dbt.type_string() }}) as expected
from (
SELECT
  {% if target.type == 'postgres' %}
    {{ get_intervals_between("'09/01/2023'::date", "'09/12/2023'::date", "day") }} as intervals,
  {% else %}
      {{ get_intervals_between("'09/01/2023'", "'09/12/2023'", "day") }} as intervals,
  {% endif %}
  11 as expected
) as fixture
where not ({{ equals('intervals', 'expected') }})
