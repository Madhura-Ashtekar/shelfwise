"""Request authentication, CSRF protection and role checks."""

from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import Connection, text

from app.db import get_conn, set_tenant
from app.security import hash_token, tokens_match

SESSION_COOKIE = "sw_session"
CSRF_COOKIE = "sw_csrf"
CSRF_HEADER = "X-CSRF-Token"
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

ROLE_RANK = {"viewer": 0, "planner": 1, "admin": 2}


@dataclass(frozen=True)
class CurrentUser:
    id: UUID
    tenant_id: UUID
    tenant_name: str
    email: str
    full_name: str
    role: str

    @property
    def label(self) -> str:
        return self.email


DbConn = Annotated[Connection, Depends(get_conn)]


def current_user(request: Request, conn: DbConn) -> CurrentUser:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")

    session = conn.execute(
        text("SELECT user_id, tenant_id, csrf_token FROM sessions WHERE token_hash = :h AND expires_at > now()"),
        {"h": hash_token(token)},
    ).one_or_none()
    if session is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expired")

    # Double-submit CSRF check: the header must echo the per-session token that only our
    # own frontend can read from the (non-httpOnly) CSRF cookie.
    if request.method in UNSAFE_METHODS:
        sent = request.headers.get(CSRF_HEADER, "")
        if not sent or not tokens_match(sent, session.csrf_token):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "CSRF token missing or invalid")

    # From here on every query in this transaction is limited to the user's tenant.
    set_tenant(conn, session.tenant_id)

    row = conn.execute(
        text(
            "SELECT u.id, u.tenant_id, t.name AS tenant_name, u.email, u.full_name, u.role "
            "FROM users u JOIN tenants t ON t.id = u.tenant_id WHERE u.id = :id"
        ),
        {"id": session.user_id},
    ).one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    return CurrentUser(**row._mapping)


User = Annotated[CurrentUser, Depends(current_user)]


def require_role(minimum: str):
    def check(user: User) -> CurrentUser:
        if ROLE_RANK[user.role] < ROLE_RANK[minimum]:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Requires role '{minimum}' or higher")
        return user

    return check


Planner = Annotated[CurrentUser, Depends(require_role("planner"))]
Admin = Annotated[CurrentUser, Depends(require_role("admin"))]
