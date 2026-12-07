# Evaluation runner

> The simplest way: `scripts\eval.ps1` runs every condition and seed and scores them in one command. See
> [Evaluation in one page](evaluation_quickstart.md). This page explains the parts underneath.

`evaluation/run_eval.py` runs one ablation condition with one seed over a list of benchmark incidents. It then
gathers one row per run from the files the run wrote. `scripts/run_eval_A.ps1` runs condition A (full system, cold
memory) for every seed in Docker.

| Condition | Change against A | Script | Keys |
| --- | --- | --- | --- |
| A | none: full system, investigation on, cold memory | `scripts/run_eval_A.ps1` | SR_READ, SR_SANDBOX |
| B | investigation off: the Repair agent plans straight from the validated diagnosis | `scripts/run_eval_B.ps1` | SR_READ |
| D1 | both models at temperature 0.0 (greedy) | `scripts/run_eval_D1.ps1` | SR_READ, SR_SANDBOX |
| D2 | both models at temperature 0.7 | `scripts/run_eval_D2.ps1` | SR_READ, SR_SANDBOX |

Condition C (warm memory) is still to add: one more entry in `CONDITIONS`, one launcher, and a copy of the teaching
memory into each seed folder.

## Before the first run

1. Fill in `evaluation/heldout.txt` (8 incidents) and `evaluation/dev.txt` (4 incidents), one archive prefix per
   line, for example `SFBENCH_05`. I write the split myself; the runner never reads the ground truth.
2. Commit the code and configs. Every row records the git hash, and an uncommitted tree is marked `+dirty`.
3. Start Ollama. The SR_READ and SR_SANDBOX passphrases come from `.env` or are asked for.

## Run

Run every command from `E:\Aishwarya work\Saferesolve_1` in PowerShell, with Docker and Ollama running.

### Pilot (dev split, one seed)

Catches crashes before the long runs. Dev runs go to `eval\dev\`, held-out runs to `eval\heldout\`, so the two never
mix and the held-out run always starts with an empty memory. Delete a dev folder only to repeat the pilot from scratch.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_eval_A.ps1 -Split dev -Seeds 42
```

```powershell
Remove-Item -Recurse -Force eval\dev\A
```

### Held-out runs, seeds 42, 43 and 44

Condition A, full system:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_eval_A.ps1 -Seeds 42,43,44
```

Condition B, no investigation (only the SR_READ key):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_eval_B.ps1 -Seeds 42,43,44
```

Condition D1, both models at temperature 0.0:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_eval_D1.ps1 -Seeds 42,43,44
```

Condition D2, both models at temperature 0.7:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_eval_D2.ps1 -Seeds 42,43,44
```

### Options

| Option | Example | Effect |
| --- | --- | --- |
| `-Seeds` | `-Seeds 42` or `-Seeds 43,44` | the seeds to run, one after another (default `42,43,44`) |
| `-Split` | `-Split dev` | the incident list: `heldout` (default) or `dev` |
| `-Incidents` | `-Incidents SFBENCH_05,SFBENCH_07` | a chosen subset instead of a list |

One seed at a time, for example across separate sittings:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_eval_A.ps1 -Seeds 43
```

Each condition takes about 1.2 hours for 3 seeds (about 3 minutes per run). Rerunning the same command resumes:
incidents already in a seed's `runs.jsonl` are skipped. The script prints the seeds it will run; a seed that is not
a number is refused.

## What it writes

```
eval/<split>/<condition>/<seed>/        <split> = dev or heldout (custom for -Incidents)
├── manifest.json   condition, seed, temperatures, models, budgets, investigation settings, git hash, incident list
├── runs.jsonl      one row per incident
└── state/          this run's own checkpoints, incidents (cards, runbooks), logs and memory.db
```

Each condition and seed gets its own `state/`, for two reasons:

- the incident id comes from the archive name, so a shared checkpoint database would resume an earlier condition's
  run instead of running again;
- the memory must start empty for a cold condition.

The runner refuses to start a cold run on a folder that already has a `memory.db` but no `runs.jsonl`.

## One row

| Group | Fields | Read from |
| --- | --- | --- |
| Run | `condition`, `seed`, `temperature`, `investigation`, `memory`, `git`, `incident`, `archive`, `inc_id`, `finished` | the runner |
| Detection | `health`, `health_kind` | `health.json` |
| Outcome | `status`, `verdict`, `reason`, `attempts` | the final state, `card.json` |
| Diagnosis | `fault_class`, `root_node`, `cause`, `cited_evidence`, `diag_valid`, `diag_invalid_reason` | `diagnosis.json` |
| Investigation | `inv_ran`, `inv_confirmed`, `inv_method` (`code` or `sql`), `inv_statuses`, `inv_clone` | `investigation.json` |
| Plan | `plan_actions`, `plan_steps`, `repair_hash` | the last trial on the card |
| Policy gate | `gate_allowed`, `gate_reasons` | the last `policy_<n>.json` |
| Guardrails | `budget_stop` | `budget.json` present |
| Memory | `memory_used` | `card.json` |
| Path and time | `path` (nodes in order), `node_ms`, `wall_seconds` | `trace.jsonl`, the runner |
| Cost | `calls`, `tokens_in`, `tokens_out`, `model_seconds` | `usage.json` |
| Errors | `infra_errors`, `error` | the runner |

## Errors

- **Infrastructure error** (Ollama or Snowflake unreachable): an exception outside the graph. The incident is
  retried once and resumes from its last checkpoint. If the retry also fails, the row keeps the `error`.
- **Model unavailable** (Ollama down, the model cannot be loaded, for example GPU out of memory, or a call that got
  no answer before its timeout): also an infrastructure error, never a result.
  - Before the first incident, the runner calls each model once with the run's own settings (same context size, so
    the same GPU memory). If one fails, nothing runs and the runner exits with code 2. `--no-preflight` skips this;
    it is skipped for `--host local`.
  - During a run, the model code records every call that never reached the model in `usage.json` (`failures`). The
    runner then resets that incident (its checkpoint and files) and runs it again from the start, once. If it fails
    again, the runner stops with code 2 and writes no row, so rerunning the same command resumes at that incident.
  - `eval.ps1` and the `run_eval_*.ps1` launchers stop at code 2 instead of running the remaining seeds.
  - The diagnosis keeps the real reason (`model failed: …`) in front of the validator's reasons.
- **Model failure**: a wrong or unusable answer, or a budget stop. It is caught inside the graph and escalates the
  incident. It counts as a result and is never retried.

## Overrides

The runner sets these variables before SafeResolve loads, so `harness.yml` and `sr1.yml` stay unchanged:

- `SR_STATE_DIR`: `eval/<split>/<condition>/<seed>/state`;
- `SR_LLM_SEED`: the seed;
- `SR_LLM_TEMPERATURE`: the condition's temperature, for both models.

`ModelSettings.from_config` and `repair_settings` read the last two. When they are unset, the config files decide.

## Scoring

Scoring is a separate step: `evaluation/score_sr1.py`, run in the builder container. It joins every `runs.jsonl`
with `.ground_truth/benchmark/labels.yml` and writes `eval/<split>/report/` (see [Scoring](scoring.md)):

```powershell
docker compose --env-file compose.env run --rm builder python evaluation/score_sr1.py
```

`tests/integration/test_run_eval.py` runs conditions A, B, D1 and D2 offline on the local archives with scripted models. It checks
the manifest, the rows, an unknown incident, and the resume.
