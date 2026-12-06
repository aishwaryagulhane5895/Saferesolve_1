-- Late rate = late delivered orders / delivered orders.
with seller_orders as (
    select
        i.seller_key,
        i.order_id,
        count(*)                                                as items,
        sum(case when i.is_counted_order then i.price else 0 end) as gmv,
        min(i.purchase_date_key)                                as purchase_date_key
    from {{ ref('fct_order_items') }} i
    group by i.seller_key, i.order_id
)

select
    s.seller_key,
    s.seller_id,
    s.city,
    s.state,
    count(*)                                                    as orders,
    sum(so.items)                                               as items,
    sum(so.gmv)                                                 as gmv,
    avg(o.delivery_days)                                        as avg_delivery_days,
    sum(case when o.is_late then 1 else 0 end)
        / nullif(sum(case when o.order_status = 'delivered' then 1 else 0 end), 0) as late_rate,
    avg(o.review_score)                                         as avg_review_score,
    min(d.date_day)                                             as first_sale_date,
    max(d.date_day)                                             as last_sale_date
from seller_orders so
join {{ ref('dim_seller') }} s on s.seller_key = so.seller_key
join {{ ref('fct_orders') }} o on o.order_id = so.order_id
join {{ ref('dim_date') }} d on d.date_key = so.purchase_date_key
group by s.seller_key, s.seller_id, s.city, s.state
