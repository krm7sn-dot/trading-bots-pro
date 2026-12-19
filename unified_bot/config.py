"""Explicit, isolated configuration snapshots for unified trading engines."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from collections.abc import Mapping
from collections import ChainMap
from functools import lru_cache
import os


ROOT = Path(__file__).resolve().parents[1]
_ACTIVE_ENGINE_ENV: ContextVar[Mapping[str, str] | None] = ContextVar(
    "zaqora_active_engine_environment", default=None
)


def _read_env_file(path: Path, values: dict[str, str]) -> None:
    """Add dotenv-style defaults without overriding inherited/process values."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def load_root_environment(path: Path | None = None) -> dict[str, str]:
    """Return a root environment snapshot; never mutate os.environ."""
    values = dict(os.environ)
    _read_env_file(path or ROOT / ".env", values)
    return values


@dataclass(frozen=True)
class EngineConfig:
    """Immutable environment snapshot owned by one engine."""
    name: str
    values: Mapping[str, str]

    def get(self, key: str, default: str = "") -> str:
        return str(self.values.get(key, default))


def load_engine_config(name: str, base: Mapping[str, str]) -> EngineConfig:
    """Build an engine-specific snapshot with local dotenv defaults."""
    if name not in {"gold", "forex"}:
        raise ValueError("Unsupported engine configuration.")
    values = dict(base)
    project = ROOT / ("gold_bot" if name == "gold" else "qawi_bot")
    _read_env_file(project / ".env", values)
    if name == "gold":
        _read_env_file(Path.home() / "gold_bot" / ".gold_env", values)
    values["ZAQORA_UNIFIED_MODE"] = "1"
    values["ZAQORA_ENGINE_NAME"] = name
    return EngineConfig(name=name, values=MappingProxyType(values))


@lru_cache(maxsize=2)
def _standalone_engine_defaults(name: str) -> dict[str, str]:
    if name not in {"gold", "forex"}:
        raise ValueError("Unsupported engine configuration.")
    defaults: dict[str, str] = {}
    _read_env_file(ROOT / ".env", defaults)
    project = ROOT / ("gold_bot" if name == "gold" else "qawi_bot")
    _read_env_file(project / ".env", defaults)
    if name == "gold":
        _read_env_file(Path.home() / "gold_bot" / ".gold_env", defaults)
    return defaults


def current_engine_environment(name: str | None = None) -> Mapping[str, str]:
    """Return the scoped snapshot, or a non-mutating standalone env + dotenv view."""
    active = _ACTIVE_ENGINE_ENV.get()
    if active is not None:
        return active
    if name is None:
        return os.environ
    return ChainMap(os.environ, _standalone_engine_defaults(name))


@contextmanager
def engine_environment_scope(config: EngineConfig):
    """Expose one engine's immutable settings during its import/initialization."""
    token = _ACTIVE_ENGINE_ENV.set(config.values)
    try:
        yield
    finally:
        _ACTIVE_ENGINE_ENV.reset(token)


def engine_env_get(key: str, default: str = "", environ: Mapping[str, str] | None = None) -> str:
    env = environ if environ is not None else _ACTIVE_ENGINE_ENV.get()
    if env is None:
        env = os.environ
    return str(env.get(key, default))


@dataclass(frozen=True)
class UnifiedConfig:
    token: str
    admin_id: int
    td_api_key: str
    dry_run: bool = True


def parse_bool(value: str | None, *, name: str, default: bool = True) -> bool:
    normalized = str(value).strip().lower() if value is not None else ("1" if default else "0")
    if not normalized:
        raise ValueError(f"{name} must not be empty.")
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be one of: 1, 0, true, false, yes, no, on, off.")


def load_config(environ: Mapping[str, str] | None = None) -> UnifiedConfig:
    """Load required credentials from an explicit snapshot without leaking values."""
    env = os.environ if environ is None else environ
    token = str(env.get("ZAQORA_BOT_TOKEN", "")).strip()
    admin_text = str(env.get("ADMIN_ID", "")).strip()
    td_api_key = str(env.get("TD_API_KEY", "")).strip()
    if not token:
        raise ValueError("ZAQORA_BOT_TOKEN is required.")
    if not admin_text.isdigit() or int(admin_text) <= 0:
        raise ValueError("ADMIN_ID must be a positive Telegram user ID.")
    if not td_api_key:
        raise ValueError("TD_API_KEY is required.")
    dry_run = parse_bool(env.get("UNIFIED_DRY_RUN"), name="UNIFIED_DRY_RUN", default=True)
    return UnifiedConfig(token=token, admin_id=int(admin_text), td_api_key=td_api_key, dry_run=dry_run)
