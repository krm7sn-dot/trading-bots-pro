"""Qawi/Forex-only environment configuration."""
from __future__ import annotations

import os
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from types import MappingProxyType
from typing import Iterator, Mapping

QAWI_DIR = Path(__file__).resolve().parent
QAWI_ENV_FILE = QAWI_DIR / ".env"
_ACTIVE_QAWI_ENV: ContextVar[Mapping[str, str] | None] = ContextVar(
    "qawi_bot_active_environment", default=None
)


@contextmanager
def engine_environment_scope(environ: Mapping[str, str]) -> Iterator[Mapping[str, str]]:
    """Temporarily bind an explicit immutable Qawi config snapshot."""
    snapshot = MappingProxyType(dict(environ))
    token = _ACTIVE_QAWI_ENV.set(snapshot)
    try:
        yield snapshot
    finally:
        _ACTIVE_QAWI_ENV.reset(token)


def load_qawi_environment(
    environ: Mapping[str, str] | None = None,
    env_file: Path | None = None,
) -> Mapping[str, str]:
    """Return an immutable Qawi environment; never read the root or Gold dotenv."""
    values = dict(os.environ if environ is None else environ)
    path = QAWI_ENV_FILE if env_file is None else Path(env_file)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []

    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            values.setdefault(key, value)

    return MappingProxyType(values)


def current_engine_environment(name: str | None = None) -> Mapping[str, str]:
    if name not in (None, "forex", "qawi"):
        raise ValueError("Qawi configuration cannot load another engine.")
    scoped = _ACTIVE_QAWI_ENV.get()
    return scoped if scoped is not None else load_qawi_environment()


def engine_env_get(
    key: str,
    default: str = "",
    environ: Mapping[str, str] | None = None,
) -> str:
    env = environ if environ is not None else os.environ
    return str(env.get(key, default))


def parse_bool(
    value: str | None,
    *,
    name: str,
    default: bool = True,
) -> bool:
    normalized = (
        str(value).strip().lower()
        if value is not None
        else ("1" if default else "0")
    )
    if not normalized:
        raise ValueError(f"{name} must not be empty.")
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(
        f"{name} must be one of: 1, 0, true, false, yes, no, on, off."
    )
