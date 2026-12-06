"""3.6 Diagnosis agent: from the incident's context, a JSON answer becomes a Diagnosis (class, root, cause, cited
evidence). The model is scripted."""
from saferesolve.agent.diagnosis_agent import DiagnosisAgent
from saferesolve.agent.llm import ModelSettings, ScriptedModel, Usage
from saferesolve.config import load_yaml
from saferesolve.context import ContextBuilder
from testkit import DIAGNOSIS, STG


def test_the_agent_turns_a_json_answer_into_a_diagnosis(sfb53):
    model = ScriptedModel([DIAGNOSIS])
    agent = DiagnosisAgent(model, ModelSettings(), context_builder=ContextBuilder.default(load_yaml("context.yml")))
    d = agent.diagnose(sfb53.incident, sfb53.inspection.evidence, Usage(), sfb53.inputs)
    assert d.fault_class == "CODE" and d.root_node == STG and d.cited_evidence == ["E1"] and d.mode == "AGENT"
    assert agent.last_context.check.decision == "ok"
    assert "Tools:" in model.seen[0][0]["content"]                  # the system prompt lists its read-only tools


def test_an_inconsistent_answer_is_sent_back_once(sfb53):
    bad = {"final": dict(DIAGNOSIS["final"], root_node="model.olist_dbt.no_such_model")}
    model = ScriptedModel([bad, DIAGNOSIS])
    d = DiagnosisAgent(model, ModelSettings()).diagnose(sfb53.incident, sfb53.inspection.evidence, Usage(),
                                                        sfb53.inputs)
    assert d.root_node == STG and "not usable" in model.seen[1][-1]["content"]
