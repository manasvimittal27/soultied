"""Environment loading for the Soultied stack.

Files, loaded in order (later ones override):
  0. ../.env         — the main Soultied repo's .env (one key file for the whole repo).
  1. .env            — Reddit OAuth creds (Stage 1 scraper).
  2. soultied.env    — the content/discovery keys: OPENAI_API_KEY, TAVILY_API_KEY.

soultied.env values OVERRIDE .env, but EMPTY values are skipped — so a half-filled
soultied.env can never wipe a working key. Either file may be absent.
"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
ENV_PATHS = (ROOT.parent / ".env", ROOT / ".env", ROOT / "soultied.env")


def load_env() -> None:
    if os.environ.get("GTM_AGENT_NO_ENV"):   # offline snapshot runs: never pick up a key
        return
    for p in ENV_PATHS:
        if not p.exists():
            continue
        for k, v in dotenv_values(p).items():
            if v:                       # skip None/empty: a blank line never overrides
                os.environ[k] = v
