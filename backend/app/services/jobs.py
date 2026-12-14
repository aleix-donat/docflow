"""Database-backed job queue.

Claiming is a conditional UPDATE (``... WHERE id = :id AND status = 'queued'``),
so two workers can never run the same job; on PostgreSQL the candidate SELECT
also uses ``FOR UPDATE SKIP LOCKED`` to avoid contention. Jobs whose worker died
are re-queued after ``stale_after`` seconds. A partial unique index guarantees
at most one active job per document.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Document, DocumentStatus, JobStatus, ProcessingJob, Source, utcnow
from app.services import audit


def enqueue(db: Session, document_id: uuid.UUID, max_attempts: int) -> ProcessingJob:
    """Create a queued job (caller commits). Raises IntegrityError if one is already active."""
    job = ProcessingJob(document_id=document_id, status=JobStatus.QUEUED, attempts=0, max_attempts=max_attempts)
    db.add(job)
    db.flush()
    return job


def active_job(db: Session, document_id: uuid.UUID) -> ProcessingJob | None:
    return db.scalar(select(ProcessingJob).where(
        ProcessingJob.document_id == document_id,
        ProcessingJob.status.in_([JobStatus.QUEUED, JobStatus.RUNNING])))


def requeue_stale(db: Session, stale_after_seconds: int, now: datetime | None = None) -> int:
    """Re-queue jobs whose worker vanished; fail those that have used up their attempts.

    Failing exhausted jobs stops a "poison" document (for example one that hangs the PDF parser)
    from being claimed again and again and tying up every worker.
    """
    now = now or utcnow()
    stale = (ProcessingJob.status == JobStatus.RUNNING,
             ProcessingJob.locked_at < now - timedelta(seconds=stale_after_seconds))
    exhausted = db.scalars(select(ProcessingJob).where(
        *stale, ProcessingJob.attempts >= ProcessingJob.max_attempts).with_for_update()).all()
    for job in exhausted:
        job.status, job.locked_at, job.locked_by = JobStatus.FAILED, None, None
        job.last_error = "Processing did not finish within the time limit on any attempt"
        doc = db.get(Document, job.document_id)
        if doc is not None:
            doc.status = DocumentStatus.FAILED
            doc.failure_reason = job.last_error
            audit.record(db, org_id=doc.org_id, action="processing_failed", entity_type="document",
                         entity_id=doc.id, actor_type=Source.SYSTEM,
                         details={"reason": job.last_error, "attempt": job.attempts})
    res = db.execute(
        update(ProcessingJob)
        .where(*stale, ProcessingJob.attempts < ProcessingJob.max_attempts)
        .values(status=JobStatus.QUEUED, locked_at=None, locked_by=None, run_after=now,
                last_error="Worker lost; job re-queued")
    )
    db.commit()
    return int(res.rowcount or 0) + len(exhausted)  # type: ignore[attr-defined]


def claim_next(db: Session, worker_id: str, now: datetime | None = None) -> ProcessingJob | None:
    now = now or utcnow()
    q = (select(ProcessingJob.id)
         .where(ProcessingJob.status == JobStatus.QUEUED, ProcessingJob.run_after <= now)
         .order_by(ProcessingJob.run_after, ProcessingJob.created_at)
         .limit(5))
    if db.get_bind().dialect.name == "postgresql":
        q = q.with_for_update(skip_locked=True)
    for job_id in db.scalars(q).all():
        res = db.execute(
            update(ProcessingJob)
            .where(ProcessingJob.id == job_id, ProcessingJob.status == JobStatus.QUEUED)
            .values(status=JobStatus.RUNNING, locked_at=now, locked_by=worker_id,
                    attempts=ProcessingJob.attempts + 1)
        )
        if res.rowcount == 1:  # type: ignore[attr-defined]
            db.commit()
            return db.get(ProcessingJob, job_id)
    db.commit()
    return None


__all__ = ["IntegrityError", "active_job", "claim_next", "enqueue", "requeue_stale"]
