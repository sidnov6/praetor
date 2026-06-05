"""Shared deterministic extraction helpers for the document-heavy agents.

These keep findings grounded in the source text: every match returns a verbatim
snippet and the document it came from, so the resulting Finding can cite a
document + locator. The LLM is used afterwards only to narrate."""
from __future__ import annotations

import re
from typing import Iterable, Optional


def clause_snippet(text: str, pattern: str, window: int = 220) -> Optional[str]:
    m = re.search(pattern, text, re.I)
    if not m:
        return None
    start = max(0, m.start() - window // 3)
    end = min(len(text), m.end() + window)
    return re.sub(r"\s+", " ", text[start:end]).strip()


def find_clause(docs: Iterable[dict], pattern: str) -> list[tuple[dict, str]]:
    """Return (doc, snippet) for each document whose text matches `pattern`."""
    out = []
    for d in docs:
        snip = clause_snippet(d.get("raw_text", ""), pattern)
        if snip:
            out.append((d, snip))
    return out


def locate_line(text: str, pattern: str) -> str:
    """A clause/section locator like 'clause 8.1' near the match, if present."""
    m = re.search(pattern, text, re.I)
    if not m:
        return ""
    head = text[max(0, m.start() - 120):m.start() + 40]
    sect = re.findall(r"(?:clause|section|art\.?|article|§)\s*\d+(?:\.\d+)*", head, re.I)
    return sect[-1] if sect else ""


def parse_table(raw_text: str) -> list[dict]:
    """Reconstruct rows from a CSV rendered by the parser ('a | b | c')."""
    lines = [ln for ln in raw_text.splitlines() if " | " in ln]
    if not lines:
        return []
    header = [h.strip() for h in lines[0].split(" | ")]
    rows = []
    for ln in lines[1:]:
        cells = [c.strip() for c in ln.split(" | ")]
        if len(cells) < 2:
            continue
        rows.append({header[i] if i < len(header) else f"col{i}": cells[i]
                     for i in range(len(cells))})
    return rows


def num(val: str) -> Optional[float]:
    if val is None:
        return None
    s = str(val).replace(",", "").replace("€", "").replace("%", "").strip()
    s = s.replace("(", "-").replace(")", "")
    try:
        return float(s)
    except ValueError:
        return None
