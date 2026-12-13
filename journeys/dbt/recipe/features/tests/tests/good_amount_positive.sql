-- singular test: every amount is positive (holds on the good data)
select * from {{ ref('orders_good') }} where amount <= 0
