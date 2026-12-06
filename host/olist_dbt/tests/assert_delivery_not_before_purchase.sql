{{ config(severity='warn') }}
-- Delivery to the customer never happens before purchase (warn: Olist has a few odd rows).
select order_id, purchased_at, delivered_to_customer_at
from {{ ref('int_orders_lifecycle') }}
where delivered_to_customer_at < purchased_at
