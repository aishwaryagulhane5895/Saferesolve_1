# Evaluation plan

This plan evaluates SafeResolve on a fixed benchmark of planted incidents. It uses four techniques: an ablation, a
human review, scoring against ground truth and a manual check of the plans. Everything here is run by me, on my PC,
against Snowflake and the local models.

**Status (8 December 2026):** the ablation (conditions A, B, D1 and D2) is done on the development and held-out
incidents and scored (section 5). Condition C, the blind human review and the manual check of the plans are not done.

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
| A. Full system, cold memory | none: investigation on, temperature 0.2, empty memory | the headline result and the reference point | done: dev and held-out |
| B. No investigation | investigation off: the Repair agent plans straight from the validated diagnosis | does checking the cause on real data help? | done: dev and held-out |
| C. Warm memory | memory taught on the 10 demos first | do lessons from past incidents help? | not built |
| D1. Temperature 0.0 | both models at 0.0 | stability against quality | done: dev and held-out |
| D2. Temperature 0.7 | both models at 0.7 | stability against quality | done: dev and held-out |
| Always-escalate | computed from the labels, not run | the trivial baseline | scorer |

Only A, D1 and D2 create investigation clones on Snowflake; B runs without the sandbox key. Nothing else changes
between conditions.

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

### 2.2 Human review: would an engineer approve this plan? (not done)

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
| `correct_diagnosis_good_plan` | right class and root, and a good plan (below) |
| `correct_diagnosis_wrong_plan` | right diagnosis, but the plan is not good |
| `wrong_diagnosis` | wrong class or root |
| `correct_escalation` / `unneeded_escalation` | escalated when a person was needed, or when a menu plan was possible |
| `run_error` | an infrastructure error; not a result |

Each failure also records the first component that failed: detect, context, diagnosis, validator, investigation,
repair or gate.

#### What a label holds

Each benchmark incident has one hidden label with:

- **clean**: whether the day is healthy;
- **fault class**: CODE, SOURCE, DATA or SYSTEM;
- **root node(s)**: the model or table where the fault enters, or none, meaning any root is accepted;
- **acceptable actions**: the fix-menu actions that would repair the fault;
- **needs person**: whether the fault can only be handled by a person, for example a file the source team must resend.
  If the label does not say, a fault with no acceptable actions counts as needing a person.

Node names are compared by their last part, in lower case, so `model.olist_dbt.fct_orders`, `core.fct_orders` and
`FCT_ORDERS` all match `fct_orders`.

#### How one run gets its outcome

The scorer (`evaluation/score_sr1.py`, `score_run`) checks these in order and stops at the first that applies:

1. The run has an infrastructure error → `run_error` (left out of every metric).
2. The incident is a clean day → `correct_close` if the run closed it as healthy, otherwise `false_alarm`.
3. The run closed a fault as healthy → `missed_incident`.
4. The class is wrong, or the root is wrong (when the label names one) → `wrong_diagnosis`.
   - If the label does not say how the fault should be handled (the demo labels), the plan is not judged:
     `correct_diagnosis_plan_unscored` or `correct_diagnosis_escalated_unscored`. The benchmark labels always say.
5. The policy gate allowed a plan (the card is awaiting a person) → `correct_diagnosis_good_plan` if the plan is good
   (below), otherwise `correct_diagnosis_wrong_plan`.
6. The run escalated and the label says the fault needs a person → `correct_escalation`.
7. The run escalated although a menu plan was possible → `unneeded_escalation`.

Any escalated run counts as detected, including one that escalated because its health was unknown.

#### How a plan is judged good

A plan is **good** only when all four hold:

1. **The diagnosis is right:** class and root match the label (steps 1 to 4 above passed).
2. **The gate allowed it:** every step is an enabled menu action for the fault class, with known, typed parameters, no
   SQL or shell text, no production names, and a passing read-only precheck.
3. **It contains a fix:** at least one step is not a check. `run_tests` and `profile_batch` are read-only checks, so a
   plan made only of checks fixes nothing.
4. **The fix matches the label:** every fix step is one of the label's acceptable actions.

The gate guarantees that a plan is safe; only the label can say whether it repairs the fault. A plan that passes the
gate but fails point 3 or 4 is a `correct_diagnosis_wrong_plan`.

Examples from the held-out run:

| Fault | Plan | Judged | Why |
|---|---|---|---|
| Code edit in `fct_orders` | `revert_model_sql` → `run_tests` | good | right diagnosis; gate allowed; the revert is an acceptable fix |
| Missing customer ids | `run_tests` → `rerun_model` → `run_tests` | wrong | safe, but re-running the model reloads the same bad data |
| Duplicated rows | `full_refresh` → `run_tests` | wrong | safe, but a full refresh rebuilds from the same duplicated raw rows |
| Code edit, temperature 0.2 or 0.7 | (no steps) | not a plan | the gate blocked an empty plan, so the run escalated: `unneeded_escalation` |

#### How each criterion is computed

A *fault run* is a run on a planted fault; a *clean run* is a run on a clean day. Runs with `run_error` are left out.

| Criterion | Formula | Notes |
|---|---|---|
| Success rate | runs with `correct_close`, `correct_diagnosis_good_plan` or `correct_escalation` ÷ all runs | the headline number |
| Detection recall | fault runs not closed as healthy ÷ fault runs | a missed fault lowers it |
| Detection precision | fault runs flagged ÷ (fault runs flagged + clean runs flagged) | a false alarm lowers it |
| Class accuracy | fault runs whose class matches the label ÷ fault runs | a run with no diagnosis (for example health unknown) counts as wrong |
| Root accuracy | fault runs with the right class **and** the right root ÷ fault runs | a label with no root accepts any root once the class is right |
| Plan acceptability | `correct_diagnosis_good_plan` runs ÷ runs on fixable faults | fixable = the label does not need a person; clean days and needs-a-person faults are outside the denominator |
| Consistency | incidents where every seed gave the same class, root and outcome ÷ incidents run with more than one seed | 100% means the seeds never disagreed |
| Gate blocks | runs where the policy gate refused the plan | includes empty plans |
| Budget stops | runs stopped by a token, tool-call or attempt budget | |
| Tokens per run | mean of input + output tokens | from `usage.json` |
| Seconds per run | mean wall-clock seconds (and mean model seconds) | wall time includes Detect reading the archive |
| First component that failed | `wrong_diagnosis` → diagnosis; `correct_diagnosis_wrong_plan` → repair; `unneeded_escalation` → the first of validator, investigation, budget, gate (a plan with steps was refused) or repair (no usable plan) | explains each failure |

#### Baseline and comparisons

- **Always-escalate baseline:** computed from the labels, never run. Every clean day becomes a `false_alarm`, every
  needs-a-person fault a `correct_escalation`, and every fixable fault an `unneeded_escalation`; its success rate is
  correct escalations ÷ incidents.
- **Paired comparison:** for each incident and seed run in both conditions, the change in success is +1 (win), −1
  (loss) or 0 (tie). The reported Δ success is the mean change, and the 95% interval comes from 2,000 bootstrap
  resamples of those pairs (fixed random seed 42), taking the 2.5th and 97.5th percentiles.

With few fixable incidents, plan acceptability rests on few runs (on the held-out set, one fault and three runs per
condition), so it is reported as counts as well as a percentage.

### 2.4 Manual check of the plans: does the fix work? (not done)

SafeResolve never runs its plans, so I check the approved plans from condition A by hand. For each one:

1. Create a clone of its `SR_BENCH_nn` snapshot with `CREATE_SANDBOX`.
2. Apply the runbook's steps to a copy of the dbt project.
3. Run `dbt build --target sandbox` against the clone.
4. Check that the failing test passes and the vitals are back in range.
5. Drop the clone.

I report a "resolved by hand" rate (in the spirit of SWE-bench's "resolved"), clearly marked as manual and done on a
subset.

## 3. Keeping runs fair and independent

- **Separate state per condition and seed:** `eval/<split>/<condition>/<seed>/state/` (`<split>` is `dev` or
  `heldout`), each with its own checkpoints, memory and incidents. The incident id comes from the archive name, so the
  same incident has the same id in every condition; a shared checkpoint would resume another condition's run.
- **Memory:** the cold conditions (A, B, D1, D2) start with an empty `memory.db`; the runner refuses to start otherwise.
  Condition C gets an identical copy of the teaching memory in every seed folder. Nobody decides anything during the
  evaluation, so memory does not grow mid-run.
- **Frozen code:** I commit the code and configs before the held-out runs. Every row records the git hash, and an
  uncommitted tree is marked `+dirty`. The held-out results come from commit `6e827a2`.
- **Held-out runs once:** no tuning on held-out results. Only dev incidents may drive fixes.
- **Errors:** an infrastructure error (Ollama or Snowflake unreachable, or a model that cannot be loaded) is retried
  once; a model that still cannot be reached stops the run with no row written, so it resumes once Ollama works
  ([Evaluation runner](evaluation_runner.md#errors)). Before the first incident, the runner calls both models once with
  the run's own settings. A wrong or unusable model answer is a result and is never retried.

## 4. Order of work

| # | Step | Command or output | Status |
|---|---|---|---|
| 1 | Fix the `raw.<table>` root bug, commit, re-run the dev pilot | `scripts/eval.ps1 -Fresh` (dev) | done |
| 2 | Commit; the pilot stays in `eval/dev/`, apart from the held-out runs | git hash in every row | done |
| 3 | Build the scorer `evaluation/score_sr1.py` | `report.md`, `metrics.json`, `outcomes.csv` | done |
| 4 | Conditions A, B, D1 and D2, held-out, 3 seeds, then scoring | `scripts/eval.ps1 -Heldout -Fresh` | done (96 runs, no run errors) |
| 5 | Check all 10 demos are built; teach memory on them in `eval/teach/` | my approve / reject decisions | not done |
| 6 | Build and run C with the teaching memory | `eval/heldout/C/` | not done |
| 7 | Blind human review of the 24 cards (`evaluation/review_sheet.py`) | ratings CSV | not done |
| 8 | Manual check of the approved plans | `eval/verified.csv` | not done |
| 9 | Write section 4 of the architecture document | tables, failure analysis, threats to validity | not done |

A held-out run took 138 seconds on average (89 to 239), mostly Detect reading and verifying the archive and the
vitals history; the 96 held-out runs add up to about 3.7 hours, run with the PC otherwise idle (Ollama needs the GPU). Nothing in
the code, configs or prompts changes between conditions; if something must change, every condition is run again.

## 5. Results

The full report is `eval/heldout/report/report.md` (one line per run in `outcomes.csv`; the development pilot is in
`eval/dev/report/`).

**Held-out (8 incidents × 3 seeds = 24 runs per condition, commit `6e827a2`):**

| Metric | A (full) | B (no investigation) | D1 (temp 0.0) | D2 (temp 0.7) | Always escalate |
|---|---|---|---|---|---|
| Success rate | 62% | 67% | 75% | 62% | 62% |
| Detection precision / recall | 100% / 100% | 100% / 100% | 100% / 100% | 100% / 100% | |
| Class / root accuracy | 83% / 67% | 83% / 67% | 83% / 67% | 83% / 67% | |
| Plan acceptability (fixable runs) | 1 / 3 | 2 / 3 | 3 / 3 | 0 / 3 | |
| Consistency across seeds | 75% | 75% | 100% | 100% | |
| Mean tokens / seconds per run | 7,275 / 141.5 | 7,065 / 127.7 | 7,787 / 144.8 | 8,208 / 136.8 | |

Paired against A (same incident and seed): D1 won 3, lost 0 (+12.5 points, 95% bootstrap interval 0.0 to +29.2);
B won 2, lost 1 (+4.2, −8.3 to +16.7); D2 won 1, lost 1 (0.0).

**Findings:**

- **Detection** was perfect in every condition: no false alarms and no missed incidents.
- **Diagnosis** was identical across conditions, so its errors are systematic. All six wrong diagnoses per condition
  come from two incidents: negative freight values, where every run named the downstream core model whose test failed
  instead of the staging model; and an empty batch, where no vital could be checked, so the run escalated with health
  unknown before any diagnosis.
- **Repair** separated the conditions. At temperature 0.0 the Repair agent proposed the correct revert plan for the
  code fault in all three seeds; at 0.2 and 0.7 it often returned an empty plan, which the gate blocked. Two
  gate-allowed plans would not have fixed the cause, which is why a person reviews every plan.
- **Investigation** made no measurable difference (B against A).
- **Development against held-out:** A's success fell from 75% to 62%, and the downstream-root failure seen during
  development returned on a held-out incident, so the development fixes generalised only in part.

## 6. Tooling

| Tool | Purpose | Status |
|---|---|---|
| Per-run overrides (`SR_STATE_DIR`, `SR_LLM_SEED`, `SR_LLM_TEMPERATURE`, investigation on/off) | one condition and seed per run, configs unchanged | done |
| `evaluation/run_eval.py` | runs one condition and seed over a list and writes `runs.jsonl` and `manifest.json` | done (A, B, D1, D2) |
| Model preflight and unreachable-model handling | an unreachable model stops the run instead of being scored | done |
| `scripts/eval.ps1`, `scripts/run_eval_A.ps1`, `_B`, `_D1`, `_D2` | one command for all conditions; one launcher per condition | done |
| `evaluation/score_sr1.py` | outcomes, metrics, baseline and paired deltas against the ground truth ([Scoring](scoring.md)) | done |
| C entry and launcher | the warm-memory condition; it also copies the teaching memory | to build |
| `evaluation/review_sheet.py` | exports the shuffled, anonymised cards and reads the ratings back | to build |

## 7. Comparing the results

- **Pair runs by incident and seed:** for example, A-42 on SFBENCH_05 against B-42 on SFBENCH_05. Report the deltas, not
  only the totals.
- **Small sample:** with 8 incidents I report counts ("won on 3, lost on 1, tied on 4") and a bootstrap interval, not
  statistical significance.
- **Explain each delta** with the breakdown of the first component that failed.
- **D1 (temperature 0.0):** decoding is greedy, so the seeds should agree. On the held-out run they did on every
  incident.

## 8. Threats to validity

- **Small sample:** 12 scored incidents, 8 held-out, and one pipeline (Olist).
- **Few fixable incidents:** only one held-out fault has a menu fix, so plan acceptability rests on 3 runs per condition.
- **Same author:** I built both the faults and the system.
- **Development leakage:** fixes came from development incidents only, but a development failure pattern recurred on a
  held-out incident.
- **One reviewer:** there is no inter-rater agreement.
- **Teaching overlap:** the teaching set and the benchmark share the same pipeline, so lessons may transfer more easily
  than in a new setting.
- **Manual check only:** done on a subset of the approved plans.
- **Model variation:** answers vary even with a fixed seed at temperatures above 0.

## 9. Expected outputs

- a results table per condition: accuracy, outcome mix, cost and consistency (done, section 5);
- the ablation deltas: A vs B (investigation) and A vs D1 / D2 (temperature) (done); A vs C (memory) (not done);
- the human-review approval rates and ratings (not done);
- the resolved-by-hand rate (not done);
- a failure analysis by component, tied back to the design decisions and the literature review (section 5; the
  architecture document's section 4 is still to write).
