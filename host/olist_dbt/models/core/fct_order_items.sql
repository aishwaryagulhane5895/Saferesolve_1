{{ config(
    materialized='incremental',
    unique_key='order_item_key',
    incremental_strategy=fact_incremental_strategy(),
    on_schema_change='fail'
) }}

with joined as (
    select
        i.order_item_key,
        i.order_id,
        i.order_item_id,
        coalesce(dp.product_key, {{ unknown_key() }})           as product_key,
        coalesce(ds.seller_key, {{ unknown_key() }})            as seller_key,
        coalesce(dc.customer_key, {{ unknown_key() }})          as customer_key,
        {{ to_date_key('o.purchased_at') }}                     as purchase_date_key,
        i.price,
        i.freight_value,
        coalesce(o.order_status not in ('canceled', 'unavailable'), false) as is_counted_order,
        coalesce(o.order_status = 'delivered', false)           as is_delivered_order,
        greatest(i._loaded_at, coalesce(o.last_change_at, i._loaded_at)) as last_change_at
    from {{ ref('stg_olist__order_items') }} i
    left join {{ ref('int_orders_lifecycle') }} o on o.order_id = i.order_id
    left join {{ ref('stg_olist__customers') }} c on c.customer_id = o.customer_id
    left join {{ ref('dim_customer') }} dc on dc.customer_key = md5(c.customer_unique_id)
    left join {{ ref('dim_product') }} dp on dp.product_id = i.product_id
    left join {{ ref('dim_seller') }} ds on ds.seller_id = i.seller_id
)

select * from joined
{{ changed_since_last_run() }}
