-- dbt.type_timestamp(), a timestamp without a time zone
select 1 as id, cast('1969-12-31 23:59:59.999999' as {{ dbt.type_timestamp() }}) as v union all
select 2, cast('2024-02-29 12:00:00' as {{ dbt.type_timestamp() }}) union all
select 3, cast('0001-01-01 00:00:00' as {{ dbt.type_timestamp() }}) union all
select 4, cast('9999-12-31 23:59:59.999999' as {{ dbt.type_timestamp() }})
