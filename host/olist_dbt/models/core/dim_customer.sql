-- One row per person (customer_unique_id); location comes from the person's latest order.
with customer_orders as (
    select c.customer_unique_id, c.zip_code_prefix, c.city, c.state, o.purchased_at
    from {{ ref('stg_olist__customers') }} c
    join {{ ref('stg_olist__orders') }} o on o.customer_id = c.customer_id
),

latest as (
    select *
    from customer_orders
    qualify row_number() over (partition by customer_unique_id order by purchased_at desc) = 1
)

select
    md5(customer_unique_id)                                     as customer_key,
    customer_unique_id,
    zip_code_prefix,
    city,
    state
from latest

union all

select {{ unknown_key() }}, '-1', null, 'unknown', 'unknown'
