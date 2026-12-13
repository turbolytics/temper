-- date at its edges
select 1 as id, cast('0001-01-01' as date) as v union all
select 2, cast('9999-12-31' as date) union all
select 3, cast('1969-12-31' as date) union all
select 4, cast('2024-02-29' as date)
