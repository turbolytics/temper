-- dbt.type_float(), dbt's portable floating-point type, at its edges
select 1 as id, cast('1.7976931348623157e308' as {{ dbt.type_float() }}) as v union all
select 2, cast('2.2250738585072014e-308' as {{ dbt.type_float() }}) union all
select 3, cast('0.1' as {{ dbt.type_float() }}) union all
select 4, cast('123456789.12345679' as {{ dbt.type_float() }})
