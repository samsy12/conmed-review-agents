"""Small file helpers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def load_dotenv() -> None:
    """Read a .env file into the environment if python-dotenv is installed; variables already set win."""
    try:
        from dotenv import load_dotenv as _load
    except ImportError:
        return
    _load()
