"""Tiny project configuration helpers (no third-party dependencies)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


DEFAULT_REALTIME_MODEL = "qwen3.8-omni-flash-realtime"
DEFAULT_REALTIME_REGION = "cn-beijing"


def env_text(name: str, default: str = "") -> str:
    """Read a stripped environment string, falling back when it is empty."""

    return os.environ.get(name, "").strip() or default


@dataclass(frozen=True)
class RealtimeConfig:
    """Immutable snapshot of the Qwen realtime settings in the environment."""

    model: str
    workspace: str
    region: str
    api_key: str

    @classmethod
    def from_env(cls) -> "RealtimeConfig":
        return cls(
            model=env_text("SUPERDIVE_REALTIME_MODEL", DEFAULT_REALTIME_MODEL),
            workspace=env_text("SUPERDIVE_REALTIME_WORKSPACE"),
            region=env_text("SUPERDIVE_REALTIME_REGION", DEFAULT_REALTIME_REGION),
            api_key=env_text("SUPERDIVE_REALTIME_API_KEY"),
        )

    @property
    def configured(self) -> bool:
        return bool(self.api_key)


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


def _env_quote(value: str) -> str:
    text = str(value)
    if text == "" or any(ch in text for ch in ' #"\n\r\t'):
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return text


def update_dotenv(path: str | Path, values: dict[str, str]) -> None:
    """Update or append KEY=VALUE lines in .env, preserving comments and other keys."""

    file = Path(path)
    lines = file.read_text(encoding="utf-8-sig").splitlines() if file.is_file() else []
    seen: set[str] = set()
    output: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.partition("=")[0].strip()
            if key.startswith("export "):
                key = key[len("export "):].strip()
            if key in values:
                output.append(f"{key}={_env_quote(values[key])}")
                seen.add(key)
                continue
        output.append(line)
    for key, value in values.items():
        if key not in seen:
            output.append(f"{key}={_env_quote(value)}")
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("\n".join(output).rstrip() + "\n", encoding="utf-8")
