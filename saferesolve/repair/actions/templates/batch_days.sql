-- Read-only. Rows per batch day, the batch day and the seven days before it. Used by profile_batch.
select "_BATCH_DATE", count(*) from {db}.{schema}.{table}
where "_BATCH_DATE" <= '{batch_date}' group by 1 order by 1 desc limit 8
