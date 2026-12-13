-- snap_hard_deletes's rows, each current or closed. Validity times aren't compared: a check or
-- hard-delete snapshot takes them from the clock.
select id, name, case when dbt_valid_to is null then 'current' else 'closed' end as state
from {{ ref('snap_hard_deletes') }}
