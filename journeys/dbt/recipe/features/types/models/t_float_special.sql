-- dbt.type_float()'s special values
select 1 as id, cast('Infinity' as {{ dbt.type_float() }}) as v union all
select 2, cast('-Infinity' as {{ dbt.type_float() }}) union all
select 3, cast('NaN' as {{ dbt.type_float() }})
