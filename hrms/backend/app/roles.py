"""Role ordering helpers. Roles are hierarchical: ADMIN > HR > MANAGER > EMPLOYEE (AUTH-05)."""
from app.enums import Role

_LEVEL = {Role.EMPLOYEE: 1, Role.MANAGER: 2, Role.HR: 3, Role.ADMIN: 4}


def at_least(role: Role, minimum: Role) -> bool:
    return _LEVEL[role] >= _LEVEL[minimum]
