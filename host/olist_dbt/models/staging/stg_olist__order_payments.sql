with latest as (
    select *
    from {{ source('olist', 'olist_order_payments') }}
    qualify row_number() over (
        partition by order_id, payment_sequential order by _loaded_at desc, _source_file desc) = 1
)

select
    md5(order_id || '-' || payment_sequential)                  as payment_key,
    order_id,
    try_cast(payment_sequential as integer)                     as payment_sequential,
    lower(trim(payment_type))                                   as payment_type,
    lower(trim(payment_type)) <> 'not_defined'                  as is_payment_type_defined,
    try_cast(payment_installments as integer)                   as payment_installments,
    try_cast(payment_value as decimal(12, 2))                   as payment_value,
    _loaded_at
from latest
