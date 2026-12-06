-- First order date to the latest order date + 2 years, plus the unknown date (-1).
with bounds as (
    select
        cast(min(purchased_at) as date)                                         as start_date,
        cast({{ dbt.dateadd('day', 730, 'max(purchased_at)') }} as date)        as end_date
    from {{ ref('stg_olist__orders') }}
),

days as (
    {{ date_spine('bounds') }}
)

select
    {{ to_date_key('date_day') }}                               as date_key,
    date_day,
    year(date_day)                                              as year,
    quarter(date_day)                                           as quarter,
    month(date_day)                                             as month,
    day(date_day)                                               as day_of_month,
    iso_day_of_week,
    iso_day_of_week in (6, 7)                                   as is_weekend
from days

union all

select -1, cast(null as date), null, null, null, null, null, null
