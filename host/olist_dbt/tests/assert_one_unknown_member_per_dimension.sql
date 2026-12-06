-- Each dimension holds exactly one unknown member.
with counts as (
    select 'dim_customer' as dim, count(*) as n from {{ ref('dim_customer') }} where customer_key = {{ unknown_key() }}
    union all
    select 'dim_product', count(*) from {{ ref('dim_product') }} where product_key = {{ unknown_key() }}
    union all
    select 'dim_seller', count(*) from {{ ref('dim_seller') }} where seller_key = {{ unknown_key() }}
    union all
    select 'dim_date', count(*) from {{ ref('dim_date') }} where date_key = -1
)

select * from counts where n <> 1
