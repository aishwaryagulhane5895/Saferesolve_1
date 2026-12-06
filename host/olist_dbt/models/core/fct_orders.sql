{{ config(
    materialized='incremental',
    unique_key='order_id',
    incremental_strategy=fact_incremental_strategy(),
    on_schema_change='fail'
) }}

-- Accumulating snapshot: one row per order, re-merged whenever the order, its
-- items, payments or review change (last_change_at, with a lookback window).
with orders as (
    select * from {{ ref('int_orders_lifecycle') }}
),

items as (
    select
        order_id,
        count(*)                                                as item_count,
        sum(price)                                              as items_value,
        sum(freight_value)                                      as freight_value,
        max(_loaded_at)                                         as last_change_at
    from {{ ref('stg_olist__order_items') }}
    group by order_id
),

customers as (
    select customer_id, md5(customer_unique_id) as customer_key
    from {{ ref('stg_olist__customers') }}
),

joined as (
    select
        o.order_id,
        coalesce(dc.customer_key, {{ unknown_key() }})          as customer_key,
        o.order_status,
        o.order_status not in ('canceled', 'unavailable')       as is_counted,
        coalesce(i.item_count, 0)                               as item_count,
        coalesce(i.items_value, 0)                              as items_value,
        coalesce(i.freight_value, 0)                            as freight_value,
        p.payment_total,
        p.payment_count,
        p.main_payment_type,
        o.delivery_days,
        o.is_late,
        r.review_score,
        {{ to_date_key('o.purchased_at') }}                     as purchase_date_key,
        {{ to_date_key('o.approved_at') }}                      as approved_date_key,
        {{ to_date_key('o.delivered_to_carrier_at') }}          as delivered_to_carrier_date_key,
        {{ to_date_key('o.delivered_to_customer_at') }}         as delivered_to_customer_date_key,
        {{ to_date_key('o.estimated_delivery_at') }}            as estimated_delivery_date_key,
        greatest(
            o.last_change_at,
            coalesce(i.last_change_at, o.last_change_at),
            coalesce(p.last_change_at, o.last_change_at),
            coalesce(r.last_change_at, o.last_change_at)
        )                                                       as last_change_at
    from orders o
    left join items i on i.order_id = o.order_id
    left join {{ ref('int_order_payments') }} p on p.order_id = o.order_id
    left join {{ ref('int_order_reviews') }} r on r.order_id = o.order_id
    left join customers c on c.customer_id = o.customer_id
    left join {{ ref('dim_customer') }} dc on dc.customer_key = c.customer_key
)

select * from joined
{{ changed_since_last_run() }}
