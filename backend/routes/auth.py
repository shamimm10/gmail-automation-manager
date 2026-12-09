"""Role-based access — STUB for Phase 1-2, honestly labelled.

The dashboard sends X-Role / X-Actor headers. Real auth (JWT / session)
is a Phase 6 item; until then this enforces role *permissions* in-process
and logs every action, but it is NOT authentication. Do not deploy this
behind the open internet without real auth.
"""
from fastapi import Header

ROLE_PERMISSIONS = {
    "owner": {"accounts", "queue", "rules", "gmail", "reports", "security", "team", "settings"},
    "admin": {"accounts", "queue", "rules", "gmail", "reports", "security"},
    "operator": {"queue", "gmail", "reports"},
    "viewer": {"reports"},
}


def get_role(x_role: str = Header(default="owner"), x_actor: str = Header(default="owner")):
    role = x_role.lower() if x_role.lower() in ROLE_PERMISSIONS else "viewer"
    return {"role": role, "actor": x_actor, "permissions": ROLE_PERMISSIONS[role]}


def require(permission: str, ctx: dict):
    if permission not in ctx["permissions"]:
        from fastapi import HTTPException

        raise HTTPException(status_code=403, detail=f"Role '{ctx['role']}' cannot do '{permission}'.")
