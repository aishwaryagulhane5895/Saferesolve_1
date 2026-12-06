select
    order_id,
    customer_id,
    order_status,
    purchased_at,
    approved_at,
    delivered_to_carrier_at,
    delivered_to_customer_at,
    estimated_delivery_at,
    datediff('day', purchased_at, delivered_to_customer_at)     as delivery_days,
    case
        when delivered_to_customer_at is null then null
        else delivered_to_customer_at > estimated_delivery_at
    end                                                         as is_late,
    _loaded_at                                                  as last_change_at
from {{ ref('stg_olist__orders') }}
