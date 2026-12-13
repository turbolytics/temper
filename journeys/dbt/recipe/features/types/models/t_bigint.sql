-- dbt.type_bigint() at its edges
select 1 as id, cast('-9223372036854775808' as {{ dbt.type_bigint() }}) as v union all
select 2, cast('9223372036854775807' as {{ dbt.type_bigint() }})
