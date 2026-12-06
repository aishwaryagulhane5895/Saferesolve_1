"""A person's decision on a card: approve or reject, always with a reason and an approver.

    python -m saferesolve approve INC-... --reason "correct: restores the reviewed column name" [--approver NAME]
    python -m saferesolve reject  INC-... --reason "hides rows instead of fixing the duplicate load"

- Only a card awaiting a person can be approved.
- The reason is required (10 characters or more); it is what a similar incident later learns from.
- Approving writes one general lesson to the shared lesson memory (memory/lessons.py); rejecting writes none.
- The latest decision wins: deciding again revokes what the earlier, opposite decision put in memory (kept, never
  shown to the agents). card["decision"] is the current decision; card["decisions"] and the "Decisions" table in
  card.md keep the last 10 with approver, time, reason and what was written or revoked.
- The reviewer steps of a later similar incident read approved and rejected cards (reviewer.memory_text).
"""
import argparse
import json
import os
import re
import sys

HISTORY = 10                                   # decisions kept on the card (latest last)


def _write_history(store, incident: str, decisions: list) -> None:
    """card.md gets (or has replaced) a '## Decisions' section: every decision, latest last, with approver and reason."""
    try:
        path = store.path(incident, "card.md")
        text = path.read_text(encoding="utf-8") if path.exists() else ""
    except Exception:
        return
    text = re.sub(r"\n## Decisions \(latest decision wins\)\n.*?(?=\n## |\Z)", "", text, flags=re.S).rstrip()
    rows = ["", "## Decisions (latest decision wins)", "", "| # | Decision | By | When (UTC) | Reason | Memory |",
            "| --- | --- | --- | --- | --- | --- |"]
    for i, d in enumerate(decisions, 1):
        mem = ("lesson " + d["lesson_id"]) if d.get("lesson_id") else ""
        if d.get("revoked"):
            mem += ("; " if mem else "") + "revoked " + ", ".join(d["revoked"])
        cur = " **(current)**" if i == len(decisions) else ""
        rows.append(f"| {i} | {d.get('decision', '-')}{cur} | {d.get('approver') or '-'} | {d.get('decided_at') or '-'} "
                    f"| {(d.get('reason') or '-').replace('|', '/')} | {mem or '-'} |")
    store.save_text(incident, "card.md", text + "\n" + "\n".join(rows) + "\n")


def main(argv, decision: str) -> int:
    ap = argparse.ArgumentParser(prog=f"python -m saferesolve {'approve' if decision == 'approved' else 'reject'}")
    ap.add_argument("incident")
    ap.add_argument("--reason", required=True, help="why: this goes into memory and teaches the next fix")
    ap.add_argument("--approver", default=os.environ.get("USERNAME") or os.environ.get("USER") or "")
    a = ap.parse_args(argv)
    from saferesolve.config import STATE_DIR
    from saferesolve.memory.store import MemoryStore
    from saferesolve.memory.writer import MemoryWriter, can_approve, outcome_from_card
    from saferesolve.store import IncidentStore
    if len(a.reason.strip()) < 10:
        print("error: give a real reason (at least 10 characters): it is what the next fix learns from",
              file=sys.stderr)
        return 2
    if not a.approver:
        print("error: --approver is required (a person must decide)", file=sys.stderr)
        return 2
    store = IncidentStore(STATE_DIR / "incidents")
    card = store.load(a.incident, "card.json")
    if not card:
        print(f"error: no card for {a.incident}", file=sys.stderr)
        return 3
    if decision == "approved" and not can_approve(card):
        print("error: only a card awaiting a person (a fix verified in a clone, or a proposed plan in plan review "
              "mode) can be approved", file=sys.stderr)
        return 2
    mem = MemoryStore.default()
    done = MemoryWriter.default(mem).record(outcome_from_card(card, decision, a.approver, a.reason))
    # The decision is also kept on the card, where later reviewer steps read it (reviewer.memory_text).
    from datetime import datetime, timezone
    previous = card.get("decision") or {}
    # The latest decision wins: card["decision"] is the current one and card["decisions"] the history, so a change
    # of mind stays visible. The writer has already revoked what the earlier decision put in memory (done["revoked"]).
    history = list(card.get("decisions") or ([previous] if previous else []))
    card["decision"] = {"decision": decision, "approver": a.approver, "reason": a.reason.strip(),
                        "decided_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if done.get("lesson"):
        card["decision"]["lesson_id"] = done["lesson"]
    if done.get("revoked"):
        card["decision"]["revoked"] = list(done["revoked"])
    card["decisions"] = (history + [card["decision"]])[-HISTORY:]
    store.save(a.incident, "card.json", card)
    _write_history(store, a.incident, card["decisions"])
    print(f"{a.incident}: {decision} by {a.approver}; memory: {json.dumps(done)}")
    if previous and previous.get("decision") != decision:
        print(f"this replaces the earlier decision: {previous.get('decision')} by {previous.get('approver') or '-'} "
              f"({previous.get('decided_at') or '-'}); revoked from memory (kept for history): "
              f"{', '.join(done.get('revoked') or []) or 'nothing'}")
    if done.get("lesson"):                                  # the shared lesson memory, written with the approval
        row = mem.con.execute("SELECT text FROM lessons WHERE lesson_id = ?", (done["lesson"],)).fetchone()
        print(f"lesson {done['lesson']} written to the shared lesson memory (used on similar incidents):\n  "
              + (row[0] if row else "").replace("\n", "\n  "))
    elif decision == "approved":
        print("no lesson written: the approved card has no plan steps")
    return 0
