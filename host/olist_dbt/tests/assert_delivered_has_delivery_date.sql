{{ config(severity='warn') }}
-- Known Olist quirk (8 orders): status is delivered but there is no delivery date,
-- so delivery_days and is_late stay null for them.
select order_id, order_status, purchased_at
from {{ ref('stg_olist__orders') }}
where order_status = 'delivered'
  and delivered_to_customer_at is null
