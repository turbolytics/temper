select cast(1 as {{ dbt.type_int() }}) as id, cast('c1' as {{ dbt.type_string() }}) as code,
       cast(1 as {{ dbt.type_int() }}) as parent_id, cast(5 as {{ dbt.type_int() }}) as qty,
       cast('first' as {{ dbt.type_string() }}) as name
union all
select cast(2 as {{ dbt.type_int() }}), cast('c2' as {{ dbt.type_string() }}),
       cast(2 as {{ dbt.type_int() }}), cast(7 as {{ dbt.type_int() }}), cast('second' as {{ dbt.type_string() }})
