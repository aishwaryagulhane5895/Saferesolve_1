# Pipeline files, step by step (6 December)

> Later the same day `sr1/` was merged into `saferesolve/` (see the README's "One package" note for the file mapping); the SR1 paths below are the old names.

> These files were then copied into Saferesolve_1, which now runs standalone, keeping only the files the end-to-end use case runs (50 from SafeResolve; `sandbox/stage.py`, `trial.py`, `verify.py` removed): the SR paths below are now `saferesolve/…`, `config/…` and `host/olist_dbt/` in this folder.

> Later still (6 December) unused code was moved to `deleted/dead_code/` (README, "Unused code moved"): `sandbox/context.py` is gone, `sandbox/dbt.py` keeps only `node_name`, `changed_models`, `model_diff`, `sandbox/plan.py` only `descendants`, and the action modules keep only their menu entry and precheck. The tables below are updated for that.

What one incident run uses today, from Detect to the person's decision. Traced statically from the two entry points
(`python -m sr1 run-incident` and `python -m sr1 approve|reject`), following every import, including imports inside
functions. **SR** = SafeResolve (`E:\Aishwarya work\SafeResolve`, mounted read-only at `/app`), **SR1** =
Saferesolve_1 (this folder, `/sr1`).

The run today: Detect → context → memory lookup → Diagnosis agent → validator → **investigation** (its own clone) →
Repair agent → policy gate → (no repair sandbox: the plan is PROPOSED) → card + detailed steps + `runbook.md` →
person approves / rejects → memory.

Status: **runs** = used in every incident; **dormant** = imported but never runs now (it needs the repair sandbox,
which was removed); **helper** = a file under `sandbox/` that holds functions the running steps call.

## 0. Entry, wiring and shared pieces

| Project | File | Role | Status |
| --- | --- | --- | --- |
| SR1 | `sr1/__main__.py` | `run-incident`, `approve`, `reject` commands | runs |
| SR1 | `sr1/build.py` | builds the graph: models, agents, context, gate, investigation client | runs |
| SR1 | `sr1/models.py` | the two models (qwen3:8b main, qwen2.5-coder repair); reads `config/sr1.yml` | runs |
| SR1 | `sr1/__init__.py` | package root (`SR1_ROOT`) | runs |
| SR1 | `sr1/services.py` | `Sr1Services`: SafeResolve's node behaviour + investigation, card additions, log blocks | runs |
| SR | `saferesolve/graph.py` | the LangGraph state machine (nodes, routing, checkpoints) | runs |
| SR | `saferesolve/services.py` | `CoreServices`: what each node does; `build_source` | runs |
| SR | `saferesolve/config.py` | config loading, state dir, logging, Snowflake settings | runs |
| SR | `saferesolve/contracts.py` | shared data types (Incident, EvidenceBundle, Diagnosis, RepairPlan, …) | runs |
| SR | `saferesolve/store.py` | incident folder store, trace writer, hashing | runs |
| SR | `saferesolve/runlog.py` | the run log file | runs |
| SR | `saferesolve/errors.py` | error types and exit codes | runs |
| SR | `saferesolve/guardrails.py` | budgets (`harness.yml`); `BudgetExceeded` + `check_tokens`: the Repair agent's token budget (`repair_tokens`, 10000), checked by `agent/llm.py` `Usage` | runs |
| SR | `saferesolve/snowflake.py` | Snowflake connections: read identity, and the sandbox client the investigation uses | runs |
| SR | `saferesolve/agent/llm.py` | model client (Ollama), schema-constrained calls, usage | runs |
| Config SR | `config/harness.yml` | models, budgets, attempts | runs |
| Config SR1 | `config/sr1.yml` | repair model, investigation, reviewer, fix settings | runs |

## 1. Detect (read the archived run, decide if it is an incident, build the evidence)

| Project | File | Role | Status |
| --- | --- | --- | --- |
| SR | `saferesolve/detect/snowflake_runs.py` | reads `RUN_LOG` / `ARTIFACT_INDEX` / `@RUN_ARCHIVE` as the read user; keeps a read-only local copy in `state/archives/` (`keep_copy`) | runs |
| SR | `saferesolve/detect/archive.py` | reads and verifies the archive (SHA-256 of every file) | runs |
| SR | `saferesolve/detect/root.py` | the root failing node and its signature | runs |
| SR | `saferesolve/detect/vitals.py` | vitals against the warm-up baseline (robust z) | runs |
| SR | `saferesolve/detect/health.py` | health verdict, incident, snapshot name | runs |
| SR | `saferesolve/detect/evidence.py` | the evidence bundle E1..En (every model a test reads) | runs |
| SR | `saferesolve/detect/scrub.py` | removes paths and fault ids from evidence | runs |
| SR | `saferesolve/detect/service.py` | `inspect_run`, model code, node index | runs |
| SR | `saferesolve/detect/profile.py` | read-only data profile of the snapshot (silent errors) | runs (ANOMALY only) |
| SR | `saferesolve/sandbox/dbt.py` | `changed_models()`, `model_diff()`: the code check and the `code_change` item | helper |
| Config SR | `config/vitals.yml`, `config/sandbox.yml` (`dbt.project_dir` only) | baseline rules; where the reviewed dbt project is | runs |
| Data SR | `host/olist_dbt/` | the reviewed dbt project (what the run's code is compared with) | runs |

## 2. Context (what each agent's prompt is built from)

| Project | File | Role | Status |
| --- | --- | --- | --- |
| SR | `saferesolve/context/builder.py` | sections, budgets, ranking | runs |
| SR | `saferesolve/context/providers.py` | incident, evidence, code facts, dbt model, contract, lineage, memory, menu | runs |
| SR | `saferesolve/context/contracts.py` | context request / item types | runs |
| SR | `saferesolve/context/guard.py` | leak guard on context and on reviewer steps | runs |
| SR1 | `sr1/services.py` (`context_config`, `InvestigationProvider`) | adds the investigation section to the repair context | runs |
| Config SR | `config/context.yml`, `config/business_contracts.yml` | budgets; owner-confirmed rules | runs |

## 3. Memory (as context; no separate lookup step since 6 December)

| Project | File | Role | Status |
| --- | --- | --- | --- |
| SR1 | `saferesolve/memory/lessons.py` | shared lesson memory: lessons of approved runs, retrieved for similar incidents (context section `lessons`, both agents) | runs |
| SR | `saferesolve/memory/store.py` | memory database: episodes, incident memory; the agents' memory search tools | runs |
| Config SR | `config/memory.yml` | memory database settings | runs |
| — | `saferesolve/memory/lookup.py`, `procedures.py` | exact reuse and learned procedures: both need a sandbox-verified fix, so they never fired | **moved to deleted/saferesolve/memory/** |

## 4. Diagnose and validate

| Project | File | Role | Status |
| --- | --- | --- | --- |
| SR | `saferesolve/agent/diagnosis_agent.py` | the Diagnosis agent (qwen3:8b), one corrective send-back | runs |
| SR | `saferesolve/agent/prompts.py` | system prompts (diagnosis and repair) | runs |
| SR | `saferesolve/agent/tools.py` | the agents' tools (`read_evidence`, `search_resolutions`, …) | runs |
| SR | `saferesolve/agent/rules.py` | playbook rules (known patterns, rules-only fallback) | runs |
| SR | `saferesolve/agent/docs.py` | dbt / Snowflake docs search (when fetched) | runs |
| SR | `saferesolve/agent/schema.py` | node lookup, `describe_table` | runs |
| SR | `saferesolve/agent/validate.py` | the validator (CODE root must be a changed model, …) | runs |
| Config SR | `config/playbook.yml`, `config/docs.yml` | rules; docs index | runs |

## 5. Investigation (Saferesolve_1; the only clone left)

| Project | File | Role | Status |
| --- | --- | --- | --- |
| SR1 | `sr1/investigate.py` | CODE cause on a changed model: confirmed by Detect's code check (no clone); else clone `SR_SBX_<incident>_9`, needed views recreated from the run's SQL, causes + one SELECT each, judged by code; escalates only when a check ran and failed | runs |
| SR1 | `sr1/sqlguard.py` | one SELECT, allowed tables only, rewritten to the clone, row cap | runs |
| SR | `saferesolve/snowflake.py` (`SnowflakeSandbox`) | create / drop the clone (sandbox procedures) | runs |

## 6. Repair agent (the plan)

| Project | File | Role | Status |
| --- | --- | --- | --- |
| SR | `saferesolve/agent/repair_agent.py` | the Repair agent (qwen2.5-coder in SR1), drafts and revision | runs |
| SR | `saferesolve/memory/semantic.py` | facts about each fix action (`config/fix_knowledge.yml`) | runs |
| SR | `saferesolve/repair/catalogue.py` | the closed fix menu | runs |
| SR | `saferesolve/repair/templates.py` | rule templates (playbook path) | runs |
| SR1 | `sr1/actions/registry.py` | discovers and merges the action modules into the menu | runs |
| SR1 | `sr1/actions/base.py` | action contract, helpers | runs |
| SR1 | `sr1/actions/dbt/full_refresh.py`, `sr1/actions/dbt/retry_failed.py` | dbt action modules | runs (menu + precheck) |
| SR1 | `sr1/actions/snowflake/profile_batch.py`, `sr1/actions/snowflake/dedupe_batch.py` | Snowflake action modules | runs (menu + precheck) |
| SR1 | `sr1/actions/executor.py` | `render_sql`, `Reader` (read-only queries used by prechecks); `CloneExecutor` moved to deleted/dead_code/ | runs |
| SR1 | `sr1/actions/templates/*.sql` | the modules' SQL templates | runs |
| Config SR / SR1 | `config/action_catalogue.yml`, `config/fix_knowledge.yml`; SR1 `config/actions.yml` | menu; action facts; module switches | runs |

## 7. Policy gate

| Project | File | Role | Status |
| --- | --- | --- | --- |
| SR | `saferesolve/repair/policy.py` | the gate (menu, params, class, step shape, changed model) | runs |
| SR1 | `sr1/actions/gate.py` | `Sr1Gate`: base gate + tier rules + module prechecks | runs |
| SR | `saferesolve/sandbox/plan.py` | `descendants()` for the full-refresh precheck | helper |
| Config SR | `config/policy.yml` | gate limits | runs |

## 8. Sandbox nodes of the graph (repair sandbox removed)

| Project | File | Role | Status |
| --- | --- | --- | --- |
| SR | `saferesolve/services.py` (`sandbox_create`, `execute`, `verify`, `sandbox_drop`) | mark the plan PROPOSED and save `trial_<n>.json`; the clone code was removed | runs (pass-through) |
| — | `saferesolve/sandbox/context.py` | failure categories and preflight of the trial | **moved to deleted/dead_code/** |
| — | `saferesolve/sandbox/stage.py`, `trial.py`, `verify.py` | the repair trial and verifier | **removed** (never ran) |
| — | `sr1/fixer.py`, `translate.py`, `patchguard.py`, `patchtrial.py` | model-written fix | **moved to deleted/** |

## 9. Card, detailed steps and runbook.md

| Project | File | Role | Status |
| --- | --- | --- | --- |
| SR | `saferesolve/card.py` | the incident card (card.json, card.md) | runs |
| SR1 | `sr1/reviewer.py` | exact facts, detailed steps (repair model), `runbook.md`, memory from decided cards | runs |
| SR1 | `sr1/logblocks.py` | REPAIR AGENT, REVIEWER STEPS blocks in the run log | runs |
| SR1 | `sr1/services.py` (`build_card`, `_exact_facts`, `_memory_text`) | wires the above into the card step | runs |

## 10. Decision and memory

| Project | File | Role | Status |
| --- | --- | --- | --- |
| SR1 | `sr1/decide.py` | `approve` / `reject` with a reason; writes `card["decision"]` | runs |
| SR | `saferesolve/memory/writer.py` | the only memory writer: approved / rejected plans; every approval also writes a lesson (`lessons.py`) | runs |
| SR | `saferesolve/memory/store.py` | memory database | runs |
| — | `sr1/fixmemory.py` | patch procedures held for review | **moved to deleted/** |
| — | review-clone release after the decision | — | **removed** (no review clones can exist) |

## Demo builder (makes incidents; not part of resolving one)

`host/make_sf_demo.py` with `host/olist_host.py`, `hosts.py`, `load_raw_duckdb.py`, `fault_injector.py`,
`archive_run.py`, `dbt_run.py`, `vitals.py`, `host/config/olist.yml`, `data/prepared/`, `data/sf_bench/`; started by
`scripts/build_demo.ps1` (harness key, `builder` service). The planted faults and the incident → fault map are in the
hidden `.ground_truth/` folder, masked (empty tmpfs) in the `sr1` service that runs incidents and tests. See the README,
"Build a demo incident".

## Not used by the run

SafeResolve's own CLI (`saferesolve/cli.py`, `__main__.py`), `evaluation/` (scoring, oracle, stress, benchmark and demo
builders), `host/` pipeline scripts (they make the incidents, not resolve them), and the tests.

## Dormant code

None left: the dormant parts (repair-sandbox branches, `build_core_graph`, the action modules' trial methods, the dbt runner, the plan compiler, `CloneExecutor`) and the never-called functions were moved to `deleted/dead_code/`. `saferesolve/sandbox/dbt.py` and `plan.py` stay as helpers (the code check, the reviewer steps and the full-refresh precheck use them).
