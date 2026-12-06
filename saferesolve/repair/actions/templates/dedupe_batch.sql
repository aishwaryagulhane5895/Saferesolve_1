-- dedupe_batch: keep ONE row per key on ONE batch day of ONE raw table, in the clone only.
-- The earliest loaded copy is kept (_LOADED_AT, then _SOURCE_FILE). Rows with a null key and every other day are
-- kept unchanged. One statement: INSERT OVERWRITE replaces the table's rows atomically.
insert overwrite into {db}.{schema}.{table}
select * from {db}.{schema}.{table} where "_BATCH_DATE" is distinct from '{batch_date}'
union all
select * from {db}.{schema}.{table} where "_BATCH_DATE" = '{batch_date}' and "{key}" is null
union all
select * from (
  select * from {db}.{schema}.{table} where "_BATCH_DATE" = '{batch_date}' and "{key}" is not null
  qualify row_number() over (partition by "{key}" order by "_LOADED_AT", "_SOURCE_FILE") = 1
)
