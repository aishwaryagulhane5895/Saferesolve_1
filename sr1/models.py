"""Model routing: SafeResolve's model for everything, a second model for investigation and repair planning.

The second model goes through SafeResolve's own client (saferesolve.agent.llm.OllamaChat), so the six-step call
(fit, invoke, stop, parse, retry on a repetition loop, bill) is identical. One difference: code models such as
qwen2.5-coder have no "thinking" mode, and newer Ollama versions reject a request that switches thinking off for
them, so this client never sends the thinking setting.
"""
from dataclasses import replace
from typing import Optional

import yaml

from saferesolve.agent.llm import ModelSettings, OllamaChat
from sr1 import SR1_ROOT


def load_config(path=None) -> dict:
    p = path or SR1_ROOT / "config" / "sr1.yml"
    return yaml.safe_load(open(p, encoding="utf-8")) or {}


class NoThinkChat(OllamaChat):
    """OllamaChat without the thinking flag (for models that have no thinking mode)."""

    def _chat(self, schema: Optional[dict], s: Optional[ModelSettings] = None):
        import json
        s = s or self.settings
        key = (json.dumps(schema, sort_keys=True) if schema else "json") + f"|{s.temperature}|{s.seed}|{s.repeat_penalty}|nothink"
        if key not in self._chats:
            from langchain_ollama import ChatOllama
            kwargs = dict(model=s.model, base_url=s.base_url, temperature=s.temperature, num_ctx=s.num_ctx,
                          num_predict=s.num_predict, seed=s.seed, keep_alive=s.keep_alive,
                          format=schema or "json", client_kwargs={"timeout": s.timeout_seconds})
            if s.repeat_penalty is not None:
                kwargs["repeat_penalty"] = s.repeat_penalty
            self._chats[key] = ChatOllama(**kwargs)
        return self._chats[key]


def repair_settings(base: ModelSettings, cfg: dict) -> ModelSettings:
    """SafeResolve's settings (host, context size, seed, timeout) with the repair model swapped in."""
    m = cfg.get("models") or {}
    return replace(base, model=str(m.get("repair") or base.model),
                   temperature=float(m.get("repair_temperature", base.temperature)),
                   num_predict=int(m.get("repair_num_predict", base.num_predict)), think=False)


def build_models(harness: dict, cfg: dict) -> dict:
    """{"main": (client, settings), "repair": (client, settings)}."""
    main = ModelSettings.from_config(harness)
    rep = repair_settings(main, cfg)
    return {"main": (OllamaChat(main), main), "repair": (NoThinkChat(rep), rep)}
