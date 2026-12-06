"""3.12 Human decision: `approve` / `reject` need a reason and an approver, only a card awaiting a person can be
approved, and the decision is kept on the card."""
from saferesolve.decide import main as decide
from saferesolve.store import IncidentStore
from testkit import PLAN, STG

INC = "INC-aaaaaaaaaaaa"
CARD = {"incident_id": INC, "status": "awaiting_human", "verdict": "PROPOSED",
        "incident": {"incident_id": INC, "incident_kind": "FAILURE", "test_kind": "unique", "root_node": STG},
        "diagnosis": {"fault_class": "CODE", "root_node": STG, "cause": "payment_key changed"},
        "trials": [{"attempt": 1, "plan": dict(PLAN["final"], repair_hash="h1"), "verdict": "PROPOSED"}]}


def test_approve_records_the_decision_on_the_card(state_dir):
    store = IncidentStore(state_dir / "incidents")
    store.save(INC, "card.json", CARD)
    assert decide([INC, "--reason", "restores the reviewed key", "--approver", "tester"], "approved") == 0
    card = store.load(INC, "card.json")
    assert card["decision"]["decision"] == "approved" and card["decision"]["approver"] == "tester"


def test_a_decision_without_a_real_reason_or_an_approver_is_refused(state_dir, monkeypatch):
    for key in ("USERNAME", "USER"):                  # the approver defaults to the signed-in user
        monkeypatch.delenv(key, raising=False)
    store = IncidentStore(state_dir / "incidents")
    store.save(INC, "card.json", CARD)
    assert decide([INC, "--reason", "short", "--approver", "tester"], "approved") != 0
    assert decide([INC, "--reason", "a long enough reason"], "approved") != 0
    assert "decision" not in store.load(INC, "card.json")


def test_an_escalated_card_cannot_be_approved(state_dir):
    store = IncidentStore(state_dir / "incidents")
    store.save(INC, "card.json", dict(CARD, status="escalated", verdict=None))
    assert decide([INC, "--reason", "a long enough reason", "--approver", "tester"], "approved") != 0
