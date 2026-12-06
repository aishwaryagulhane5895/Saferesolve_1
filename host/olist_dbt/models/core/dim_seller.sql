select
    md5(seller_id)                                              as seller_key,
    seller_id,
    zip_code_prefix,
    city,
    state
from {{ ref('stg_olist__sellers') }}

union all

select {{ unknown_key() }}, '-1', null, 'unknown', 'unknown'
