-- Its contract says id is an integer; the SQL returns text. dbt should refuse to build it.
select cast('one' as {{ dbt.type_string() }}) as id
