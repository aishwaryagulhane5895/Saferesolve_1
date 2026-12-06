with reviews as (
    select * from {{ ref('stg_olist__order_reviews') }}
)

select
    order_id,
    review_score,
    review_created_at,
    max(_loaded_at) over (partition by order_id)                as last_change_at
from reviews
qualify row_number() over (
    partition by order_id order by review_created_at desc, review_answered_at desc, review_id) = 1
