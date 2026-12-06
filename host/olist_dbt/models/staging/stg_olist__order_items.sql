with latest as (
    select *
    from {{ source('olist', 'olist_order_items') }}
    qualify row_number() over (
        partition by order_id, order_item_id order by _loaded_at desc, _source_file desc) = 1
)

select
    md5(order_id || '-' || order_item_id)                       as order_item_key,
    order_id,
    try_cast(order_item_id as integer)                          as order_item_id,
    product_id,
    seller_id,
    try_cast(shipping_limit_date as timestamp)                  as shipping_limit_at,
    try_cast(price as decimal(12, 2))                           as price,
    try_cast(freight_value as decimal(12, 2))                   as freight_value,
    _loaded_at
from latest
