"""root_facts(): for a silent error, the full upstream path and the first model that reads data that differs, so the
Diagnosis agent names that model as the root (found on dev incident SFBENCH_07: it named fct_orders instead of
stg_olist__order_items because the staging view was never profiled)."""
from saferesolve.detect.profile import root_facts
from saferesolve.detect.service import node_index

SRC = "source.p.olist.olist_order_items"
STG, FCT, MART = "model.p.stg_items", "model.p.fct_orders", "model.p.mart_daily_revenue"
OTHER = "model.p.stg_customers"
INDEX = node_index({
    "sources": {SRC: {"resource_type": "source", "name": "olist_order_items", "schema": "raw",
                      "identifier": "olist_order_items"},
                "source.p.olist.olist_customers": {"resource_type": "source", "name": "olist_customers",
                                                   "schema": "raw", "identifier": "olist_customers"}},
    "nodes": {
        STG: {"resource_type": "model", "name": "stg_items", "schema": "staging", "config": {"materialized": "view"},
              "depends_on": {"nodes": [SRC]}},
        OTHER: {"resource_type": "model", "name": "stg_customers", "schema": "staging",
                "depends_on": {"nodes": ["source.p.olist.olist_customers"]}},
        FCT: {"resource_type": "model", "name": "fct_orders", "schema": "core", "depends_on": {"nodes": [STG, OTHER]}},
        MART: {"resource_type": "model", "name": "mart_daily_revenue", "schema": "marts",
               "depends_on": {"nodes": [FCT]}}}})


def test_the_first_model_reading_a_differing_source_is_named_with_its_path():
    facts = root_facts(INDEX, [MART], {SRC: ["mean PRICE: 52.4 (0.48× the previous days ← differs)"]})
    kinds = [k for k, _, _ in facts]
    assert kinds == ["lineage", "data_origin"]
    text = facts[1][2]
    assert f"FIRST MODEL READING IT: stg_items ({STG})" in text
    assert "PATH TO THE FLAGGED VITAL: raw.olist_order_items -> stg_items -> fct_orders -> mart_daily_revenue" in text
    assert "0.48×" in text
    up = facts[0][2]
    assert up.startswith("every node upstream of mart_daily_revenue, nearest first: fct_orders")
    assert "stg_items" in up and "olist_order_items" in up


def test_a_differing_table_model_is_its_own_first_model():
    text = root_facts(INDEX, [MART], {FCT: ["mean ITEMS_VALUE: 1.0 (0.5× the previous days ← differs)"]})[1][2]
    assert f"FIRST MODEL READING IT: fct_orders ({FCT})" in text
    assert "PATH TO THE FLAGGED VITAL: fct_orders -> mart_daily_revenue" in text


def test_nothing_differs_gives_only_the_upstream_path_and_unrelated_tables_are_ignored():
    assert [k for k, _, _ in root_facts(INDEX, [MART], {})] == ["lineage"]
    assert [k for k, _, _ in root_facts(INDEX, [STG], {"source.p.olist.olist_customers": ["x ← differs"]})] == [
        "lineage"]                                          # the customers source does not feed stg_items
