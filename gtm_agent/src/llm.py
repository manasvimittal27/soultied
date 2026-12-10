"""Shared LLM client for the content subsystem.

OpenAI-first (founder's choice), falls back to Anthropic, then to 'no key' so callers
use their own template fallback. One method: .complete(system, user, ...) -> str.
Keys are read from .env (OPENAI_API_KEY / ANTHROPIC_API_KEY).
"""
from __future__ import annotations

import os
from pathlib import Path

from .envload import load_env

ROOT = Path(__file__).resolve().parent.parent
load_env()


class LLM:
    def __init__(self, model: str | None = None, prefer: str = "openai"):
        self.openai_key = os.getenv("OPENAI_API_KEY")
        self.anthropic_key = os.getenv("ANTHROPIC_API_KEY")
        if prefer == "openai" and self.openai_key:
            self.provider, self.model = "openai", model or "gpt-4o-mini"
        elif self.anthropic_key:
            self.provider, self.model = "anthropic", model or "claude-haiku-5-5"
        elif self.openai_key:
            self.provider, self.model = "openai", model or "gpt-4o-mini"
        else:
            self.provider, self.model = None, None
        self.name = f"llm:{self.model}" if self.provider else "template(no-key)"
        # live-call telemetry so callers can tell a real success from a silent fallback
        self.calls = 0
        self.ok = 0
        self.failures = 0
        self.last_error: str | None = None

    @property
    def available(self) -> bool:
        return self.provider is not None

    @property
    def healthy(self) -> bool:
        """True only once at least one live call has actually succeeded."""
        return self.ok > 0

    # transient failures worth retrying (network blips, rate limits, 5xx);
    # permanent ones (401/403/400) are raised immediately so we don't spin.
    _RETRY_HTTP = {429, 500, 502, 503, 504}

    def _is_transient(self, e: Exception) -> bool:
        import requests
        if isinstance(e, (requests.ConnectionError, requests.Timeout)):
            return True
        if isinstance(e, requests.HTTPError) and e.response is not None:
            return e.response.status_code in self._RETRY_HTTP
        return False

    def complete(self, system: str, user: str, json_mode: bool = False,
                 max_tokens: int = 700, temperature: float = 0.8,
                 retries: int = 3) -> str:
        """Completion with backoff on transient errors. Raises once retries are spent
        (or immediately on a permanent error) so the caller can fall back."""
        import random
        import time
        self.calls += 1
        for attempt in range(retries + 1):
            try:
                out = self._complete(system, user, json_mode, max_tokens, temperature)
                self.ok += 1
                return out
            except Exception as e:
                self.last_error = self._explain(e)
                if attempt < retries and self._is_transient(e):
                    time.sleep(min(2 ** attempt, 8) + random.uniform(0, 0.5))
                    continue
                self.failures += 1
                raise

    @staticmethod
    def _explain(e: Exception) -> str:
        import requests
        if isinstance(e, requests.HTTPError) and e.response is not None:
            code = e.response.status_code
            try:
                msg = e.response.json().get("error", {}).get("message", "")
            except Exception:
                msg = ""
            hint = {401: "key invalid/expired", 429: "rate-limited or out of quota",
                    403: "key lacks access"}.get(code, "")
            return f"HTTP {code} {hint}: {msg}".strip()
        return f"{type(e).__name__}: {e}"

    def _complete(self, system: str, user: str, json_mode: bool = False,
                  max_tokens: int = 700, temperature: float = 0.8) -> str:
        import requests
        if self.provider == "openai":
            body = {
                "model": self.model, "temperature": temperature,
                "messages": [{"role": "system", "content": system},
                             {"role": "user", "content": user}],
            }
            if json_mode:
                body["response_format"] = {"type": "json_object"}
            r = requests.post("https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {self.openai_key}",
                         "content-type": "application/json"},
                json=body, timeout=60)
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"].strip()

        if self.provider == "anthropic":
            r = requests.post("https://api.anthropic.com/v1/messages",
                headers={"x-api-key": self.anthropic_key,
                         "anthropic-version": "2023-06-01",
                         "content-type": "application/json"},
                json={"model": self.model, "max_tokens": max_tokens,
                      "system": system,
                      "messages": [{"role": "user", "content": user}]},
                timeout=60)
            r.raise_for_status()
            return r.json()["content"][0]["text"].strip()

        raise RuntimeError("no LLM key configured")
