select cast(1 as {{ dbt.type_int() }}) as id
union all select cast(2 as {{ dbt.type_int() }})
