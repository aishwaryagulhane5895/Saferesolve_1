with latest as (
    select *
    from {{ source('olist', 'olist_customers') }}
    qualify row_number() over (partition by customer_id order by _loaded_at desc, _source_file desc) = 1
)

select
    customer_id,
    customer_unique_id,
    lpad(trim(customer_zip_code_prefix), 5, '0')                as zip_code_prefix,
    lower(trim(customer_city))                                  as city,
    upper(trim(customer_state))                                 as state,
    _loaded_at
from latest
