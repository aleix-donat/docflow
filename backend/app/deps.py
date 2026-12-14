"""FastAPI dependencies: settings, DB session, authentication and authorization."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Document, Role, User
from app.security import decode_access_token

_bearer = HTTPBearer(auto_error=False)


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_db(request: Request) -> Iterator[Session]:
    db: Session = request.app.state.session_factory()
    try:
        yield db
    finally:
        db.close()


SettingsDep = Annotated[Settings, Depends(get_settings)]
DbDep = Annotated[Session, Depends(get_db)]

_UNAUTHORIZED = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated", headers={"WWW-Authenticate": "Bearer"}
)


def get_current_user(
    request: Request,
    db: DbDep,
    settings: SettingsDep,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User:
    if creds is None or creds.scheme.lower() != "bearer":
        raise _UNAUTHORIZED
    try:
        payload = decode_access_token(settings, creds.credentials)
        user_id = uuid.UUID(str(payload["sub"]))
    except (jwt.PyJWTError, ValueError, KeyError):
        raise _UNAUTHORIZED from None
    user = db.get(User, user_id)
    # Re-check the database on every request: deactivation or role/org changes
    # take effect immediately rather than when the token expires.
    if user is None or not user.is_active or str(user.org_id) != str(payload.get("org")):
        raise _UNAUTHORIZED
    try:
        issued_version = int(str(payload.get("tv", 0)))  # tokens from before the field existed count as 0
    except ValueError:
        raise _UNAUTHORIZED from None
    if issued_version != user.token_version:  # the user logged out or changed their password since
        raise _UNAUTHORIZED
    request.state.user_id = str(user.id)
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_roles(*roles: Role) -> Callable[[User], User]:
    def checker(user: CurrentUser) -> User:
        if user.role not in roles:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions")
        return user

    return checker


ReviewerUser = Annotated[User, Depends(require_roles(Role.ADMIN, Role.REVIEWER))]
UploaderUser = Annotated[User, Depends(require_roles(Role.ADMIN, Role.REVIEWER, Role.UPLOADER))]
AdminUser = Annotated[User, Depends(require_roles(Role.ADMIN))]


def get_org_document(db: Session, user: User, document_id: uuid.UUID, *, for_update: bool = False) -> Document:
    """Load a document belonging to the caller's organisation, else 404.

    404 (not 403) for other tenants' documents so their existence is not revealed.
    """
    q = select(Document).where(Document.id == document_id, Document.org_id == user.org_id)
    if for_update and db.get_bind().dialect.name == "postgresql":
        q = q.with_for_update(key_share=True)  # FOR NO KEY UPDATE: does not block FK checks (see pipeline._owned)
    doc = db.scalar(q)
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    return doc
