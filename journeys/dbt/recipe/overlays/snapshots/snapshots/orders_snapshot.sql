{% snapshot orders_snapshot %}
-- A snapshot (SCD type 2), per dbt's "Snapshots" docs: it records how each row
-- changes over time, with dbt_valid_from / dbt_valid_to columns.
{{
    config(
        target_schema='snapshots',
        unique_key='id',
        strategy='timestamp',
        updated_at='order_date'
    )
}}
select id, user_id, order_date, status
from {{ ref('raw_orders') }}
{% endsnapshot %}
