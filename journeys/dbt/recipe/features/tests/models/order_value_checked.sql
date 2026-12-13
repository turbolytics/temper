select id, amount * 2 as doubled from {{ ref('orders_good') }}
