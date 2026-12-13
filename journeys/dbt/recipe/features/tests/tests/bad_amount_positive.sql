-- singular test: every amount is positive (fails on the bad data's -5)
select * from {{ ref('orders_bad') }} where amount <= 0
