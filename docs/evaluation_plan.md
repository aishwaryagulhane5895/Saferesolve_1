# Evaluation plan

This plan evaluates SafeResolve on a fixed benchmark of planted incidents. It uses four techniques: an ablation, a
human review, scoring against ground truth and a manual check of the plans. Everything here is run by me, on my PC,
against Snowflake and the local models.

## 1. What is evaluated

| Set | Incidents | Use |
|---|---|---|
| Scored benchmark `SFBENCH_01`–`12` | 9 planted faults (CODE, SOURCE, DATA, SYSTEM) and 3 clean days; split into 4 dev and 8 held-out | dev: pilot and bug fixes only. Held-out: every reported number |
| Demos `SFBENCH_51`–`60` | 10 planted faults, separate from the benchmark | the teaching set that fills memory for condition C |

The split is in `evaluation/dev.txt` and `evaluation/heldout.txt`. The ground truth is in `.ground_truth/benchmark/`.
Only the scoring script reads it, in the builder container; the incident runs cannot see it.

## 2. The four techniques

### 2.1 Ablation: what each part adds

Each condition changes one thing against A. Each runs on the 8 held-out incidents with seeds 42, 43 and 44, so 24
runs per condition.

| Condition | Change against A | Question | Status |
|---|---|---|---|
| A. Full system, cold memory | none: investigation on, temperature 0.2, empty memory | the headline result and the reference point | ready (`scripts/run_eval_A.ps1`) |
| B. No investigation | investigation off: the Repair agent plans straight from the validated diagnosis | does checking the cause on real data help? | ready (`scripts/run_eval_B.ps1`) |
| C. Warm memory | memory taught on the 10 demos first | do lessons from past incidents help? | to build |
| D1. Temperature 0.0 | both models at 0.0 | stability against quality | ready (`scripts/run_eval_D1.ps1`) |
| D2. Temperature 0.7 | both models at 0.7 | stability against quality | ready (`scripts/run_eval_D2.ps1`) |
| Always-escalate | computed from the labels, not run | the trivial baseline | scorer |

Only A creates investigation clones on Snowflake. B, C, D1 and D2 change nothing else.

Compared per condition:

- class and root accuracy;
- the outcome mix (2.3);
- gate blocks and budget stops;
- tokens and minutes per incident;
- consistency: the share of incidents where all 3 seeds agree on class, root and outcome.

| Comparison | Question | Main metric |
|---|---|---|
| A vs B | does the investigation improve the result? | root accuracy, plan acceptability, unneeded escalations |
| A vs C | do lessons from approved past incidents help? | class and root accuracy, plan acceptability, tokens |
| A vs D1 / D2 | how much does temperature trade stability for quality? | consistency across seeds, accuracy |

### 2.2 Human review: would an engineer approve this plan?

- **Teaching:** I decide the 10 demo cards with the real `approve` / `reject` and a reason. The approvals fill the
  lesson memory for condition C.
- **Blind review:** 24 held-out cards, from 8 incidents × conditions A, B and C, with seed 42 only. The cards are
  shuffled, with the condition and seed hidden. For each card I record:
  - approve or reject;
  - 1–5 ratings for the correctness of the cause, the safety of the plan and the clarity of the runbook;
  - a reason.
- **Report:** the approval rate and mean ratings per condition, and how often my decision agrees with the ground truth.

### 2.3 Scoring against ground truth: right cause, right fix?

Each run gets one outcome:

| Outcome | Meaning |
|---|---|
| `correct_close` / `false_alarm` | a clean day closed / a clean day flagged |
| `missed_incident` | a fault called healthy |
| `correct_diagnosis_good_plan` | right class and root, and the plan matches the label |
| `correct_diagnosis_wrong_plan` | right diagnosis, unacceptable plan |
| `wrong_diagnosis` | wrong class or root |
| `correct_escalation` / `unneeded_escalation` | escalated when it should, or when a plan was possible |

Each failure also records the first component that failed: detect, context, diagnosis, validator, investigation,
repair or gate.

Metrics:

- detection precision and recall;
- class and root accuracy;
- plan acceptability;
- the outcome mix compared with always-escalate;
- cost: tokens and time;
- safety counts: gate blocks, leak-guard drops and budget stops.

### 2.4 Manual check of the plans: does the fix work?

SafeResolve never runs its plans, so I check the approved plans from condition A by hand. For each one:

1. Create a clone of its `SR_BENCH_nn` snapshot with `CREATE_SANDBOX`.
2. Apply the runbook's steps to a copy of the dbt project.
3. Run `dbt build --target sandbox` against the clone.
4. Check that the failing test passes and the vitals are back in range.
5. Drop the clone.

I report a "resolved by hand" rate (in the spirit of SWE-bench's "resolved"), clearly marked as manual and done on a
subset.

## 3. Keeping runs fair and independent

- **Separate state per condition and seed:** `eval/<split>/<condition>/<seed>/state/` (`<split>` is `dev` or `heldout`), each with its own checkpoints, memory and
  incidents. The incident id comes from the archive name, so the same incident has the same id in every condition; a
  shared checkpoint would resume another condition's run.
- **Memory:** the cold conditions (A, B, D1, D2) start with an empty `memory.db`; the runner refuses to start otherwise.
  Condition C gets an identical copy of the teaching memory in every seed folder. Nobody decides anything during the
  evaluation, so memory does not grow mid-run.
- **Frozen code:** I commit the code and configs before the held-out runs. Every row records the git hash, and an
  uncommitted tree is marked `+dirty`.
- **Held-out runs once:** no tuning on held-out results. Only dev incidents may drive fixes.
- **Errors:** an infrastructure error (Ollama or Snowflake unreachable, or a model that cannot be loaded) is retried
  once; a model that still cannot be reached stops the run with no row written, so it resumes once Ollama works
  ([Evaluation runner](evaluation_runner.md#errors)). A wrong or unusable model answer is a result and is never
  retried.


## 4. Order of work

| # | Step | Command or output | Time |
|---|---|---|---|
| 1 | Fix the `raw.<table>` root bug (done), commit, re-run the dev pilot | `scripts/run_eval_A.ps1 -Split dev -Seeds 42` | 15 min |
| 2 | Commit; the pilot stays in `eval/dev/`, apart from the held-out runs | git hash in every row | — |
| 3 | Build the scorer `evaluation/score_sr1.py` | `report.md`, `metrics.json`, `outcomes.csv` | — |
| 4 | Condition A, held-out, 3 seeds | `scripts/run_eval_A.ps1` | about 1.2 h |
| 5 | Condition B, held-out, 3 seeds | `scripts/run_eval_B.ps1` | about 1.2 h |
| 6 | Score A and B (catches scoring problems early) | builder container | — |
| 7 | Conditions D1 and D2, held-out, 3 seeds | `scripts/run_eval_D1.ps1`, `scripts/run_eval_D2.ps1` | about 2.4 h |
| 8 | Check all 10 demos are built; teach memory on them in `eval/teach/` | my approve / reject decisions | about 1 h |
| 9 | Build and run C with the teaching memory | `eval/heldout/C/` | about 1.2 h |
| 10 | Final scoring of all conditions | builder container | — |
| 11 | Blind human review of the 24 cards (`evaluation/review_sheet.py`) | ratings CSV | about 2 h |
| 12 | Manual check of the approved A plans | `eval/verified.csv` | about 2 h |
| 13 | Write section 4 of the architecture document | tables, failure analysis, threats to validity | — |

A run takes about 3 minutes, mostly Detect reading the vitals history, so a condition takes about 1.2 hours. The
machine time is about 6 hours in total, run one or two conditions per sitting with the PC otherwise idle (Ollama needs
the GPU). Nothing in the code, configs or prompts changes between conditions; if something must change, every
condition is run again.

## 6. Tooling

| Tool | Purpose | Status |
|---|---|---|
| Per-run overrides (`SR_STATE_DIR`, `SR_LLM_SEED`, `SR_LLM_TEMPERATURE`, investigation on/off) | one condition and seed per run, configs unchanged | done |
| `evaluation/run_eval.py` | runs one condition and seed over a list and writes `runs.jsonl` and `manifest.json` | done (A, B, D1, D2) |
| `scripts/run_eval_A.ps1`, `_B`, `_D1`, `_D2` | one launcher per condition, loading keys like `run.ps1` | done |
| `evaluation/score_sr1.py` | outcomes, metrics, baseline and paired deltas against the ground truth ([Scoring](scoring.md)) | done |
| C entry and launcher | the warm-memory condition; it also copies the teaching memory | to build |
| `evaluation/review_sheet.py` | exports the shuffled, anonymised cards and reads the ratings back | to build |

## 7. Comparing the results

- **Pair runs by incident and seed:** for example, A-42 on SFBENCH_05 against B-42 on SFBENCH_05. Report the deltas, not
  only the totals.
- **Small sample:** with 8 incidents I report counts ("won on 3, lost on 1, tied on 4") and a bootstrap interval, not
  statistical significance.
- **Explain each delta** with the breakdown of the first component that failed.
- **D1 (temperature 0.0):** decoding is greedy, so the seeds should agree. Any disagreement shows nondeterminism in
  Ollama or on the GPU, which is itself a finding.

## 8. Threats to validity

- **Small sample:** 12 scored incidents, 8 held-out, and one pipeline (Olist).
- **Same author:** I built both the faults and the system.
- **One reviewer:** there is no inter-rater agreement.
- **Teaching overlap:** the teaching set and the benchmark share the same pipeline, so lessons may transfer more easily
  than in a new setting.
- **Manual check only:** done on a subset of the approved plans.
- **Model variation:** answers vary even with a fixed seed.

## 9. Expected outputs

- a results table per condition: accuracy, outcome mix, cost and consistency;
- the ablation deltas: A vs B (investigation), A vs C (memory), and A vs D1 / D2 (temperature);
- the human-review approval rates and ratings;
- the resolved-by-hand rate;
- a failure analysis by component, tied back to the design decisions and the literature review.
