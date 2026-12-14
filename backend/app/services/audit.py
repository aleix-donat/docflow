"""Audit trail helper. Audit rows are written in the same transaction as the
change they describe, so an action and its audit record commit or roll back together."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.logging_config import correlation_id_var
from app.models import AuditEvent, Source


def record(
    db: Session,
    *,
    org_id: uuid.UUID | None,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | None,
    actor_id: uuid.UUID | None = None,
    actor_type: Source = Source.HUMAN,
    details: dict[str, Any] | None = None,
) -> AuditEvent:
    ev = AuditEvent(
        org_id=org_id,
        actor_id=actor_id,
        actor_type=actor_type,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details or {},
        correlation_id=correlation_id_var.get(),
    )
    db.add(ev)
    return ev
