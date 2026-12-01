"""Authenticated identity and role-based permissions."""

import uuid
from dataclasses import dataclass

ROLES = ("owner", "admin", "manager", "sales", "marketing", "viewer")

_ALL = set(ROLES)
ROLE_PERMISSIONS: dict[str, set[str]] = {
    "tenant:manage": {"owner", "admin"},
    "business:write": {"owner", "admin"},
    "products:write": {"owner", "admin", "manager"},
    "crm:read": _ALL,
    "crm:write": {"owner", "admin", "manager", "sales"},
    "crm:import": {"owner", "admin", "manager"},
    "crm:export": {"owner", "admin", "manager"},
    "consent:write": {"owner", "admin", "manager", "sales"},
    "suppression:write": {"owner", "admin", "manager"},
    "integrations:manage": {"owner", "admin"},
}


@dataclass(frozen=True)
class Identity:
    """Who is calling. tenant_id comes from the verified token plus a live membership check."""

    user_id: uuid.UUID
    tenant_id: uuid.UUID
    session_id: uuid.UUID
    role: str

    def can(self, permission: str) -> bool:
        return self.role in ROLE_PERMISSIONS.get(permission, set())
