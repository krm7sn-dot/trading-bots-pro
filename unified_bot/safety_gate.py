"""Fail-closed centralized policy decisions."""
from dataclasses import dataclass


@dataclass(frozen=True)
class SafetyGate:
    admin_id: int | None
    dry_run: bool = True

    def is_admin(self, user_id: int | None) -> bool:
        return self.admin_id is not None and user_id == self.admin_id

    def can_emit(self, user_id: int | None) -> bool:
        return self.is_admin(user_id) and not self.dry_run
