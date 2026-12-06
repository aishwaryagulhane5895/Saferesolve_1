"""Lineage helper: every model, snapshot or seed built from a node (used by the full-refresh precheck and the
context builder)."""


def descendants(index: dict, uid: str) -> list:
    out, todo = [], [uid]
    while todo:
        cur = todo.pop()
        for u, n in index.items():
            if cur in (n.get("parents") or []) and n.get("kind") in ("model", "snapshot", "seed") and u not in out:
                out.append(u)
                todo.append(u)
    return sorted(out)


__all__ = ["descendants"]
