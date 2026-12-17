"""Local user configuration for the optional DeepSeek-compatible agent."""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from threading import RLock


DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-v4-pro"
DEFAULT_TEMPERATURE = 0.2
MAX_TEMPERATURE = 2.0

_CONFIG_LOCK = RLock()
CONFIG_DIR = Path.home() / ".perfcattle"
CONFIG_PATH = CONFIG_DIR / "agent.json"


@dataclass(frozen=True)
class AgentConfig:
    api_key: str | None
    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    temperature: float = DEFAULT_TEMPERATURE

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def public_dict(self) -> dict:
        return {
            "configured": self.configured,
            "has_key": self.configured,
            "key_hint": mask_key(self.api_key),
            "base_url": self.base_url,
            "model": self.model,
            "temperature": self.temperature,
            "config_path": str(CONFIG_PATH),
        }


def mask_key(api_key: str | None) -> str:
    if not api_key:
        return ""
    if len(api_key) <= 4:
        return "*" * len(api_key)
    return f"{api_key[:3]}...{api_key[-4:]}"


def _read_file() -> dict:
    if not CONFIG_PATH.exists():
        return {}
    try:
        payload = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _normalise_temperature(value, default: float = DEFAULT_TEMPERATURE) -> float:
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return default
    if not (0.0 <= numeric <= MAX_TEMPERATURE):
        return default
    return numeric


def load_config() -> AgentConfig:
    """Load the saved user config, falling back to environment variables."""
    with _CONFIG_LOCK:
        stored = _read_file()
    if "api_key" in stored:
        api_key = stored.get("api_key") or None
    else:
        api_key = os.getenv("DEEPSEEK_API_KEY") or None
    base_url = (
        stored.get("base_url")
        or os.getenv("DEEPSEEK_BASE_URL")
        or DEFAULT_BASE_URL
    )
    model = stored.get("model") or os.getenv("DEEPSEEK_MODEL") or DEFAULT_MODEL
    temperature = _normalise_temperature(
        stored.get("temperature", os.getenv("DEEPSEEK_TEMPERATURE"))
    )
    return AgentConfig(
        api_key=str(api_key).strip() or None if api_key else None,
        base_url=str(base_url).strip().rstrip("/") or DEFAULT_BASE_URL,
        model=str(model).strip() or DEFAULT_MODEL,
        temperature=temperature,
    )


def save_config(
    *,
    api_key: str | None = None,
    clear_api_key: bool = False,
    base_url: str | None = None,
    model: str | None = None,
    temperature: float | None = None,
) -> AgentConfig:
    """Persist user configuration atomically to the user's home directory.

    An omitted ``api_key`` keeps the previously saved key. Pass
    ``clear_api_key=True`` to remove it.
    """
    with _CONFIG_LOCK:
        stored = _read_file()
        if clear_api_key:
            stored["api_key"] = ""
        elif api_key is not None:
            cleaned = str(api_key).strip()
            if cleaned:
                stored["api_key"] = cleaned
        if base_url is not None and str(base_url).strip():
            stored["base_url"] = str(base_url).strip().rstrip("/")
        if model is not None and str(model).strip():
            stored["model"] = str(model).strip()
        if temperature is not None:
            stored["temperature"] = _normalise_temperature(temperature)

        config_dir = CONFIG_PATH.parent
        config_dir.mkdir(parents=True, exist_ok=True)
        fd, temp_path = tempfile.mkstemp(
            prefix="agent.", suffix=".tmp", dir=str(config_dir)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(stored, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.chmod(temp_path, 0o600)
            except OSError:
                pass
            os.replace(temp_path, CONFIG_PATH)
        finally:
            if os.path.exists(temp_path):
                os.unlink(temp_path)
    return load_config()
