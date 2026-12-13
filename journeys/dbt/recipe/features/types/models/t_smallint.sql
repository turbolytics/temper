-- smallint at its edges
select 1 as id, cast('-32768' as smallint) as v union all
select 2, cast('32767' as smallint)
