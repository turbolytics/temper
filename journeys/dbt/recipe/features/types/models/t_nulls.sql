-- NULL in every type
select
  cast(null as smallint) as c_smallint,
  cast(null as {{ dbt.type_int() }}) as c_int,
  cast(null as {{ dbt.type_bigint() }}) as c_bigint,
  cast(null as decimal(38,0)) as c_decimal,
  cast(null as {{ dbt.type_float() }}) as c_float,
  cast(null as {{ dbt.type_string() }}) as c_string,
  cast(null as {{ dbt.type_boolean() }}) as c_boolean,
  cast(null as date) as c_date,
  cast(null as {{ dbt.type_timestamp() }}) as c_timestamp
