# Design decisions: how I arrived at this architecture

The goal: resolve data-pipeline incidents reliably and cheaply with a small local model (Qwen3 8B) instead of a
large hosted one, with memory that makes it better over time. Every decision below follows from that goal and ends in
a part of the implemented architecture ([SafeResolve_architecture.md](SafeResolve_architecture.md)).

## The path

1. **Harness first.** I started with a heavy layered design; I kept its safety layers and dropped the rest.
2. **One agent, no memory.** Simple, but a small model then solves every incident from scratch and never gets
   cheaper, which defeats the goal.
3. **Two agents with memory.** Separating diagnosis from repair keeps each prompt small and stops past fixes from
   anchoring the diagnosis; memory lets later incidents benefit from earlier ones.
4. **Proof before planning, a person before any change.** Live runs showed where a small model needs evidence from
   the data itself, so I added an investigation step; plans are proposed for a person to approve; memory is built
   from those decisions; and the project runs on its own.

## Decisions

| Decision | Why | Leads to |
| --- | --- | --- |
| Small open models, local on Ollama | no per-token cost, no data leaves the machine, reproducible | **Models**: Qwen3 8B (diagnosis), Qwen2.5-Coder 7B (investigation, repair, runbook; the 14B did not fit 8 GB) |
| The model proposes, code decides | a small model can be confidently wrong | **Validator, policy gate, runbook filter** |
| Two agents, not one | each gets its own small context; past fixes cannot anchor the diagnosis | **Diagnosis agent** and **Repair agent** |
| Build every prompt in code | small models need short, relevant, safe prompts; same input, same prompt | **Context builder** with leak guard and token budgets |
| JSON protocol, one call path | native tool calling is unreliable on small local models | **Six-step model call** (`agent/llm.py`) |
| Verify the archive before reading it | evidence must be trustworthy | **Detect**: read-only user, SHA-256 per file |
| Test the cause on real data | a validated diagnosis is still an opinion; SFBENCH_53 showed checks must reach views and code faults need no query | **Investigation** on a throw-away clone, confirmed by code |
| Fix menu only, no model-written SQL | invented commands are the biggest risk | **Repair agent** constrained to menu actions; **action modules** add prechecks |
| Plans are proposed, a person applies them | the safest way to act on a small model's plan, and a person owns every change to the pipeline | **Card + runbook.md**: a person approves or rejects |
| Memory from human decisions | reusing only identical incidents helps too rarely; lessons from approvals help on similar ones | **Shared lesson memory** for similar incidents; latest decision wins |
| Bound the cost in code | a model loop must not decide when to stop | **Token budget** (10k on repair), tool-call and attempt limits |
| Resume, don't restart | an incident takes minutes | **LangGraph** flow with checkpoints |
| Known faults, hidden answers | real incidents are rare and their causes uncertain | **Fault injection** with `.ground_truth/` masked from the run |
| Standalone, one package | easier to run, explain and evaluate | `saferesolve/` package in Docker; unused code in `deleted/` |

## The result

A run detects and verifies the incident, builds a guarded context, diagnoses with Qwen3 8B, validates the diagnosis,
proves the cause on the data, plans a menu-only fix with Qwen2.5-Coder, passes it through the policy gate, and hands a
card and runbook to a person, whose approval becomes a lesson for the next similar incident.

**Trade-offs I accepted:** fixes are proposed, not automatically verified; one pipeline and a small benchmark;
one reviewer; some variation between runs.

More: [guardrails.md](guardrails.md) · [fault_injection.md](fault_injection.md) ·
[development_notes.md](development_notes.md) (dated change history)
