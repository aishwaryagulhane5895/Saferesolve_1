-- review_id repeats across orders in the source, so the key is review_id + order_id.
with latest as (
    select *
    from {{ source('olist', 'olist_order_reviews') }}
    qualify row_number() over (
        partition by review_id, order_id order by _loaded_at desc, _source_file desc) = 1
)

select
    md5(review_id || '-' || order_id)                           as review_key,
    review_id,
    order_id,
    try_cast(review_score as integer)                           as review_score,
    review_comment_title,
    review_comment_message,
    try_cast(review_creation_date as timestamp)                 as review_created_at,
    try_cast(review_answer_timestamp as timestamp)              as review_answered_at,
    _loaded_at
from latest
