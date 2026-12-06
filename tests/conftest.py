"""Suite markers by folder (tests/smoke -> smoke, tests/integration -> integration, the rest -> unit) and the live
switch: tests marked `live` need Ollama and Snowflake and are skipped unless SR_LIVE=1."""
import os

import pytest


def pytest_collection_modifyitems(config, items):
    live = os.environ.get("SR_LIVE") == "1"
    skip = pytest.mark.skip(reason="live test: set SR_LIVE=1 (needs Ollama and the Snowflake read key)")
    for item in items:
        path = item.path.as_posix()
        item.add_marker("smoke" if "/tests/smoke/" in path else
                        "integration" if "/tests/integration/" in path else "unit")
        if "live" in item.keywords and not live:
            item.add_marker(skip)
