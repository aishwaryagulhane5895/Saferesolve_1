"""Shared helpers for the smoke and integration suites: the local run archives, scripted models in place of Ollama,
and an isolated state folder. Nothing here connects to Ollama or Snowflake or reads the hidden ground truth."""
from dataclasses import replace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ARCHIVES = ROOT / "data" / "sf_bench" / "archive"
STG = "model.olist_dbt.stg_olist__order_payments"          # SFBENCH_53: payment_key lost payment_sequential

# Scripted answers for SFBENCH_53 (a CODE fault), in the JSON protocol the agents use.
DIAGNOSIS = {"final": {"fault_class": "CODE", "root_node": STG,
                       "cause": "payment_key no longer includes payment_sequential, so split payments share a key "
                                "and the unique test on payment_key fails.",
                       "cited_evidence": ["E1"]}}
LOOK = {"tool": "describe_table", "args": {}}               # the Repair agent looks before it plans
PLAN = {"final": {"english_plan": ["Revert stg_olist__order_payments to the reviewed SQL.",
                                   "Run the tests of the model."],
                  "verification_plan": ["unique_stg_olist__order_payments_payment_key passes"],
                  "steps": [{"bullet": 1, "action": "revert_model_sql", "params": {"model": STG},
                             "purpose": "restore the reviewed payment_key"},
                            {"bullet": 2, "action": "run_tests", "params": {"select": STG},
                             "purpose": "confirm the unique test passes"}],
                  "cited": ["E1"]}}
STEPS = {"steps": [{"step": "Revert stg_olist__order_payments to the reviewed version of payment_key.",
                    "why": "E1: the unique test on payment_key fails.", "confirm": "The diff shows the reviewed SQL."},
                   {"step": "Run dbt build for stg_olist__order_payments and its tests.",
                    "why": "Downstream models read payment_key.", "confirm": "Every selected test passes."}]}


def archive(prefix: str) -> str:
    """The newest local archive whose name starts with prefix; the test is skipped when there is none."""
    names = sorted(p.name for p in ARCHIVES.glob(prefix + "__*") if p.is_dir()) if ARCHIVES.is_dir() else []
    if not names:
        pytest.skip(f"no local archive for {prefix} in {ARCHIVES}")
    return names[-1]


def isolate(mp, state_dir) -> None:
    """STATE_DIR in a temporary folder and no sandbox key, so nothing reaches state/ or a Snowflake clone."""
    import saferesolve.config as config
    mp.setattr(config, "STATE_DIR", Path(state_dir))
    for key in ("SR_SANDBOX_KEY_PATH", "SR_SANDBOX_CONNECTION"):
        mp.delenv(key, raising=False)


def script_models(mp, diagnosis_answers, repair_answers):
    """build_models returns ScriptedModel clients (same settings as harness.yml); returns (main, repair) models."""
    import saferesolve.agent.models as models
    from saferesolve.agent.llm import ScriptedModel
    main_m, rep_m = ScriptedModel(diagnosis_answers), ScriptedModel(repair_answers)

    def fake_build(harness, cfg):
        main = models.ModelSettings.from_config(harness)
        return {"main": (main_m, main), "repair": (rep_m, models.repair_settings(main, cfg))}
    mp.setattr(models, "build_models", fake_build)
    return main_m, rep_m


def repair_budget(mp, tokens: int) -> None:
    """A scripted model reports no token counts, so prompts are estimated and run larger than Ollama's counts."""
    import saferesolve.guardrails as guardrails
    real = guardrails.Budgets.from_config.__func__
    mp.setattr(guardrails.Budgets, "from_config",
               classmethod(lambda cls, cfg: replace(real(cls, cfg), repair_tokens=tokens)))


def build(state_dir):
    """The SafeResolve_1 graph on the local archives: (graph, services)."""
    from saferesolve.build_sr1 import build_graph_sr1
    return build_graph_sr1("local", root=ARCHIVES, incident_root=Path(state_dir) / "incidents")


def run(name: str, state_dir):
    """Run one incident through the graph: (incident_id, final state, services)."""
    from saferesolve.detect.health import incident_id
    from saferesolve.graph import run_incident
    inc = incident_id(name)
    graph, services = build(state_dir)
    return inc, run_incident(graph, inc, {"archive": name}), services
