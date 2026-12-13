{% snapshot snap_hard_deletes %}
{{ config(file_format=('delta' if target.type == 'spark' else none), unique_key='id', strategy='timestamp', updated_at='updated_at', hard_deletes='invalidate') }}
select * from {{ ref('src') }}
{% endsnapshot %}
