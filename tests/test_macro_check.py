"""Macro code check (dev incident SFBENCH_10: to_date_key changed month * 100 to month * 10, dim_date.sql unchanged).
A changed project macro counts as changed code for the models that use it; the gate refuses revert_model_sql for a
model changed only through a macro, so the card escalates with the macro's diff for a person."""
from pathlib import Path

from saferesolve.agent import reviewer
from saferesolve.agent.investigate import confirm_by_code
from saferesolve.agent.tools import plan_from_steps
from saferesolve.detect.service import macro_code
from saferesolve.repair.policy import PolicyGate
from saferesolve.sandbox.dbt import changed_macros

REVIEWED = """{% macro to_date_key(expr) -%}
    coalesce(year({{ expr }}) * 10000 + month({{ expr }}) * 100 + day({{ expr }}), -1)
{%- endmacro %}

{% macro wrap_key(expr) -%}
    {{ to_date_key(expr) }}
{%- endmacro %}
"""
RUN_TO_DATE_KEY = """{% macro to_date_key(expr) -%}
    coalesce(year({{ expr }}) * 10000 + month({{ expr }}) * 10 + day({{ expr }}), -1)
{%- endmacro %}"""
DIM, FCT = "model.p.dim_date", "model.p.fct_orders"
MANIFEST = {
    "metadata": {"project_name": "p"},
    "macros": {
        "macro.p.to_date_key": {"name": "to_date_key", "package_name": "p", "original_file_path": "macros/helpers.sql",
                                "macro_sql": RUN_TO_DATE_KEY, "depends_on": {"macros": []}},
        "macro.p.wrap_key": {"name": "wrap_key", "package_name": "p", "original_file_path": "macros/helpers.sql",
                             "macro_sql": "{% macro wrap_key(expr) -%}\n    {{ to_date_key(expr) }}\n{%- endmacro %}",
                             "depends_on": {"macros": ["macro.p.to_date_key"]}},
        "macro.dbt.run_query": {"name": "run_query", "package_name": "dbt", "original_file_path": "macros/x.sql",
                                "macro_sql": "anything", "depends_on": {"macros": []}}},
    "nodes": {
        DIM: {"resource_type": "model", "name": "dim_date", "package_name": "p",
              "depends_on": {"macros": ["macro.p.to_date_key"]}},
        FCT: {"resource_type": "model", "name": "fct_orders", "package_name": "p",
              "depends_on": {"macros": ["macro.p.wrap_key"]}}}}


def repo(tmp_path) -> Path:
    (tmp_path / "macros").mkdir()
    (tmp_path / "macros" / "helpers.sql").write_text(REVIEWED, encoding="utf-8")
    return tmp_path


def test_only_project_macros_are_read_with_their_users_transitively():
    mc = macro_code(MANIFEST)
    assert set(mc) == {"macro.p.to_date_key", "macro.p.wrap_key"}                  # dbt's own macro left out
    assert mc["macro.p.to_date_key"]["users"] == [DIM, FCT]                         # fct_orders via wrap_key


def test_a_changed_macro_is_found_with_its_diff_and_an_unchanged_one_is_not(tmp_path):
    ch = changed_macros(repo(tmp_path), macro_code(MANIFEST))
    assert list(ch) == ["macro.p.to_date_key"]
    assert ch["macro.p.to_date_key"]["diff"] == [
        "- coalesce(year({{ expr }}) * 10000 + month({{ expr }}) * 100 + day({{ expr }}), -1)",
        "+ coalesce(year({{ expr }}) * 10000 + month({{ expr }}) * 10 + day({{ expr }}), -1)"]


def test_the_gate_refuses_revert_model_sql_for_a_model_changed_only_through_a_macro():
    gate = PolicyGate.load()
    plan = plan_from_steps([{"action": "revert_model_sql", "params": {"model": DIM}},
                            {"action": "run_tests", "params": {"select": DIM}}], gate.catalogue, "INC-x", 1)
    d = gate.check(plan, "CODE", context={"code_changed": [DIM], "macro_only": [DIM]})
    assert not d.allowed and any("comes from a macro it uses" in r for r in d.reasons)
    assert gate.check(plan, "CODE", context={"code_changed": [DIM], "macro_only": []}).allowed


def test_the_investigation_confirms_a_macro_change_by_its_diff():
    incident = {"code_changes": [DIM], "macro_only_models": [DIM],
                "macro_changes": {"to_date_key": {"path": "macros/helpers.sql", "users": [DIM],
                                                  "diff": ["- month * 100", "+ month * 10"]}}}
    h = confirm_by_code({"fault_class": "CODE", "root_node": DIM, "cause": "date keys collide"}, incident, {}, {})
    assert h.status == "confirmed" and h.method == "code" and "macros/helpers.sql" in h.where
    assert "to_date_key: + month * 10" in h.observed


def test_the_reviewer_facts_name_the_macro_line_to_restore():
    text = reviewer.exact_facts({}, {}, [], None, "INC-x", DIM, {"to_date_key": {
        "path": "macros/helpers.sql", "users": [DIM], "diff": ["- month * 100", "+ month * 10"]}})
    assert "Change in macros/helpers.sql (macro to_date_key): line `month * 10` -> `month * 100`" in text
    assert "dbt build --select dim_date+" in text
