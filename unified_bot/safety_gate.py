"""Fail-closed policy decisions. Safe to import without side effects."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import os


def _enabled(value: str | None) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class SafetyGate:
    admin_id: int | None
    dry_run: bool = True
    allow_external_apis: bool = False
    allow_directional_signals: bool = False
    allow_broadcast: bool = False

    @classmethod
    def from_environment(cls, environ: Mapping[str, str] | None = None) -> "SafetyGate":
        env = os.environ if environ is None else environ
        admin_raw = str(env.get("ADMIN_ID", "")).strip()
        admin_id = int(admin_raw) if admin_raw.isdecimal() and int(admin_raw) > 0 else None
        return cls(
            admin_id=admin_id,
            dry_run=not str(env.get("ZAQORA_DRY_RUN", "1")).strip().lower() in {"0", "false", "no", "off"},
            allow_external_apis=_enabled(env.get("ZAQORA_EXTERNAL_APIS_ENABLED")),
            allow_directional_signals=_enabled(env.get("ZAQORA_DIRECTIONAL_SIGNALS_ENABLED")),
            allow_broadcast=_enabled(env.get("GOLD_BROADCAST_ENABLED")),
        )

    def is_admin(self, user_id: int | None) -> bool:
        return self.admin_id is not None and self.admin_id == user_id

    def can_invoke_api(self, user_id: int | None) -> bool:
        return self.is_admin(user_id) and not self.dry_run and self.allow_external_apis

    def can_emit_directional_signal(self, user_id: int | None) -> bool:
        return self.can_invoke_api(user_id) and self.allow_directional_signals

    def can_broadcast(self, user_id: int | None) -> bool:
        return self.can_emit_directional_signal(user_id) and self.allow_broadcast
