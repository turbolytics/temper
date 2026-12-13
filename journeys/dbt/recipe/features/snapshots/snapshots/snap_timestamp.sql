{% snapshot snap_timestamp %}
{{ config(file_format=('delta' if target.type == 'spark' else none), unique_key='id', strategy='timestamp', updated_at='updated_at') }}
select * from {{ ref('src') }}
{% endsnapshot %}
