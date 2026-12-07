# SafeResolve, explained from scratch

## 1. Problem statement

Companies move data through **pipelines**: chains of steps that load raw files, clean them and build the reports
people rely on (sales, revenue). These pipelines break all the time. A file arrives late or with an extra column,
someone changes a formula, bad rows slip in, or the warehouse has a hiccup.

When that happens, an engineer has to work out three things by hand: *what broke, why, and how to fix it safely*.
That is slow, and a wrong fix can damage good data. Some failures are **silent**: nothing crashes, but a number such
as daily revenue is quietly wrong.

## 2. Project objective

Build and evaluate an **AI assistant that handles pipeline incidents safely**. It should:

- **detect** a broken or suspicious run;
- **diagnose** it: what kind of fault, where it started, and why;
- **propose** a fix, chosen only from a safe menu of actions;
- **hand the decision to a person**, who approves or rejects. It never changes production itself;
- **learn** from approved fixes, so similar incidents later are handled better.

All of this runs on **small, free, local AI models**. The research question is how far careful engineering
(guardrails, checks, memory) can make small models reliable.

## 3. Project structure

```
Saferesolve_1/
├── saferesolve/   the system: detect, context, agents, policy gate, memory, card
├── host/          the test pipeline (Olist e-commerce data, dbt) and the fault injector
├── config/        all settings as YAML (no secrets)
├── evaluation/    the evaluation runner, the scorer and the incident lists
├── scripts/       one-command launchers (run, test, evaluate)
├── tests/         unit, smoke (one per component) and integration tests
├── docs/          architecture, guardrails, evaluation plan, literature review
└── docker-compose.yml   everything runs in Docker
```

## 4. Configs (the main dials)

| File | Controls |
|---|---|
| `harness.yml` | main model, temperature, seed, context size, **budgets** (tokens, tool calls, attempts) |
| `sr1.yml` | repair model and the investigation step |
| `action_catalogue.yml` / `actions.yml` | the **fix menu**: the only actions the AI may propose |
| `policy.yml` | policy gate rules |
| `context.yml` | what each agent is shown, and how much |
| `vitals.yml` | when a business number counts as abnormal |
| `playbook.yml`, `fix_knowledge.yml` | known error patterns and fix facts |

Secrets (key passphrases) live only in `.env`, never in code or config.

## 5. Architecture

```
Pipeline run (Snowflake) ──► sealed archive (every file fingerprinted)
        │
        ▼
 DETECT ─► CONTEXT ─► DIAGNOSIS AGENT ─► VALIDATOR ─► INVESTIGATION ─► REPAIR AGENT ─► POLICY GATE ─► CARD
 (code)    (code)     (Qwen3 8B)         (code)       (checks on a     (Qwen2.5-Coder   (code)         + runbook
                                                       data copy)       7B)                              │
                                                                                                         ▼
                                                              PERSON approves / rejects ──► LESSON MEMORY
```

- **LangGraph** runs the steps and saves progress after each one, so a crash resumes where it stopped.
- **Two local models** on Ollama: Qwen3 8B diagnoses, and Qwen2.5-Coder 7B investigates, plans and writes the steps.
- Each step that can be done by plain code is done by code. The AI does only what needs judgement.

## 6. Key features

**Guardrails (safety at every stage)**

- **Tamper check:** every archived file is hashed. If anything changed, the run is not trusted.
- **Leak guard:** hints that would give away the answer, and secrets, are removed before the AI sees anything.
- **Read-only tools:** the AI can look but never write.
- **Validator:** the diagnosis must cite real evidence and name a real part of the pipeline. A CODE fault needs actual
  changed code.
- **SQL guard:** investigation queries are SELECT-only, and only on a throw-away copy of the data.
- **Policy gate:** the plan must come from the fix menu, fit the fault type, contain no raw SQL and never touch
  production.
- **Budgets:** caps on tokens (10,000 for repair), tool calls and attempts, so the AI can't loop forever.
- **A person decides:** SafeResolve never applies a fix.

**Memory**

- Every **approved** fix becomes a short, general **lesson**: for example, "unique test failed on a staging model;
  reverting the changed key fixed it."
- On a *similar* later incident (same fault type, same layer, similar text), both agents are shown the lesson as
  context.
- The **latest decision wins:** rejecting a fix that was approved earlier revokes its lesson.

**Tools the agents use:** list and read evidence, check known patterns, search past incidents, describe a table or
model, search offline dbt and Snowflake docs, and list the fix menu.

## 7. How it works (one incident, start to finish)

1. The nightly pipeline fails, for example because a file arrived with an unexpected `discount` column.
2. **Detect** reads the sealed archive, verifies it and finds the root: the loader refused the file. It opens an
   incident with evidence.
3. **Context** builds a clean, budgeted briefing.
4. The **Diagnosis agent** answers: *SOURCE fault in `raw.olist_order_items`: an undeclared column.*
5. The **Validator** checks the answer against the facts.
6. The **Investigation** proves the cause, either from the code change or with read-only checks on a copy of the data.
7. The **Repair agent** proposes a plan from the menu, and the **Policy gate** checks it.
8. A **card and runbook** explain the problem, the evidence and the step-by-step fix.
9. A person runs `approve` or `reject` with a reason. An approval becomes a lesson.

**Testing it:** I plant known faults (the "fault injector") into a realistic e-commerce pipeline. That gives 12 scored
benchmark incidents and 10 teaching incidents, with the answers hidden from the system.

## 8. Cost analysis

| Item | Cost |
|---|---|
| AI models | **$0**: local Qwen models on my own GPU (RTX 5060, 8 GB); no API fees, and no data leaves the machine |
| Tokens per incident | about 10–15k, measured and capped; it costs time, not money |
| Snowflake per incident | an extra-small warehouse for about 2–3 min (mostly reading archives); copies of the data are free at creation (zero-copy). **Roughly 0.05 credits, about $0.10–0.15** (estimate) |
| Time per incident | about 3 min, compared with typical manual triage of 30–60 min |
| Full evaluation (about 120 runs) | about 6 credits, **about $12–18**, and about 6 hours of machine time (estimate) |

The trade-off: small local models are cheap and private, but weaker. The guardrails and checks are what make them
usable.

## 9. Evaluation (how I prove it works)

- **Ablation:** the same 8 incidents × 3 seeds under conditions A (full system), B (no investigation), C (with
  memory), and D1/D2 (temperature 0.0 or 0.7). Each comparison shows what one part adds.
- **Ground-truth scoring:** right fault type, right location, acceptable plan, correct escalation
  ([Scoring](scoring.md)).
- **Blind human review** of the cards, and a **manual check** that the approved fixes really work, on a copy of the
  data.

The full plan is in [Evaluation plan](evaluation_plan.md).

## 10. Conclusion

SafeResolve shows that small, free, local models can take a data incident from detection to a reviewed fix proposal,
*safely*, when code does the checking and a person makes the decision. The main ideas:

1. let **code do everything it can**, and the AI only what needs judgement;
2. put a **guardrail at every stage**;
3. **never act alone**: the system proposes, a person decides;
4. **learn from approvals**, so the next similar incident goes better.

**Limits:** a small benchmark, one pipeline, one reviewer, and fixes checked by hand rather than run automatically.

**Future work:** automatic fix testing in a sandbox, stronger models, and richer memory.
