"""Offline search over the downloaded dbt and Snowflake documentation (config/docs.yml, knowledge/docs/).

The agents' search_docs tool. Pages were fetched once by scripts/fetch_docs.py; searching never touches the network,
so no incident detail leaves the machine and a frozen corpus gives the same results every run (its hash is shown with
every result). Pages are split into passages at headings, ranked with BM25 (title and heading words count double).

Results are reference text: they explain what dbt and Snowflake features and errors mean. They are not evidence about
the incident, so they are never cited, and like every tool result they are untrusted data, never instructions.
"""
import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from saferesolve.config import ROOT, load_yaml

_WORD = re.compile(r"[a-z0-9_]+")
_STOP = set("a an and are as at be by can for from has have how if in into is it its of on or that the this to was "
            "were what when where which will with you your not do does i".split())


def words(text: str) -> list:
    return [w for w in _WORD.findall((text or "").lower()) if w not in _STOP and len(w) > 1]


@dataclass
class Passage:
    source: str        # dbt / snowflake
    url: str
    title: str
    section: str
    text: str


def split_page(source: str, raw: str, size: int = 900) -> list:
    """A downloaded page (url/title header, '---', markdown text) → passages of about `size` chars, cut at headings."""
    head, _, body = raw.partition("\n---\n")
    meta = dict(l.split(": ", 1) for l in head.splitlines() if ": " in l)
    url, title = meta.get("url", ""), meta.get("title", "")
    out, section, buf = [], title, []

    def flush():
        text = "\n".join(buf).strip()
        while text:
            cut = text[:size]
            if len(text) > size and "\n" in cut[size // 2:]:
                cut = cut[: cut.rfind("\n")]
            out.append(Passage(source, url, title, section, cut.strip()))
            text = text[len(cut):].strip()

    for line in body.splitlines():
        if line.startswith("#"):
            flush()
            buf = []
            section = line.lstrip("#").strip() or section
        else:
            buf.append(line)
    flush()
    return [p for p in out if len(p.text) > 40]


class DocsIndex:
    def __init__(self, passages: list, version: str = "", k1: float = 1.4, b: float = 0.75):
        self.passages, self.version, self.k1, self.b = passages, version, k1, b
        self._tf = [Counter(words(p.text) + 2 * words(f"{p.title} {p.section}")) for p in passages]
        self._len = [sum(c.values()) for c in self._tf]
        self._avg = (sum(self._len) / len(self._len)) if self._len else 0
        df = Counter(w for c in self._tf for w in c)
        n = len(passages)
        self._idf = {w: math.log(1 + (n - d + 0.5) / (d + 0.5)) for w, d in df.items()}

    @classmethod
    def load(cls, corpus_dir=None, passage_chars: int = 900) -> "DocsIndex":
        corpus = Path(corpus_dir) if corpus_dir else ROOT / "knowledge" / "docs"
        passages, h = [], hashlib.sha256()
        for f in sorted(corpus.glob("*/*.md")):
            raw = f.read_text(encoding="utf-8")
            h.update(f.relative_to(corpus).as_posix().encode() + b"\0" + raw.encode())
            passages += split_page(f.parent.name, raw, passage_chars)
        return cls(passages, h.hexdigest()[:12] if passages else "")

    @classmethod
    def from_config(cls, config_dir=None):
        """The index from config/docs.yml, or None when it is switched off or nothing has been downloaded yet."""
        try:
            cfg = load_yaml("docs.yml", config_dir)
        except Exception:
            return None
        if not cfg.get("enabled", True):
            return None
        idx = cls.load(ROOT / cfg.get("corpus_dir", "knowledge/docs"), int(cfg.get("passage_chars", 900)))
        idx.results = int(cfg.get("results", 3))
        return idx if idx.passages else None

    def search(self, query: str, k: int = 3, source: str = None) -> list:
        q = words(query)[:30]
        scored = []
        for i, (tf, ln) in enumerate(zip(self._tf, self._len)):
            if source and self.passages[i].source != source:
                continue
            s = sum(self._idf.get(w, 0) * tf[w] * (self.k1 + 1) /
                    (tf[w] + self.k1 * (1 - self.b + self.b * ln / (self._avg or 1))) for w in q if tf[w])
            if s > 0:
                scored.append((s, i))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [self.passages[i] for _, i in scored[:k]]

    def render(self, query: str, source: str = None) -> str:
        """Tool output: the top passages with their page and section, marked as reference text."""
        source = (source or "").lower() or None
        if source not in (None, "dbt", "snowflake"):
            return "error: source must be dbt or snowflake (or left out)"
        hits = self.search(str(query)[:200], getattr(self, "results", 3), source)
        if not hits:
            return f"[docs {self.version}] nothing found for {query!r}; try other words (feature or error name)"
        out = [f"[docs {self.version}, reference text about {source or 'dbt and snowflake'}; not incident evidence, "
               "do not cite]"]
        for n, p in enumerate(hits, 1):
            out.append(f"({n}) {p.source} · {p.title} › {p.section}\n{p.url}\n{p.text}")
        return "\n\n".join(out)
