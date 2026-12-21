"""Central fail-closed gate for external side effects.

UNIFIED_DRY_RUN defaults to enabled. Every external provider entry point and
polling startup must consult this gate before doing work.
"""
from __future__ import annotations

import os
from collections.abc import Mapping


class SafetyGateBlocked(RuntimeError):
    """Raised when a dry-run configuration attempts an external side effect."""


class SafetyGate:
    ENV_NAME = "UNIFIED_DRY_RUN"
    TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
    FALSE_VALUES = frozenset({"0", "false", "no", "off"})
    _default_environment: Mapping[str, str] | None = None

    @classmethod
    def configure_environment(cls, environ: Mapping[str, str] | None) -> None:
        """Set an explicit application config snapshot without changing os.environ."""
        cls._default_environment = environ

    @classmethod
    def dry_run_enabled(cls, environ=None) -> bool:
        if environ is None:
            # Explicit process values remain authoritative; otherwise use the
            # immutable unified .env snapshot loaded by the application.
            env = (
                os.environ
                if cls.ENV_NAME in os.environ or cls._default_environment is None
                else cls._default_environment
            )
        else:
            env = environ
        raw = str(env.get(cls.ENV_NAME, "1")).strip().lower()
        if raw in cls.TRUE_VALUES:
            return True
        if raw in cls.FALSE_VALUES:
            return False
        raise ValueError(
            f"{cls.ENV_NAME} must be one of: 1, 0, true, false, yes, no, on, off."
        )

    @classmethod
    def require_external_access(cls, action: str, environ=None) -> None:
        if cls.dry_run_enabled(environ):
            raise SafetyGateBlocked(
                f"Blocked external action '{action}': {cls.ENV_NAME} is enabled."
            )

    @classmethod
    def require_polling(cls, environ=None) -> None:
        cls.require_external_access("telegram_polling", environ)

    @classmethod
    def require_admin_polling(
        cls, *, admin_commands_only: bool, environ=None
    ) -> None:
        """Permit Telegram polling only for the restricted admin-only dry-run UI."""
        if not admin_commands_only:
            raise SafetyGateBlocked(
                "Blocked admin polling: ADMIN_COMMANDS_ONLY must be enabled."
            )
        if not cls.dry_run_enabled(environ):
            raise SafetyGateBlocked(
                "Blocked admin polling: UNIFIED_DRY_RUN must remain enabled."
            )

    @classmethod
    def require_market_data(cls, environ=None) -> None:
        cls.require_external_access("market_data_api", environ)

    @classmethod
    def require_ai_provider(cls, environ=None) -> None:
        cls.require_external_access("ai_provider_api", environ)

    @classmethod
    def require_telegram_send(cls, environ=None) -> None:
        cls.require_external_access("telegram_send", environ)
