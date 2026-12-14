from __future__ import annotations

from collections import Counter
from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.orm import selectinload

from app.deps import CurrentUser, DbDep
from app.models import (
    Anomaly,
    AnomalyLevel,
    AuditEvent,
    Document,
    DocumentStatus,
    DuplicateCandidate,
    DuplicateStatus,
    Extraction,
    Review,
    ReviewDecision,
    Role,
    Severity,
    ValidationResult,
    utcnow,
)
from app.schemas import AuditOut, DocTypeOut, DocumentSummary, FieldSpecOut, StatsOut
from app.services.doc_types import DOC_TYPES, FIELDS
from app.services.listing import current_amount_subquery, current_field_subquery, with_key_values

router = APIRouter(tags=["dashboard"])
OPEN_STATUSES = (DocumentStatus.NEEDS_REVIEW, DocumentStatus.QUEUED, DocumentStatus.PROCESSING)


@router.get("/dashboard/stats", response_model=StatsOut)
def stats(user: CurrentUser, db: DbDep) -> StatsOut:
    org = user.org_id
    by_status = dict(db.execute(select(Document.status, func.count()).where(Document.org_id == org)
                                .group_by(Document.status)).all())
    by_type = dict(db.execute(select(Document.document_type, func.count()).where(Document.org_id == org)
                              .group_by(Document.document_type)).all())
    open_docs = select(Document.id).where(Document.org_id == org, Document.status.in_(OPEN_STATUSES))
    sev = dict(db.execute(select(ValidationResult.severity, func.count())
                          .where(ValidationResult.document_id.in_(open_docs)).group_by(ValidationResult.severity)).all())
    levels = dict(db.execute(select(Anomaly.level, func.count()).where(Anomaly.document_id.in_(open_docs))
                             .group_by(Anomaly.level)).all())
    dups = db.scalar(select(func.count(DuplicateCandidate.id))
                     .join(Document, Document.id == DuplicateCandidate.document_id)
                     .where(Document.org_id == org, DuplicateCandidate.status == DuplicateStatus.OPEN)) or 0
    since = utcnow() - timedelta(days=13)
    since = since.replace(hour=0, minute=0, second=0, microsecond=0)
    created = db.scalars(select(Document.created_at).where(Document.org_id == org, Document.created_at >= since)).all()
    per_day = Counter(c.date().isoformat() for c in created)
    days = [(since + timedelta(days=i)).date().isoformat() for i in range(14)]
    tokens = db.execute(select(func.coalesce(func.sum(Extraction.input_tokens), 0),
                               func.coalesce(func.sum(Extraction.output_tokens), 0))
                        .join(Document, Document.id == Extraction.document_id).where(Document.org_id == org)).one()
    decided = db.execute(select(Review.created_at, Review.decision).join(Document, Document.id == Review.document_id)
                         .where(Document.org_id == org, Review.created_at >= since,
                                Review.decision.in_((ReviewDecision.APPROVED, ReviewDecision.REJECTED)))).all()
    decisions = Counter((c.date().isoformat(), d) for c, d in decided)
    # Extracted totals per currency (current extraction only), awaiting review vs approved.
    amt = current_amount_subquery(db, org)
    cur = current_field_subquery(db, org, "currency", "currency")
    value_rows = db.execute(
        select(Document.status, cur.c.currency, func.count(), func.sum(amt.c.amount))
        .join(amt, amt.c.document_id == Document.id)
        .outerjoin(cur, cur.c.document_id == Document.id)
        .where(Document.org_id == org, Document.status.in_((DocumentStatus.NEEDS_REVIEW, DocumentStatus.APPROVED)))
        .group_by(Document.status, cur.c.currency)).all()
    return StatsOut(
        total_documents=sum(by_status.values()),
        by_status={s.value: int(by_status.get(s, 0)) for s in DocumentStatus},
        by_type={(t.value if t else "unclassified"): int(n) for t, n in by_type.items()},
        needs_review=int(by_status.get(DocumentStatus.NEEDS_REVIEW, 0)),
        failed=int(by_status.get(DocumentStatus.FAILED, 0)),
        validation_errors=int(sev.get(Severity.ERROR, 0)),
        validation_warnings=int(sev.get(Severity.WARNING, 0)),
        open_anomalies_by_level={lv.value: int(levels.get(lv, 0)) for lv in AnomalyLevel},
        open_duplicates=int(dups),
        uploads_last_14_days=[{"date": d, "count": per_day.get(d, 0)} for d in days],
        tokens_used={"input": int(tokens[0]), "output": int(tokens[1])},
        decisions_last_14_days=[{"date": d, "approved": decisions.get((d, ReviewDecision.APPROVED), 0),
                                 "rejected": decisions.get((d, ReviewDecision.REJECTED), 0)} for d in days],
        value_by_currency=sorted(
            ({"status": s.value, "currency": c or "unknown", "count": int(n), "total": str(t)}
             for s, c, n, t in value_rows),
            key=lambda r: (r["status"], r["currency"])),
    )


@router.get("/dashboard/activity", response_model=list[AuditOut])
def activity(user: CurrentUser, db: DbDep, limit: Annotated[int, Query(ge=1, le=200)] = 30) -> list[AuditOut]:
    events = db.scalars(select(AuditEvent).options(selectinload(AuditEvent.actor))
                        .where(AuditEvent.org_id == user.org_id)
                        .order_by(AuditEvent.created_at.desc()).limit(limit)).all()
    is_admin = user.role is Role.ADMIN
    return [AuditOut.model_validate(e).model_copy(update={
        "actor_email": e.actor.email if e.actor else None,
        # Login IP addresses are personal data: only admins see them.
        "details": e.details if is_admin else {k: v for k, v in e.details.items() if k != "ip"},
    }) for e in events]


class QueueItem(DocumentSummary):
    error_count: int = 0
    warning_count: int = 0
    anomaly_count: int = 0
    duplicate_count: int = 0
    priority: int = 0


@router.get("/reviews/queue", response_model=list[QueueItem], tags=["reviews"])
def review_queue(user: CurrentUser, db: DbDep) -> list[QueueItem]:
    docs = db.scalars(select(Document).where(Document.org_id == user.org_id,
                                             Document.status == DocumentStatus.NEEDS_REVIEW)
                      .order_by(Document.created_at).limit(500)).all()
    ids = [d.id for d in docs]
    if not ids:
        return []
    sev = Counter((d, s) for d, s in db.execute(select(ValidationResult.document_id, ValidationResult.severity)
                                                .where(ValidationResult.document_id.in_(ids))).all())
    anom = Counter(d for (d,) in db.execute(select(Anomaly.document_id).where(Anomaly.document_id.in_(ids))).all())
    high = {d for (d,) in db.execute(select(Anomaly.document_id).where(Anomaly.document_id.in_(ids),
                                                                       Anomaly.level == AnomalyLevel.HIGH)).all()}
    dup = Counter(d for (d,) in db.execute(select(DuplicateCandidate.document_id).where(
        DuplicateCandidate.document_id.in_(ids), DuplicateCandidate.status == DuplicateStatus.OPEN)).all())
    items = []
    for d in docs:
        item = QueueItem.model_validate(d)
        item.error_count = sev[(d.id, Severity.ERROR)]
        item.warning_count = sev[(d.id, Severity.WARNING)]
        item.anomaly_count = anom[d.id]
        item.duplicate_count = dup[d.id]
        item.priority = (3 if d.id in high else 0) + (2 if item.duplicate_count else 0) + min(item.error_count, 3)
        items.append(item)
    items.sort(key=lambda i: (-i.priority, i.created_at))
    return with_key_values(db, items)


class AnomalyListItem(BaseModel):
    id: Any
    document_id: Any
    document_filename: str
    kind: str
    level: AnomalyLevel
    explanation: str
    created_at: Any


@router.get("/anomalies", response_model=list[AnomalyListItem], tags=["anomalies"])
def list_anomalies(user: CurrentUser, db: DbDep, level: AnomalyLevel | None = None) -> list[AnomalyListItem]:
    q = (select(Anomaly, Document.original_filename).join(Document, Document.id == Anomaly.document_id)
         .where(Document.org_id == user.org_id, Document.status.in_(OPEN_STATUSES))
         .order_by(Anomaly.created_at.desc()).limit(200))
    if level:
        q = q.where(Anomaly.level == level)
    return [AnomalyListItem(id=a.id, document_id=a.document_id, document_filename=fn, kind=a.kind, level=a.level,
                            explanation=a.explanation, created_at=a.created_at) for a, fn in db.execute(q).all()]


@router.get("/meta/document-types", response_model=list[DocTypeOut], tags=["meta"])
def document_types(_: CurrentUser) -> list[DocTypeOut]:
    return [DocTypeOut(type=s.type, fields=list(s.fields), mandatory=list(s.mandatory)) for s in DOC_TYPES.values()]


@router.get("/meta/fields", response_model=list[FieldSpecOut], tags=["meta"])
def fields(_: CurrentUser) -> list[FieldSpecOut]:
    return [FieldSpecOut(name=f.name, label=f.label, kind=f.kind.value, description=f.description)
            for f in FIELDS.values()]


health_router = APIRouter(tags=["health"])


@health_router.get("/health/live")
def live() -> dict[str, str]:
    return {"status": "ok"}


@health_router.get("/health/ready")
def ready(db: DbDep) -> dict[str, str]:
    from fastapi import HTTPException

    try:
        db.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001 - any DB failure means "not ready"
        raise HTTPException(status_code=503, detail="database unavailable") from None
    return {"status": "ok", "database": "ok"}
