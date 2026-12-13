{{ config(file_format=('delta' if target.type == 'spark' else none), materialized='incremental', incremental_strategy='append') }}
-- append: new rows are added, so id 2 is kept in both versions.
select id, batch, amount from {{ ref('src') }}
{% if is_incremental() %} where batch > (select max(batch) from {{ this }}) {% endif %}
