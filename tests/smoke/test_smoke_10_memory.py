"""3.13 Memory: an approval writes one general lesson; a similar later incident gets it as context, the same
incident never does; the curated fix knowledge loads."""
from saferesolve.context import ContextRequest
from saferesolve.memory.lessons import LessonProvider, record_lesson
from saferesolve.memory.semantic import FixKnowledge
from saferesolve.memory.store import MemoryStore
from testkit import PLAN, STG

INC = {"incident_id": "INC-aaaaaaaaaaaa", "incident_kind": "FAILURE", "test_kind": "unique", "root_node": STG}
DIAG = {"fault_class": "CODE", "root_node": STG, "cause": "payment_key no longer includes payment_sequential"}


def test_a_lesson_is_written_and_read_by_a_similar_incident():
    store = MemoryStore(":memory:")
    assert record_lesson(store.con, INC, DIAG, PLAN["final"], "approved", "restores the reviewed key")
    later = dict(INC, incident_id="INC-bbbbbbbbbbbb")
    items = LessonProvider(store).provide(ContextRequest(agent="repair", incident=later, diagnosis=DIAG))
    assert items and "revert_model_sql" in items[0].text
    assert LessonProvider(store).provide(ContextRequest(agent="repair", incident=INC, diagnosis=DIAG)) == []


def test_the_curated_fix_knowledge_loads():
    assert FixKnowledge.load() is not None
