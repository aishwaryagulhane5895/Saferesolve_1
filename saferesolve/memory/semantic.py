"""Curated fix knowledge: facts about each fix action (config/fix_knowledge.yml).

Written by me, read-only at run time. Read by the Repair agent through search_fix_knowledge,
filtered to the enabled catalogue actions that fit the diagnosed fault class.
"""
from saferesolve.config import load_yaml


class FixKnowledge:
    def __init__(self, entries: dict, catalogue: dict):
        actions = (catalogue or {}).get("actions") or {}
        unknown = sorted(set(entries) - set(actions))
        if unknown:
            raise ValueError(f"fix_knowledge.yml names actions that are not in the catalogue: {unknown}")
        self.entries, self.actions = entries, actions

    @classmethod
    def load(cls, name: str = "fix_knowledge.yml", catalogue: str = "action_catalogue.yml", config_dir=None):
        return cls((load_yaml(name, config_dir) or {}).get("actions") or {}, load_yaml(catalogue, config_dir))

    def search(self, fault_class: str, action: str = None, max_chars: int = 1500) -> str:
        names = [action] if action else [n for n, a in self.actions.items()
                                         if a.get("enabled", True) and fault_class in (a.get("classes") or [])]
        out = []
        for n in names:
            e = self.entries.get(n)
            if not e:
                continue
            lines = [f"[fix knowledge {n}, curated] {e.get('what', '')}"]
            for key, label in (("use_when", "use when"), ("do_not_use_when", "do not use when"),
                               ("preconditions", "preconditions"), ("side_effects", "side effects")):
                if e.get(key):
                    lines.append(f"{label}: " + "; ".join(e[key]))
            out.append("\n".join(lines))
        text = "\n\n".join(out) or f"[fix knowledge] nothing for class {fault_class}"
        return text if len(text) <= max_chars else text[: max_chars - 15].rstrip() + "\n[... capped]"
