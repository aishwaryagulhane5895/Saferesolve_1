"""Scrub text before any model, signature or card sees it (pure, no I/O).

The fault injector writes each planted fault to a folder named after the fault, and the loader's error quotes that
path, which would give the model the answer. So every local path and fault id is replaced with a placeholder in the
evidence, the health symptoms, the root error text and the signature. The file name at the end of a message (e.g.
olist_order_items_dataset.csv) is kept.

    scrub("MISSING FILE in E:\\work\\data\\faults\\FC-XYZ-99\\2026-11-10: orders.csv")
        -> "MISSING FILE in <path>: orders.csv"
"""
import re

# Windows paths, which may contain spaces ("E:\\Aishwarya work\\..."): from a drive letter (or a UNC \\\\server) up to
# the first ':' that ends the path, a quote, a newline or the end; single or escaped double backslashes.
_WIN_PATH = re.compile(r"(?:\b[A-Za-z]:|\\\\)(?:\\{1,2}[^\\:\n\"'<>|]+)+(?:\\{1,2})?")
# The injector's folders and fault ids, wherever they appear (also inside POSIX-style paths).
_FAULT_DIR = re.compile(r"(?i)[\w./\\-]*(?:data[\\/]+faults|\.ground_truth|data[\\/]+sf_bench[\\/]+batches)"
                        r"[\\/]+[\w.\\/-]*")
# Fault ids: FC-XYZ-99 / ex_code_01 / DM-CODE-03 (demo faults; any case, the shape is specific), and pipeline names
# FAULT_<ID> (upper case only, so ordinary words such as fault_class are never touched).
_FAULT_ID = re.compile(r"(?i:\b(?:FAULT_)?(?:FC|EX|DM)[-_][A-Z]+[-_]\d+\b)|\bFAULT_[A-Z0-9][A-Z0-9_.-]*")


def scrub(text):
    """Text with local paths and fault ids replaced; None and non-text pass through unchanged."""
    if not isinstance(text, str) or not text:
        return text
    t = _WIN_PATH.sub("<path>", text)
    t = _FAULT_DIR.sub("<path>", t)
    t = _FAULT_ID.sub("<fault>", t)
    return re.sub(r"(?:<path>\s*)+<path>", "<path>", t)


def leaks(text) -> list:
    """Fault ids or injector folders still present (for tests and checks)."""
    if not isinstance(text, str):
        return []
    return [m.group(0) for rx in (_FAULT_ID, _FAULT_DIR) for m in rx.finditer(text)]
