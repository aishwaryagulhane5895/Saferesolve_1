{{ config(severity='warn') }}
-- Known Olist quirk (~1,000 orders): payments differ from items + freight by more than 1 BRL
-- (vouchers, interest on instalments). GMV uses item price only, so this only warns.
select order_id, payment_total, items_value, freight_value
from {{ ref('fct_orders') }}
where payment_total is not null
  and abs(payment_total - (items_value + freight_value)) > 1
