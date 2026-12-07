"""The six-step model call shared by both agents. The only module that imports LangChain.

    1 assemble   messages in a fixed order (system prompt → task → evidence / tool results)
    2 fit        estimated prompt tokens + num_predict must fit num_ctx, else ContextOverflow (never silently cut)
    3 invoke     through the ChatModel port; the Ollama adapter uses LangChain ChatOllama (imported lazily)
    4 stop?      done_reason must be "stop"; "length" means a cut-off answer → TruncatedAnswer
    5 parse      the answer must be one JSON object; one corrective retry, then InvalidAnswer
    6 bill       tokens and durations recorded on the Usage log (and as a trace span)

Agents speak a small JSON protocol instead of native tool calling, so any local model works the same way:
    {"tool": "<name>", "args": {...}}      ask the gateway to run a tool
    {"final": {...}}                       the answer in the agent's output schema
"""
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Optional, Protocol


class LLMError(Exception):
    """Base for every model-call failure; the graph escalates on any of them."""


class ModelUnavailable(LLMError):
    pass


class ContextOverflow(LLMError):
    pass


class TruncatedAnswer(LLMError):
    pass


class InvalidAnswer(LLMError):
    pass


class ModelLooped(LLMError):
    """Ollama aborted the answer because the model kept repeating the same token ("token repeat limit reached")."""


def _looped(e: Exception) -> bool:
    return "repeat limit" in str(e).lower()


@dataclass(frozen=True)
class ModelSettings:
    model: str = "qwen3:8b"
    base_url: str = "http://localhost:11434"
    temperature: float = 0.2
    timeout_seconds: int = 120
    num_ctx: int = 16384
    num_predict: int = 1024
    seed: int = 42
    keep_alive: str = "10m"
    think: bool = False
    repeat_penalty: Optional[float] = None          # None = Ollama's default; set only on a retry after a loop

    @classmethod
    def from_config(cls, harness: dict, env=None) -> "ModelSettings":
        import os
        env = os.environ if env is None else env
        c = dict((harness or {}).get("llm") or {})
        known = {f for f in cls.__dataclass_fields__}
        c = {k: v for k, v in c.items() if k in known}
        if env.get("OLLAMA_HOST"):                      # the Docker runtime reaches Ollama on the Windows host
            c["base_url"] = env["OLLAMA_HOST"]
        # Evaluation overrides (evaluation/run_eval.py): seed and temperature per run, without editing harness.yml.
        if env.get("SR_LLM_SEED"):
            c["seed"] = int(env["SR_LLM_SEED"])
        if env.get("SR_LLM_TEMPERATURE"):
            c["temperature"] = float(env["SR_LLM_TEMPERATURE"])
        return cls(**c)


@dataclass
class ModelReply:
    text: str
    done_reason: str = "stop"
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    seconds: float = 0.0


class ChatModel(Protocol):
    def invoke(self, messages: list, settings: ModelSettings, schema: Optional[dict] = None) -> ModelReply: ...


@dataclass
class Usage:
    """Per-incident bill: one entry per model call.

    limits {agent prefix: max tokens}: a token budget per agent. Every call whose agent label starts with the prefix
    counts (e.g. "repair" covers repair and repair_revise). Tokens = input + output (the estimated prompt when the
    model does not report input). Over the budget, guardrails.BudgetExceeded is raised right after the call that went
    over (add) and before any further call (check)."""
    calls: list = field(default_factory=list)
    limits: dict = field(default_factory=dict)
    failures: list = field(default_factory=list)    # calls that never reached the model (Ollama down, out of memory)

    def add(self, agent, reply: ModelReply, estimated_prompt: int):
        self.calls.append({"agent": agent, "input_tokens": reply.input_tokens, "output_tokens": reply.output_tokens,
                           "estimated_prompt_tokens": estimated_prompt, "seconds": round(reply.seconds, 3),
                           "done_reason": reply.done_reason})
        self.check(agent)

    def tokens(self, prefix: str) -> int:
        return sum((c["input_tokens"] if c["input_tokens"] is not None else c["estimated_prompt_tokens"] or 0)
                   + (c["output_tokens"] or 0) for c in self.calls if str(c["agent"]).startswith(prefix))

    def check(self, agent: str) -> None:
        from saferesolve.guardrails import BudgetExceeded, check_tokens
        for prefix, cap in (self.limits or {}).items():
            if str(agent).startswith(prefix):
                verdict = check_tokens(self.tokens(prefix), int(cap or 0), f"the {prefix} agent")
                if not verdict:
                    raise BudgetExceeded(verdict)

    def totals(self) -> dict:
        def s(k):
            return sum(c[k] or 0 for c in self.calls)
        out = {"calls": len(self.calls), "input_tokens": s("input_tokens"), "output_tokens": s("output_tokens"),
               "seconds": round(sum(c["seconds"] for c in self.calls), 3)}
        if self.failures:
            out["failures"] = list(self.failures)
        return out


def estimate_tokens(text: str) -> int:
    """Characters / 3: conservative for code-heavy text (Detect uses the same rule)."""
    return (len(text) + 2) // 3


def prompt_tokens(messages: list) -> int:
    return sum(estimate_tokens(m["content"]) + 4 for m in messages)


def check_fit(messages: list, settings: ModelSettings) -> int:
    need = prompt_tokens(messages) + settings.num_predict
    if need > settings.num_ctx:
        raise ContextOverflow(f"prompt ~{need - settings.num_predict} + output {settings.num_predict} tokens "
                              f"exceed num_ctx {settings.num_ctx}")
    return need - settings.num_predict


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.M)
_THINK = re.compile(r"<think>.*?</think>", re.S)


def parse_json(text: str) -> dict:
    """The first JSON object in the answer (tolerates code fences and a stray <think> block)."""
    t = _FENCE.sub("", _THINK.sub("", text or "")).strip()
    start = t.find("{")
    if start < 0:
        raise InvalidAnswer("no JSON object in the answer")
    try:
        obj, _ = json.JSONDecoder().raw_decode(t[start:])
    except json.JSONDecodeError as e:
        raise InvalidAnswer(f"answer is not valid JSON: {e.msg}") from None
    if not isinstance(obj, dict):
        raise InvalidAnswer("answer is not a JSON object")
    return obj


def run_call(model: ChatModel, messages: list, settings: ModelSettings, usage: Usage, agent: str,
             trace=None, schema: Optional[dict] = None) -> dict:
    """Steps 2–6 for one call. Returns the parsed JSON object. With `schema`, the model's output is constrained to
    that JSON schema (Ollama structured outputs), e.g. an enum of the allowed fix-menu actions."""
    base = settings
    usage.check(agent)                                                        # over its token budget: no more calls
    for attempt in (1, 2):
        est = check_fit(messages, settings)                                   # 2 fit
        span = trace.span("model_call", kind="gen_ai", **{"gen_ai.request.model": settings.model,
                                                          "gen_ai.agent.name": agent}) if trace else None
        with (span if span else _null()):
            try:
                reply = model.invoke(messages, settings, schema)              # 3 invoke
            except LLMError:
                raise
            except Exception as e:                                            # connection refused, timeout, ...
                # A repetition loop belongs to one sampled answer: retry once with a repetition penalty, a little
                # more temperature and another seed.
                if _looped(e) and attempt == 1:
                    from dataclasses import replace
                    settings = replace(base, temperature=max(base.temperature, 0.6), seed=base.seed + 1,
                                       repeat_penalty=1.15)
                    logging.getLogger("saferesolve.run").info(
                        "    model call · %s · aborted: the model repeated itself (token repeat limit); retrying once "
                        "with repeat_penalty 1.15, temperature %.1f, seed %d", agent, settings.temperature,
                        settings.seed)
                    continue
                if _looped(e):
                    raise ModelLooped(f"model call failed twice: the model kept repeating itself ({e})") from None
                # Recorded, so an evaluation can tell an unavailable model (infrastructure) from a wrong answer.
                usage.failures.append({"agent": agent, "model": settings.model,
                                       "error": f"{type(e).__name__}: {str(e)[:300]}"})
                raise ModelUnavailable(f"model call failed: {type(e).__name__}: {e}") from None
        usage.add(agent, reply, est)                                          # 6 bill
        logging.getLogger("saferesolve.run").info(
            "    model call · %s · %s · ~%s prompt tokens est · %s in / %s out · %.1fs · %s%s", agent, settings.model,
            est, reply.input_tokens, reply.output_tokens, reply.seconds or 0.0, reply.done_reason,
            " · constrained by schema" if schema else "")
        if reply.done_reason == "length":                                     # 4 stop?
            raise TruncatedAnswer(f"answer cut off at num_predict={settings.num_predict}")
        try:
            return parse_json(reply.text)                                     # 5 parse
        except InvalidAnswer as e:
            if attempt == 2:
                raise
            messages = [*messages, {"role": "assistant", "content": reply.text[:2000]},
                        {"role": "user", "content": f"Your answer was not usable ({e}). Reply with one JSON object "
                                                    "only, exactly in the required format."}]
    raise InvalidAnswer("unreachable")


class _null:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class OllamaChat:
    """ChatModel adapter over LangChain's ChatOllama (langchain-ollama). Imported lazily, so the rest of the
    package and its tests never need LangChain. One ChatOllama per output format (plain JSON or a schema)."""

    def __init__(self, settings: ModelSettings):
        self.settings, self._chats = settings, {}

    def _chat(self, schema: Optional[dict], s: Optional[ModelSettings] = None):
        s = s or self.settings
        key = (json.dumps(schema, sort_keys=True) if schema else "json") + f"|{s.temperature}|{s.seed}|{s.repeat_penalty}"
        if key not in self._chats:
            from langchain_ollama import ChatOllama
            kwargs = dict(model=s.model, base_url=s.base_url, temperature=s.temperature, num_ctx=s.num_ctx,
                          num_predict=s.num_predict, seed=s.seed, keep_alive=s.keep_alive,
                          format=schema or "json", client_kwargs={"timeout": s.timeout_seconds})
            if s.repeat_penalty is not None:
                kwargs["repeat_penalty"] = s.repeat_penalty
            try:
                self._chats[key] = ChatOllama(reasoning=s.think, **kwargs)
            except TypeError:                                                 # older langchain-ollama
                self._chats[key] = ChatOllama(**kwargs)
        return self._chats[key]

    def invoke(self, messages: list, settings: ModelSettings, schema: Optional[dict] = None) -> ModelReply:
        from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
        kinds = {"system": SystemMessage, "user": HumanMessage, "assistant": AIMessage}
        started = time.monotonic()
        msg = self._chat(schema, settings).invoke([kinds[m["role"]](content=m["content"]) for m in messages])
        meta = getattr(msg, "response_metadata", {}) or {}
        use = getattr(msg, "usage_metadata", None) or {}
        return ModelReply(text=msg.content if isinstance(msg.content, str) else json.dumps(msg.content),
                          done_reason=meta.get("done_reason") or "stop",
                          input_tokens=use.get("input_tokens") or meta.get("prompt_eval_count"),
                          output_tokens=use.get("output_tokens") or meta.get("eval_count"),
                          seconds=time.monotonic() - started)


class ScriptedModel:
    """A fake ChatModel for tests and dry runs: returns the given answers in order."""

    def __init__(self, answers: list, done_reason: str = "stop"):
        self.answers, self.done_reason, self.seen = list(answers), done_reason, []

    def invoke(self, messages: list, settings: ModelSettings, schema: Optional[dict] = None) -> ModelReply:
        self.seen.append(messages)
        self.schemas = [*getattr(self, "schemas", []), schema]
        if not self.answers:
            raise ModelUnavailable("scripted model has no answers left")
        a = self.answers.pop(0)
        text = a if isinstance(a, str) else json.dumps(a)
        return ModelReply(text, self.done_reason, estimate_tokens(" ".join(m["content"] for m in messages)),
                          estimate_tokens(text), 0.01)
