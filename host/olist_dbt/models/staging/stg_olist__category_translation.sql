with latest as (
    select *
    from {{ source('olist', 'olist_category_translation') }}
    qualify row_number() over (
        partition by product_category_name order by _loaded_at desc, _source_file desc) = 1
)

select
    lower(trim(product_category_name))                          as product_category_name,
    lower(trim(product_category_name_english))                  as product_category_name_english,
    _loaded_at
from latest
