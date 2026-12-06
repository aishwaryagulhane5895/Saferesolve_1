-- Lifetime value = GMV of the person's counted orders. "Days since last order" is
-- measured from the latest purchase in the data, not today, so rebuilds are repeatable.
with counted as (
    select f.customer_key, f.items_value, d.date_day as purchase_date
    from {{ ref('fct_orders') }} f
    join {{ ref('dim_date') }} d on d.date_key = f.purchase_date_key
    where f.is_counted
),

as_of as (
    select max(purchase_date) as as_of_date from counted
)

select
    c.customer_key,
    dc.customer_unique_id,
    count(*)                                                    as orders,
    sum(c.items_value)                                          as lifetime_value,
    min(c.purchase_date)                                        as first_order_date,
    max(c.purchase_date)                                        as last_order_date,
    datediff('day', max(c.purchase_date), max(a.as_of_date))    as days_since_last_order,
    count(*) > 1                                                as is_repeat_customer
from counted c
cross join as_of a
join {{ ref('dim_customer') }} dc on dc.customer_key = c.customer_key
group by c.customer_key, dc.customer_unique_id
