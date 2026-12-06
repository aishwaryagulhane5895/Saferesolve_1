-- Data profiling: one row per known Olist quirk, with its count and the decision taken.
-- An analysis is compiled, not run: `dbt compile -s olist_quirks`, then run the SQL in
-- target/compiled/... against DuckDB or Snowflake.
-- Counts on the full Kaggle data (26 Nov 2026) are in the build plan doc.
with orders as (select * from {{ ref('stg_olist__orders') }}),
reviews as (select * from {{ ref('stg_olist__order_reviews') }}),
fct as (select * from {{ ref('fct_orders') }})

select 'review_id used on more than one order' as quirk,
       (select count(*) from (select review_id from reviews group by 1 having count(distinct order_id) > 1) x) as n,
       'key reviews on review_id + order_id (staging)' as decision
union all
select 'orders with more than one review',
       (select count(*) from (select order_id from reviews group by 1 having count(*) > 1) x),
       'keep the latest review per order (int_order_reviews)'
union all
select 'products with no category',
       (select count(*) from {{ ref('stg_olist__products') }} where product_category_name = 'unknown'),
       'category becomes unknown (staging)'
union all
select 'categories with no English name',
       (select count(distinct p.product_category_name)
          from {{ ref('stg_olist__products') }} p
          left join {{ ref('stg_olist__category_translation') }} t on t.product_category_name = p.product_category_name
         where t.product_category_name is null and p.product_category_name <> 'unknown'),
       'fall back to the Portuguese name (dim_product)'
union all
select 'payment type not_defined',
       (select count(*) from {{ ref('stg_olist__order_payments') }} where not is_payment_type_defined),
       'keep and flag (staging)'
union all
select 'orders with no items',
       (select count(*) from fct where item_count = 0),
       'keep with item_count 0'
union all
select 'orders with no payment',
       (select count(*) from fct where payment_total is null),
       'keep; payment_total stays null'
union all
select 'payment differs from items + freight by more than 1 BRL',
       (select count(*) from fct where abs(coalesce(payment_total, 0) - (items_value + freight_value)) > 1),
       'GMV uses item price only; warn test'
union all
select 'delivered status but no delivery date',
       (select count(*) from orders where order_status = 'delivered' and delivered_to_customer_at is null),
       'delivery days stay null; warn test'
union all
select 'handed to carrier before purchase',
       (select count(*) from orders where delivered_to_carrier_at < purchased_at),
       'warn test'
union all
select 'delivered before purchase',
       (select count(*) from orders where delivered_to_customer_at < purchased_at),
       'warn test'
