# Snowflake layout

This page describes how SafeResolve uses Snowflake: the administration database (`SR_ADMIN`) with its two schemas,
`OPS` and `ARTIFACTS`; the pipeline and snapshot databases; and the naming conventions for snapshots and clones.

## Databases at a glance

| Database | Holds | Written by |
|---|---|---|
| `SR_ADMIN` | administration: the run register, the run archive and the clone procedures | the archiver; the sandbox procedures |
| `SR_PROD` | the pipeline's data: `RAW`, `STAGING`, `INTERMEDIATE`, `CORE`, `MARTS` | the dbt pipeline (never SafeResolve) |
| `SR_WARM`, `SR_BASELINE` | clean starting points, used to reset `SR_PROD` between incidents | the incident builder |
| `SR_BENCH_nn` | a frozen snapshot of each incident | the incident builder |
| `SR_SBX_…` | temporary investigation clones | `CREATE_SANDBOX` (and dropped by `DROP_SANDBOX`) |

`SR_ADMIN` is kept apart from the pipeline data on purpose: bookkeeping and evidence never mix with the data they
describe, and the read-only role can read the archive without any write access to production.

## SR_ADMIN: OPS and ARTIFACTS

```
SR_ADMIN
├── OPS                          bookkeeping
│   ├── RUN_LOG                  one row per pipeline run
│   ├── SANDBOX_REGISTRY         one row per clone
│   ├── CREATE_SANDBOX()         procedure: make a clone
│   └── DROP_SANDBOX()           procedure: drop a clone
└── ARTIFACTS                    the run archive
    ├── RUN_ARCHIVE              stage: the archived run files
    └── ARTIFACT_INDEX           one row per archived file, with its SHA-256
```

### OPS: bookkeeping

| Object | Holds | Written by | Read by |
|---|---|---|---|
| `RUN_LOG` | one row per run: `archive`, `pipeline`, `status` (PASS or FAIL), `status_reason`, `started_at`, `finished_at`, `archived_at` | the archiver (`host/archive_run.py`), when a run is published | Detect: which runs exist |
| `SANDBOX_REGISTRY` | one row per clone: `name`, `created_at`, `dropped_at` | `CREATE_SANDBOX` and `DROP_SANDBOX` | the clean-up at start-up: clones still open |
| `CREATE_SANDBOX(source, incident, attempt)` | owner's-rights procedure: makes a zero-copy clone of a snapshot for the sandbox role | — | the investigation |
| `DROP_SANDBOX(name)` | owner's-rights procedure: drops a clone and records the time | — | the investigation; the clean-up |

The sandbox role cannot create or drop databases itself, and cannot see `SR_PROD`. It works only through these two
procedures, which accept only valid names.

### ARTIFACTS: the run archive

| Object | Holds |
|---|---|
| `RUN_ARCHIVE` (stage) | each run's files under `<archive>/`: `archive.json`, `target/manifest.json` (the exact SQL of every model and macro), `target/run_results.json`, `logs/dbt.log`, `vitals.json`, failing rows |
| `ARTIFACT_INDEX` | one row per file: `archive`, `path`, `bytes`, `sha256` |

### How a run is archived

1. dbt runs (`dbt build --target dev`).
2. The archiver uploads the run's files to `@SR_ADMIN.ARTIFACTS.RUN_ARCHIVE/<archive>/`, uncompressed.
3. It writes one `ARTIFACT_INDEX` row per file, with its SHA-256.
4. It writes one `RUN_LOG` row for the run.

Detect reads in the same order, as `SR_READ_USER`: `RUN_LOG` to find the run, `ARTIFACT_INDEX` for the hashes, and the
stage for the files. Each downloaded file is hashed again; a changed, missing or extra file means the run is not
trusted.

## Naming conventions

| Name | Pattern | Example | Meaning |
|---|---|---|---|
| Archive | `<PIPELINE>__<UTC start>__<PASS\|FAIL>` | `SFBENCH_53__20261206T163307.709Z__FAIL` | one archived run |
| Incident | `INC-<first 12 hex of SHA-256(archive name)>` | `INC-a565641e7a6e` | the same archive always gives the same id; it reveals nothing about the fault |
| Snapshot | `SR_BENCH_<nn>` | `SR_BENCH_53` | the incident's frozen data, for pipeline `SFBENCH_<nn>` |
| Investigation clone | `SR_SBX_<incident token>_<attempt>` | `SR_SBX_INC_6806A081A599_9` | a temporary copy of a snapshot for read-only checks |

### Snapshots: `SR_BENCH_nn`

- **What:** a zero-copy clone of `SR_PROD`, taken right after the incident's dbt run:
  `CREATE OR REPLACE DATABASE SR_BENCH_<nn> CLONE SR_PROD`. It freezes the incident's data, so it can be read later
  even though `SR_PROD` is reset and rebuilt for the next incident.
- **Number:** `nn` is the incident's number: `SFBENCH_53` → `SR_BENCH_53`. Benchmark incidents are `01`–`12`, demo
  incidents `51` and up.
- **Access:** the read-only role (`SR_READ_ROLE`) is granted read access, so Detect's data profile and the agents'
  `describe_table` tool can query it.
- **Rule in code:** a clone may be made only from `SR_PROD` or `SR_BENCH_<two digits>`
  (`saferesolve/snowflake.py`, `SOURCE_OK`).
- **Caution:** views in a snapshot still name `SR_PROD`, so querying a snapshot's view shows today's data. Query its
  tables (for example `SR_BENCH_53.RAW.OLIST_ORDER_PAYMENTS`) to see the incident's data.

### Investigation clones: `SR_SBX_<incident token>_<attempt>`

- **What:** a zero-copy clone of the incident's snapshot, made by `CREATE_SANDBOX` for the investigation's read-only
  checks, and dropped by `DROP_SANDBOX` as soon as the checks finish (even if a check or the model fails).
- **Incident token:** the incident id in upper case, with every character other than letters, digits and `_` turned
  into `_`: `INC-6806a081a599` → `INC_6806A081A599` (`incident_token()` in `saferesolve/snowflake.py`).
- **Attempt:** `9` for the investigation (`config/sr1.yml`, `investigation.clone_attempt`), kept apart from the numbers
  1–2 reserved for repair attempts. The repair plan itself is never run in a clone.
- **Rule in code:** every name must match `SR_SBX_[A-Z0-9_]{1,60}`, checked before any SQL is sent
  (`SANDBOX_OK`).
- **When none is made:** a CODE fault confirmed from the code diff (for example SFBENCH_53) needs no clone; neither
  does a run without the sandbox key.
- **Clean-up:** at start-up, with the sandbox key set, SafeResolve lists clones still open in `SANDBOX_REGISTRY` and
  drops them (`saferesolve/build_sr1.py`).

## Roles and users

| User | Role | Can do |
|---|---|---|
| `SR_READ_USER` | `SR_READ_ROLE` | read `RUN_LOG`, `ARTIFACT_INDEX` and the `RUN_ARCHIVE` stage; read the `SR_BENCH_nn` snapshots. Query tag `sr_read` |
| `SR_SANDBOX_USER` | `SR_SANDBOX_ROLE` | call `CREATE_SANDBOX` and `DROP_SANDBOX`; read `SANDBOX_REGISTRY`; query its own clones. Cannot see `SR_PROD`. Query tag `sr_sandbox` |
| `SR_HARNESS_USER` | `SR_HARNESS_ROLE` | the incident builder: load data, run dbt, archive runs, make snapshots. Never used by the incident run |

Every query is tagged, so each one can be traced in `QUERY_HISTORY` (the dbt project's own queries are tagged
`olist_dbt`).

## Account management and security

Every measure below is in the code or configuration of this repository unless marked *(setup scripts)*: those are made
once in Snowflake by the account's setup scripts, outside this repository.

### Separate service users, one job each

- **One user per job:** `SR_READ_USER` reads, `SR_SANDBOX_USER` makes and drops clones, and `SR_HARNESS_USER` builds
  incidents. The incident run never holds the harness key, so it cannot load data or run dbt against `SR_PROD`.
- **Each user has its own role:** `IDENTITIES` in `saferesolve/config.py`. The role is set by the code at connect time,
  not taken from a connection file, so least privilege does not depend on local settings (`saferesolve/snowflake.py`).
- **Least privilege** *(grants in the setup scripts)*: the read role can only read the run register, the archive and
  the snapshots; the sandbox role cannot see `SR_PROD` or create databases.

### Key-pair authentication, no passwords

- **Key pairs:** every service user logs in with an encrypted private key (`SNOWFLAKE_JWT`), never a password.
- **One key per user:** `sr_read_key.p8`, `sr_sandbox_key.p8` and `sr_harness_key.p8`, each with its own passphrase,
  so one leaked key exposes one role only.
- **Keys outside the project:** in `%USERPROFILE%\.snowflake\keys\`, mounted into the containers **read-only**
  (`docker-compose.yml`), and git-ignored (`*.p8`).

### Passphrases never stored in code or images

- **Environment only:** passphrases are read only from environment variables (`SR_<ROLE>_KEY_PASSPHRASE`), set from
  `.env` (git-ignored, never committed) or typed masked at a prompt (`scripts/load_env.ps1`).
- **Passed by name:** Docker Compose receives them by name from the PowerShell session; it reads `compose.env`, which
  has no secrets, never `.env`. Nothing secret is written into the image.
- **Cleared after use:** the launch scripts remove the passphrases from the session when they finish
  (`Remove-SecretValues`).
- **Hidden in output:** the settings object hides the passphrase from its printed form, so a stray print or log line
  cannot show it (`SnowflakeSettings.key_passphrase`, `repr=False`).
- **Never logged:** credentials and passphrases are never logged, and the context leak guard drops any private-key
  block, `PASSPHRASE=` or `password=` text, or `.p8` path before it can reach a model (`context/guard.py`).

### Writes only through controlled procedures

- **No direct writes:** the sandbox role makes and drops clones only through the owner's-rights procedures
  `CREATE_SANDBOX` and `DROP_SANDBOX` *(setup scripts)*.
- **Names checked first:** the code validates every name before calling them. A clone may be made only of `SR_PROD`
  or `SR_BENCH_<nn>`, and only `SR_SBX_…` names may be dropped (`SOURCE_OK`, `SANDBOX_OK`).
- **Allowlisted, rewritten SQL:** investigation SQL passes the SQL guard. It must be one SELECT, read only allowlisted
  tables, and is rewritten to the clone and capped at 50 rows (`agent/sqlguard.py`). It also runs under a 60-second
  statement timeout (`config/sr1.yml`).
- **Production is never written:** SafeResolve never sends a write to `SR_PROD`, and the repair plan is never
  executed.

### Traceability and audit

- **Query tags:** every query carries the identity's tag (`sr_read`, `sr_sandbox`, `sr_harness`; dbt's own queries
  `olist_dbt`), so every query in `QUERY_HISTORY` can be traced to the part of the system that sent it.
- **Clone register:** every clone is recorded in `SANDBOX_REGISTRY` with its creation and drop time.
- **Archive seal:** every archived file has a SHA-256 in `ARTIFACT_INDEX`, and Detect refuses a run whose files have
  changed.
- **Proof queries:** `demo/snowflake_proof.sql` checks all of this from Snowflake's own records, including that the
  read and sandbox users never wrote to production.

### Connection hygiene and cost control

- **Session settings:** sessions run in UTC, with a login timeout (30 s), a network timeout (120 s) and up to 3
  retries with back-off for network errors. Login and permission errors are not retried.
- **Small warehouse:** all work uses the extra-small warehouse `SR_XS_WH`. Clones are zero-copy, so they cost almost
  no storage while they exist, and they are dropped straight after use.

### Isolation of the hidden answers

- **Masked from the run:** the ground truth (`.ground_truth/`) is never in Snowflake and is masked inside the container
  that resolves incidents.
- **Builder only:** only the builder container, which has the harness key, can read it.

## Look at it in Snowflake

```sql
SHOW SCHEMAS IN DATABASE SR_ADMIN;
SHOW TABLES IN SCHEMA SR_ADMIN.OPS;
SHOW STAGES IN SCHEMA SR_ADMIN.ARTIFACTS;
SHOW DATABASES LIKE 'SR_BENCH_%';
SELECT name, created_at, dropped_at FROM SR_ADMIN.OPS.SANDBOX_REGISTRY ORDER BY created_at DESC LIMIT 10;
```

For proof queries (runs archived, snapshots and clones made, production never written), see
[demo/snowflake_proof.sql](demo/snowflake_proof.sql).
