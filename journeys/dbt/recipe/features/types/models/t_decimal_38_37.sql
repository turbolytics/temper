-- decimal(38,37): 37 digits after the point
select 1 as id, cast('9.9999999999999999999999999999999999999' as decimal(38,37)) as v union all
select 2, cast('0.0000000000000000000000000000000000001' as decimal(38,37))
