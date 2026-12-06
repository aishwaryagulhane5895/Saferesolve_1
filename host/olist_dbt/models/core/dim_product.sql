select
    md5(p.product_id)                                           as product_key,
    p.product_id,
    p.product_category_name                                     as category_name_pt,
    coalesce(t.product_category_name_english, p.product_category_name) as category_name_en,
    p.product_name_length,
    p.product_description_length,
    p.product_photos_qty,
    p.product_weight_g,
    p.product_length_cm,
    p.product_height_cm,
    p.product_width_cm,
    p.product_length_cm * p.product_height_cm * p.product_width_cm as product_volume_cm3
from {{ ref('stg_olist__products') }} p
left join {{ ref('stg_olist__category_translation') }} t
    on t.product_category_name = p.product_category_name

union all

select {{ unknown_key() }}, '-1', 'unknown', 'unknown', null, null, null, null, null, null, null, null
