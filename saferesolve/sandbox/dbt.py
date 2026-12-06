"""dbt helpers used by Detect's code check, the actions and the reviewer steps.

* node_name(): unique_id → dbt selector name (actions, plans, reviewer steps)
* changed_models(), model_diff(): which models' SQL differs from the reviewed project (host/olist_dbt) and the
  changed lines; Detect's code check and the reviewer's exact facts use them.
"""
from pathlib import Path
from typing import Optional


def node_name(unique_id: str) -> str:
    """model.olist_dbt.fct_orders → fct_orders (the dbt selector form). A test id ends with a hash
    (test.olist_dbt.not_null_x_col.8ec24e571b): its selector is the test's name, not the hash."""
    parts = (unique_id or "").split(".")
    if parts[0] == "test" and len(parts) >= 4:
        return parts[2]
    return parts[-1]


def _norm_sql(text: str) -> str:
    return " ".join((text or "").split())


def changed_models(repo_project: Path, model_code: dict) -> Optional[list]:
    """Models whose SQL in the incident's run differs from the reviewed project (whitespace ignored), as sorted
    unique_ids. None when it cannot be told (no reviewed project or no model code). A fact computed by code: the
    agents are shown it and the gate and the diagnosis validator use it (a revert of an unchanged model changes
    nothing; a CODE fault needs changed code)."""
    repo = Path(repo_project)
    if not model_code or not repo.is_dir():
        return None
    out = []
    for uid, m in model_code.items():
        f = repo / (m.get("path") or "").replace("\\", "/")
        if not f.is_file() or _norm_sql(f.read_text(encoding="utf-8")) != _norm_sql(m.get("raw_code", "")):
            out.append(uid)
    return sorted(out)


def model_diff(repo_project: Path, m: dict, cap: int = 20) -> list:
    """Changed lines of one model, reviewed project -> this run ('- ' reviewed, '+ ' this run; whitespace-only
    changes ignored), at most `cap` lines. [] when the reviewed file is missing or nothing differs."""
    import difflib
    f = Path(repo_project) / (m.get("path") or "").replace("\\", "/")
    if not f.is_file():
        return []
    old = [ln for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip()]
    new = [ln for ln in (m.get("raw_code") or "").splitlines() if ln.strip()]
    out = [f"{d[0]} {d[1:].strip()}" for d in difflib.ndiff([" ".join(x.split()) for x in old],
                                                            [" ".join(x.split()) for x in new])
           if d[:1] in "-+"]
    return out[:cap]


