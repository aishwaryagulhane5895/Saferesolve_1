with latest as (
    select *
    from {{ source('olist', 'olist_products') }}
    qualify row_number() over (partition by product_id order by _loaded_at desc, _source_file desc) = 1
)

select
    product_id,
    coalesce(nullif(lower(trim(product_category_name)), ''), 'unknown') as product_category_name,
    -- the source spells these columns "lenght"
    try_cast(product_name_lenght as integer)                    as product_name_length,
    try_cast(product_description_lenght as integer)             as product_description_length,
    try_cast(product_photos_qty as integer)                     as product_photos_qty,
    try_cast(product_weight_g as integer)                       as product_weight_g,
    try_cast(product_length_cm as integer)                      as product_length_cm,
    try_cast(product_height_cm as integer)                      as product_height_cm,
    try_cast(product_width_cm as integer)                       as product_width_cm,
    _loaded_at
from latest
