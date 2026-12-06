-- Read-only. Rows on the batch day, duplicate keys on the batch day (null keys are not duplicates), rows on every
-- other day. Used by dedupe_batch's precheck on the incident snapshot.
select
  (select count(*) from {db}.{schema}.{table} where "_BATCH_DATE" = '{batch_date}'),
  (select count("{key}") - count(distinct "{key}") from {db}.{schema}.{table} where "_BATCH_DATE" = '{batch_date}'),
  (select count(*) from {db}.{schema}.{table} where "_BATCH_DATE" is distinct from '{batch_date}')
