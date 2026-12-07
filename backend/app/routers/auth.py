from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request, Response, status
from sqlalchemy import text

from app.config import get_settings
from app.db import set_tenant
from app.deps import CSRF_COOKIE, SESSION_COOKIE, DbConn, User
from app.schemas import LoginRequest, UserOut
from app.security import LoginThrottle, hash_token, new_token, verify_password
from app.services import audit

router = APIRouter(prefix="/api/auth", tags=["auth"])
settings = get_settings()
throttle = LoginThrottle(settings.login_max_failures, settings.login_window_seconds)


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.post("/login", response_model=UserOut)
def login(body: LoginRequest, request: Request, response: Response, conn: DbConn) -> UserOut:
    email = body.email.lower()
    keys = (f"email:{email}", f"ip:{_client_ip(request)}")
    if throttle.is_blocked(*keys):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed attempts. Try again later.")

    found = conn.execute(text("SELECT * FROM auth_find_user(:email)"), {"email": email}).one_or_none()
    # verify_password runs even when the user does not exist (constant-ish timing).
    if not verify_password(found.password_hash if found else None, body.password):
        throttle.record_failure(*keys)
        # Same message for "no such user" and "wrong password".
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
    throttle.reset(f"email:{email}")

    token, csrf = new_token(), new_token()
    expires = datetime.now(UTC) + timedelta(hours=settings.session_ttl_hours)
    conn.execute(
        text(
            "INSERT INTO sessions (token_hash, user_id, tenant_id, csrf_token, expires_at) "
            "VALUES (:h, :uid, :tid, :csrf, :exp)"
        ),
        {"h": hash_token(token), "uid": found.id, "tid": found.tenant_id, "csrf": csrf, "exp": expires},
    )

    set_tenant(conn, found.tenant_id)
    user = conn.execute(
        text(
            "SELECT u.id, u.email, u.full_name, u.role, u.tenant_id, t.name AS tenant_name "
            "FROM users u JOIN tenants t ON t.id = u.tenant_id WHERE u.id = :id"
        ),
        {"id": found.id},
    ).one()
    audit.record(
        conn,
        tenant_id=found.tenant_id,
        actor_type="user",
        actor_id=found.id,
        actor_label=user.email,
        action="auth.login",
        entity_type="user",
        entity_id=found.id,
        details={"ip": _client_ip(request)},
    )

    max_age = settings.session_ttl_hours * 3600
    # Session cookie: httpOnly, so JavaScript (and any injected script) can never read it.
    response.set_cookie(
        SESSION_COOKIE, token, max_age=max_age, httponly=True, secure=settings.cookie_secure, samesite="lax", path="/"
    )
    # CSRF cookie: readable by our frontend, which echoes it in the X-CSRF-Token header.
    response.set_cookie(
        CSRF_COOKIE, csrf, max_age=max_age, httponly=False, secure=settings.cookie_secure, samesite="lax", path="/"
    )
    return UserOut(**user._mapping)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, response: Response, conn: DbConn, user: User) -> None:
    token = request.cookies.get(SESSION_COOKIE, "")
    conn.execute(text("DELETE FROM sessions WHERE token_hash = :h"), {"h": hash_token(token)})
    audit.record(
        conn,
        tenant_id=user.tenant_id,
        actor_type="user",
        actor_id=user.id,
        actor_label=user.label,
        action="auth.logout",
        entity_type="user",
        entity_id=user.id,
    )
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")


@router.get("/me", response_model=UserOut)
def me(user: User) -> UserOut:
    return UserOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        tenant_id=user.tenant_id,
        tenant_name=user.tenant_name,
    )
