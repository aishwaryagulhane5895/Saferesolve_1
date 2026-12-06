{{ config(severity='warn') }}
-- Known Olist quirk (~170 orders): hand-over to the carrier is recorded before the purchase.
select order_id, purchased_at, delivered_to_carrier_at
from {{ ref('stg_olist__orders') }}
where delivered_to_carrier_at < purchased_at
