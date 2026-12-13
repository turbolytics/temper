-- dbt.type_int() at its edges
select 1 as id, cast('-2147483648' as {{ dbt.type_int() }}) as v union all
select 2, cast('2147483647' as {{ dbt.type_int() }})
