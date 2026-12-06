"""Detect step 2: root node, symptoms and the error signature (pure and deterministic, no AI, no I/O).

Signature: "<type>:<kind>|<normalised first error line>", lower-cased, with paths, ids, timestamps and numbers
replaced, so the same fault gives the same signature on every run.

Root rules, applied in order to a FAIL run:
    1. load error present                         → LOADER   (the source broke before dbt ran)
    2. no run_results.json, or exit code 2        → PLATFORM (dbt could not start / connect)
    3. failing nodes whose parents all ran fine   → the roots; failing or skipped nodes below
                                                    a root are symptoms, never the root
    4. ≥ 3 roots, all `error`, same message       → PLATFORM (e.g. warehouse missing)
    5. FAIL with nothing else to go on            → PLATFORM, from the run's status reason
The primary root is the first in execution order; the rest are listed as `other_roots`.
Inputs are already-loaded artifacts (dicts and strings), so the rules can be tested without files.
"""
from enum import StrEnum
import hashlib
import re
from typing import Optional, Sequence
from saferesolve.contracts import RootCause
from saferesolve.contracts import RunRecord
from saferesolve.detect.scrub import scrub


class RunStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"


class RootType(StrEnum):
    LOADER = "LOADER"          # the source broke before dbt ran
    PLATFORM = "PLATFORM"      # dbt could not start / connect, or the platform failed every node
    MODEL = "MODEL"
    TEST = "TEST"
    SNAPSHOT = "SNAPSHOT"
    SEED = "SEED"


# dbt run_results statuses
FAILED_STATUSES = frozenset({"error", "fail", "runtime error"})
BROKEN_STATUSES = FAILED_STATUSES | {"skipped"}             # a node in this state is never a healthy parent


MESSAGE_CAP = 2000
SIGNATURE_TEXT_CAP = 300

_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_NORMALISE = [
    (re.compile(r"\b\d{4}-\d{2}-\d{2}[t ]\d{2}:\d{2}:\d{2}(?:\.\d+)?z?\b"), "<ts>"),
    (re.compile(r"\b\d{4}-\d{2}-\d{2}\b"), "<date>"),
    (re.compile(r"\b\d{2}:\d{2}:\d{2}(?:\.\d+)?\b"), "<time>"),
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"), "<uuid>"),
    (re.compile(r"\b01[0-9a-f]{6}-[0-9a-f]{4}-[0-9a-f]{4,}\b"), "<qid>"),          # Snowflake query id
    (re.compile(r"(?:[a-z]:\\|\\\\)[^\s\"'():]*"), "<path>"),                      # Windows path
    (re.compile(r"(?<![\w.])(?:\.{0,2}/)?(?:[\w.-]+/)+[\w.-]+"), "<path>"),         # POSIX / relative path
    (re.compile(r"\b[0-9a-f]{10,}\b"), "<hex>"),
    (re.compile(r"\bpid \d+\b"), "pid <n>"),
    (re.compile(r"\b\d+(?:\.\d+)?\b"), "<n>"),
    (re.compile(r"\bresult\b"), "results"),                                          # "1 result" = "92 results"
    (re.compile(r"\s+"), " "),
]

# lines that name the actual failure inside a log (most specific first)
_LOG_ERROR = re.compile(
    r"(\w+(?:Error|Exception)\b:.*|.*does not exist or not authorized.*|.*Database Error.*|"
    r".*being used by another process.*|.*No active warehouse.*)", re.I)


def normalise(text: str | None) -> str:
    t = scrub(_ANSI.sub("", text or "")).strip().lower()
    t = t.splitlines()[0] if t else ""
    for rx, repl in _NORMALISE:
        t = rx.sub(repl, t)
    return t.strip()[:SIGNATURE_TEXT_CAP]


def first_error_line(text: str | None) -> str:
    """The most telling line of a log: the last exception-style line (the final cause)."""
    hits = [m.group(1).strip() for m in _LOG_ERROR.finditer(_ANSI.sub("", text or ""))]
    hits = [h for h in hits if "traceback" not in h.lower()]
    return hits[-1] if hits else ""


def make_signature(root_type: str, kind: str, text: str) -> tuple[str, str]:
    """(signature, signature_id); id = first 12 hex of SHA-256(signature)."""
    sig = f"{str(root_type).lower()}:{kind}|{normalise(text)}"
    return sig, hashlib.sha256(sig.encode()).hexdigest()[:12]


PLATFORM_MIN_ROOTS = 3


def _make(rec, root_type, kind, text, reason, node=None, test_kind=None, others=(), symptoms=()):
    text = scrub(text or "")[:MESSAGE_CAP]           # no local paths or fault ids reach the model or the signature
    sig, sig_id = make_signature(root_type, kind, text)
    return RootCause(archive=rec.archive, root_type=str(root_type), root_node=node, test_kind=test_kind,
                     error_text=text, signature=sig, signature_id=sig_id, reason=reason,
                     other_roots=list(others), symptoms=list(symptoms))


def decide_root(rec: RunRecord, run_results: Optional[dict] = None, manifest: Optional[dict] = None,
                logs: Sequence[str] = ()) -> RootCause:
    """RootCause from the RunRecord and loaded artifacts. `logs` = console text first, then dbt.log.
    A PASS run has no root (root_type None)."""
    if rec.status != RunStatus.FAIL:
        return RootCause(archive=rec.archive, root_type=None, reason="run passed")

    if rec.load_error:                                                            # rule 1
        return _make(rec, RootType.LOADER, "load", rec.load_error, "load error before dbt")

    if not rec.has_run_results or rec.exit_code == 2:                             # rule 2
        line = next((x for x in (first_error_line(t) for t in logs) if x), "")
        return _make(rec, RootType.PLATFORM, "dbt", line or rec.status_reason or "dbt failed without results",
                     "dbt wrote no results" if not rec.has_run_results else "dbt exit code 2")

    results = (run_results or {}).get("results", [])
    status = {r["unique_id"]: r.get("status") for r in results}
    message = {r["unique_id"]: r.get("message") or "" for r in results}
    parents = (manifest or {}).get("parent_map", {})
    nodes = (manifest or {}).get("nodes", {})

    failing = [r["unique_id"] for r in results if r.get("status") in FAILED_STATUSES]   # execution order
    roots = [u for u in failing if not any(status.get(p) in BROKEN_STATUSES for p in parents.get(u, []))]
    symptoms = [u for u, s in status.items() if s in BROKEN_STATUSES and u not in roots]

    if not roots:                                                                 # rule 5
        return _make(rec, RootType.PLATFORM, "dbt", rec.status_reason, "FAIL without a failing node",
                     symptoms=symptoms)

    msgs = {normalise(message[u]) for u in roots}
    if len(roots) >= PLATFORM_MIN_ROOTS and len(msgs) == 1 and all(status[u] != "fail" for u in roots):
        return _make(rec, RootType.PLATFORM, "dbt", message[roots[0]],            # rule 4
                     f"{len(roots)} independent nodes failed with the same error", others=roots,
                     symptoms=symptoms)

    root = roots[0]                                                               # rule 3
    node = nodes.get(root, {})
    rtype = (node.get("resource_type") or root.split(".")[0]).upper()
    test_kind = None
    if rtype == RootType.TEST:
        test_kind = (node.get("test_metadata") or {}).get("name") or "singular"
        kind = test_kind
    else:
        kind = status[root].replace(" ", "_")
    return _make(rec, rtype, kind, message[root], "first failing node whose parents ran fine",
                 node=root, test_kind=test_kind, others=roots[1:], symptoms=symptoms)
