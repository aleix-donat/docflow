from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Request, Response, status
from sqlalchemy import func, select

from app.deps import AdminUser, CurrentUser, DbDep, SettingsDep
from app.models import Source, User
from app.schemas import (
    ChangePasswordRequest,
    LoginRequest,
    ResetPasswordRequest,
    TokenResponse,
    UserCreate,
    UserOut,
)
from app.security import (
    SlidingWindowLimiter,
    create_access_token,
    hash_password,
    validate_password_strength,
    verify_password,
)
from app.services import audit

router = APIRouter(tags=["auth"])
_limiters: dict[str, SlidingWindowLimiter] = {}


def _limiter(settings: SettingsDep) -> SlidingWindowLimiter:
    key = f"{settings.login_max_attempts}:{settings.login_window_seconds}"
    if key not in _limiters:
        _limiters[key] = SlidingWindowLimiter(settings.login_max_attempts, settings.login_window_seconds)
    return _limiters[key]


def _ip_limiter(settings: SettingsDep) -> SlidingWindowLimiter:
    max_failures = settings.login_max_attempts * 4
    key = f"ip:{max_failures}:{settings.login_window_seconds}"
    if key not in _limiters:
        _limiters[key] = SlidingWindowLimiter(max_failures, settings.login_window_seconds)
    return _limiters[key]


@router.post("/auth/login", response_model=TokenResponse)
def login(body: LoginRequest, request: Request, db: DbDep, settings: SettingsDep) -> TokenResponse:
    email = body.email.strip().lower()
    ip = request.client.host if request.client else "unknown"
    limiter = _limiter(settings)
    ip_limiter = _ip_limiter(settings)
    # Per-email: every attempt counts (reset on success). Per-IP: only failures count, and with a
    # higher ceiling, so users behind one NAT or proxy cannot lock each other out by logging in.
    if ip_limiter.blocked(f"login-ip:{ip}") or not limiter.hit(f"login:{email}"):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many login attempts; try again later",
                            headers={"Retry-After": str(settings.login_window_seconds)})
    user = db.scalar(select(User).where(func.lower(User.email) == email))
    ok = verify_password(body.password, user.password_hash if user else None)
    if not ok or user is None or not user.is_active:
        ip_limiter.hit(f"login-ip:{ip}")
        limiter.prune()
        ip_limiter.prune()
        audit.record(db, org_id=user.org_id if user else None, action="login_failed", entity_type="user",
                     entity_id=user.id if user else None, actor_type=Source.SYSTEM, details={"ip": ip})
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
    limiter.reset(f"login:{email}")
    audit.record(db, org_id=user.org_id, actor_id=user.id, action="login_succeeded", entity_type="user",
                 entity_id=user.id, details={"ip": ip})
    db.commit()
    token = create_access_token(settings, user.id, user.org_id, user.role.value, user.token_version)
    return TokenResponse(access_token=token, expires_in=settings.access_token_minutes * 60)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT, summary="End all of this user's sessions")
def logout(user: CurrentUser, db: DbDep) -> Response:
    """Raises the user's token version, so this token and every other one issued before now stop working."""
    user.token_version = User.token_version + 1
    audit.record(db, org_id=user.org_id, actor_id=user.id, action="logout", entity_type="user", entity_id=user.id)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/auth/change-password", response_model=TokenResponse)
def change_password(body: ChangePasswordRequest, user: CurrentUser, db: DbDep, settings: SettingsDep) -> TokenResponse:
    """Needs the current password. Ends every other session and returns a token for this one."""
    limiter = _limiter(settings)
    key = f"pwchange:{user.id}"
    if not limiter.hit(key):  # a stolen token must not be able to guess the current password
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many attempts; try again later",
                            headers={"Retry-After": str(settings.login_window_seconds)})
    if not verify_password(body.current_password, user.password_hash):
        audit.record(db, org_id=user.org_id, actor_id=user.id, action="password_change_failed", entity_type="user",
                     entity_id=user.id)
        db.commit()
        # 422, not 401: the client treats a 401 as "your session ended" and signs the user out.
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The current password is incorrect")
    try:
        validate_password_strength(body.new_password)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    if body.new_password == body.current_password:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The new password must differ from the current one")
    limiter.reset(key)
    user.password_hash = hash_password(body.new_password)
    user.token_version = User.token_version + 1
    audit.record(db, org_id=user.org_id, actor_id=user.id, action="password_changed", entity_type="user",
                 entity_id=user.id)
    db.commit()
    db.refresh(user)
    token = create_access_token(settings, user.id, user.org_id, user.role.value, user.token_version)
    return TokenResponse(access_token=token, expires_in=settings.access_token_minutes * 60)


@router.get("/auth/me", response_model=UserOut)
def me(user: CurrentUser) -> User:
    return user


@router.get("/users", response_model=list[UserOut])
def list_users(admin: AdminUser, db: DbDep) -> list[User]:
    return list(db.scalars(select(User).where(User.org_id == admin.org_id).order_by(User.email)).all())


@router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(body: UserCreate, admin: AdminUser, db: DbDep) -> User:
    try:
        validate_password_strength(body.password)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    email = body.email.strip().lower()
    if db.scalar(select(User.id).where(func.lower(User.email) == email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "A user with this email already exists")
    user = User(org_id=admin.org_id, email=email, full_name=body.full_name, role=body.role,
                password_hash=hash_password(body.password), is_active=True)
    db.add(user)
    db.flush()
    audit.record(db, org_id=admin.org_id, actor_id=admin.id, action="user_created", entity_type="user",
                 entity_id=user.id, details={"role": body.role.value})
    db.commit()
    return user


@router.post("/users/{user_id}/reset-password", response_model=UserOut)
def reset_password(user_id: uuid.UUID, body: ResetPasswordRequest, admin: AdminUser, db: DbDep) -> User:
    """An admin sets a new password for someone who forgot theirs. Ends all of that user's sessions."""
    user = db.scalar(select(User).where(User.id == user_id, User.org_id == admin.org_id))
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    if user.id == admin.id:
        raise HTTPException(status.HTTP_409_CONFLICT, "Use change-password for your own account")
    try:
        validate_password_strength(body.new_password)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    user.password_hash = hash_password(body.new_password)
    user.token_version = User.token_version + 1
    audit.record(db, org_id=admin.org_id, actor_id=admin.id, action="password_reset", entity_type="user",
                 entity_id=user.id)
    db.commit()
    db.refresh(user)
    return user


@router.post("/users/{user_id}/deactivate", response_model=UserOut)
def deactivate_user(user_id: uuid.UUID, admin: AdminUser, db: DbDep) -> User:
    user = db.scalar(select(User).where(User.id == user_id, User.org_id == admin.org_id))
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    if user.id == admin.id:
        raise HTTPException(status.HTTP_409_CONFLICT, "You cannot deactivate your own account")
    user.is_active = False
    audit.record(db, org_id=admin.org_id, actor_id=admin.id, action="user_deactivated", entity_type="user",
                 entity_id=user.id)
    db.commit()
    return user
