-- Cross-layer: fct_orders has exactly one row per staged order.
select f.n as fact_rows, s.n as staging_rows
from (select count(*) as n from {{ ref('fct_orders') }}) f
cross join (select count(*) as n from {{ ref('stg_olist__orders') }}) s
where f.n <> s.n
