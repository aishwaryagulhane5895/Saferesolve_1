-- Marts invariant 4: every fact row joins to exactly one member of each dimension it uses
-- (zero = an orphan key, more than one = a duplicated dimension key).
with checks as (
    select 'fct_orders.customer_key' as link, f.order_id as fact_key, count(d.customer_key) as matches
    from {{ ref('fct_orders') }} f left join {{ ref('dim_customer') }} d on d.customer_key = f.customer_key
    group by f.order_id
    union all
    select 'fct_orders.purchase_date_key', f.order_id, count(d.date_key)
    from {{ ref('fct_orders') }} f left join {{ ref('dim_date') }} d on d.date_key = f.purchase_date_key
    group by f.order_id
    union all
    select 'fct_order_items.product_key', f.order_item_key, count(d.product_key)
    from {{ ref('fct_order_items') }} f left join {{ ref('dim_product') }} d on d.product_key = f.product_key
    group by f.order_item_key
    union all
    select 'fct_order_items.seller_key', f.order_item_key, count(d.seller_key)
    from {{ ref('fct_order_items') }} f left join {{ ref('dim_seller') }} d on d.seller_key = f.seller_key
    group by f.order_item_key
    union all
    select 'fct_order_items.customer_key', f.order_item_key, count(d.customer_key)
    from {{ ref('fct_order_items') }} f left join {{ ref('dim_customer') }} d on d.customer_key = f.customer_key
    group by f.order_item_key
    union all
    select 'fct_order_items.purchase_date_key', f.order_item_key, count(d.date_key)
    from {{ ref('fct_order_items') }} f left join {{ ref('dim_date') }} d on d.date_key = f.purchase_date_key
    group by f.order_item_key
    union all
    select 'fct_payments.customer_key', f.payment_key, count(d.customer_key)
    from {{ ref('fct_payments') }} f left join {{ ref('dim_customer') }} d on d.customer_key = f.customer_key
    group by f.payment_key
    union all
    select 'fct_payments.purchase_date_key', f.payment_key, count(d.date_key)
    from {{ ref('fct_payments') }} f left join {{ ref('dim_date') }} d on d.date_key = f.purchase_date_key
    group by f.payment_key
)

select * from checks where matches <> 1
