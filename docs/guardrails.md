# Guardrails

The guardrails implemented in SafeResolve (Saferesolve_1), stage by stage. A small local model can be wrong, so I do
not rely on it anywhere: every model output is checked by code, every database access is read-only or confined to a
throw-away clone, and a person makes the final decision. Each guardrail below names the code that enforces it and what
happens when it trips. Overview: section 3.14 of [SafeResolve_architecture.md](SafeResolve_architecture.md).

<img src="images/guardrails.svg" alt="Guardrails" width="560">

## Summary

| # | Stage | Guardrail | On failure |
| --- | --- | --- | --- |
| 1 | Access | read-only user for incidents; clones only through two procedures | operation refused |
| 2 | Detect | SHA-256 of every archived file; validated names and paths | run stops, incident escalates (UNKNOWN) |
| 3 | Evidence | scrub paths and fault ids; mask customer, seller and order ids | text replaced |
| 4 | Context | leak guard, token caps, required sections, final check | item dropped / escalate / run stops |
| 5 | Model calls | fit, cut-off, single-JSON, retry once, schema-constrained answers | call fails, incident escalates |
| 6 | Tools | read-only tools only, at most 6 calls, results capped and labelled untrusted | tool refused |
| 7 | Diagnosis | consistency send-back, validator | answer corrected once / escalate |
| 8 | Investigation | SQL guard, clone-only, row cap, timeout, code-judged rules | check rejected, never run |
| 9 | Repair | fix menu in the answer schema, gate dry-run, token budget | one revision / escalate |
| 10 | Policy gate | plan and step rules, action-module tiers and prechecks | plan blocked, incident escalates |
| 11 | Runbook | command allow-list, no data-changing SQL, leak guard | step or command dropped |
| 12 | Decision | a person decides, with a reason; latest decision wins | command refused |
| 13 | Secrets | passphrases only in `.env` and the process; keys mounted read-only | — |
| 14 | Evaluation | ground truth masked from the run, git-ignored, tested | test fails |

## 1. Access and isolation

- **Read-only incident access.** Detect, schema lookups and gate prechecks connect as `SR_READ_USER`
  (`SR_READ_ROLE`), which can only read the run archive and the `SR_BENCH_nn` snapshots (`saferesolve/snowflake.py`).
- **Clones only through procedures.** The investigation's sandbox user can only call `CREATE_SANDBOX` /
  `DROP_SANDBOX`; the source must match `SR_PROD|SR_BENCH_nn` and the clone name `SR_SBX_*` before any SQL is sent
  (`SOURCE_OK`, `SANDBOX_OK`). Every create and drop is recorded in `SANDBOX_REGISTRY`.
- **Clones are always dropped.** The investigation drops its clone in a `finally` block; clones a crashed run left
  open are dropped at the next start (`build_sr1.py`).
- **Traceable sessions.** Key-pair authentication, a `QUERY_TAG`, login and network timeouts, UTC.
- **No automatic fixes.** There is no repair sandbox and no step that applies a plan: plans are only proposed.

## 2. Detect: trusted input

- **Integrity.** Every file of a run is checked against its SHA-256 in `ARTIFACT_INDEX`; a changed, missing or
  unexpected file makes the run unverified and Detect stops there (`detect/archive.py`, `detect/service.py`). The
  incident escalates as UNKNOWN; no evidence is built from an untrusted run.
- **Safe names and paths.** Archive names and file paths come from table rows, so they are validated (no quotes, no
  `..`, no absolute paths) before they are used in a `GET` (`detect/snowflake_runs.py` `safe_name`, `safe_rel`).
- **Local copies kept apart.** A verified run is copied to `state/archives/`; an unverified one only to
  `state/archives/_unverified/`. Copies are read-only and never overwritten.

## 3. Evidence: scrubbing and masking

- **Scrub** (`detect/scrub.py`): Windows paths, fault-injector folders and fault ids (`FC-…`, `EX-…`, `DM-…`,
  `FAULT_…`) are removed from every evidence text, so nothing the model reads names the planted fault.
- **Mask** (`detect/evidence.py`): customer, seller and order ids and zip codes in sampled rows are hashed; row samples
  are capped.

## 4. Context: what an agent may see

`saferesolve/context/builder.py`, `context/guard.py`, `config/context.yml`.

- **Leak guard.** Any context item containing a fault id or injector folder, a fault-overlay name, an evaluator-only
  path (`ground_truth`, `labels_to_fill`, the benchmark fault folder), a held-out answer field (`expected_class`,
  `true_cause`, …) or a credential (private key block, `…PASSPHRASE=`, `password=`, `.p8` file) is dropped whole and
  recorded.
- **Final check.** The fully rendered prompt is checked again; a hit raises `ContextLeak` and the run stops, so a leak
  can never reach a model silently.
- **Budgets.** Per-section and total token caps; citable evidence is never cut (left out whole and listed).
- **Required sections.** If a required section is missing the agent is not called (`InsufficientContext`) and the
  incident escalates.
- **Freshness and consistency.** Items older than the run by more than `max_age_days`, or a root node, code fact or
  diagnosis that is not in the run's manifest, are flagged.

## 5. Model calls

`saferesolve/agent/llm.py` `run_call`, used by every agent.

- **Fit.** Estimated prompt plus answer length must fit the context window, else `ContextOverflow` (never cut silently).
- **Cut-off answers.** An answer that stopped on length is rejected (`TruncatedAnswer`).
- **One JSON object.** The answer must parse as one JSON object; one corrective retry, then `InvalidAnswer`.
- **Repetition loops.** A looping answer is retried once with a repetition penalty and another seed, then fails.
- **Constrained output.** Answers that feed decisions use a JSON schema (e.g. the Repair agent may only name enabled
  menu actions; the investigation must give `where`, `why` and a rule).
- **Timeouts.** 120 s per call (`config/harness.yml`). Any model failure escalates the incident.
- **Unreachable model recorded.** A call that never reached the model (Ollama down, out of GPU memory, timeout) is
  recorded in `usage.json` (`failures`), and the diagnosis keeps `model failed: …` as its reason, so an evaluation
  treats it as an infrastructure error, not as a wrong answer.

## 6. Tools

`saferesolve/agent/tools.py` `ToolGateway`.

- Agents get **read-only tools only** (read evidence, playbook hint, past incidents and resolutions, fix knowledge,
  dbt docs, describe node or table).
- **At most 6 calls** per agent run (`budgets.tool_calls_per_agent_run`); after that the agent must answer.
- Every result is **capped** (2,000 characters) and labelled `untrusted data`, so tool output is never treated as an
  instruction.

## 7. Diagnosis

- **Consistency send-back** (`agent/diagnosis_agent.py`): if the answer contradicts a code-checked fact (CODE with no
  changed model, a root that is not a node of the run, a CODE root that is not a changed model feeding the incident),
  it is sent back once with the fact. Citations of context items (not evidence) are dropped.
- **Validator** (`agent/validate.py`): a specific known fault class, a one-sentence cause, at least one cited evidence
  id and all cited ids existing, a root that is a node of the run, a CODE fault with a changed model as root, and
  enough agreeing samples. Any failure escalates the incident with the reason.

## 8. Investigation

`saferesolve/agent/investigate.py`, `agent/sqlguard.py`.

- **SQL guard.** A model-written check runs only if it is one `SELECT`, has no write, DDL, session, stage, procedure or
  metadata keyword, reads only the incident's allowed tables, and is rewritten to the clone database; a row cap
  (`LIMIT`) is added. Anything else is rejected and never runs.
- **Clone only.** Checks run as the sandbox user in `SR_SBX_<incident>_9` with a statement timeout (60 s). Views are
  recreated in the clone from the run's compiled SQL only if every database reference can be rewritten to the clone.
- **Judged by code.** The model's rule (`column`, `op`, `value`) is evaluated by code on the result; the model never
  says whether its own cause is confirmed. Results are masked and capped.
- **Outcome.** A cause refuted by checks that ran escalates the incident; checks that could not run do not block.

## 9. Repair agent

`saferesolve/agent/repair_agent.py`.

- **Fix menu only.** The answer schema allows only the actions enabled for the fault class; the agent cannot invent a
  command.
- **Gate dry-run.** The plan is checked by the same policy gate before it leaves the agent; a blocked plan gets one
  revision with the gate's reasons.
- **Token budget.** All repair calls share `budgets.repair_tokens` (10,000). Over it, `BudgetExceeded` stops the agent
  (no further calls are sent), the incident escalates and `budget.json` records the numbers (`guardrails.py`,
  `agent/llm.py` `Usage`).
- **Attempts.** At most `budgets.repair_attempts` (2) planning attempts per incident.

## 10. Policy gate

`saferesolve/repair/policy.py`, `repair/actions/gate.py`, `config/policy.yml`.

- **Plan:** 1 to 8 steps; at least one real fix step; ends with a read-only check; every English step maps to a menu
  action; not the same change as an attempt that already failed.
- **Each step:** the action is in the catalogue, enabled and allowed for the fault class; parameters are known,
  required ones present and well-typed; no SQL or shell text (`; ' " -- /*`, `drop`, `delete`, `update`, …); never
  names production (`SR_PROD`); a renamed column exists in the parents; a reverted model really changed, in its own SQL (a model changed only through a macro it uses cannot be fixed by
  `revert_model_sql`: a person restores the macro); the post-check
  is the catalogue's own.
- **Action modules:** T4 actions are for a person only (never a step); at most one T3 data change per plan; each
  module's precheck runs read-only on the incident snapshot (e.g. `dedupe_batch` counts the duplicates and blocks if
  there are none).
- **Bound to the plan.** The decision carries the plan's `repair_hash`, so it can never be reused for another plan.
- Any reason blocks the plan and the incident escalates with the reasons.

## 11. Runbook and reviewer steps

`saferesolve/agent/reviewer.py`.

- **Command allow-list.** Only `dbt build|run|test|compile|ls|list|show`, `git diff|show|log` and
  `python -m saferesolve approve|reject` survive; any other command is removed.
- **No data changes.** A step that tells a person to change data with SQL (`insert`, `update`, `delete`, `merge`,
  `drop`, `truncate`) is dropped.
- **Leak guard** on every step; 2 to 8 steps, capped in length.
- **Fallback.** If the model fails or gives nothing usable, a fixed template for the fault class is used. Nothing in
  the runbook is executed by SafeResolve.

## 12. Human decision

`saferesolve/decide.py`, `memory/writer.py`.

- **A person decides.** Every plan waits for `approve` or `reject`; nothing is applied automatically.
- **Reason and approver required.** A reason of at least 10 characters and an approver's name; approval only for a card
  awaiting a person with a proposed plan, and only for the plan on the card (`repair_hash`).
- **Latest decision wins.** Deciding again revokes what the earlier, opposite decision wrote to memory (kept, never
  shown to the agents); the card keeps the last 10 decisions.
- **Memory is gated.** Only decisions write memory; lessons come only from approved runs; an incident never reads its
  own memory.

## 13. Secrets

- Passphrases live only in `.env` (git-ignored) and the PowerShell process; `scripts/load_env.ps1` loads them and
  clears them at the end.
- Docker Compose reads `compose.env` (no secrets), never `.env`; passphrases reach the container by name only.
- Key files stay outside the project and are mounted read-only at `/keys`.

## 14. Evaluation integrity

- `.ground_truth/` (planted faults, which incident has which, labels) is git-ignored and masked by an empty tmpfs in the
  container that resolves incidents; only the incident builder sees it.
- Incident names are neutral (`SFBENCH_nn`); fault ids are scrubbed and blocked by the leak guard.
- `tests/test_ground_truth_hidden.py` fails if run code refers to the folder or the mask is missing.

## Budgets (enforced)

| Budget | Value | Enforced in |
| --- | --- | --- |
| `tool_calls_per_agent_run` | 6 | tool gateway |
| `evidence_tokens` | 12,000 | evidence bundle |
| `repair_tokens` | 10,000 | `Usage` → `BudgetExceeded` |
| `repair_attempts` | 2 | graph routing |
| context section / total tokens | per agent | context builder (`config/context.yml`) |
| plan steps | 1–8 | policy gate (`config/policy.yml`) |
| model call timeout | 120 s | model client |
| investigation statement timeout, row cap | 60 s, 50 rows | investigation (`config/sr1.yml`) |

`config/harness.yml` also lists `agent_seconds`, `incident_minutes`, `credits_per_incident`, `repair_max_steps` and
`diagnosis_samples`; these are not enforced by the current code and are not counted as guardrails here.
