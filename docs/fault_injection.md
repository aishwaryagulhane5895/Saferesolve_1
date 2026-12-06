# Fault injection: the errors planted in the host pipeline

What kinds of error SafeResolve is tested on, how each one is planted in the real Snowflake pipeline, and the public
demo incidents built from them. Linked from section 3.2 of [SafeResolve_architecture.md](SafeResolve_architecture.md);
the pipeline itself is in [host_architecture.md](host_architecture.md).

## 1. Fault classes

| Class | What is wrong | Where it shows |
| --- | --- | --- |
| **CODE** | a dbt model's SQL was changed | a model errors, a test fails, or the numbers silently change |
| **SOURCE** | the day's input files are wrong, missing or late | the loader refuses a file, a test fails, or the data goes stale |
| **DATA** | the files load, but some values or rows are wrong | tests fail or business metrics drift |
| **SYSTEM** | the platform, not the code or data, stops the run | a node fails on infrastructure (warehouse, lock) |

## 2. Fault kinds and how they are planted

A fault is a small YAML file: its kind, what to change, and on which batch day. It never contains the answer; that
is kept separately, hidden (section 4).

| Kind | Class | What it does | How it is planted on Snowflake |
| --- | --- | --- | --- |
| `code_edit` | CODE (or SYSTEM) | replaces text in one dbt file; the text must match exactly once | dbt builds from a temporary copy of the project with that one edit |
| `rename_column` | SOURCE | renames a column in one file's header | the day's file is copied with the change; the loader's own file check refuses it, so nothing reaches Snowflake |
| `add_column` | SOURCE | adds an undeclared column to one file | as above: the load is refused with a load error |
| `drop_file` | SOURCE | the day's file for one table is missing | as above: the loader reports the missing file |
| `skip_batch` | SOURCE | the whole day's batch never arrives (stale feed) | the day is skipped when loading |
| `empty_batch` | SOURCE | every daily file arrives with zero rows | the day is loaded, then its rows are deleted and the load log set to 0 rows |
| `batch_edit` | DATA or SOURCE | changes rows of one table in that day's batch | the day is loaded, then an `UPDATE` changes the matching rows of that day |
| `duplicate_rows` | DATA | rows of one table arrive twice or more | the day is loaded, then the matching rows are inserted again |
| `db_lock` | SYSTEM | another process holds the database during the build | local DuckDB only (Snowflake has no file lock); on Snowflake SYSTEM faults are `code_edit`s, e.g. a warehouse that does not exist |

Code: `host/fault_injector.py` (file overlays, faulted project copy) and `host/make_sf_demo.py` (SQL faults after
load, the Snowflake build).

## 3. How one incident is built

1. `SR_PROD` is reset to the warm state `SR_WARM` (seven clean days already loaded and archived, which also give
   Detect its baseline for the business vitals).
2. The clean days before the incident day are loaded.
3. The incident day is loaded with the fault planted (one of the ways above).
4. `dbt build --target dev` runs for real on Snowflake; the run is sealed and published to `RUN_ARCHIVE` /
   `ARTIFACT_INDEX` / `RUN_LOG` under a neutral name `SFBENCH_nn__<time>__<PASS|FAIL>`.
5. The state is frozen as the snapshot `SR_BENCH_nn`, then `SR_PROD` goes back to `SR_WARM`.

The failure, the logs and the dbt artifacts are therefore real: only the cause was introduced on purpose. Names never
reveal the fault: overlay folders are neutral hashes, and fault ids are scrubbed from any text the agents see.

Run it: `scripts\build_demo.ps1 -List | -Status | -Only SFBENCH_nn` (harness key, `builder` service).

## 4. Ground truth is hidden

What was planted in each incident is kept in `.ground_truth/` (git-ignored). The container that resolves incidents
mounts an empty folder over it, so Detect, the agents and the tests cannot read it; only the demo builder sees it.
The leak guard also drops any text that names a fault id or that folder. It is used only to score results afterwards.

## 5. The demo incidents (public, never scored)

Ten demo faults, one per incident, built on later days than the scored benchmark (day 0 + 19 onwards). They cover
CODE, SOURCE and SYSTEM; DATA faults are kept for the scored benchmark.

| Incident | Class | Kind | Error injected |
| --- | --- | --- | --- |
| SFBENCH_51 | CODE | `code_edit` | `fct_orders` stops excluding canceled orders from counted orders (silent: only the vitals show it) |
| SFBENCH_52 | CODE | `code_edit` | `stg_olist__order_payments` reads a column that does not exist (the model errors) |
| SFBENCH_53 | CODE | `code_edit` | the payment surrogate key drops `payment_sequential`, so split payments share a key (unique test fails) |
| SFBENCH_54 | SOURCE | `batch_edit` | the orders feed sends a status value it never used before (accepted_values test fails) |
| SFBENCH_55 | SOURCE | `rename_column` | the orders file renames a column (the loader refuses the file) |
| SFBENCH_56 | SOURCE | `drop_file` | the day's payments file is missing |
| SFBENCH_57 | SOURCE | `add_column` | the order items file arrives with an extra, undeclared column |
| SFBENCH_58 | SOURCE | `empty_batch` | every daily file arrives with zero rows |
| SFBENCH_59 | SOURCE | `skip_batch` | the day's batch never arrives (stale feed) |
| SFBENCH_60 | SYSTEM | `code_edit` | the marts layer points at a warehouse that does not exist (staging and core build, marts fail) |

The scored benchmark (12 incidents, `SFB_01`–`SFB_12`: 9 faults across all four classes plus 3 clean days, shuffled)
is deliberately not described here, so the evaluation stays blind. Its 12 incidents are already built in Snowflake
(`SFBENCH_01`–`SFBENCH_12`, snapshots `SR_BENCH_01`–`12`), and its ground truth (planted faults, build plan, labels)
is kept with the demos' in the hidden `.ground_truth/benchmark/` folder.
