"""Tiny project configuration helpers (no third-party dependencies)."""

from __future__ import annotations

import os
from pathlib import Path


def load_dotenv(path: str | Path) -> None:
    """Load simple KEY=VALUE lines from a .env file without overriding real env vars.

    This deliberately does not do variable interpolation or command substitution.
    """

    file = Path(path)
    if not file.is_file():
        return
    for raw_line in file.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value
