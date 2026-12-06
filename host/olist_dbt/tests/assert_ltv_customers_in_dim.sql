-- Invariant 3: every person in the LTV mart exists in dim_customer and is not the unknown member.
select l.customer_key
from {{ ref('mart_customer_ltv') }} l
left join {{ ref('dim_customer') }} d on d.customer_key = l.customer_key
where d.customer_key is null or l.customer_key = {{ unknown_key() }}
