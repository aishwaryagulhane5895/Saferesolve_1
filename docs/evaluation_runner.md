# Evaluation runner

`evaluation/run_eval.py` runs one ablation condition with one seed over a list of benchmark incidents. It then
gathers one row per run from the files the run wrote. `scripts/run_eval_A.ps1` runs condition A (full system, cold
memory) for every seed in Docker.

Only condition A is defined so far. Each later condition (B, C, D1, D2) is one more entry in `CONDITIONS`.

## Before the first run

1. Fill in `evaluation/heldout.txt` (8 incidents) and `evaluation/dev.txt` (4 incidents), one archive prefix per
   line, for example `SFBENCH_05`. I write the split myself; the runner never reads the ground truth.
2. Commit the code and configs. Every row records the git hash, and an uncommitted tree is marked `+dirty`.
3. Start Ollama. The SR_READ and SR_SANDBOX passphrases come from `.env` or are asked for.

## Run

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_eval_A.ps1 -Split dev -Seeds 42
```

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_eval_A.ps1
```

The first command is the pilot (dev split, one seed). The second runs the held-out split with seeds 42, 43 and 44.
`-Incidents SFBENCH_05,SFBENCH_07` runs a chosen subset. Rerunning resumes: incidents already in a seed's
`runs.jsonl` are skipped.

## What it writes

```
eval/A/<seed>/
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
- **Model failure**: a bad answer, a timeout inside a call, or a budget stop. It is caught inside the graph and
  escalates the incident. It counts as a result and is never retried.

## Overrides

The runner sets these variables before SafeResolve loads, so `harness.yml` and `sr1.yml` stay unchanged:

- `SR_STATE_DIR`: `eval/<condition>/<seed>/state`;
- `SR_LLM_SEED`: the seed;
- `SR_LLM_TEMPERATURE`: the condition's temperature, for both models.

`ModelSettings.from_config` and `repair_settings` read the last two. When they are unset, the config files decide.

## Scoring

Scoring is a separate step, still to build: `evaluation/score_sr1.py` in the builder container. It joins
`runs.jsonl` with `.ground_truth/benchmark/` and sets the outcome of each run.

`tests/integration/test_run_eval.py` runs condition A offline on the local archives with scripted models. It checks
the manifest, the rows, an unknown incident, and the resume.
