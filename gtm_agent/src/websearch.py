"""Shared open-web search (Tavily) + URL classification + keyword helpers.

Used by the research agents (map_channels = Agent 3, competitors = Agent 4). The discovery
agent (src.discover) keeps its own thin wrapper; this module is the common toolkit so the
new agents don't each re-implement the Tavily call and URL parsing.

Public web only. Live search needs TAVILY_API_KEY (in soultied.env); offline runs pass a
--mock JSON of the shape {"<query>": [ {title,url,content,score}, ... ], "*": [ ... ]}.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .envload import load_env

load_env()

ROOT = Path(__file__).resolve().parent.parent
TAVILY_URL = "https://api.tavily.com/search"
_WS = re.compile(r"\s+")


# --------------------------------------------------------------------------- text
def norm(s: str) -> str:
    return _WS.sub(" ", (s or "").strip().lower())


def collapse(s: str) -> str:
    return _WS.sub(" ", (s or "")).strip()


# --------------------------------------------------------------------------- search
def get_api_key() -> str:
    return os.getenv("TAVILY_API_KEY", "")


def tavily_search(query: str, *, depth: str = "basic", max_results: int = 6,
                  include_answer: bool = False, include_domains: list[str] | None = None,
                  api_key: str | None = None) -> list[dict]:
    import requests
    body = {
        "api_key": api_key or get_api_key(),
        "query": query,
        "search_depth": depth,
        "max_results": max_results,
        "include_answer": include_answer,
    }
    if include_domains:
        body["include_domains"] = include_domains
    r = requests.post(TAVILY_URL, json=body, timeout=45)
    r.raise_for_status()
    data = r.json()
    return [
        {"title": x.get("title", ""), "url": x.get("url", ""),
         "content": x.get("content", ""), "score": x.get("score", 0.0)}
        for x in data.get("results", [])
    ]


def load_mock(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def mock_search(query: str, mock: dict) -> list[dict]:
    return mock.get(query) or mock.get(norm(query)) or mock.get("*", [])


def search(query: str, *, mock: dict | None, api_key: str, depth: str = "basic",
           max_results: int = 6) -> list[dict]:
    """One entry point: mock if given, else live Tavily. Never raises — returns []."""
    try:
        if mock is not None:
            return mock_search(query, mock)
        return tavily_search(query, depth=depth, max_results=max_results,
                             api_key=api_key)
    except Exception as e:
        print(f"  search failed for {query!r}: {type(e).__name__}")
        return []


# --------------------------------------------------------------------------- URLs
_RE_SUB = re.compile(r"reddit\.com/r/([A-Za-z0-9_]+)", re.I)


def subreddit_of(url: str) -> str | None:
    m = _RE_SUB.search(url or "")
    return m.group(1) if m else None


def domain_of(url: str) -> str:
    m = re.search(r"https?://([^/]+)", url or "")
    d = (m.group(1).lower() if m else "")
    return d[4:] if d.startswith("www.") else d


def classify_url(url: str) -> str:
    """Coarse channel type: reddit | quora | youtube | substack | forum | web."""
    d = domain_of(url)
    u = (url or "").lower()
    if "reddit.com/r/" in u:
        return "reddit"
    if "quora.com" in d:
        return "quora"
    if "youtube.com" in d or "youtu.be" in d:
        return "youtube"
    if d.endswith("substack.com"):
        return "substack"
    if "forum" in u or "community" in d:
        return "forum"
    return "web"


# --------------------------------------------------------------------------- keywords
def relevant_keywords(cfg: dict, intents=("highest", "high"), cap: int = 50) -> list[str]:
    """The query base for the research agents: on-intent bank phrases + discovery seeds."""
    out: list[str] = []
    for spec in (cfg.get("keyword_bank") or {}).values():
        if spec.get("intent") in intents:
            out.extend(spec.get("phrases", []))
    out.extend(cfg.get("discovery", {}).get("seeds", []))
    seen: set[str] = set()
    uniq: list[str] = []
    for p in out:
        n = norm(p)
        if n and n not in seen:
            seen.add(n)
            uniq.append(p)
    return uniq[:cap]
