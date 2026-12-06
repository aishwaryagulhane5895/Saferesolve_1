"""Every action module meets the contract and fits SafeResolve's catalogue, menu and plan schema."""
import pytest

from saferesolve.config import load_yaml
from saferesolve.repair.catalogue import Catalogue
from saferesolve.repair.actions.base import TIERS, Action
from saferesolve.repair.actions.registry import Registry, discover, impact_of


def test_every_module_is_found_and_meets_the_contract():
    found = discover()
    assert {"full_refresh", "retry_failed", "profile_batch", "dedupe_batch"} <= set(found)
    for name, a in found.items():
        assert isinstance(a, Action) and a.name == name
        assert a.tier in TIERS and a.platform in ("dbt", "snowflake") and a.classes
        assert a.post_check_name and a.expected and a.describe
        assert a.read_only == (a.impact == "read_only")
        for p in a.params.values():
            assert p["type"] in ("dbt_node", "dbt_model", "dbt_selector", "date", "identifier")


def test_the_merged_catalogue_is_valid_for_safe_resolve(registry):
    merged = registry.merge(load_yaml("action_catalogue.yml"))
    cat = Catalogue.from_dict(merged)                         # SafeResolve's own validation
    assert cat.get("dedupe_batch").post_check["check"] == "duplicates_removed"
    assert merged["actions"]["dedupe_batch"]["tier"] == "T3"
    assert "rerun_build" in merged["actions"]                  # SafeResolve's actions are kept


def test_config_switches_modules_and_a_name_clash_is_refused():
    reg = Registry(discover(), {"actions": {"profile_batch": {"enabled": True}, "dedupe_batch": {"enabled": False}}})
    assert set(reg.actions) == {"profile_batch"}
    with pytest.raises(ValueError):
        reg.merge({"actions": {"profile_batch": {}}})
    assert impact_of("dedupe_batch") == "reversible_in_clone" and impact_of("nope") == ""


def test_the_repair_agent_is_offered_the_new_actions_for_the_class(registry):
    from saferesolve.agent.repair_agent import RepairAgent
    from saferesolve.repair.policy import PolicyGate
    from saferesolve.repair.actions.gate import Sr1Gate
    gate = Sr1Gate(PolicyGate.load(), registry)
    agent = RepairAgent(None, None, gate)
    data = agent.plan_schema("DATA")["properties"]["steps"]["items"]["properties"]
    assert {"dedupe_batch", "profile_batch", "full_refresh"} <= set(data["action"]["enum"])
    assert {"source", "batch_date", "key"} <= set(data["params"]["properties"])
    assert "retry_failed" in agent.plan_schema("SYSTEM")["properties"]["steps"]["items"]["properties"]["action"]["enum"]
