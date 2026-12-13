{{ config(file_format=('delta' if target.type == 'spark' else none), materialized='incremental', incremental_strategy='insert_overwrite', partition_by=['part']) }}
-- insert_overwrite by part: the run's partitions (b) are replaced with its rows.
select id, batch, amount, part from (
select id, batch, part, event_date, amount from (
    select id, batch, part, event_date, amount,
           row_number() over (partition by id order by batch desc) as rn
    from {{ ref('src') }}
) latest
where rn = 1
) l
{% if is_incremental() %} where batch > (select max(batch) from {{ this }}) {% endif %}
