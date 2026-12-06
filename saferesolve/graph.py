"""The LangGraph incident graph: state, routing, checkpointer and graph construction. The only module that imports
LangGraph.

    detect → build_context → diagnose → validate_diagnosis → plan_repair → policy_gate → sandbox_create → execute
    → verify → sandbox_drop → (failure_report → plan_repair | build_card) → close

- The state holds small values only; large files live in state/incidents/<id>/.
- Routing is done by the after_* functions: pure functions of the state, with no I/O and no model.
- The SQLite checkpointer keeps one thread per incident, so a stopped run resumes at the last finished node.
- Every node is traced (one span each) and calls PhaseServices.
"""
from typing import Optional, TypedDict
import sqlite3
from pathlib import Path
from langgraph.checkpoint.sqlite import SqliteSaver
from functools import partial
from langgraph.graph import END, START, StateGraph
from saferesolve.store import TraceWriter
from saferesolve.services import NODE_NAMES, PhaseServices


class IncidentState(TypedDict, total=False):
    incident_id: str
    archive: str
    snapshot: str                 # Snowflake database holding the incident state (SR_BENCH_nn / SR_PROD)
    health: str                   # HEALTHY | UNHEALTHY | UNKNOWN
    signature_id: str
    root_node: Optional[str]
    evidence_hash: str
    path: str                     # adapt (escalate is shown on the card)
    memory_used: list             # memory ids shown to the agents
    diagnosis: dict               # Diagnosis.to_dict()
    repair: dict                  # RepairPlan.to_dict()
    policy: dict                  # PolicyDecision.to_dict()
    attempt: int                  # 1..repair_attempts
    trial: dict                   # current TrialResult.to_dict()
    trials: list                  # all attempts, for the card
    verdict: str                  # PROPOSED | VERIFIED | REJECTED | INCONCLUSIVE
    failure: dict                 # last FailureReport (fed to the next repair)
    status: str                   # running | awaiting_human | escalated | closed_healthy
    reason: str                   # escalation reason / outcome text
    card_path: str


def after_detect(s: dict) -> str:
    h = s.get("health")
    if h == "HEALTHY":
        return "close"
    if h == "UNHEALTHY":
        return "build_context"
    return "escalate"                         # UNKNOWN: archive not verified or unreadable


def after_validate(s: dict) -> str:
    return "plan_repair" if (s.get("diagnosis") or {}).get("valid") else "escalate"


def after_failure(s: dict) -> str:
    """Plan again when the diagnosis is valid; otherwise diagnose first."""
    return "plan_repair" if (s.get("diagnosis") or {}).get("valid") else "diagnose"


def after_policy(s: dict) -> str:
    return "sandbox_create" if (s.get("policy") or {}).get("allowed") else "escalate"


def after_drop(s: dict, max_attempts: int) -> str:
    if s.get("verdict") in ("VERIFIED", "PROPOSED"):    # PROPOSED: a person reviews the plan
        return "build_card"
    # An attempt that already escalated goes to the card, not to a retry.
    if s.get("status") == "escalated":
        return "escalate"
    if s.get("attempt", 1) < max_attempts:
        return "failure_report"
    return "escalate"


def open_checkpointer(db_path) -> SqliteSaver:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db_path), check_same_thread=False)
    return SqliteSaver(con)


def _progress(name, out, seconds):
    """One line per finished node, to the run log and (unless SR_PROGRESS=0) to stderr, so a long run shows progress."""
    import logging
    import os
    import sys
    d = (out or {}).get("diagnosis") or {}
    detail = {"detect": out.get("health"), "diagnose": d.get("fault_class"),
              "validate_diagnosis": ("valid" if d.get("valid") else f"invalid: {d.get('invalid_reason')}") if d else None,
              "policy_gate": ((out.get("policy") or {}).get("allowed")), "verify": out.get("verdict"),
              "build_card": out.get("status")}.get(name)
    line = f"[{name}] done in {seconds:.1f}s" + (f" · {detail}" if detail not in (None, "") else "")
    logging.getLogger("saferesolve.run").info(line)
    if os.environ.get("SR_PROGRESS", "1") != "0":
        print("  " + line, file=sys.stderr, flush=True)


def _node(services, trace, name):
    def run(state):
        import logging
        import time
        log = logging.getLogger("saferesolve.run")
        log.info("[%s] started · attempt %s", name, state.get("attempt") or 1)
        t0 = time.monotonic()
        try:
            with trace.span(name, kind="node", incident=state.get("incident_id"), attempt=state.get("attempt")):
                out = getattr(services, name)(state) or {}
        except Exception as e:
            log.error("[%s] failed after %.1fs: %s: %s", name, time.monotonic() - t0, type(e).__name__, e)
            raise
        # Each node's details go to the run log, in the order the nodes ran.
        describe = getattr(services, "describe", None)
        for line in (describe(name, state, out) if describe else []):
            log.info("    %s", line)
        _progress(name, out, time.monotonic() - t0)
        return out
    run.__name__ = name
    return run


def _escalate(state):
    """Mark the incident escalated; a reason set earlier is kept."""
    upd = {"status": "escalated"}
    if not state.get("reason"):
        upd["reason"] = {"UNKNOWN": "archive not verified or unreadable"}.get(state.get("health"),
                                                                              "fix not verified within the attempt budget")
    return upd


def build_graph(services: PhaseServices, max_attempts: int = 3, checkpointer=None, trace: TraceWriter = None):
    trace = trace or TraceWriter()
    g = StateGraph(IncidentState)
    for name in NODE_NAMES:
        g.add_node(name, _node(services, trace, name))
    g.add_node("escalate", _escalate)

    g.add_edge(START, "detect")
    g.add_conditional_edges("detect", after_detect, ["close", "build_context", "escalate"])
    g.add_edge("build_context", "diagnose")
    g.add_edge("diagnose", "validate_diagnosis")
    g.add_conditional_edges("validate_diagnosis", after_validate, ["plan_repair", "escalate"])
    g.add_edge("plan_repair", "policy_gate")
    g.add_conditional_edges("policy_gate", after_policy, ["sandbox_create", "escalate"])
    g.add_edge("sandbox_create", "execute")
    g.add_edge("execute", "verify")
    g.add_edge("verify", "sandbox_drop")              # saves the attempt (no clone exists in plan review mode)
    g.add_conditional_edges("sandbox_drop", partial(after_drop, max_attempts=max_attempts),
                            ["build_card", "failure_report", "escalate"])
    g.add_conditional_edges("failure_report", after_failure, ["plan_repair", "diagnose"])
    g.add_edge("escalate", "build_card")
    g.add_edge("build_card", "close")
    g.add_edge("close", END)
    return g.compile(checkpointer=checkpointer)


def run_incident(graph, incident_id: str, initial: dict = None):
    """Run (or resume) one incident; the thread id is the incident id."""
    config = {"configurable": {"thread_id": incident_id}}
    snapshot = graph.get_state(config) if graph.checkpointer else None
    if snapshot and snapshot.next:                       # an earlier run stopped part-way: resume
        return graph.invoke(None, config)
    return graph.invoke({"incident_id": incident_id, **(initial or {})}, config)
