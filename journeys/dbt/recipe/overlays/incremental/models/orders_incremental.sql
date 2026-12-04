-- An incremental model, per dbt's "Incremental models" docs. The first run
-- builds the whole table; later runs add only rows newer than what is there.
{{ config(materialized='incremental', unique_key='id') }}

select id, user_id, order_date, status
from {{ ref('raw_orders') }}
{% if is_incremental() %}
where order_date > (select max(order_date) from {{ this }})
{% endif %}
