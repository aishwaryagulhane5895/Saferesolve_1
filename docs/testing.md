# Testing

I test SafeResolve at three levels, each in its own folder. Every suite runs in Docker in the `sr1` container,
where the ground truth is masked. Only the live checks need Ollama or Snowflake.

| Suite | Folder | What it checks | Needs | Time |
| --- | --- | --- | --- | --- |
| Unit | `tests/*.py`, `tests/actions/` | single functions and rules: guardrails, investigation, policy gate rules, memory, decisions, root resolution, the scorer (made-up labels), ground truth hidden | nothing | ~3 s |
| Smoke | `tests/smoke/` | one quick check per component, on the real Detect output of the local SFBENCH_53 archive | the local archives | ~7 s |
| Integration | `tests/integration/` | the whole LangGraph run, offline, plus the escalation paths, every local archive, and an unreachable model stopping an evaluation run | the local archives | ~35 s |
| Live | `tests/integration/test_live.py` | Ollama serves both models, one real model call, Snowflake lists runs (read-only) | Ollama, SR_READ key | ~30 s |

The local archives are the sealed run copies in `data/sf_bench/archive` (SFBENCH_53 to 59). If they are missing,
the tests that need them are skipped, not failed.

## How to run

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run.ps1
```

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test_smoke.ps1
```

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test_smoke.ps1 -Component repair
```

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test_integration.ps1
```

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test_integration.ps1 -Live
```

`run.ps1` runs every suite. Live tests are skipped unless `SR_LIVE=1`; `-Live` sets it and loads the SR_READ
passphrase the same way `run.ps1 -Incident` does. Pytest markers select a suite: `-m unit`, `-m smoke`,
`-m integration`, `-m live`.

## Smoke tests, one per component

Each file matches a section of the [architecture document](SafeResolve_architecture.md). The models are scripted
(`ScriptedModel`), so each check is deterministic and costs no GPU time.

| Component | `-Component` | File | Checks |
| --- | --- | --- | --- |
| 3.4 Detect | `detect` | `test_smoke_01_detect.py` | the archive verifies by SHA-256; a FAIL run is an incident with evidence and the changed model code; a PASS run is not |
| 3.5 Context builder | `context` | `test_smoke_02_context.py` | the diagnosis and repair contexts are `ok`, within the token budget, and free of fault ids and paths |
| 3.6 Diagnosis agent | `diagnosis` | `test_smoke_03_diagnosis_agent.py` | a JSON answer becomes a Diagnosis; an inconsistent answer is sent back once |
| 3.7 Validator | `validator` | `test_smoke_04_validator.py` | a grounded CODE diagnosis is valid; made-up evidence or nodes are rejected |
| 3.8 Investigation | `investigation` | `test_smoke_05_investigation.py` | a CODE fault is confirmed by its diff; the SQL guard allows SELECT on a clone only |
| 3.9 Repair agent | `repair` | `test_smoke_06_repair_agent.py` | the agent researches, plans from the menu and the gate allows the plan; the schema offers only the class's actions |
| 3.10 Policy gate | `policy` | `test_smoke_07_policy_gate.py` | a menu plan is allowed; the wrong class, an unchanged model, a disabled action or an empty plan are blocked |
| 3.11 Card and runbook | `card` | `test_smoke_08_card_runbook.py` | the model writes the reviewer steps; a model failure falls back to the template; data-changing steps are dropped |
| 3.12 Human decision | `decision` | `test_smoke_09_decision.py` | approve records the decision; no real reason or no approver is refused; an escalated card cannot be approved |
| 3.13 Memory | `memory` | `test_smoke_10_memory.py` | a lesson is written and read by a similar incident, never by the same one; fix knowledge loads |
| 3.14 Guardrails | `guardrails` | `test_smoke_11_guardrails.py` | budgets load and the token budget blocks; the scrubber removes fault ids; the ground truth is masked |
| 3.15 Models | `models` | `test_smoke_12_models.py` | one call parses JSON and bills usage; a bad answer is retried once; both models are configured |
| 3.3 Orchestrator | `graph` | `test_smoke_13_graph.py` | the graph compiles with every node and takes a checkpointer |

## Integration tests

| File | Checks |
| --- | --- |
| `test_pipeline_offline.py` | SFBENCH_53 runs through the real graph to `awaiting_human` with a PROPOSED plan (revert_model_sql, run_tests); the CODE fault is confirmed by the diff, with no clone; approving writes a lesson and a later reject revokes it; a wrong root node is stopped by the validator; a small repair token budget escalates and writes `budget.json`; a passing run (SFBENCH_58) opens no incident |
| `test_detect_archives.py` | every local archive verifies; FAIL runs are incidents with evidence, PASS runs are not |
| `test_run_eval.py` | the evaluation runner offline. Condition A: manifest, one row per incident (proposed CODE plan, passing run, unknown incident), and a rerun resumes. Condition B: no investigation runs and the plan is still proposed. D1 and D2: both models get the condition's temperature |
| `test_live.py` | marked `live`: Ollama serves both models, one real call returns JSON, Snowflake lists sealed runs |

## How the offline runs are isolated

`tests/testkit.py` holds the shared helpers:

- `STATE_DIR` goes to a temporary folder, so `state/` and `memory.db` are never touched;
- the sandbox key variables are removed, so the investigation never opens a Snowflake clone;
- `build_models` returns scripted models with the real settings from `harness.yml` and `sr1.yml`;
- the repair token budget is raised in the full-run tests. A scripted model reports no token counts, so its prompts
  are estimated, and the estimates run larger than Ollama's real counts. One test sets a small budget to check the
  escalation.

The scripted answers follow the real protocol: `{"tool": ...}` for a tool call and `{"final": {...}}` for the
answer. The Repair agent calls `describe_table` before it plans, as it does in a real run.
