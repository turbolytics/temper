-- The rows a source holds by the batch run: batch 2 changes id 2 and adds id 4.
{{ config(materialized='view', event_time='event_date') }}
select id, batch, part, event_date, amount
from {{ ref('events') }}
where batch <= {{ var('batch', 1) }}
