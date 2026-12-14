"""Idempotency keys for the two operations a client may have to retry after a lost response.

Contract (same as common payment APIs): the client sends an ``Idempotency-Key`` header.
* First use: the request runs normally and the key is stored in the same transaction as its effects, so a
  crash cannot leave one without the other.
* Same key, same request: nothing runs again; the current state of the resource is returned and the response
  carries ``Idempotent-Replayed: true``.
* Same key, different request: 422, because the client is reusing a key by mistake.
* Failed requests store nothing, so they can be retried with the same key.
* Keys are scoped to organisation + user + operation and expire after 24 hours.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import UTC, timedelta
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import IdempotencyKey, utcnow

HEADER = "Idempotency-Key"
REPLAY_HEADER = "Idempotent-Replayed"
TTL = timedelta(hours=24)
_KEY_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")


def parse_key(raw: str | None) -> str | None:
    """Returns the validated key, or None when the client sent none."""
    if raw is None:
        return None
    if not _KEY_RE.fullmatch(raw):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"{HEADER} must be 8 to 128 characters: letters, digits, '.', '_', ':' or '-'")
    return raw


def fingerprint(*parts: Any) -> str:
    """Stable SHA-256 over the parts that define "the same request"."""
    blob = json.dumps(parts, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


def lookup(db: Session, *, org_id: uuid.UUID, user_id: uuid.UUID, scope: str, key: str,
           request_fingerprint: str) -> uuid.UUID | None:
    """Resource id of an earlier identical request, or None if the key is unused (or expired)."""
    row = db.scalar(select(IdempotencyKey).where(
        IdempotencyKey.org_id == org_id, IdempotencyKey.user_id == user_id,
        IdempotencyKey.scope == scope, IdempotencyKey.key == key))
    if row is None:
        return None
    created = row.created_at if row.created_at.tzinfo else row.created_at.replace(tzinfo=UTC)  # SQLite drops the zone
    if created <= utcnow() - TTL:
        db.execute(delete(IdempotencyKey).where(IdempotencyKey.id == row.id))
        db.flush()
        return None
    if row.fingerprint != request_fingerprint:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"This {HEADER} was already used for a different request")
    return row.resource_id


def remember(db: Session, *, org_id: uuid.UUID, user_id: uuid.UUID, scope: str, key: str,
             request_fingerprint: str, resource_id: uuid.UUID) -> None:
    """Adds the key to the caller's transaction. A concurrent twin makes the commit fail with IntegrityError."""
    db.add(IdempotencyKey(org_id=org_id, user_id=user_id, scope=scope, key=key,
                          fingerprint=request_fingerprint, resource_id=resource_id))


def purge_expired(db: Session) -> int:
    """Deletes expired keys; safe to call from the worker loop. Returns how many were removed."""
    result = db.execute(delete(IdempotencyKey).where(IdempotencyKey.created_at <= utcnow() - TTL))
    return int(getattr(result, "rowcount", 0) or 0)
