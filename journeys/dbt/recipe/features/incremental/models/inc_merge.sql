{{ config(file_format=('delta' if target.type == 'spark' else none), materialized='incremental', incremental_strategy='merge', unique_key='id') }}
-- merge on id: id 2's new version replaces the old one.
select id, batch, amount from (
select id, batch, part, event_date, amount from (
    select id, batch, part, event_date, amount,
           row_number() over (partition by id order by batch desc) as rn
    from {{ ref('src') }}
) latest
where rn = 1
) l
{% if is_incremental() %} where batch > (select max(batch) from {{ this }}) {% endif %}
