"""Load config.yaml and .env. Single source of truth for the scrape layer."""
from __future__ import annotations

import os
from pathlib import Path

import yaml

from .envload import load_env

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.yaml"
DATA_DIR = ROOT / "data"
EXPORT_DIR = DATA_DIR / "exports"
LOG_DIR = ROOT / "logs"
DB_PATH = DATA_DIR / "soultied.db"


def load_config(path: Path = CONFIG_PATH) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def load_credentials() -> dict:
    """Read Reddit OAuth creds from .env / environment. Not needed in --mock mode."""
    load_env()
    return {
        "client_id": os.getenv("REDDIT_CLIENT_ID", ""),
        "client_secret": os.getenv("REDDIT_CLIENT_SECRET", ""),
    }


def ensure_dirs() -> None:
    for d in (DATA_DIR, EXPORT_DIR, LOG_DIR):
        d.mkdir(parents=True, exist_ok=True)
