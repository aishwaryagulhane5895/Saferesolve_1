# SafeResolve demo: commands

Folder: `E:\Aishwarya work\Saferesolve_1`. Each command is in its own block, so each can be copied on its own.

## 0. Initial setup (VS Code terminal, PowerShell)

```powershell
cd "E:\Aishwarya work\Saferesolve_1"
```

```powershell
Rename-Item state state_backup
```

```powershell
$env:SR_KEY_DIR = "$HOME\.snowflake\keys"; $env:SR_READ_KEY_PATH = "/keys/sr_read_key.p8"; $env:SR_SANDBOX_KEY_PATH = "/keys/sr_sandbox_key.p8"
```

```powershell
$env:SR_READ_KEY_PASSPHRASE = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR((Read-Host "SR_READ passphrase" -AsSecureString)))
```

```powershell
$env:SR_SANDBOX_KEY_PASSPHRASE = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR((Read-Host "SR_SANDBOX passphrase" -AsSecureString)))
```

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\eval_demo.ps1 -Fresh
```

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\eval_demo.ps1 -Incidents SFBENCH_07
```

```powershell
docker compose --env-file compose.env run --rm sr1 bash
```

Inside the container (warm-up):

```bash
python -m saferesolve run-incident SFBENCH_53
```

```bash
python -m saferesolve run-incident SFBENCH_07
```

```bash
rm -rf state/incidents state/logs state/saferesolve.db state/memory.db
```

```bash
exit
```

```powershell
clear
```

## Part 1: Start the project (PowerShell)

```powershell
docker --version; docker info --format "Docker engine {{.ServerVersion}} is running"
```

```powershell
ollama list
```

```powershell
docker compose --env-file compose.env build sr1
```

```powershell
docker image ls saferesolve1
```

```powershell
docker compose --env-file compose.env run --rm sr1 bash
```

## Part 2: Code fault SFBENCH_53 (inside the container, bash)

```bash
python -m saferesolve run-incident SFBENCH_53
```

Open in VS Code: `state/incidents/INC-a565641e7a6e/runbook.md`

```bash
python -m saferesolve approve INC-a565641e7a6e --reason "restores the reviewed payment_key" --approver Aishwarya
```

```bash
python -m saferesolve lessons
```

```bash
python -m saferesolve reject INC-a565641e7a6e --reason "wrong model for this fault" --approver Aishwarya
```

```bash
python -m saferesolve lessons
```

## Part 3: Data fault SFBENCH_07 with a clone (inside the container)

```bash
python -m saferesolve run-incident SFBENCH_07
```

In Snowsight, run P6 (below).

```bash
grep -h "investigation\|clone\|check" state/logs/*.log | tail -8
```

```bash
exit
```

## Part 4: Evaluation (PowerShell)

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\eval_demo.ps1 -Incidents SFBENCH_53,SFBENCH_07 -ScoreOnly
```

Open in VS Code: `eval\custom\report\report.md`

## Snowflake proof SQL (Snowsight worksheet)

Run first:

```sql
USE ROLE ACCOUNTADMIN;
```

```sql
USE WAREHOUSE SR_XS_WH;
```

**P1: the incident runs were archived (the dbt build happened)**

```sql
SELECT archive, pipeline, status, status_reason, started_at, finished_at, archived_at
FROM SR_ADMIN.OPS.RUN_LOG
WHERE archive LIKE 'SFBENCH_53__%' OR archive LIKE 'SFBENCH_07__%'
ORDER BY archived_at DESC;
```

**P2: every archived file has a fingerprint**

```sql
SELECT archive, path, bytes, sha256
FROM SR_ADMIN.ARTIFACTS.ARTIFACT_INDEX
WHERE archive LIKE 'SFBENCH_53__%'
  AND path IN ('archive.json', 'target/manifest.json', 'target/run_results.json', 'vitals.json')
ORDER BY path;
```

**P3: the archive files are in the stage**

```sql
LIST @SR_ADMIN.ARTIFACTS.RUN_ARCHIVE PATTERN = '.*SFBENCH_53__.*manifest\\.json';
```

**P4: the faulty SQL that actually ran (from the run's own manifest).** Run these three in order:

```sql
USE SCHEMA SR_ADMIN.ARTIFACTS;
```

```sql
CREATE OR REPLACE TEMPORARY FILE FORMAT sr_json TYPE = JSON;
```

```sql
SELECT $1:nodes:"model.olist_dbt.stg_olist__order_payments":raw_code::string AS sql_that_ran
FROM @SR_ADMIN.ARTIFACTS.RUN_ARCHIVE/SFBENCH_53__20261206T163307.709Z__FAIL/target/manifest.json
     (FILE_FORMAT => 'sr_json');
```

**P5: the incident snapshots (zero-copy copies of production) exist**

```sql
SHOW DATABASES LIKE 'SR_BENCH_%';
```

**P6: the investigation clone was created and dropped (SFBENCH_07)**

```sql
SELECT name, created_at, dropped_at
FROM SR_ADMIN.OPS.SANDBOX_REGISTRY
WHERE name LIKE 'SR_SBX_%'
ORDER BY created_at DESC
LIMIT 10;
```

**P7: clone calls and guarded checks in query history (lags up to about 45 minutes)**

```sql
SELECT start_time, user_name, role_name, database_name, query_type,
       LEFT(query_text, 120) AS query_text, query_tag
FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
WHERE start_time >= DATEADD('hour', -3, CURRENT_TIMESTAMP())
  AND user_name = 'SR_SANDBOX_USER'
ORDER BY start_time;
```

**P7, no lag (last few minutes)**

```sql
SELECT start_time, user_name, query_type, database_name, LEFT(query_text, 120) AS query_text, query_tag
FROM TABLE(INFORMATION_SCHEMA.QUERY_HISTORY_BY_USER(USER_NAME => 'SR_SANDBOX_USER', RESULT_LIMIT => 50))
ORDER BY start_time;
```

**P8: how the snapshot copies were made**

```sql
SELECT start_time, user_name, role_name, query_text
FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
WHERE query_text ILIKE 'create or replace database SR_BENCH_53 clone%'
   OR query_text ILIKE 'create or replace database SR_BENCH_07 clone%'
ORDER BY start_time DESC;
```

**P9: SafeResolve never wrote to production**

```sql
SELECT user_name, query_type, COUNT(*) AS statements
FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
WHERE start_time >= DATEADD('hour', -3, CURRENT_TIMESTAMP())
  AND user_name IN ('SR_READ_USER', 'SR_SANDBOX_USER')
GROUP BY user_name, query_type
ORDER BY user_name, statements DESC;
```

## After recording (PowerShell)

```powershell
Remove-Item -Recurse -Force state; Rename-Item state_backup state
```

```powershell
Remove-Item Env:\SR_READ_KEY_PASSPHRASE, Env:\SR_SANDBOX_KEY_PASSPHRASE, Env:\SR_READ_KEY_PATH, Env:\SR_SANDBOX_KEY_PATH, Env:\SR_KEY_DIR -ErrorAction SilentlyContinue
```
