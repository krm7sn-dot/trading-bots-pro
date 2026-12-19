"""Validated configuration for the single Zaqora Telegram bot."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load_root_environment(path: Path | None = None) -> None:
    """Load the unified root .env without overriding existing process values."""
    env_file = path or ROOT / ".env"
    try:
        for raw_line in env_file.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    except OSError:
        # Configuration validation below reports missing required values.
        return


@dataclass(frozen=True)
class UnifiedConfig:
    token: str
    admin_id: int
    td_api_key: str
    dry_run: bool = True


def parse_bool(value: str | None, *, name: str, default: bool = True) -> bool:
    """Parse an explicit environment boolean; reject ambiguous values."""
    normalized = str(value).strip().lower() if value is not None else ("1" if default else "0")
    if not normalized:
        raise ValueError(f"{name} must not be empty.")
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"", "0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be one of: 1, 0, true, false, yes, no, on, off.")


def load_config(environ: dict[str, str] | None = None) -> UnifiedConfig:
    """Load required credentials without exposing their values in errors."""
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
