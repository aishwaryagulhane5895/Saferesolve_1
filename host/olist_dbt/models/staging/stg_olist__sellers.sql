with latest as (
    select *
    from {{ source('olist', 'olist_sellers') }}
    qualify row_number() over (partition by seller_id order by _loaded_at desc, _source_file desc) = 1
)

select
    seller_id,
    lpad(trim(seller_zip_code_prefix), 5, '0')                  as zip_code_prefix,
    lower(trim(seller_city))                                    as city,
    upper(trim(seller_state))                                   as state,
    _loaded_at
from latest
