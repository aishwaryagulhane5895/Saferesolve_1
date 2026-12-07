-- =====================================================================================================================
-- SafeResolve: Snowflake proof queries for the demo (SFBENCH_53 and SFBENCH_07)
--
-- Read-only: every query only reads, except P4, which creates a TEMPORARY file format that disappears when the
-- session ends. Nothing is written to SR_PROD, the snapshots or SR_ADMIN.
--
-- Run in a Snowsight worksheet, one block at a time. Each block sets the role it needs:
--   SR_READ_ROLE     the read-only role SafeResolve's Detect uses: the run log, the archive and the snapshots
--   SR_SANDBOX_ROLE  the sandbox role: the clone registry
--   ACCOUNTADMIN     account-wide query history (SNOWFLAKE.ACCOUNT_USAGE) and other users' queries
-- If your login has not been granted SR_READ_ROLE or SR_SANDBOX_ROLE, use ACCOUNTADMIN for that block instead.
-- ACCOUNT_USAGE views can lag up to about 45 minutes; P7b has no lag.
-- =====================================================================================================================

USE WAREHOUSE SR_XS_WH;


-- ---------------------------------------------------------------------------------------------------------------------
-- P1  The incident runs happened and were archived.
--     Expected: SFBENCH_53 (FAIL: the unique test failed) and SFBENCH_07 (PASS: a silent fault, every test passed),
--     with start, finish and archive times.
-- ---------------------------------------------------------------------------------------------------------------------
USE ROLE SR_READ_ROLE;

SELECT archive, pipeline, status, status_reason, started_at, finished_at, archived_at
FROM SR_ADMIN.OPS.RUN_LOG
WHERE archive LIKE 'SFBENCH_53__%' OR archive LIKE 'SFBENCH_07__%'
ORDER BY archived_at DESC;


-- ---------------------------------------------------------------------------------------------------------------------
-- P2  Every archived file has a fingerprint (SHA-256). Detect re-hashes each file and refuses a run if one differs.
-- ---------------------------------------------------------------------------------------------------------------------
USE ROLE SR_READ_ROLE;

SELECT archive, path, bytes, sha256
FROM SR_ADMIN.ARTIFACTS.ARTIFACT_INDEX
WHERE archive LIKE 'SFBENCH_53__%'
  AND path IN ('archive.json', 'target/manifest.json', 'target/run_results.json', 'vitals.json')
ORDER BY path;


-- ---------------------------------------------------------------------------------------------------------------------
-- P3  The archive files are stored in the run archive stage.
-- ---------------------------------------------------------------------------------------------------------------------
USE ROLE SR_READ_ROLE;

LIST @SR_ADMIN.ARTIFACTS.RUN_ARCHIVE PATTERN = '.*SFBENCH_53__.*manifest\\.json';


-- ---------------------------------------------------------------------------------------------------------------------
-- P4  The faulty SQL that actually ran, read from the run's own dbt manifest.
--     Expected: "md5(order_id) as payment_key". The reviewed project has "md5(order_id || '-' || payment_sequential)".
--     That difference is what SafeResolve found. The fault was planted in a temporary copy of the dbt project; the
--     reviewed project was never edited.
--     ACCOUNTADMIN: creating even a temporary file format needs CREATE FILE FORMAT on the schema.
-- ---------------------------------------------------------------------------------------------------------------------
USE ROLE ACCOUNTADMIN;
USE SCHEMA SR_ADMIN.ARTIFACTS;

CREATE OR REPLACE TEMPORARY FILE FORMAT sr_json TYPE = JSON;

SELECT $1:nodes:"model.olist_dbt.stg_olist__order_payments":raw_code::string AS sql_that_ran
FROM @SR_ADMIN.ARTIFACTS.RUN_ARCHIVE/SFBENCH_53__20261206T163307.709Z__FAIL/target/manifest.json
     (FILE_FORMAT => 'sr_json');


-- ---------------------------------------------------------------------------------------------------------------------
-- P5  The incident snapshots exist: zero-copy copies of production taken right after each run.
--     Expected: SR_BENCH_53, SR_BENCH_07, ... with created_on times just after the runs in P1.
-- ---------------------------------------------------------------------------------------------------------------------
USE ROLE SR_READ_ROLE;

SHOW DATABASES LIKE 'SR_BENCH_%';


-- ---------------------------------------------------------------------------------------------------------------------
-- P6  The investigation clone was created and dropped (SFBENCH_07).
--     Expected: SR_SBX_INC_6806A081A599_9, created during the SFBENCH_07 run, with a dropped_at time.
--     SFBENCH_53 adds no row: it was confirmed from the code diff, without a clone.
-- ---------------------------------------------------------------------------------------------------------------------
USE ROLE SR_SANDBOX_ROLE;

SELECT name, created_at, dropped_at
FROM SR_ADMIN.OPS.SANDBOX_REGISTRY
WHERE name LIKE 'SR_SBX_%'
ORDER BY created_at DESC
LIMIT 10;


-- ---------------------------------------------------------------------------------------------------------------------
-- P7a The clone's life in query history: CREATE_SANDBOX, the guarded SELECT checks inside the clone (each wrapped as
--     "select * from (...) limit 50"), then DROP_SANDBOX. Query tag: sr_sandbox.  (Lag: up to ~45 minutes.)
-- ---------------------------------------------------------------------------------------------------------------------
USE ROLE ACCOUNTADMIN;

SELECT start_time, user_name, role_name, database_name, query_type,
       LEFT(query_text, 120) AS query_text, query_tag
FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
WHERE start_time >= DATEADD('hour', -3, CURRENT_TIMESTAMP())
  AND user_name = 'SR_SANDBOX_USER'
ORDER BY start_time;


-- ---------------------------------------------------------------------------------------------------------------------
-- P7b The same, with no lag: the last queries of the sandbox user (last 7 days).
-- ---------------------------------------------------------------------------------------------------------------------
USE ROLE ACCOUNTADMIN;

SELECT start_time, user_name, query_type, database_name, LEFT(query_text, 120) AS query_text, query_tag
FROM TABLE(INFORMATION_SCHEMA.QUERY_HISTORY_BY_USER(USER_NAME => 'SR_SANDBOX_USER', RESULT_LIMIT => 50))
ORDER BY start_time;


-- ---------------------------------------------------------------------------------------------------------------------
-- P8  How each snapshot copy was made: CREATE OR REPLACE DATABASE SR_BENCH_nn CLONE SR_PROD, by the incident builder.
--     (SFBENCH_07 was built by the earlier benchmark builder, so its user or statement text may differ.)
-- ---------------------------------------------------------------------------------------------------------------------
USE ROLE ACCOUNTADMIN;

SELECT start_time, user_name, role_name, query_text
FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
WHERE query_text ILIKE 'create or replace database SR_BENCH_53 clone%'
   OR query_text ILIKE 'create or replace database SR_BENCH_07 clone%'
ORDER BY start_time DESC;


-- ---------------------------------------------------------------------------------------------------------------------
-- P9  SafeResolve never wrote to production.
--     Expected: SR_READ_USER only reads (SELECT, LIST and GET of the archive, SHOW, DESCRIBE); SR_SANDBOX_USER only calls
--     the sandbox procedures and SELECTs in the clone. No INSERT, UPDATE, DELETE, MERGE or CREATE TABLE by either user.
--     Add  AND database_name = 'SR_PROD'  to see that SR_SANDBOX_USER has no queries on production at all.
-- ---------------------------------------------------------------------------------------------------------------------
USE ROLE ACCOUNTADMIN;

SELECT user_name, query_type, COUNT(*) AS statements
FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
WHERE start_time >= DATEADD('hour', -3, CURRENT_TIMESTAMP())
  AND user_name IN ('SR_READ_USER', 'SR_SANDBOX_USER')
GROUP BY user_name, query_type
ORDER BY user_name, statements DESC;


-- =====================================================================================================================
-- Incident checks: what happened in SFBENCH_53 and SFBENCH_07 (read-only)
-- =====================================================================================================================

-- I1  The runs: SFBENCH_53 failed a test, SFBENCH_07 passed every test (a silent fault).
USE ROLE SR_READ_ROLE;

SELECT archive, pipeline, status, status_reason, started_at, finished_at, archived_at
FROM SR_ADMIN.OPS.RUN_LOG
WHERE archive LIKE 'SFBENCH_53__%' OR archive LIKE 'SFBENCH_07__%'
ORDER BY archived_at DESC;

-- I2  SFBENCH_53: the failing tests in the run's archived run_results.json (needs the temporary JSON file format).
USE ROLE ACCOUNTADMIN;
USE SCHEMA SR_ADMIN.ARTIFACTS;
CREATE OR REPLACE TEMPORARY FILE FORMAT sr_json TYPE = JSON;

SELECT r.value:unique_id::string AS node, r.value:status::string AS status,
       LEFT(r.value:message::string, 150) AS message
FROM @SR_ADMIN.ARTIFACTS.RUN_ARCHIVE/SFBENCH_53__20261206T163307.709Z__FAIL/target/run_results.json
     (FILE_FORMAT => 'sr_json') t,
     LATERAL FLATTEN(input => t.$1:results) r
WHERE r.value:status::string IN ('fail', 'error');

-- I3  SFBENCH_07: the business vitals the archiver captured with the run (where the silent fault shows).
SELECT $1 AS vitals
FROM @SR_ADMIN.ARTIFACTS.RUN_ARCHIVE/SFBENCH_07__20261202T191835.421Z__PASS/vitals.json
     (FILE_FORMAT => 'sr_json');

-- I4  SFBENCH_53: the run's key (md5 of order_id) collides; the reviewed key (with payment_sequential) is unique.
--     Reads the raw table in the snapshot (a view in a snapshot still points at SR_PROD, so it would show today's data).
USE ROLE SR_READ_ROLE;

SELECT COUNT(*)                                                               AS payment_rows,
       COUNT(*) - COUNT(DISTINCT MD5(order_id))                               AS duplicates_with_run_key,
       COUNT(*) - COUNT(DISTINCT MD5(order_id || '-' || payment_sequential))  AS duplicates_with_reviewed_key
FROM SR_BENCH_53.RAW.OLIST_ORDER_PAYMENTS;

-- I5  SFBENCH_07: raw item prices per batch day; the incident day (2026-11-15) is about half the others.
SELECT _BATCH_DATE, COUNT(*) AS item_rows,
       ROUND(AVG(TRY_CAST(PRICE AS DOUBLE)), 2) AS avg_price
FROM SR_BENCH_07.RAW.OLIST_ORDER_ITEMS
WHERE _BATCH_DATE BETWEEN '2026-11-07' AND '2026-11-15'
GROUP BY _BATCH_DATE
ORDER BY _BATCH_DATE;

-- I6  SFBENCH_07: the business effect in the mart; GMV and order value drop on the same day.
SELECT PURCHASE_DATE, COUNTED_ORDERS, GMV, AVERAGE_ORDER_VALUE
FROM SR_BENCH_07.MARTS.MART_DAILY_REVENUE
WHERE PURCHASE_DATE BETWEEN '2026-11-07' AND '2026-11-15'
ORDER BY PURCHASE_DATE;

-- I7  SFBENCH_07: its investigation clone was created and dropped (SFBENCH_53 has none: confirmed from the code diff).
USE ROLE SR_SANDBOX_ROLE;

SELECT name, created_at, dropped_at
FROM SR_ADMIN.OPS.SANDBOX_REGISTRY
WHERE name = 'SR_SBX_INC_6806A081A599_9'
ORDER BY created_at DESC;
