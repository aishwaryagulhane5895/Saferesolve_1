-- Invariant 1: mart daily GMV equals GMV summed from the order-line fact (± 0.01).
with fact as (
    select d.date_day as purchase_date, sum(i.price) as gmv
    from {{ ref('fct_order_items') }} i
    join {{ ref('dim_date') }} d on d.date_key = i.purchase_date_key
    where i.is_counted_order
    group by d.date_day
)

select m.purchase_date, m.gmv as mart_gmv, f.gmv as fact_gmv
from {{ ref('mart_daily_revenue') }} m
full outer join fact f on f.purchase_date = m.purchase_date
where abs(coalesce(m.gmv, 0) - coalesce(f.gmv, 0)) > 0.01
