"""SafeResolve_1: an extension of SafeResolve (imported, never copied or changed).

    Diagnosis and every other model call   SafeResolve's model (config/harness.yml, qwen3:8b)
    Investigation + repair planning         a second model (config/sr1.yml models.repair, qwen2.5-coder:7b)

Investigation: the repair model proposes the top causes of the validated diagnosis, each with one read-only SQL check;
code checks the SQL (sr1/sqlguard.py), runs it on a disposable clone of the incident snapshot, and decides whether the
cause is confirmed from the check's own rule. A confirmed cause is given to repair planning as cited context; when
none is confirmed the incident escalates with the three checks on the card.
"""
from pathlib import Path

SR1_ROOT = Path(__file__).resolve().parents[1]
