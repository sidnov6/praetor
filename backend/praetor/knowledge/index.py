"""Hybrid retrieval index: BM25 (keyword) + a hashing embedding (semantic-ish),
score-fused. Dependency-light and fully offline so the demo always runs.

Production swap: replace the hashing embedding with Azure OpenAI / sentence
embeddings and BM25 with Azure AI Search hybrid queries — the interface is the
same (`add` then `search`).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Optional

import numpy as np

try:
    from rank_bm25 import BM25Okapi
except Exception:  # pragma: no cover
    BM25Okapi = None  # type: ignore

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_DIM = 512


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def _embed(text: str) -> np.ndarray:
    """Deterministic hashing embedding: tf-weighted hashing trick, L2-normalised."""
    vec = np.zeros(_DIM, dtype=np.float32)
    toks = _tokenize(text)
    if not toks:
        return vec
    for tok in toks:
        h = hash(tok)
        idx = h % _DIM
        sign = 1.0 if (h >> 16) & 1 else -1.0
        vec[idx] += sign
    norm = float(np.linalg.norm(vec))
    return vec / norm if norm else vec


@dataclass
class Hit:
    chunk_id: str
    document_id: str
    text: str
    score: float
    meta: dict


class HybridIndex:
    def __init__(self):
        self._chunks: list[dict] = []
        self._bm25 = None
        self._matrix: Optional[np.ndarray] = None

    @property
    def size(self) -> int:
        return len(self._chunks)

    def add(self, chunks: list[dict]) -> None:
        """chunks: dicts with id, document_id, text, meta."""
        self._chunks.extend(chunks)
        self._rebuild()

    def _rebuild(self) -> None:
        if not self._chunks:
            return
        corpus = [_tokenize(c["text"]) for c in self._chunks]
        if BM25Okapi is not None:
            self._bm25 = BM25Okapi(corpus)
        self._matrix = np.vstack([_embed(c["text"]) for c in self._chunks])

    def search(self, query: str, k: int = 6, alpha: float = 0.5) -> list[Hit]:
        """alpha blends semantic (alpha) and keyword (1-alpha) scores."""
        if not self._chunks:
            return []
        n = len(self._chunks)

        # semantic leg
        qv = _embed(query)
        sem = (self._matrix @ qv) if self._matrix is not None else np.zeros(n)
        sem = _minmax(sem)

        # keyword leg
        if self._bm25 is not None:
            kw = np.asarray(self._bm25.get_scores(_tokenize(query)), dtype=np.float32)
        else:
            kw = np.array([_overlap(query, c["text"]) for c in self._chunks], dtype=np.float32)
        kw = _minmax(kw)

        fused = alpha * sem + (1 - alpha) * kw
        order = np.argsort(-fused)[:k]
        return [
            Hit(chunk_id=self._chunks[i]["id"],
                document_id=self._chunks[i].get("document_id", ""),
                text=self._chunks[i]["text"],
                score=float(fused[i]),
                meta=self._chunks[i].get("meta", {}))
            for i in order if fused[i] > 0
        ]


def _minmax(arr: np.ndarray) -> np.ndarray:
    if arr.size == 0:
        return arr
    lo, hi = float(arr.min()), float(arr.max())
    if math.isclose(hi, lo):
        return np.zeros_like(arr)
    return (arr - lo) / (hi - lo)


def _overlap(query: str, text: str) -> float:
    q = set(_tokenize(query))
    t = set(_tokenize(text))
    return len(q & t) / (len(q) or 1)
