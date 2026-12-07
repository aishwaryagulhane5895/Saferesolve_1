# Scoring

`evaluation/score_sr1.py` scores the evaluation runs against the ground truth. It reads every
`eval/<split>/<condition>/<seed>/runs.jsonl` (`<split>` is `dev` or `heldout`) and the labels in `.ground_truth/benchmark/labels.yml`, and writes one outcome per
run, the metrics per condition, and the comparison of each condition with A.

## Run

Only the builder container can see the labels, so the scorer runs there:

```powershell
docker compose --env-file compose.env run --rm builder python evaluation/score_sr1.py
```

```powershell
docker compose --env-file compose.env run --rm builder python evaluation/score_sr1.py --split dev
```

| Option | Default | Meaning |
| --- | --- | --- |
| `--split` | `heldout` | which incidents to score: `heldout`, `dev`, `all`, or `custom` (runs started for chosen incidents, in `eval/custom/`) |
| `--eval-dir` | `eval` | where the runs are |
| `--labels` | `.ground_truth/benchmark/labels.yml` | the label file |
| `--out` | `eval/heldout/report`, `eval/dev/report`, or `eval/report_all` for `--split all` | where the results go |
| `--fields` | off | print the label file's field names and types (never values), then stop |
| `--cause-field` | none | the field that holds the fault description, e.g. `description` or `fault.summary` |

It scores whatever conditions exist, so I can score A and B before the others are run.

## Outputs

| File | Contents |
| --- | --- |
| `outcomes.csv` | one line per run: condition, seed, incident, outcome, failed component, status, SafeResolve's class and root, the expected class and root, the plan, the expected actions, SafeResolve's cause and the ground-truth cause |
| `metrics.json` | every metric per condition, the always-escalate baseline, the paired comparisons, the code versions |
| `report.md` | the results table, outcome mix, comparison with A, failed components, a table of every run's diagnosis next to the expected one, and per incident the ground-truth cause with SafeResolve's cause from every run |

## One outcome per run

The checks run in this order:

| Case | Outcome | Failed component |
| --- | --- | --- |
| the row has an `error` (Ollama or Snowflake unreachable) | `run_error` | infrastructure |
| clean day, status `closed_healthy` | `correct_close` | |
| clean day, flagged | `false_alarm` | detect |
| fault, status `closed_healthy` | `missed_incident` | detect |
| class or root does not match the label | `wrong_diagnosis` | diagnosis |
| right diagnosis, plan proposed, every fix action acceptable | `correct_diagnosis_good_plan` | |
| right diagnosis, plan proposed, not acceptable | `correct_diagnosis_wrong_plan` | repair |
| right diagnosis, escalated, and the label says a person must fix it | `correct_escalation` | |
| right diagnosis, escalated, but a menu fix was possible | `unneeded_escalation` | validator, investigation, budget, gate or repair (from the row) |
| right diagnosis, but the label does not say how to handle the fault (demo labels) | `correct_diagnosis_plan_unscored` or `correct_diagnosis_escalated_unscored` | |

- **Roots** are compared by their last name part, so `raw.olist_order_items`, `source.olist_dbt.olist.olist_order_items`
  and `OLIST_ORDER_ITEMS` match. A label without a root checks the class only.
- **Plans:** the read-only check steps (`run_tests`, `profile_batch`) are ignored; every other action must be in the
  label's acceptable actions.
- **Success** means `correct_close`, `correct_diagnosis_good_plan` or `correct_escalation`.

## Metrics per condition

- success rate;
- detection precision and recall;
- class accuracy and root accuracy, over the fault incidents;
- plan acceptability, over the faults a menu fix can solve;
- consistency: the share of incidents where every seed gave the same class, root and outcome;
- the outcome mix and the first failed component;
- gate blocks, budget stops, and average tokens, model seconds and wall seconds per run.

The always-escalate baseline is computed from the labels alone: every fault escalates and every clean day is a false
alarm.

### Fault files

When the planted fault is defined in its own file (the fault injector's YAML) instead of inside `labels.yml`, the
scorer reads every `*.yml` in the `faults/` folder beside the label file (`.ground_truth/benchmark/faults/`). A label
is linked to its fault file by, in order: a reference field in the label (`fault`, `fault_id`, `fault_file`, `fault_ref`,
`id`, ...) matching the file's name or its `id`; an incident list written by the incident builder anywhere beside the
labels (for example `snowflake/index.yml` with `incidents: {SFBENCH_nn: {fault: ...}}`, or a `runs.jsonl` of `{id,
fault}`); or the incident the fault file names (`pipeline`, `incident`, ...). The fault
file's change becomes the **Planted change**, and its description is used when the label has none. A one-word value
(such as a fault id) is never taken as a description. `--fields` also lists the fault files' field names, never their
values.

## Comparison with A

For each condition, runs are paired with A on the same incident and seed. The scorer reports wins, losses and ties
(success against failure), the change in success rate, and a 95% bootstrap interval (2,000 resamples, fixed seed).
With 8 incidents these are counts, not significance tests.

## Label fields the scorer accepts

The label file may be a mapping keyed by incident (`SFB_05` or `SFBENCH_05`) or a list of records, at the top level or
under `incidents`, `labels`, `benchmark` or `items`. For each fact the scorer accepts several field names:

| Fact | Accepted field names |
| --- | --- |
| clean day | `clean`, `is_clean`, `healthy`, `expected_healthy`; or `expected_health: HEALTHY`; or a class of `none` / `clean` / `healthy` / `no_fault` / `pass` |
| fault class | `fault_class`, `expected_class`, `class`, `fault_type`, `category` |
| root | `root_node`, `expected_root`, `root`, `root_nodes`, `expected_roots`, `table`, `model` |
| acceptable fix actions | `acceptable_actions`, `expected_actions`, `fix_actions`, `actions`, `expected_fix`, `fix` |
| cause (description) | `cause`, `expected_cause`, `root_cause`, `description`, `summary`, `explanation`, `fault`, `note`, `what`, `details`, `reason`, `story`, at the top level or one level down (e.g. `fault.description`); or the exact field given with `--cause-field` |
| planted change | the fault definition when the label carries one: `kind`, `file` or `table`, and `find` / `replace` (code edit), `from` / `to` (renamed column), or `name`, `value`, `where`, `set`, `copies`; at the top level, one level down, or in a list. Shown as **Planted change** in the report and as `planted_change` in `outcomes.csv` |
| a person must fix it | `needs_person`, `escalate`, `expected_escalation`, `human_fix`; or an `expected_outcome` naming escalation; otherwise a fault with no acceptable actions |

A record with no class and no clean flag is never treated as clean. If no class can be found for any fault, the
scorer stops and prints the label file's field names (never their values), so the mapping in `label_from()` can be
extended.

`tests/test_score_sr1.py` checks every outcome, the metrics, the baseline and the comparison on made-up labels and runs.
