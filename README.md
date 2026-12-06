# SafeResolve_1: two models and an investigation step

An experimental variant of SafeResolve. **SafeResolve itself is not copied or changed**: it is mounted read-only and
imported as a library; this project only adds the `sr1/` package.

| Step | Model |
| --- | --- |
| Diagnosis, citation and fact checks, everything else | SafeResolve's model (`config/harness.yml`, `qwen3:8b`) |
| **Investigation** (new) and **repair planning** | `config/sr1.yml` `models.repair` (`qwen2.5-coder:7b`) |

## What it does

```text
Diagnosis (qwen3:8b) ──► validated diagnosis
                              │
        Investigation (repair model), attempt 1 only
        1. propose the top 3 causes, each with ONE read-only SQL check and a rule "confirmed if ..."
        2. sqlguard: one SELECT, allowed tables only, rewritten to the clone, LIMIT 50
        3. run each check on a disposable clone SR_SBX_<incident>_9 (sandbox user, 60 s timeout)
        4. code tests the rule on the result → confirmed / not_confirmed / rejected / error
        5. the clone is dropped
                              │
     a cause confirmed ──► repair planning (repair model) with the checks in its context
                           → SafeResolve's own policy gate → sandbox → verifier → card (unchanged)
     none confirmed    ──► escalate; the card lists the three causes, their checks and results
                              │
        every card ends with "Steps for the reviewer" (repair model, checked by code, template fallback)
```

The model only ever proposes. Whether a cause is confirmed is decided by code, from the check's own rule on real data;
a rejected or failed check never confirms anything.

## Steps for the reviewer

Every card (any incident with a diagnosis) ends with numbered English steps a person can follow, each with **what to
do** (which table, model, file and batch day), **why** (the evidence or check behind it) and **how to confirm** it
worked. If a fix was verified in the sandbox, the steps are how to review it before approving; otherwise they are how a
person fixes it. They are written by the repair model from the facts already on the card (diagnosis, plan or why it
could not run, policy gate, sandbox attempts, investigation), and code then:

* keeps 2–8 steps and caps their length;
* drops any step that leaks (fault ids, labels, credentials) or tells a person to change data with SQL;
* uses a fixed template for the fault class (SOURCE, DATA, CODE, SYSTEM, or a generic one) when the model fails or
  leaves fewer than 2 usable steps, so a card is never without steps.

Nothing in these steps is executed. They are also saved as `reviewer_steps.json` and in `card.json`.

## Files

| File | Purpose |
| --- | --- |
| `config/sr1.yml` | repair model, number of causes, clone attempt slot, row cap, timeout |
| `sr1/models.py` | model routing; a client that never sends the "thinking" flag (code models have no thinking mode) |
| `sr1/sqlguard.py` | the SQL guard (pure, tested) |
| `sr1/investigate.py` | queryable tables, the proposal call, running and judging each check, card and context text |
| `sr1/services.py` | `Sr1Services(CoreServices)`: investigation before `plan_repair`; card sections; repair-context provider |
| `sr1/reviewer.py` | the reviewer's steps: prompt, checks by code, template per fault class |
| `sr1/build.py` | the graph with two models (same construction as SafeResolve's `build_core_graph`) |
| `sr1/__main__.py` | `python -m sr1 run-incident SFBENCH_nn` |
| `scripts/run.ps1` | tests, model smoke test, live incident, in Docker |
| `scripts/smoke_models.py` | one call to each model |
| `docker-compose.yml` | SafeResolve's image, both projects mounted, own state folder `state/` |
| `tests/` | 28 offline tests (guard, investigation on a fake clone, services, reviewer steps) |

## Run (PowerShell, in `E:\Aishwarya work\Saferesolve_1`; Docker Desktop and Ollama running)

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run.ps1
```
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run.ps1 -Smoke
```
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run.ps1 -Incident SFBENCH_02
```

Passphrases are read from `..\SafeResolve\.env` by SafeResolve's own loader (or asked for). Incidents, logs and memory
of this variant go to `Saferesolve_1\state\`, apart from SafeResolve's. The card is
`state\incidents\<id>\card.md` (with an "Investigation" section); the checks are in `investigation.json`.

## Safety rules for model-written SQL (sqlguard)

1. Exactly one statement, and it must be a `SELECT` (`WITH … SELECT` allowed). No `;`, comments, writes, DDL,
   session commands, stages (`@`), procedures, `INFORMATION_SCHEMA`, `system$`, `table(…)`, `identifier(…)`.
2. Only the allowed tables: the diagnosed model (or the model a flagged vital is read from), its upstream tables and
   raw sources, from the run's manifest. **Views are never offered**: in a fresh clone they still read production,
   which the sandbox user cannot see.
3. Every table is rewritten to the clone database; a query can never reach production or the snapshot.
4. `LIMIT 50` around every check; 60-second statement timeout; run as the sandbox user.
5. Results are masked like SafeResolve's evidence (customer / seller / order ids hashed), capped and labelled untrusted.

## Limits

* **GPU:** the repair model is `qwen2.5-coder:7b`, which fits the 8 GB RTX 5060. `qwen2.5-coder:14b` needs about
  8.5 GB, ran partly on the CPU and crashed with an Ollama CUDA flash-attention error; switch back in
  `config/sr1.yml` only after updating Ollama or on a larger GPU.
* **Cost:** one extra model call, up to three queries and one extra clone per incident (about 2–5 minutes).
* **Checks can be wrong:** a confirmed rule shows a pattern in the data, not that it is the only cause. The repair
  is still verified by SafeResolve's verifier and approved by a person.
* **SQL forms:** `extract(... from ...)` is refused by the guard (it looks like a table read); the prompt asks for
  `date_part`.
* **Not part of SafeResolve's frozen evaluation.** Use it on dev incidents as a separate experiment.
* Approve or reject with SafeResolve's CLI against this state folder
  (`docker compose run --rm sr1 python -m saferesolve approve INC-...`).
