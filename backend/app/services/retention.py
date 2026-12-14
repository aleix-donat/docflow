"""Retention: permanently delete documents that were decided long ago.

Only documents that are finished (approved, rejected or failed) are ever eligible; anything waiting for a
person, queued or being processed is never touched, however old. Each deletion writes an audit event with the
reason, the file hash and the size, but not the file name or any content, then removes the rows and the PDF.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Document, DocumentStatus, Source, utcnow
from app.services import audit
from app.services.storage import LocalStorage, StorageError

logger = logging.getLogger(__name__)
ELIGIBLE = (DocumentStatus.APPROVED, DocumentStatus.REJECTED, DocumentStatus.FAILED)


@dataclass(frozen=True)
class PurgeResult:
    matched: int
    deleted: int
    files_missing: int


def purge_documents(db: Session, storage: LocalStorage, *, older_than_days: int, dry_run: bool = True,
                    limit: int = 1000) -> PurgeResult:
    """Deletes (or, as a dry run, only counts) finished documents older than ``older_than_days``."""
    if older_than_days < 1:
        raise ValueError("older_than_days must be at least 1")
    cutoff = utcnow() - timedelta(days=older_than_days)
    docs = list(db.scalars(select(Document).where(Document.status.in_(ELIGIBLE), Document.created_at < cutoff)
                           .order_by(Document.created_at).limit(limit)).all())
    if dry_run:
        return PurgeResult(matched=len(docs), deleted=0, files_missing=0)
    deleted = missing = 0
    for doc in docs:
        key = doc.storage_key
        audit.record(db, org_id=doc.org_id, action="document_deleted", entity_type="document", entity_id=doc.id,
                     actor_type=Source.SYSTEM,
                     details={"reason": f"retention: older than {older_than_days} days", "status": doc.status.value,
                              "sha256": doc.sha256, "size": doc.size_bytes})
        db.delete(doc)
        db.commit()
        deleted += 1
        try:
            storage.delete(key)
        except (OSError, StorageError):
            missing += 1
            logger.warning("stored file could not be removed during retention")
    return PurgeResult(matched=len(docs), deleted=deleted, files_missing=missing)
