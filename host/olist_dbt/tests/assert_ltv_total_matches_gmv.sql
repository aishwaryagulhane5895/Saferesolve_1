-- Invariant 2: total lifetime value equals total GMV (± 0.01).
select l.total_ltv, r.total_gmv
from (select sum(lifetime_value) as total_ltv from {{ ref('mart_customer_ltv') }}) l
cross join (select sum(gmv) as total_gmv from {{ ref('mart_daily_revenue') }}) r
where abs(coalesce(l.total_ltv, 0) - coalesce(r.total_gmv, 0)) > 0.01
