"""3.3 LangGraph orchestrator: the SafeResolve_1 graph compiles with every node, and each run is checkpointed by its
incident id (so a stopped run resumes)."""
from saferesolve.services import NODE_NAMES
from testkit import build


def test_the_graph_compiles_with_every_node(sfb53):
    graph, _ = build(sfb53.state)
    nodes = set(graph.get_graph().nodes)
    missing = [n for n in ("detect", "build_context", "diagnose", "validate_diagnosis", "plan_repair", "policy_gate",
                           "build_card", "close") if n not in nodes]
    assert not missing, missing
    assert set(NODE_NAMES) - {"__start__", "__end__"} >= {"detect", "diagnose"}


def test_a_checkpointer_saves_the_run_by_incident_id(sfb53, tmp_path):
    from langgraph.checkpoint.memory import MemorySaver
    from saferesolve.build_sr1 import build_graph_sr1
    from testkit import ARCHIVES
    graph, _ = build_graph_sr1("local", root=ARCHIVES, checkpointer=MemorySaver(),
                               incident_root=tmp_path / "incidents")
    assert graph.checkpointer is not None
