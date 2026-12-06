"""One call to each model through the same client SafeResolve uses (run inside the container, Ollama on the host).

    python scripts/smoke_models.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from saferesolve.agent.llm import LLMError, Usage, run_call  # noqa: E402
from saferesolve.config import load_yaml  # noqa: E402
from saferesolve.agent.models import build_models, load_config  # noqa: E402


def main() -> int:
    models = build_models(load_yaml("harness.yml") or {}, load_config())
    ok = True
    for role, (client, settings) in models.items():
        try:
            out = run_call(client, [{"role": "user", "content": 'Reply with exactly {"ok": true, "role": "%s"}' % role}],
                           settings, Usage(), f"smoke_{role}")
            print(f"{role:7} {settings.model:24} ok   {out}")
        except LLMError as e:
            ok = False
            print(f"{role:7} {settings.model:24} FAIL {e}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
