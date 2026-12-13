-- decimal(38,0), the widest exact integer most warehouses store
select 1 as id, cast('99999999999999999999999999999999999999' as decimal(38,0)) as v union all
select 2, cast('-99999999999999999999999999999999999999' as decimal(38,0)) union all
select 3, cast('9007199254740993' as decimal(38,0))
