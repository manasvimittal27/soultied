"""Alignment scoring for discovery — how close is a candidate to Soultied's core?

Two metrics, same interface:
  - EMBEDDINGS (real path, founder's choice): OpenAI text-embedding-3-small via raw
    requests (no SDK, same style as llm.py), then cosine similarity to the value-prop
    anchors. Needs OPENAI_API_KEY in .env.
  - LEXICAL (offline fallback / --no-embed): token-overlap (Jaccard) similarity, so the
    pipeline still runs and is testable with no key and zero spend. Scores run lower, so
    it uses its own thresholds; the report always says which method was used.

A candidate's score = its MAX similarity to ANY anchor (we only need it to be about one
of the things we care about, not all of them).
"""
from __future__ import annotations

import math
import os
import re
from pathlib import Path

from .envload import load_env

ROOT = Path(__file__).resolve().parent.parent
load_env()

_TOKEN = re.compile(r"[a-z][a-z'+-]*")
EMBED_MODEL = "text-embedding-3-small"


# --------------------------------------------------------------------------- lexical
def _tokens(s: str) -> set[str]:
    return set(_TOKEN.findall((s or "").lower()))


def lexical_sim(a: str, b: str) -> float:
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


# --------------------------------------------------------------------------- cosine
def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


class Embedder:
    """OpenAI embeddings via raw requests; .available is False with no key."""

    def __init__(self, enabled: bool = True):
        self.key = os.getenv("OPENAI_API_KEY") if enabled else None
        self.method = "embeddings" if self.key else "lexical"

    @property
    def available(self) -> bool:
        return self.key is not None

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Batched embedding. Raises on API/transport error (caller may fall back)."""
        import requests
        vecs: list[list[float]] = []
        for i in range(0, len(texts), 128):          # API batch limit safety
            batch = [t[:8000] for t in texts[i:i + 128]]
            r = requests.post(
                "https://api.openai.com/v1/embeddings",
                headers={"Authorization": f"Bearer {self.key}",
                         "content-type": "application/json"},
                json={"model": EMBED_MODEL, "input": batch},
                timeout=60,
            )
            r.raise_for_status()
            data = sorted(r.json()["data"], key=lambda d: d["index"])
            vecs.extend(d["embedding"] for d in data)
        return vecs


class Aligner:
    """Scores candidate strings against the value-prop anchors.

    thresholds: (min_keep, strong) chosen per method, since lexical scores run lower.
    Returns, for each candidate: {score, tier (strong|priority|below), best_anchor, method}.
    """

    # default thresholds (used when callers pass None).
    EMB = (0.35, 0.55)
    LEX = (0.12, 0.25)          # lexical Jaccard runs lower, so its own band

    def __init__(self, anchors: list[str], enabled: bool = True,
                 min_keep: float | None = None, strong: float | None = None):
        # min_keep/strong are the EMBEDDING thresholds (e.g. from config). The lexical
        # path always uses its own LEX band, never the embedding numbers — otherwise an
        # offline/--no-embed run would apply cosine thresholds to Jaccard and keep almost
        # nothing.
        self.anchors = anchors
        self.embedder = Embedder(enabled=enabled)
        self.method = self.embedder.method
        self._emb = (min_keep if min_keep is not None else self.EMB[0],
                     strong if strong is not None else self.EMB[1])
        self._apply_method_thresholds()
        self._anchor_vecs: list[list[float]] | None = None

    def _apply_method_thresholds(self):
        self.min_keep, self.strong = (
            self._emb if self.method == "embeddings" else self.LEX)

    def _prepare(self):
        if self.method == "embeddings" and self._anchor_vecs is None:
            try:
                self._anchor_vecs = self.embedder.embed(self.anchors)
            except Exception as e:
                print(f"  (embedding anchors failed: {type(e).__name__}; "
                      f"falling back to lexical)")
                self.method = "lexical"
                self._apply_method_thresholds()

    def score(self, candidates: list[str]) -> list[dict]:
        self._prepare()
        out: list[dict] = []
        if self.method == "embeddings":
            try:
                cand_vecs = self.embedder.embed(candidates)
            except Exception as e:
                print(f"  (embedding candidates failed: {type(e).__name__}; "
                      f"falling back to lexical)")
                self.method = "lexical"
                self._apply_method_thresholds()
                return self.score(candidates)
            for text, v in zip(candidates, cand_vecs):
                best_s, best_a = 0.0, ""
                for a, av in zip(self.anchors, self._anchor_vecs):
                    s = cosine(v, av)
                    if s > best_s:
                        best_s, best_a = s, a
                out.append(self._row(text, best_s, best_a))
        else:
            for text in candidates:
                best_s, best_a = 0.0, ""
                for a in self.anchors:
                    s = lexical_sim(text, a)
                    if s > best_s:
                        best_s, best_a = s, a
                out.append(self._row(text, best_s, best_a))
        return out

    def _row(self, text: str, score: float, anchor: str) -> dict:
        tier = "strong" if score >= self.strong else (
            "priority" if score >= self.min_keep else "below")
        return {"text": text, "score": round(score, 3), "tier": tier,
                "best_anchor": anchor, "method": self.method}
