"""Model routing: the main model (harness.yml) for diagnosis, the repair model (sr1.yml) for the investigation,
repair planning and reviewer steps.

Both go through the same client and six-step call. Code models such as qwen2.5-coder have no thinking mode, and
Ollama rejects a request that switches it off for them, so the repair client never sends that setting.
"""
from dataclasses import replace
from typing import Optional

import yaml

from saferesolve.agent.llm import ModelSettings, OllamaChat
from saferesolve.config import CONFIG_DIR


def load_config(path=None) -> dict:
    p = path or CONFIG_DIR / "sr1.yml"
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
    """The main settings (host, context size, seed, timeout) with the repair model and its temperature."""
    import os
    m = cfg.get("models") or {}
    # SR_LLM_TEMPERATURE (evaluation override) sets both models; otherwise sr1.yml repair_temperature decides.
    temp = os.environ.get("SR_LLM_TEMPERATURE") or m.get("repair_temperature", base.temperature)
    return replace(base, model=str(m.get("repair") or base.model), temperature=float(temp),
                   num_predict=int(m.get("repair_num_predict", base.num_predict)), think=False)


def build_models(harness: dict, cfg: dict) -> dict:
    """{"main": (client, settings), "repair": (client, settings)}."""
    main = ModelSettings.from_config(harness)
    rep = repair_settings(main, cfg)
    return {"main": (OllamaChat(main), main), "repair": (NoThinkChat(rep), rep)}
