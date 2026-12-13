-- dbt.type_boolean()
select 1 as id, cast(true as {{ dbt.type_boolean() }}) as v union all
select 2, cast(false as {{ dbt.type_boolean() }})
