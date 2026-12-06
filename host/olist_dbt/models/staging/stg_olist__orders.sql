with latest as (
    select *
    from {{ source('olist', 'olist_orders') }}
    qualify row_number() over (partition by order_id order by _loaded_at desc, _source_file desc) = 1
)

select
    order_id,
    customer_id,
    lower(trim(order_status))                                   as order_status,
    try_cast(order_purchase_timestamp as timestamp)             as purchased_at,
    try_cast(order_approved_at as timestamp)                    as approved_at,
    try_cast(order_delivered_carrier_date as timestamp)         as delivered_to_carrier_at,
    try_cast(order_delivered_customer_date as timestamp)        as delivered_to_customer_at,
    try_cast(order_estimated_delivery_date as timestamp)        as estimated_delivery_at,
    _loaded_at
from latest
