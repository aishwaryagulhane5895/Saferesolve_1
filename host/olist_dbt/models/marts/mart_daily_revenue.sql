-- GMV = item price of orders not canceled or unavailable, by purchase date, in BRL.
select
    d.date_day                                                  as purchase_date,
    sum(case when f.is_counted then 1 else 0 end)               as counted_orders,
    sum(case when f.order_status = 'canceled' then 1 else 0 end) as cancelled_orders,
    sum(case when f.is_counted then f.items_value else 0 end)   as gmv,
    sum(case when f.is_counted then f.freight_value else 0 end) as freight,
    sum(case when f.order_status = 'delivered' then f.items_value else 0 end) as delivered_revenue,
    sum(case when f.is_counted then f.items_value else 0 end)
        / nullif(sum(case when f.is_counted then 1 else 0 end), 0) as average_order_value
from {{ ref('fct_orders') }} f
join {{ ref('dim_date') }} d on d.date_key = f.purchase_date_key
group by d.date_day
