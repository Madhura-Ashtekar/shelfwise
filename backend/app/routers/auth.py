import random
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request, Response, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.config import get_settings
from app.db import set_tenant
from app.deps import CSRF_COOKIE, SESSION_COOKIE, CurrentUser, DbConn, User, current_user
from app.schemas import LoginRequest, SignupRequest, UserOut
from app.security import LoginThrottle, hash_password, hash_token, new_token, verify_password
from app.seed import TENANTS, seed_tenant
from app.services import audit

router = APIRouter(prefix="/api/auth", tags=["auth"])
settings = get_settings()
throttle = LoginThrottle(settings.login_max_failures, settings.login_window_seconds)
signup_throttle = LoginThrottle(settings.signups_per_ip_per_hour, 3600)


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

    return _start_session(conn, request, response, found.id, found.tenant_id, "auth.login")


@router.post("/signup", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def signup(body: SignupRequest, request: Request, response: Response, conn: DbConn) -> UserOut:
    """Create a new workspace (tenant) with this person as its admin, filled with sample data.

    Each sign-up is isolated from every other workspace by row-level security, so reviewers can
    try every feature without touching the shared demo tenants.
    """
    if not settings.signup_enabled:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Sign-up is disabled")
    ip_key = f"signup:{_client_ip(request)}"
    if signup_throttle.is_blocked(ip_key):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many sign-ups from this network. Try again later.")
    signup_throttle.record_failure(ip_key)  # counts every attempt

    email = body.email.lower()
    if conn.execute(text("SELECT 1 FROM auth_find_user(:email)"), {"email": email}).first():
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists. Sign in instead.")

    tenant_id = uuid4()
    # From here on RLS only accepts rows for the new workspace.
    set_tenant(conn, tenant_id)
    template = TENANTS[0]
    # Same catalog and sales history as the demo brand. No past purchase orders: the API's role
    # may only insert agent drafts (a database policy), so the new workspace starts with none.
    spec = {
        **template,
        "name": body.company_name.strip(),
        "users": [(email, body.full_name.strip(), "admin")],
        "history": False,
    }
    rng = random.Random()  # noqa: S311 - sample sales data, not a secret
    try:
        seed_tenant(conn, spec, hash_password(body.password), rng, tenant_id=tenant_id)
    except IntegrityError:  # the same email signed up concurrently
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists.") from None
    user_id = conn.execute(text("SELECT id FROM users WHERE email = :e"), {"e": email}).scalar_one()
    return _start_session(conn, request, response, user_id, tenant_id, "auth.signup")


def _start_session(
    conn: DbConn, request: Request, response: Response, user_id: UUID, tenant_id: UUID, action: str
) -> UserOut:
    token, csrf = new_token(), new_token()
    expires = datetime.now(UTC) + timedelta(hours=settings.session_ttl_hours)
    conn.execute(
        text(
            "INSERT INTO sessions (token_hash, user_id, tenant_id, csrf_token, expires_at) "
            "VALUES (:h, :uid, :tid, :csrf, :exp)"
        ),
        {"h": hash_token(token), "uid": user_id, "tid": tenant_id, "csrf": csrf, "exp": expires},
    )

    set_tenant(conn, tenant_id)
    user = conn.execute(
        text(
            "SELECT u.id, u.email, u.full_name, u.role, u.tenant_id, t.name AS tenant_name "
            "FROM users u JOIN tenants t ON t.id = u.tenant_id WHERE u.id = :id"
        ),
        {"id": user_id},
    ).one()
    audit.record(
        conn,
        tenant_id=tenant_id,
        actor_type="user",
        actor_id=user_id,
        actor_label=user.email,
        action=action,
        entity_type="user",
        entity_id=user_id,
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
    return _user_out(user)


@router.get("/session")
def session(request: Request, conn: DbConn) -> dict[str, UserOut | None]:
    """Who is signed in, if anyone. Always 200, so the app's startup check does not log a
    401 error in the browser console for signed-out visitors."""
    try:
        user = current_user(request, conn)
    except HTTPException as e:
        if e.status_code != status.HTTP_401_UNAUTHORIZED:
            raise
        return {"user": None}
    return {"user": _user_out(user)}


def _user_out(user: CurrentUser) -> UserOut:
    return UserOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        tenant_id=user.tenant_id,
        tenant_name=user.tenant_name,
    )
