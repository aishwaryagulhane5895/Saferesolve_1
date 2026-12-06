with payments as (
    select * from {{ ref('stg_olist__order_payments') }}
),

main_type as (
    -- the payment type that paid the largest share of the order
    select order_id, payment_type as main_payment_type
    from payments
    qualify row_number() over (
        partition by order_id order by payment_value desc, payment_sequential) = 1
)

select
    p.order_id,
    sum(p.payment_value)                                        as payment_total,
    count(*)                                                    as payment_count,
    max(m.main_payment_type)                                    as main_payment_type,
    max(p.payment_installments)                                 as max_installments,
    max(p._loaded_at)                                           as last_change_at
from payments p
join main_type m on m.order_id = p.order_id
group by p.order_id
