{{ config(file_format=('delta' if target.type == 'spark' else none), materialized='incremental', incremental_strategy='microbatch', event_time='event_date',
          begin='2024-01-01', batch_size='day', unique_key='id', partition_by=['event_date']) }}
-- microbatch by day: each run reprocesses the window's days, so day 2's rows are replaced.
select id, batch, amount, event_date from (
select id, batch, part, event_date, amount from (
    select id, batch, part, event_date, amount,
           row_number() over (partition by id order by batch desc) as rn
    from {{ ref('src') }}
) latest
where rn = 1
) l
