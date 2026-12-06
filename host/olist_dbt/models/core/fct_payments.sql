{{ config(
    materialized='incremental',
    unique_key='payment_key',
    incremental_strategy=fact_incremental_strategy(),
    on_schema_change='fail'
) }}

with joined as (
    select
        p.payment_key,
        p.order_id,
        coalesce(dc.customer_key, {{ unknown_key() }})          as customer_key,
        {{ to_date_key('o.purchased_at') }}                     as purchase_date_key,
        p.payment_sequential,
        p.payment_type,
        p.is_payment_type_defined,
        p.payment_installments,
        p.payment_value,
        greatest(p._loaded_at, coalesce(o.last_change_at, p._loaded_at)) as last_change_at
    from {{ ref('stg_olist__order_payments') }} p
    left join {{ ref('int_orders_lifecycle') }} o on o.order_id = p.order_id
    left join {{ ref('stg_olist__customers') }} c on c.customer_id = o.customer_id
    left join {{ ref('dim_customer') }} dc on dc.customer_key = md5(c.customer_unique_id)
)

select * from joined
{{ changed_since_last_run() }}
