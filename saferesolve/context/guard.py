"""Leakage guard: nothing that would tell the model the answer, or that is secret, reaches agent context.

Blocked in any item (the item is dropped whole and recorded in ContextCheck.removed_by_guard):

    fault ids and injector folders      detect/scrub.py leaks() (FC-XXX-nn, data/faults/...)
    fault overlay folder names          b_<10 hex> (host/fault_injector.py overlay_name)
    evaluator-only material             ground_truth, labels_to_fill, host/faults/benchmark, evaluation labels
    held-out solution fields            expected_fix, gold_fix, true_cause, expected_class, oracle_checks
    credentials                         private key blocks, *_PASSPHRASE= / password= assignments, .p8 key files

The rendered text is checked once more as a whole (defence in depth); a hit there raises ContextLeak, so a leak can
never be sent silently.
"""
import re

from saferesolve.detect.scrub import leaks

_PATTERNS = {
    "fault overlay name": re.compile(r"\bb_[0-9a-f]{10}\b"),
    "evaluator-only path": re.compile(r"(?i)ground[_ ]truth|labels_to_fill|host[\\/]+faults[\\/]+benchmark|"
                                      r"evaluation[\\/]+(?:ground_truth|labels)"),
    "held-out solution field": re.compile(r"(?i)\b(?:expected_fix|gold_fix|true_cause|expected_class|oracle_checks)\b"),
    "credential": re.compile(r"(?i)-----BEGIN [A-Z ]*PRIVATE KEY-----|\b\w*PASSPHRASE\s*[=:]\s*\S+|"
                             r"\bpassword\s*[=:]\s*\S+|\b[\w./\\-]+\.p8\b"),
}


class ContextLeak(Exception):
    pass


def findings(text: str) -> list:
    """Names of the leak kinds found in text (empty = clean)."""
    out = ["fault id or injector folder"] if leaks(text or "") else []
    return out + [name for name, rx in _PATTERNS.items() if rx.search(text or "")]


class LeakageGuard:
    def filter(self, items: list) -> tuple:
        """(clean items, ["item_id: reason", ...] for every dropped item)."""
        kept, removed = [], []
        for i in items:
            f = findings(i.text) or findings(i.title)
            if f:
                removed.append(f"{i.item_id}: {', '.join(f)}")
            else:
                kept.append(i)
        return kept, removed

    def assert_clean(self, text: str) -> None:
        f = findings(text)
        if f:
            raise ContextLeak("agent context would contain: " + ", ".join(f))
