"""Queries over previously processed documents of the same organisation."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Document, DocumentStatus, ExtractedField, Extraction

HISTORY_LIMIT = 2000


def current_field_values(
    db: Session,
    org_id: uuid.UUID,
    names: Iterable[str],
    *,
    exclude: uuid.UUID | None = None,
    statuses: Iterable[DocumentStatus] | None = None,
    limit: int = HISTORY_LIMIT,
) -> dict[uuid.UUID, dict[str, str | None]]:
    """Return {document_id: {field: value}} for the current extraction of recent documents."""
    doc_q = select(Document.id).where(Document.org_id == org_id)
    if exclude is not None:
        doc_q = doc_q.where(Document.id != exclude)
    if statuses is not None:
        doc_q = doc_q.where(Document.status.in_(list(statuses)))
    doc_ids = doc_q.order_by(Document.created_at.desc()).limit(limit).scalar_subquery()
    rows = db.execute(
        select(Extraction.document_id, ExtractedField.name, ExtractedField.value)
        .join(ExtractedField, ExtractedField.extraction_id == Extraction.id)
        .where(Extraction.is_current.is_(True), Extraction.document_id.in_(doc_ids),
               ExtractedField.name.in_(list(names)))
    ).all()
    out: dict[uuid.UUID, dict[str, str | None]] = defaultdict(dict)
    for doc_id, name, value in rows:
        out[doc_id][name] = value
    return dict(out)
