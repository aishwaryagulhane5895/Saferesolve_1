"""resolve(): a root node written as a warehouse name (raw.olist_order_items) maps to its dbt node, so a correct SOURCE
diagnosis is not rejected by the validator (found on dev incident SFBENCH_04)."""
from saferesolve.agent.schema import resolve
from saferesolve.agent.validate import validate
from saferesolve.contracts import Diagnosis, EvidenceBundle, EvidenceItem
from saferesolve.detect.service import node_index

SRC = "source.olist_dbt.olist.olist_order_items"
STG = "model.olist_dbt.stg_olist__order_items"
FCT = "model.olist_dbt.fct_order_items"
INDEX = node_index({
    "sources": {SRC: {"resource_type": "source", "name": "olist_order_items", "schema": "raw",
                      "identifier": "olist_order_items"}},
    "nodes": {
        STG: {"resource_type": "model", "name": "stg_olist__order_items", "schema": "staging",
              "alias": "stg_olist__order_items", "depends_on": {"nodes": [SRC]}},
        FCT: {"resource_type": "model", "name": "fct_order_items", "schema": "core", "alias": "fct_order_items",
              "depends_on": {"nodes": [STG]}}}})


def test_a_schema_table_name_resolves_to_its_node():
    assert resolve(INDEX, "raw.olist_order_items") == SRC
    assert resolve(INDEX, "RAW.OLIST_ORDER_ITEMS") == SRC                  # case does not matter
    assert resolve(INDEX, "SR_PROD.raw.olist_order_items") == SRC         # database.schema.table
    assert resolve(INDEX, "core.fct_order_items") == FCT


def test_existing_forms_still_resolve_and_unknown_names_do_not():
    assert resolve(INDEX, SRC) == SRC
    assert resolve(INDEX, "fct_order_items") == FCT
    assert resolve(INDEX, "model.olist_dbt.fct_order_items") == FCT
    assert resolve(INDEX, "raw.no_such_table") is None
    assert resolve(INDEX, "staging.olist_order_items") is None            # right table name, wrong schema


def test_the_sfbench_04_diagnosis_is_valid_once_its_root_is_resolved():
    """What services.validate_diagnosis does: resolve a root that is not a unique_id, then validate."""
    bundle = EvidenceBundle("INC-x", items=[EvidenceItem(f"E{i}", "root", "archive", "x") for i in (1, 2, 3)])
    d = Diagnosis(incident_id="INC-x", fault_class="SOURCE", root_node="raw.olist_order_items",
                  cause="The file has an undeclared column discount, so the load was refused.",
                  cited_evidence=["E1", "E2", "E3"], mode="AGENT")
    assert not validate(Diagnosis(**{**d.__dict__}), bundle, 1, [], set(INDEX)).valid   # before: rejected
    d.root_node = resolve(INDEX, d.root_node) or d.root_node
    out = validate(d, bundle, 1, [], set(INDEX))
    assert out.valid, out.invalid_reason
    assert out.root_node == SRC
