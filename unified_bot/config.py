"""Explicit, isolated configuration snapshots for unified trading engines."""
from __future__ import annotations

from collections import ChainMap
from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import lru_cache
import os
from pathlib import Path
from types import MappingProxyType

from config_utils import add_env_file_defaults

ROOT = Path(__file__).resolve().parents[1]
_ACTIVE_ENGINE_ENV: ContextVar[Mapping[str, str] | None] = ContextVar(
    "zaqora_active_engine_environment", default=None
)


def _read_env_file(path: Path, values: dict[str, str]) -> None:
    """Compatibility wrapper around the shared dotenv-default parser."""
    add_env_file_defaults(path, values)


def _is_foreign_engine_setting(name: str, key: str) -> bool:
    """Return whether a setting belongs exclusively to the other engine."""
    normalized = str(key).upper()
    if name == "gold":
        prefixes = ("QAWI_", "FOREX_", "FX_", "MARSHAL_")
    elif name == "forex":
        prefixes = ("GOLD_",)
    else:
        raise ValueError("Unsupported engine configuration.")
    return normalized.startswith(prefixes)


def _without_foreign_engine_settings(name: str, values: Mapping[str, str]) -> dict[str, str]:
    return {
        key: value
        for key, value in values.items()
        if not _is_foreign_engine_setting(name, key)
    }

def load_root_environment(path: Path | None = None) -> dict[str, str]:
    values = dict(os.environ)
    _read_env_file(path or ROOT / ".env", values)
    return values


@dataclass(frozen=True)
class EngineConfig:
    name: str
    values: Mapping[str, str]

    def __post_init__(self) -> None:
        if self.name not in {"gold", "forex"}:
            raise ValueError("Unsupported engine configuration.")
        if not isinstance(self.values, Mapping):
            raise TypeError("EngineConfig.values must be a mapping.")
        if any(not isinstance(k, str) or not isinstance(v, str)
               for k, v in self.values.items()):
            raise TypeError("EngineConfig keys and values must be strings.")
        object.__setattr__(
            self, "values",
            MappingProxyType(_without_foreign_engine_settings(self.name, self.values)),
        )

    def __repr__(self) -> str:
        return f"EngineConfig(name={self.name!r}, keys={tuple(sorted(self.values))!r})"

    def get(self, key: str, default: str = "") -> str:
        return str(self.values.get(key, default))


def load_engine_config(name: str, base: Mapping[str, str]) -> EngineConfig:
    if name not in {"gold", "forex"}:
        raise ValueError("Unsupported engine configuration.")
    values = dict(base)
    project = ROOT / ("gold_bot" if name == "gold" else "qawi_bot")
    _read_env_file(project / ".env", values)
    if name == "gold":
        _read_env_file(Path.home() / "gold_bot" / ".gold_env", values)
    values = _without_foreign_engine_settings(name, values)
    values["ZAQORA_UNIFIED_MODE"] = "1"
    values["ZAQORA_ENGINE_NAME"] = name
    return EngineConfig(name=name, values=values)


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
    return _without_foreign_engine_settings(name, defaults)


def current_engine_environment(name: str | None = None) -> Mapping[str, str]:
    active = _ACTIVE_ENGINE_ENV.get()
    if active is not None:
        active_name = active.get("ZAQORA_ENGINE_NAME")
        if name is not None and active_name not in (None, name):
            raise ValueError("Requested engine does not match the active configuration scope.")
        return active
    if name is None:
        return os.environ
    if name not in {"gold", "forex"}:
        raise ValueError("Unsupported engine configuration.")
    process_values = _without_foreign_engine_settings(name, os.environ)
    return ChainMap(process_values, _standalone_engine_defaults(name))


@contextmanager
def engine_environment_scope(config: EngineConfig):
    scoped = _without_foreign_engine_settings(config.name, config.values)
    scoped.setdefault("ZAQORA_ENGINE_NAME", config.name)
    token = _ACTIVE_ENGINE_ENV.set(MappingProxyType(scoped))
    try:
        yield
    finally:
        _ACTIVE_ENGINE_ENV.reset(token)


def engine_env_get(key: str, default: str = "", environ: Mapping[str, str] | None = None) -> str:
    """Read a setting without crossing an active engine's namespace boundary."""
    active = _ACTIVE_ENGINE_ENV.get()
    if active is not None:
        active_name = active.get("ZAQORA_ENGINE_NAME")
        if active_name in {"gold", "forex"} and _is_foreign_engine_setting(active_name, key):
            raise ValueError(
                f"{active_name} configuration cannot access a setting owned by the other engine."
            )
        env = active if environ is None else environ
    else:
        env = os.environ if environ is None else environ
    return str(env.get(key, default))


@dataclass(frozen=True)
class UnifiedConfig:
    token: str = field(repr=False)
    admin_id: int
    td_api_key: str = field(repr=False)
    dry_run: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.token, str) or not self.token.strip():
            raise ValueError("ZAQORA_BOT_TOKEN is required.")
        if isinstance(self.admin_id, bool) or not isinstance(self.admin_id, int) or self.admin_id <= 0:
            raise ValueError("ADMIN_ID must be a positive Telegram user ID.")
        if not isinstance(self.td_api_key, str) or not self.td_api_key.strip():
            raise ValueError("TD_API_KEY is required.")
        if not isinstance(self.dry_run, bool):
            raise TypeError("dry_run must be a bool.")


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
