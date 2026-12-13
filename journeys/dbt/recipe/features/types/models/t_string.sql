-- dbt.type_string(): Unicode and the empty string
select 1 as id, cast('é' as {{ dbt.type_string() }}) as v union all
select 2, cast('日本語' as {{ dbt.type_string() }}) union all
select 3, cast('😀' as {{ dbt.type_string() }}) union all
select 4, cast('' as {{ dbt.type_string() }})
