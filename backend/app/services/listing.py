"""Read-only helpers for list views: key values from each document's current extraction."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from typing import Any

from sqlalchemy import ColumnElement, Numeric, case, cast, select
from sqlalchemy.orm import Session

from app.models import Document, ExtractedField, Extraction
from app.schemas import DocumentSummary

KEY_FIELDS = ("supplier_name", "total_amount", "currency", "document_date")


def key_values(db: Session, document_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, dict[str, str | None]]:
    ids = list(document_ids)
    if not ids:
        return {}
    rows = db.execute(
        select(Extraction.document_id, ExtractedField.name, ExtractedField.value)
        .join(ExtractedField, ExtractedField.extraction_id == Extraction.id)
        .where(Extraction.document_id.in_(ids), Extraction.is_current.is_(True), ExtractedField.name.in_(KEY_FIELDS))
    ).all()
    out: dict[uuid.UUID, dict[str, str | None]] = {}
    for doc_id, name, value in rows:
        out.setdefault(doc_id, {})[name] = value
    return out


def with_key_values[S: DocumentSummary](db: Session, items: Sequence[S]) -> list[S]:
    values = key_values(db, (i.id for i in items))
    return [i.model_copy(update=values.get(i.id, {})) for i in items]


# Values are normalised before they are stored, so this always matches today. The guard keeps one malformed
# row (a manual fix, a future import path) from making amount sorting and the dashboard fail.
_AMOUNT_RE = r"^-?[0-9]{1,15}(\.[0-9]+)?$"


def _amount(db: Session) -> ColumnElement[Any]:
    value = ExtractedField.value
    if db.get_bind().dialect.name == "postgresql":
        return case((value.op("~")(_AMOUNT_RE), cast(value, Numeric(18, 2))), else_=None)
    return cast(value, Numeric(18, 2))  # SQLite casts non-numbers to 0 instead of raising


def current_field_subquery(db: Session, org_id: uuid.UUID, name: str, label: str):  # type: ignore[no-untyped-def]
    """(document_id, <label>) for one field of each current extraction, limited to one organisation."""
    column = _amount(db) if name == "total_amount" else ExtractedField.value
    return (
        select(Extraction.document_id.label("document_id"), column.label(label))
        .join(ExtractedField, ExtractedField.extraction_id == Extraction.id)
        .join(Document, Document.id == Extraction.document_id)
        .where(Document.org_id == org_id, Extraction.is_current.is_(True), ExtractedField.name == name,
               ExtractedField.value.is_not(None))
        .subquery()
    )


def current_amount_subquery(db: Session, org_id: uuid.UUID):  # type: ignore[no-untyped-def]
    """(document_id, amount) for the organisation's documents whose current extraction has a total."""
    return current_field_subquery(db, org_id, "total_amount", "amount")
