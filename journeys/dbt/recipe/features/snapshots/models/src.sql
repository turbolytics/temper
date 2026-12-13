-- The source as of the batch run: batch 2 renames id 2 (a new updated_at) and deletes id 3.
{{ config(materialized='view') }}
select id, name, updated_at  -- the seed's own timestamp type (the type lattice checks dbt.type_timestamp())
from {{ ref('customers') }}
where first_batch <= {{ var('batch', 1) }} and last_batch >= {{ var('batch', 1) }}
