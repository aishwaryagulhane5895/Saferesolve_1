# SafeResolve

**LLM-assisted incident response for a dbt data pipeline on Snowflake, running entirely on small local models.**

SafeResolve tests whether data-pipeline incidents can be resolved reliably and at minimal cost using a small, locally
hosted language model (Qwen3 8B) in place of a large hosted one, supported by purpose-built memory so the system
becomes cheaper and more accurate as it gains experience.

When a pipeline run fails, or passes but produces wrong numbers, SafeResolve reads the run's sealed archive, finds the
root cause, checks it against the incident's own data, and proposes a fix from a fixed menu of safe actions. A person
approves or rejects every plan; nothing is applied automatically.

<img src="docs/images/safe_resolve_architecture.svg" alt="SafeResolve architecture" width="620">

## Contents

- [Key features](#key-features)
- [Tech stack](#tech-stack)
- [Requirements](#requirements)
- [Getting started](#getting-started)
- [Usage](#usage)
- [Outputs](#outputs)
- [Configuration](#configuration)
- [Project structure](#project-structure)
- [Testing](#testing)
- [Security](#security)
- [Documentation](#documentation)

## Key features

- **Deterministic detection.** Reads each run from Snowflake as a read-only user, verifies every archived file's
  SHA-256, finds the root failing node, and compares business vitals against a baseline to catch silent errors.
- **Small local models, kept on a short leash.** Qwen3 8B diagnoses; Qwen2.5-Coder 7B investigates and plans. Both use
  read-only tools, a fixed JSON answer format and token budgets.
- **The model proposes, code decides.** A validator checks every diagnosis, an investigation confirms the cause with
  guarded read-only SQL on a throw-away clone, and a policy gate allows only actions from a fixed fix menu.
- **Human in the loop.** Each incident ends in a card and a step-by-step `runbook.md`; a person approves or rejects,
  with a reason. The latest decision wins.
- **Learns from experience.** Every approved run writes a general lesson; later, similar incidents receive those
  lessons as context.
- **Honest evaluation.** Incidents are created by injecting known faults into the real pipeline; the answers are kept
  in a hidden ground-truth folder that the incident run cannot read.

## Tech stack

| Area | Technology |
| --- | --- |
| Data pipeline | dbt Core 1.11 (`dbt-snowflake`) on Snowflake, Olist e-commerce dataset |
| Models | Ollama: `qwen3:8b` (diagnosis), `qwen2.5-coder:7b` (investigation, repair, runbook) |
| Orchestration | LangGraph state machine with a SQLite checkpointer |
| Runtime | Python 3.13 in Docker (`saferesolve1:dev`), PowerShell launch scripts |
| Storage | Snowflake (run archive, snapshots, clones); SQLite (`state/memory.db`, checkpoints) |

## Requirements

- Windows with PowerShell, **Docker Desktop** (WSL 2 backend), **Git** and **Ollama**
- An NVIDIA GPU with 8 GB or more (recommended, so the models run on the GPU)
- Access to the project's Snowflake account and its key files: `sr_read_key.p8` (read-only),
  `sr_sandbox_key.p8` (investigation clones) and `sr_harness_key.p8` (only to build incidents)

## Getting started

### On a new PC

1. Install Git, Docker Desktop and Ollama.
2. Copy this folder to the new PC (a local git repository with no remote). Git does not carry these, so copy them too
   if you have them:
   - `.ground_truth\`: hidden fault answers (needed to build incidents and to score)
   - `data\`: prepared Olist days and run copies (needed to build incidents)
   - `state\memory.db`: optional, keeps the memory learned so far
3. Copy the Snowflake key files to `%USERPROFILE%\.snowflake\keys\` by a private route (never by email or chat). The
   Snowflake account, users and roles already exist; nothing is set up there again.

### Setup

1. Start Docker Desktop and Ollama, then pull both models:
   ```powershell
   ollama pull qwen3:8b
   ```
   ```powershell
   ollama pull qwen2.5-coder:7b
   ```
2. Copy `.env.example` to `.env` and fill in `SR_READ_KEY_PASSPHRASE`, `SR_SANDBOX_KEY_PASSPHRASE` and
   `SR_HARNESS_KEY_PASSPHRASE`. Anything missing is asked for, masked, when needed.
3. Check the installation (the first run builds the Docker image, which takes a few minutes):
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run.ps1
   ```
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run.ps1 -Smoke
   ```
   The first runs the offline test suite; the second makes one call to each model.

All commands below run from this folder in PowerShell.

## Usage

The workflow is: build an incident → resolve it → approve or reject the plan → the decision becomes memory.

### 1. Build an incident (fault injection)

Plants one known fault in the real pipeline, runs `dbt build` on Snowflake, archives the run and snapshots the data
(about 8 minutes per incident). See [docs/fault_injection.md](docs/fault_injection.md).

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\build_demo.ps1 -List
```
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\build_demo.ps1 -Status
```
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\build_demo.ps1 -Only SFBENCH_53
```

| Incidents | Purpose |
| --- | --- |
| `SFBENCH_51`–`60` | public demo incidents (CODE, SOURCE, SYSTEM), never scored |
| `SFBENCH_01`–`12` | the scored blind benchmark (already built) |

`-Rebuild SFBENCH_53` builds an incident again (the newest archive wins).

### 2. Resolve an incident

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run.ps1 -Incident SFBENCH_53
```

SafeResolve picks the newest archived run of that pipeline and prints the incident id (for example
`INC-a565641e7a6e`), its status (`awaiting_human` or `escalated`) and the paths of the card and log.

### 3. Approve or reject the plan

A reason of at least 10 characters is required: it is what later incidents learn from. Approval is accepted only for a
card awaiting a person with a proposed plan. Deciding again on the same incident replaces the earlier decision.

```powershell
docker compose --env-file compose.env run --rm sr1 python -m saferesolve approve INC-a565641e7a6e --reason "restores the reviewed payment_key"
```
```powershell
docker compose --env-file compose.env run --rm sr1 python -m saferesolve reject INC-a565641e7a6e --reason "hides the duplicates instead of fixing the key"
```

`--approver NAME` sets the approver (default: the Windows user name).

### All in one: demo SFBENCH_51

`scripts\Run_Demo_51.ps1` runs steps 1 and 2 for SFBENCH_51 in one go: it builds the incident only if it is not built
yet (`-Rebuild` builds it again), resolves it, and prints the card, runbook and log paths with the approve / reject
commands for the new incident id. The decision stays with you.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\Run_Demo_51.ps1
```

### 4. Inspect memory

Lists the lessons written by approved runs, which the agents receive on similar incidents:

```powershell
docker compose --env-file compose.env run --rm sr1 python -m saferesolve lessons
```

### 5. Evaluation, conditions A, B, D1 and D2

Runs the full system with cold memory over the held-out incidents, once per seed (42, 43, 44), into `eval\heldout\A\<seed>\` (dev runs go to `eval\dev\`). Fill `evaluation\heldout.txt` first. See [Evaluation runner](docs/evaluation_runner.md).

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_eval_A.ps1
```

Condition B is the same without the investigation step (only the SR_READ key is needed):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_eval_B.ps1
```

Conditions D1 and D2 are the same as A with both models at temperature 0.0 and 0.7:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_eval_D1.ps1
```

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_eval_D2.ps1
```

## Outputs

| Path | Contents |
| --- | --- |
| `state\incidents\<INC-id>\card.md`, `card.json` | the incident card: detection, diagnosis, investigation, plan, gate decision, decision history |
| `state\incidents\<INC-id>\runbook.md` | numbered steps for the engineer to apply and check the fix |
| `state\incidents\<INC-id>\investigation.json`, `diagnosis.json`, `usage.json` | step results and token usage |
| `state\logs\` | one readable run log per incident run |
| `state\archives\<archive>\` | verified local copy of each run read from Snowflake |
| `state\memory.db` | shared memory: lessons and decided plans |

### The incident card

Every run ends in `state\incidents\<INC-id>\card.md` (readable) and `card.json` (the same data for tools). It is what
the reviewer reads before approving or rejecting:

| Section | Shows |
| --- | --- |
| Header | status (`awaiting_human` / `escalated`), archived run, failure signature, root node, and the reason |
| Diagnosis | fault class, root model, one-sentence cause, cited evidence ids |
| Investigation | each cause checked on the data (or confirmed by the code change), with its rule and result |
| Plan in plain English, Plan | the Repair agent's steps in words, then as menu actions with their parameters |
| Policy gate | allowed, or the reasons it blocked |
| Model usage | model calls, tokens in and out, time |
| Steps for the reviewer | numbered steps with the exact commands; the same steps are in `runbook.md` |
| Decisions | after approve / reject: every decision with approver, time, reason and what it wrote to memory |

The same folder holds each step's raw result (`incident.json`, `evidence.json`, `diagnosis.json`,
`investigation.json`, `repair_1.json`, `policy_1.json`, `reviewer_steps.json`, `usage.json`), the exact prompts the
agents saw (`context_diagnosis.json`, `context_repair_1.json`), a trace (`trace.jsonl`) and, if the repair token
budget was hit, `budget.json`.

### The run log

Each run writes one log, `state\logs\<UTC start>__<INC-id>.log`; its path is printed at the end of the run. It reads
top to bottom in the order the steps ran:

- **Header:** incident id, archive, host, models.
- **One block per step:** `[detect] started` … `[detect] done in 68.3s · UNHEALTHY`, with what the step did:
  evidence items, every model call (model, tokens in / out, seconds), tool calls, the investigation's checks, the gate's
  verdict.
- **Summary blocks:** `REPAIR AGENT` (each plan the agent proposed and the gate's dry-run verdict) and
  `REVIEWER STEPS` (the steps written for the card).
- **Outcome:** final status, diagnosis, the card's path and the total time.

The `[step] done …` lines are also shown on screen while the run is in progress.

## Configuration

| File | Controls |
| --- | --- |
| `config/harness.yml` | diagnosis model and settings (temperature, seed, context size), budgets (tool calls, tokens, attempts) |
| `config/sr1.yml` | repair model, investigation settings |
| `config/context.yml` | what each agent sees: sections and token caps |
| `config/policy.yml`, `config/action_catalogue.yml`, `config/actions.yml` | policy gate rules and the fix menu |
| `config/vitals.yml` | business vitals and their baseline |
| `.env` | key passphrases (never committed; see `.env.example`) |

## Project structure

```
Saferesolve_1/
├── saferesolve/          # the application
│   ├── detect/           #   read, verify and assess archived runs
│   ├── context/          #   build each agent's prompt (guarded, budgeted)
│   ├── agent/            #   diagnosis, investigation, repair, reviewer steps, model client
│   ├── repair/           #   fix menu, policy gate, action modules
│   ├── memory/           #   lessons, episodes, memory writer
│   ├── graph.py          #   LangGraph state machine
│   └── __main__.py       #   run-incident, approve, reject, lessons
├── host/                 # dbt project (olist_dbt) and the incident builder
├── config/               # all settings
├── scripts/              # run.ps1, test_smoke.ps1, test_integration.ps1, build_demo.ps1, load_env.ps1
├── tests/                # unit tests; smoke/ one per component; integration/ the whole graph
├── docs/                 # architecture and component documentation
├── deleted/              # code removed from the run, kept for reference
├── Dockerfile, docker-compose.yml, compose.env
└── .env.example
```

## Testing

Three suites, each in its own folder, all in Docker. Only the live checks need Ollama or Snowflake.

| Suite | Folder | Command |
| --- | --- | --- |
| Everything | `tests/` | `scripts\run.ps1` |
| Smoke, one per component | `tests/smoke/` | `scripts\test_smoke.ps1` (or `-Component repair`, `policy`, ...) |
| Integration, whole graph offline | `tests/integration/` | `scripts\test_integration.ps1` |
| Live (Ollama, Snowflake read-only) | `tests/integration/test_live.py` | `scripts\test_integration.ps1 -Live` |

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test_smoke.ps1
```

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test_integration.ps1
```

The smoke and integration suites run on the sealed local archives in `data/sf_bench/archive`, with scripted models
and a temporary state folder. See [Testing](docs/testing.md) for what each test checks.

## Security

- Passphrases live only in `.env` and the PowerShell process; Docker Compose reads `compose.env`, never `.env`.
- Key files stay outside the project and are mounted read-only.
- Incident resolution reads Snowflake as a read-only user and writes only to throw-away `SR_SBX_*` clones.
- `.ground_truth/` is git-ignored and masked from the container that resolves incidents.

## Documentation

| Document | Covers |
| --- | --- |
| [SafeResolve architecture](docs/SafeResolve_architecture.md) | purpose, architecture and every component |
| [Host architecture](docs/host_architecture.md) | the Olist pipeline, Snowflake objects, schemas |
| [Fault injection](docs/fault_injection.md) | fault classes, how faults are planted, demo incidents |
| [Guardrails](docs/guardrails.md) | every implemented guardrail, where it is enforced, what happens when it trips |
| [Design decisions](docs/design_decisions.md) | how the architecture was reached: each decision, the options and why |
| [Evaluation plan](docs/evaluation_plan.md) | the four evaluation techniques, conditions A–D, order of work, fairness rules |
| [Scoring](docs/scoring.md) | how runs are scored against the ground truth, outcomes and metrics |
| [Evaluation runner](docs/evaluation_runner.md) | running conditions A, B, D1 and D2 per seed, the row each run produces |
| [Testing](docs/testing.md) | unit, smoke (one per component) and integration suites, and how to run them |
| [Literature review](docs/literature_review.md) | the research supporting each phase, with the top 5 papers |
| [Pipeline files](docs/pipeline_files.md) | which files each step uses |
| [Development notes](docs/development_notes.md) | detailed change history and design notes |
