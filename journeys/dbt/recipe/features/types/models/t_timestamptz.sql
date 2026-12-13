-- a timestamp with a time zone, in the warehouse's own type (macros/lattice.sql)
select 1 as id, {{ tz_value('2024-03-10 02:30:00-05:00') }} as v union all
select 2, {{ tz_value('1969-12-31 23:59:59.999999+00:00') }}
