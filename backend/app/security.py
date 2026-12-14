"""Password hashing, JWT handling and a small in-process rate limiter."""

from __future__ import annotations

import math
import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.config import Settings

_hasher = PasswordHasher()  # Argon2id with library defaults (OWASP-aligned)
# A valid hash of a random password: verifying against it keeps login timing
# similar whether or not the account exists (mitigates user enumeration).
_DUMMY_HASH = _hasher.hash(uuid.uuid4().hex)


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def validate_password_strength(password: str) -> None:
    if len(password) < 12:
        raise ValueError("Password must be at least 12 characters long")
    if password.lower() == password or password.upper() == password or not any(c.isdigit() for c in password):
        raise ValueError("Password must mix upper- and lower-case letters and digits")


def create_access_token(settings: Settings, user_id: uuid.UUID, org_id: uuid.UUID, role: str,
                        token_version: int = 0) -> str:
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "org": str(org_id),
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=settings.access_token_minutes)).timestamp()),
        "jti": uuid.uuid4().hex,
        "tv": token_version,
        "typ": "access",
    }
    return jwt.encode(payload, settings.jwt_secret.get_secret_value(), algorithm=settings.jwt_algorithm)


def decode_access_token(settings: Settings, token: str) -> dict[str, object]:
    """Decode and verify a token. Raises ``jwt.PyJWTError`` on any problem."""
    payload: dict[str, object] = jwt.decode(
        token,
        settings.jwt_secret.get_secret_value(),
        algorithms=[settings.jwt_algorithm],  # explicit allow-list: no "none", no alg confusion
        options={"require": ["exp", "iat", "sub", "typ"]},
    )
    if payload.get("typ") != "access":
        raise jwt.InvalidTokenError("wrong token type")
    return payload


class SlidingWindowLimiter:
    """Per-key sliding-window limiter.

    In-process only: with several API replicas each enforces its own window.
    A shared store (e.g. Redis) is the documented upgrade path.
    """

    def __init__(self, max_events: int, window_seconds: float) -> None:
        self.max_events = max_events
        self.window = window_seconds
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str) -> bool:
        """Record an event; return False if the key is over its limit."""
        now = time.monotonic()
        with self._lock:
            q = self._events[key]
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.max_events:
                return False
            q.append(now)
            return True

    def blocked(self, key: str) -> bool:
        """True if the key is at its limit, without recording an event."""
        now = time.monotonic()
        with self._lock:
            q = self._events.get(key)
            if not q:
                return False
            while q and now - q[0] > self.window:
                q.popleft()
            return len(q) >= self.max_events

    def retry_after(self, key: str) -> int:
        """Whole seconds until the key's oldest event leaves the window (at least 1)."""
        now = time.monotonic()
        with self._lock:
            q = self._events.get(key)
            if not q:
                return 1
            return max(1, math.ceil(self.window - (now - q[0])))

    def reset(self, key: str) -> None:
        with self._lock:
            self._events.pop(key, None)

    def prune(self, max_keys: int = 100_000) -> None:
        """Bound memory: drop expired keys, and the oldest keys if there are still too many."""
        now = time.monotonic()
        with self._lock:
            for k in [k for k, q in self._events.items() if not q or now - q[-1] > self.window]:
                del self._events[k]
            if len(self._events) > max_keys:
                for k in sorted(self._events, key=lambda k: self._events[k][-1])[: len(self._events) - max_keys]:
                    del self._events[k]
