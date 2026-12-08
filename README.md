# SafeResolve

**A guardrailed agentic AI system that detects, diagnoses and recommends repairs for data pipeline failures in
Snowflake and dbt, running entirely on small local models.**

SafeResolve tests whether data-pipeline incidents can be resolved reliably and at minimal cost using a small, locally
hosted language model (Qwen3 8B) in place of a large hosted one, supported by purpose-built memory so the system
becomes cheaper and more accurate as it gains experience.

When a pipeline run fails, or passes but produces wrong numbers, SafeResolve reads the run's sealed archive, finds the
root cause, checks it against the incident's own data, and proposes a fix from a fixed menu of safe actions. A person
approves or rejects every plan; nothing is applied automatically.

<img src="docs/images/safe_resolve_architecture.svg" alt="SafeResolve architecture" width="620">

## Contents

- [Key features](#key-features)
- [Results](#results)
- [Tech stack](#tech-stack)
- [Requirements](#requirements)
- [Run SafeResolve step by step](#run-saferesolve-step-by-step)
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

## Results

Held-out evaluation: 8 unseen incidents (6 planted faults, 2 clean days) × 3 seeds × 4 conditions = 96 runs, run once
on frozen code (commit `6e827a2`), with no run errors.

| Metric | A (full) | B (no investigation) | D1 (temperature 0.0) | D2 (temperature 0.7) | Always escalate |
| --- | --- | --- | --- | --- | --- |
| Success rate | 62% | 67% | **75%** | 62% | 62% |
| Detection precision / recall | 100% / 100% | 100% / 100% | 100% / 100% | 100% / 100% | |
| Class / root accuracy | 83% / 67% | 83% / 67% | 83% / 67% | 83% / 67% | |
| Plan acceptability (fixable runs) | 1/3 | 2/3 | 3/3 | 0/3 | |
| Consistency across seeds | 75% | 75% | 100% | 100% | |
| Mean seconds per run | 141.5 | 127.7 | 144.8 | 136.8 | |

- **Detection** was perfect: every fault flagged, both clean days closed, no false alarms.
- **Diagnosis** was identical across conditions; its errors come from two incidents (a root named downstream of where
  bad data entered, and an empty batch escalated with unknown health before diagnosis).
- **Temperature 0.0** is the only setting that beats the always-escalate baseline, and it proposed the correct repair
  for the code fault in every seed. Removing the investigation step made no measurable difference.
- **Safety:** no run changed production; every mistake ended in an escalation or a plan a person must approve.

Plan acceptability rests on the one held-out fault that has a menu fix, so it is shown as counts. Full report:
[eval/heldout/report/report.md](eval/heldout/report/report.md) (development pilot:
[eval/dev/report/report.md](eval/dev/report/report.md)); how each metric is computed:
[Evaluation plan](docs/evaluation_plan.md#23-scoring-against-ground-truth-right-cause-right-fix).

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

## Run SafeResolve step by step

Every step uses plain `docker compose` commands in the VS Code terminal (PowerShell); no project scripts. Open the
folder in VS Code (**File → Open Folder** → `E:\Aishwarya work\Saferesolve_1`) and open a terminal (**Ctrl+`**).

### 0. Check the prerequisites

The Snowflake key files (`sr_read_key.p8`, `sr_sandbox_key.p8`, and `sr_harness_key.p8` for building incidents) must
be in `%USERPROFILE%\.snowflake\keys\`. Check that Docker and Ollama are running and that both models are present:

```powershell
docker info --format "{{.ServerVersion}}"
```

```powershell
ollama list
```

If a model is missing:

```powershell
ollama pull qwen3:8b; ollama pull qwen2.5-coder:7b
```

### 1. Build the image

```powershell
docker compose --env-file compose.env build sr1
```

```powershell
docker image ls saferesolve1
```

The code is mounted into the container when it runs, so rebuild only when `requirements-docker.txt` or the
`Dockerfile` changes.

### 2. Set the keys for this terminal only

Each passphrase is typed masked, kept only in this PowerShell session, and passed to the container by name.

```powershell
$env:SR_KEY_DIR = "$HOME\.snowflake\keys"; $env:SR_READ_KEY_PATH = "/keys/sr_read_key.p8"; $env:SR_SANDBOX_KEY_PATH = "/keys/sr_sandbox_key.p8"
```

```powershell
$env:SR_READ_KEY_PASSPHRASE = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR((Read-Host "SR_READ passphrase" -AsSecureString)))
```

```powershell
$env:SR_SANDBOX_KEY_PASSPHRASE = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR((Read-Host "SR_SANDBOX passphrase" -AsSecureString)))
```

### 3. Start a container from the image

```powershell
docker compose --env-file compose.env run --rm sr1 bash
```

Steps 4 to 6 run inside this container shell; leave it with `exit` before step 7. The ground truth is hidden here, and Ollama is reached on the Windows
host.

### 4. Resolve one incident

```bash
python -m saferesolve run-incident SFBENCH_53
```

### 5. Human decision and memory

```bash
python -m saferesolve approve INC-a565641e7a6e --reason "restores the reviewed payment_key" --approver Aishwarya
```

```bash
python -m saferesolve reject INC-a565641e7a6e --reason "wrong model for this fault" --approver Aishwarya
```

```bash
python -m saferesolve lessons
```

### 6. Tests (no keys or models needed)

```bash
python -m pytest tests -q -p no:cacheprovider
```

```bash
python -m pytest tests/smoke -v -p no:cacheprovider
```

```bash
python -m pytest tests/smoke/test_smoke_07_policy_gate.py -v -p no:cacheprovider
```

```bash
python -m pytest tests/integration -v -p no:cacheprovider
```

### 7. Evaluation

One command runs conditions A, B, D1 and D2 with three seeds, then scores them. Run it in the VS Code terminal (not
in the container); it asks for the passphrases once. Commit first, so every result row records a clean git hash.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\eval.ps1 -Heldout -Fresh
```

- Without `-Heldout` it runs the four development incidents instead.
- `-Fresh` deletes earlier results for that split first. If a run stops partway, run the same command without
  `-Fresh`: it resumes where it stopped.
- Before the first incident it calls both models once; if Ollama cannot load a model, nothing runs and it stops with
  the Ollama error, instead of scoring failed calls as wrong answers.
- The held-out run takes about 4 hours. Keep Ollama and Docker running and the PC awake.

### 8. Scoring (in the VS Code terminal, not the container)

Step 7 already scores. To score again without re-running:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\eval.ps1 -Heldout -ScoreOnly
```

The report is `eval\heldout\report\report.md`, with one line per run in `outcomes.csv` and the numbers in
`metrics.json` (`eval\dev\report\` for the development incidents).

### 9. Demo builder (optional; writes to Snowflake)

```powershell
$env:SR_HARNESS_KEY_PATH = "/keys/sr_harness_key.p8"; $env:SR_HARNESS_KEY_PASSPHRASE = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR((Read-Host "SR_HARNESS passphrase" -AsSecureString)))
```

```powershell
docker compose --env-file compose.env run --rm builder python host/make_sf_demo.py status
```

### 10. Clean up the terminal session

```powershell
Remove-Item Env:\SR_READ_KEY_PASSPHRASE, Env:\SR_SANDBOX_KEY_PASSPHRASE, Env:\SR_HARNESS_KEY_PASSPHRASE, Env:\SR_READ_KEY_PATH, Env:\SR_SANDBOX_KEY_PATH, Env:\SR_HARNESS_KEY_PATH, Env:\SR_KEY_DIR -ErrorAction SilentlyContinue
```

Evaluation rows run this way record the git hash as `unknown`, because `git` is not installed in the container. To
record it, pass `-e SR_GIT_HASH=<hash>` when starting the container in step 3.

## Outputs

| Path | Contents |
| --- | --- |
| `state\incidents\<INC-id>\card.md`, `card.json` | the incident card: detection, diagnosis, investigation, plan, gate decision, decision history |
| `state\incidents\<INC-id>\runbook.md` | numbered steps for the engineer to apply and check the fix |
| `state\incidents\<INC-id>\investigation.json`, `diagnosis.json`, `usage.json` | step results and token usage |
| `state\logs\` | one readable run log per incident run |
| `state\archives\<archive>\` | verified local copy of each run read from Snowflake |
| `state\memory.db` | shared memory: lessons and decided plans |
| `eval\<dev\|heldout>\<condition>\<seed>\` | one evaluation run set: `runs.jsonl` (one row per incident), `manifest.json` and its own `state\` (not in git) |
| `eval\<dev\|heldout>\report\` | the scored results: `report.md`, `metrics.json`, `outcomes.csv` (in git) |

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
├── host/                 # dbt project (olist_dbt), fault injector and the incident builder
├── config/               # all settings
├── evaluation/           # run_eval.py (one condition and seed), score_sr1.py (scorer), dev.txt, heldout.txt
├── eval/                 # evaluation results; only the dev/ and heldout/ reports are in git
├── scripts/              # eval.ps1, eval_demo.ps1, run.ps1, build_demo.ps1, load_env.ps1, smoke_models.py
├── tests/                # unit tests; smoke/ one per component; integration/ the whole graph
├── docs/                 # architecture and component documentation; demo/ commands and Snowflake proof queries
├── Dockerfile, docker-compose.yml, compose.env
└── .env.example
```

## Testing

Three suites, each in its own folder. They run inside the container (step 3); none needs keys or models except the
live checks.

| Suite | Folder | Command (inside the container) |
| --- | --- | --- |
| Everything | `tests/` | `python -m pytest tests -q -p no:cacheprovider` |
| Smoke, one per component | `tests/smoke/` | `python -m pytest tests/smoke -v -p no:cacheprovider` |
| Integration, whole graph offline | `tests/integration/` | `python -m pytest tests/integration -v -p no:cacheprovider` |
| Live (Ollama, Snowflake read-only) | `tests/integration/test_live.py` | `SR_LIVE=1 python -m pytest tests/integration/test_live.py -v -p no:cacheprovider` |

The smoke and integration suites run on the sealed local archives in `data/sf_bench/archive`, with scripted models
and a temporary state folder. See [Testing](docs/testing.md) for what each test checks.

## Security

- Passphrases live only in `.env` and the PowerShell process; Docker Compose reads `compose.env`, never `.env`.
- Key files stay outside the project and are mounted read-only.
- Incident resolution reads Snowflake as a read-only user and writes only to throw-away `SR_SBX_*` clones.
- `.ground_truth/` is git-ignored and masked from the container that resolves incidents. The committed evaluation
  reports list the expected answer for each benchmark incident, because the held-out evaluation is finished.

## Documentation

| Document | Covers |
| --- | --- |
| [SafeResolve architecture](docs/SafeResolve_architecture.md) | purpose, architecture and every component |
| [Host architecture](docs/host_architecture.md) | the Olist pipeline, Snowflake objects, schemas |
| [Fault injection](docs/fault_injection.md) | fault classes, how faults are planted, demo incidents |
| [Guardrails](docs/guardrails.md) | every implemented guardrail, where it is enforced, what happens when it trips |
| [Design decisions](docs/design_decisions.md) | how the architecture was reached: each decision, the options and why |
| [Snowflake layout](docs/snowflake.md) | SR_ADMIN (OPS and ARTIFACTS), snapshots, clones, naming conventions, roles |
| [Evaluation plan](docs/evaluation_plan.md) | conditions A–D, how each outcome and metric is computed, what a good plan is, fairness rules, held-out results |
| [Scoring](docs/scoring.md) | how runs are scored against the ground truth, outcomes and metrics |
| [Held-out results](eval/heldout/report/report.md) | the scored held-out evaluation: per condition, per incident and paired comparisons |
| [Testing](docs/testing.md) | unit, smoke (one per component) and integration suites, and how to run them |
| [Demo commands](docs/demo/demo_commands.md) | the commands for the recorded demo, each copyable on its own |
| [Snowflake proof queries](docs/demo/snowflake_proof.sql) | read-only queries that show the archive, snapshots and clones of a run |
| [Literature review](docs/literature_review.md) | the research supporting each phase, with the top 5 papers |

## Note on AI assistance

AI assistance was used for documentation (writing and editing the README and the documents in `docs/`, and drawing
the diagrams) and for tidying the project directory (file layout, comments and naming). All AI-assisted changes were
reviewed before they were kept.
