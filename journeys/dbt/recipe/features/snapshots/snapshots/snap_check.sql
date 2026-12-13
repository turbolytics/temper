{% snapshot snap_check %}
{{ config(file_format=('delta' if target.type == 'spark' else none), unique_key='id', strategy='check', check_cols=['name']) }}
select * from {{ ref('src') }}
{% endsnapshot %}
