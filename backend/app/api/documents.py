from __future__ import annotations

import csv
import io
import logging
import threading
import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, BackgroundTasks, File, Header, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import Select, func, or_, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.exc import StaleDataError

from app.config import Settings
from app.deps import AdminUser, CurrentUser, DbDep, ReviewerUser, SettingsDep, UploaderUser, get_org_document
from app.models import (
    AuditEvent,
    Classification,
    Document,
    DocumentStatus,
    DocumentType,
    DuplicateCandidate,
    DuplicateStatus,
    ExtractedField,
    Extraction,
    User,
    utcnow,
)
from app.schemas import (
    AuditOut,
    DocumentDetail,
    DocumentPage,
    DocumentSummary,
    DuplicateOut,
    DuplicateResolveRequest,
    ExtractionOut,
    FieldOut,
    ReviewOut,
    ReviewRequest,
    ValidationOut,
)
from app.security import SlidingWindowLimiter
from app.services import audit, idempotency, jobs
from app.services.doc_types import DOC_TYPES, FIELDS
from app.services.listing import current_amount_subquery, with_key_values
from app.services.pdf import ParseLimits, PdfValidationError, check_extension, check_magic, inspect_pdf
from app.services.review import ReviewError, ReviewInput, apply_review, blocking_issues
from app.services.storage import LocalStorage, StorageError, UploadTooLarge, safe_display_filename

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/documents", tags=["documents"])
_upload_limiters: dict[int, SlidingWindowLimiter] = {}
_inspection_slots: dict[int, threading.BoundedSemaphore] = {}


def _storage(request: Request) -> LocalStorage:
    storage: LocalStorage = request.app.state.storage
    return storage


def _schedule_inline(request: Request, background: BackgroundTasks, settings: Settings, job_id: uuid.UUID) -> None:
    if settings.processing_mode == "inline":
        background.add_task(request.app.state.run_job_inline, job_id)


@router.post("", response_model=DocumentSummary, status_code=status.HTTP_202_ACCEPTED,
             summary="Upload a PDF for processing")
def upload_document(
    request: Request,
    background: BackgroundTasks,
    user: UploaderUser,
    db: DbDep,
    settings: SettingsDep,
    response: Response,
    file: Annotated[UploadFile, File(description="PDF document")],
    idempotency_key: Annotated[str | None, Header(alias=idempotency.HEADER, description=(
        "Optional. Retrying with the same key returns the first result instead of creating a second document"))] = None,
) -> Document:
    key_value = idempotency.parse_key(idempotency_key)
    limiter = _upload_limiters.setdefault(settings.uploads_per_minute,
                                          SlidingWindowLimiter(settings.uploads_per_minute, 60))
    if not limiter.hit(str(user.id)):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Upload rate limit exceeded",
                            headers={"Retry-After": str(limiter.retry_after(str(user.id)))})
    display_name = safe_display_filename(file.filename)
    storage = _storage(request)
    try:
        check_extension(display_name)
        staged = storage.stage(file.file, settings.max_upload_bytes)
    except PdfValidationError as exc:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, str(exc)) from None
    except UploadTooLarge as exc:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, str(exc)) from None
    request_fp = idempotency.fingerprint("upload", staged.sha256, display_name)
    if key_value:
        try:
            earlier = _earlier_upload(db, user, key_value, request_fp)
        except HTTPException:  # key reused for a different file: do not leave the staged copy behind
            storage.discard(staged)
            raise
        if earlier is not None:
            storage.discard(staged)
            response.headers[idempotency.REPLAY_HEADER] = "true"
            return earlier
    slots = _inspection_slots.setdefault(settings.max_concurrent_pdf_inspections,
                                         threading.BoundedSemaphore(settings.max_concurrent_pdf_inspections))
    if not slots.acquire(timeout=2):
        # Bounded parallel parsing: a burst of hostile uploads cannot exhaust threads or memory.
        storage.discard(staged)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The server is busy; try the upload again shortly",
                            headers={"Retry-After": "5"})
    try:
        if staged.size == 0:
            raise PdfValidationError("The file is empty")
        check_magic(staged.head)
        info = inspect_pdf(staged.path, settings.max_pdf_pages,
                           ParseLimits(settings.pdf_parse_timeout_seconds, settings.pdf_parse_memory_mb))
    except PdfValidationError as exc:
        storage.discard(staged)
        audit.record(db, org_id=user.org_id, actor_id=user.id, action="upload_rejected", entity_type="document",
                     entity_id=None, details={"reason": str(exc), "size": staged.size})
        db.commit()
        code = status.HTTP_415_UNSUPPORTED_MEDIA_TYPE if "not a PDF" in str(exc) else status.HTTP_422_UNPROCESSABLE_CONTENT
        raise HTTPException(code, str(exc)) from None
    except Exception:  # e.g. the parser process could not be started: never leave the staged file behind
        storage.discard(staged)
        raise
    finally:
        slots.release()

    key = storage.commit(staged, user.org_id)
    try:
        doc = Document(org_id=user.org_id, uploaded_by_id=user.id, original_filename=display_name,
                       storage_key=key, sha256=staged.sha256, size_bytes=staged.size, mime_type="application/pdf",
                       page_count=info.page_count, status=DocumentStatus.QUEUED, review_reasons=[])
        db.add(doc)
        db.flush()
        job = jobs.enqueue(db, doc.id, settings.job_max_attempts)
        audit.record(db, org_id=user.org_id, actor_id=user.id, action="document_uploaded", entity_type="document",
                     entity_id=doc.id, details={"size": staged.size, "pages": info.page_count,
                                                "sha256": staged.sha256})
        if key_value:
            idempotency.remember(db, org_id=user.org_id, user_id=user.id, scope="upload", key=key_value,
                                 request_fingerprint=request_fp, resource_id=doc.id)
        db.commit()
    except Exception as exc:
        db.rollback()
        storage.delete(key)  # never leave orphaned files behind
        if key_value and isinstance(exc, IntegrityError):
            # Two identical requests raced; the other one won. Return its document.
            winner = _earlier_upload(db, user, key_value, request_fp)
            if winner is not None:
                response.headers[idempotency.REPLAY_HEADER] = "true"
                return winner
        raise
    logger.info("document uploaded", extra={"ctx": {"document_id": str(doc.id), "size": staged.size}})
    _schedule_inline(request, background, settings, job.id)
    return doc


def _earlier_upload(db: Session, user: UploaderUser, key: str, request_fp: str) -> Document | None:
    doc_id = idempotency.lookup(db, org_id=user.org_id, user_id=user.id, scope="upload", key=key,
                                request_fingerprint=request_fp)
    return db.get(Document, doc_id) if doc_id else None


SortKey = Literal["newest", "oldest", "name", "status", "amount_desc", "amount_asc"]


def _filtered(user: User, status_: DocumentStatus | None, document_type: DocumentType | None, q: str | None,
              date_from: date | None, date_to: date | None) -> Select[Any]:
    """The documents of the caller's organisation that match the list filters (shared by the list and the export)."""
    base = select(Document).where(Document.org_id == user.org_id)
    if status_:
        base = base.where(Document.status == status_)
    if document_type:
        base = base.where(Document.document_type == document_type)
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        supplier_match = (select(Extraction.id)
                          .join(ExtractedField, ExtractedField.extraction_id == Extraction.id)
                          .where(Extraction.document_id == Document.id, Extraction.is_current.is_(True),
                                 ExtractedField.name == "supplier_name",
                                 ExtractedField.value.ilike(pattern, escape="\\")).exists())
        base = base.where(or_(Document.original_filename.ilike(pattern, escape="\\"), supplier_match))
    if date_from:
        base = base.where(Document.created_at >= datetime.combine(date_from, time.min, tzinfo=UTC))
    if date_to and date_to < date.max:  # date.max is "no upper bound" (and would overflow below)
        base = base.where(Document.created_at < datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=UTC))
    return base


def _sorted(db: Session, user: User, base: Select[Any], sort: str
            ) -> tuple[Select[Any], list[Any]]:
    order: list[Any]
    if sort in ("amount_desc", "amount_asc"):
        amt = current_amount_subquery(db, user.org_id)
        base = base.outerjoin(amt, amt.c.document_id == Document.id)
        order = [(amt.c.amount.desc() if sort == "amount_desc" else amt.c.amount.asc()).nulls_last()]
    elif sort == "oldest":
        order = [Document.created_at.asc()]
    elif sort == "name":
        order = [func.lower(Document.original_filename)]
    elif sort == "status":
        order = [Document.status, Document.created_at.desc()]
    else:
        order = [Document.created_at.desc()]
    return base, order


@router.get("", response_model=DocumentPage)
def list_documents(
    user: CurrentUser,
    db: DbDep,
    status_: Annotated[DocumentStatus | None, Query(alias="status")] = None,
    document_type: DocumentType | None = None,
    q: Annotated[str | None, Query(max_length=100, description="Matches file name or supplier")] = None,
    date_from: Annotated[date | None, Query(description="Uploaded on or after (UTC date)")] = None,
    date_to: Annotated[date | None, Query(description="Uploaded on or before (UTC date)")] = None,
    sort: SortKey = "newest",
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> DocumentPage:
    base = _filtered(user, status_, document_type, q, date_from, date_to)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    base, order = _sorted(db, user, base, sort)
    items = db.scalars(base.order_by(*order, Document.id).offset((page - 1) * page_size).limit(page_size)).all()
    summaries = with_key_values(db, [DocumentSummary.model_validate(d) for d in items])
    return DocumentPage(items=summaries, total=total, page=page, page_size=page_size)


MAX_EXPORT_ROWS = 10_000
_CSV_COLUMNS = ("id", "file_name", "status", "document_type", "supplier", "amount", "currency", "document_date",
                "uploaded_at", "pages")


def _csv_text(value: str | None) -> str:
    """Neutralises spreadsheet formulas: a cell that starts with = + - @ (or a control character) is prefixed
    with an apostrophe, so opening the file in Excel or Sheets cannot run something a PDF put in a name."""
    text_value = value or ""
    return "'" + text_value if text_value[:1] in ("=", "+", "-", "@", "\t", "\r", "\n") else text_value


@router.get("/export.csv", summary="Export the filtered document list as CSV")
def export_documents(
    user: ReviewerUser,
    db: DbDep,
    status_: Annotated[DocumentStatus | None, Query(alias="status")] = None,
    document_type: DocumentType | None = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    date_from: date | None = None,
    date_to: date | None = None,
    sort: SortKey = "newest",
) -> Response:
    base = _filtered(user, status_, document_type, q, date_from, date_to)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    if total > MAX_EXPORT_ROWS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"{total} documents match; narrow the filters to at most {MAX_EXPORT_ROWS:,}")
    base, order = _sorted(db, user, base, sort)
    docs = db.scalars(base.order_by(*order, Document.id)).all()
    summaries = with_key_values(db, [DocumentSummary.model_validate(d) for d in docs])
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(_CSV_COLUMNS)
    for d in summaries:
        writer.writerow([
            str(d.id), _csv_text(d.original_filename), d.status.value, d.document_type.value if d.document_type else "",
            _csv_text(d.supplier_name), d.total_amount or "", d.currency or "", d.document_date or "",
            d.created_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M"), d.page_count or "",
        ])
    audit.record(db, org_id=user.org_id, actor_id=user.id, action="documents_exported", entity_type="document",
                 entity_id=None, details={"rows": len(summaries), "status": status_.value if status_ else None,
                                          "document_type": document_type.value if document_type else None,
                                          "filtered_by_text": bool(q), "date_from": str(date_from) if date_from else None,
                                          "date_to": str(date_to) if date_to else None})
    db.commit()
    name = f"docflow-documents-{datetime.now(UTC):%Y-%m-%d}.csv"
    # The byte-order mark makes Excel read the file as UTF-8 (accents, non-Latin names).
    return Response("\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


def build_detail(db: Session, doc: Document) -> DocumentDetail:
    db.refresh(doc)
    detail = DocumentDetail.model_validate(doc)
    detail.uploaded_by_email = doc.uploaded_by.email if doc.uploaded_by else None
    classes = db.scalars(select(Classification).where(Classification.document_id == doc.id)
                         .order_by(Classification.created_at.desc())).all()
    detail.classification_history = [c for c in classes]  # type: ignore[misc]
    current = next((c for c in classes if c.is_current), None)
    detail.classification = current  # type: ignore[assignment]
    ext = db.scalar(select(Extraction).options(selectinload(Extraction.fields))
                    .where(Extraction.document_id == doc.id, Extraction.is_current.is_(True)))
    detail.extraction_versions = db.scalar(select(func.count(Extraction.id))
                                           .where(Extraction.document_id == doc.id)) or 0
    doc_type = doc.document_type or DocumentType.OTHER
    detail.expected_fields = list(DOC_TYPES[doc_type].fields)
    if ext:
        eo = ExtractionOut.model_validate(ext)
        eo.fields = [FieldOut.model_validate(f).model_copy(update={"label": FIELDS[f.name].label})
                     for f in ext.fields if f.name in FIELDS]
        order = {n: i for i, n in enumerate(DOC_TYPES[doc_type].fields)}
        eo.fields.sort(key=lambda f: order.get(f.name, 999))
        detail.extraction = eo
    detail.validation_results = [ValidationOut.model_validate(v) for v in sorted(
        doc.validation_results, key=lambda v: (v.severity.value, v.rule_code))]
    detail.anomalies = list(doc.anomalies)  # type: ignore[arg-type]
    dups = db.scalars(select(DuplicateCandidate).options(selectinload(DuplicateCandidate.candidate))
                      .where(DuplicateCandidate.document_id == doc.id)
                      .order_by(DuplicateCandidate.score.desc())).all()
    detail.duplicates = [DuplicateOut.model_validate(d).model_copy(
        update={"candidate_filename": d.candidate.original_filename}) for d in dups]
    detail.reviews = [ReviewOut.model_validate(r).model_copy(
        update={"reviewer_email": r.reviewer.email if r.reviewer else "system"}) for r in doc.reviews]
    detail.jobs = list(doc.jobs)  # type: ignore[arg-type]
    detail.blocking_issues = blocking_issues(db, doc) if doc.status is DocumentStatus.NEEDS_REVIEW else []
    return detail


@router.get("/{document_id}", response_model=DocumentDetail)
def get_document(document_id: uuid.UUID, user: CurrentUser, db: DbDep) -> DocumentDetail:
    return build_detail(db, get_org_document(db, user, document_id))


@router.get("/{document_id}/file", response_class=FileResponse,
            responses={200: {"content": {"application/pdf": {}}}})
def download_file(request: Request, document_id: uuid.UUID, user: CurrentUser, db: DbDep) -> FileResponse:
    doc = get_org_document(db, user, document_id)
    path = _storage(request).path_for(doc.storage_key)
    audit.record(db, org_id=user.org_id, actor_id=user.id, action="document_file_accessed",
                 entity_type="document", entity_id=doc.id)
    db.commit()
    return FileResponse(path, media_type="application/pdf", filename=doc.original_filename,
                        content_disposition_type="attachment",
                        headers={"Content-Security-Policy": "sandbox", "Cache-Control": "private, no-store"})


@router.get("/{document_id}/audit", response_model=list[AuditOut])
def document_audit(document_id: uuid.UUID, user: CurrentUser, db: DbDep) -> list[AuditOut]:
    doc = get_org_document(db, user, document_id)
    events = db.scalars(select(AuditEvent).options(selectinload(AuditEvent.actor))
                        .where(AuditEvent.entity_type == "document", AuditEvent.entity_id == doc.id,
                               AuditEvent.org_id == user.org_id)
                        .order_by(AuditEvent.created_at.desc()).limit(200)).all()
    return [AuditOut.model_validate(e).model_copy(update={"actor_email": e.actor.email if e.actor else None})
            for e in events]


@router.post("/{document_id}/reprocess", response_model=DocumentSummary, status_code=status.HTTP_202_ACCEPTED)
def reprocess(request: Request, background: BackgroundTasks, document_id: uuid.UUID, user: ReviewerUser,
              db: DbDep, settings: SettingsDep) -> Document:
    doc = get_org_document(db, user, document_id, for_update=True)
    if doc.status not in (DocumentStatus.FAILED, DocumentStatus.NEEDS_REVIEW):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Document is '{doc.status.value}' and cannot be reprocessed")
    try:
        job = jobs.enqueue(db, doc.id, settings.job_max_attempts)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Document is already queued for processing") from None
    doc.status = DocumentStatus.QUEUED
    doc.failure_reason = None
    audit.record(db, org_id=user.org_id, actor_id=user.id, action="reprocess_requested", entity_type="document",
                 entity_id=doc.id)
    db.commit()
    _schedule_inline(request, background, settings, job.id)
    return doc


@router.post("/{document_id}/review", response_model=DocumentDetail)
def review_document(document_id: uuid.UUID, body: ReviewRequest, user: ReviewerUser, db: DbDep,
                    settings: SettingsDep, response: Response,
                    idempotency_key: Annotated[str | None, Header(alias=idempotency.HEADER, description=(
                        "Optional. Retrying with the same key returns the current document instead of a "
                        "version conflict"))] = None) -> DocumentDetail:
    key_value = idempotency.parse_key(idempotency_key)
    doc = get_org_document(db, user, document_id, for_update=True)  # the row lock serialises twin requests
    request_fp = idempotency.fingerprint("review", str(document_id), body.model_dump(mode="json"))
    if key_value and idempotency.lookup(db, org_id=user.org_id, user_id=user.id, scope="review", key=key_value,
                                        request_fingerprint=request_fp) is not None:
        db.commit()  # releases the row lock; nothing changed
        response.headers[idempotency.REPLAY_HEADER] = "true"
        return build_detail(db, doc)
    try:
        apply_review(db, doc, user, ReviewInput(**body.model_dump()), settings)
        if key_value:
            idempotency.remember(db, org_id=user.org_id, user_id=user.id, scope="review", key=key_value,
                                 request_fingerprint=request_fp, resource_id=doc.id)
        db.commit()
    except ReviewError as exc:
        try:
            if exc.keep_changes:
                db.commit()
            else:
                db.rollback()
        except (StaleDataError, OperationalError):
            db.rollback()
            raise HTTPException(status.HTTP_409_CONFLICT, "The document was modified concurrently; reload") from None
        code = status.HTTP_409_CONFLICT if exc.code == "conflict" else status.HTTP_422_UNPROCESSABLE_CONTENT
        raise HTTPException(code, str(exc)) from None
    except (StaleDataError, OperationalError):  # OperationalError: lock timeout / deadlock victim
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "The document was modified concurrently; reload") from None
    return build_detail(db, doc)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Permanently delete a document")
def delete_document(document_id: uuid.UUID, admin: AdminUser, db: DbDep, request: Request,
                    reason: Annotated[str, Query(min_length=5, max_length=500,
                                                 description="Why it is being deleted (recorded in the audit trail)")]
                    ) -> Response:
    """Removes the document, its extractions, checks, reviews and the stored PDF. The audit trail keeps a record
    that it happened (who, when, why, file hash and size) but not the document's name or contents."""
    doc = get_org_document(db, admin, document_id, for_update=True)
    if doc.status in (DocumentStatus.QUEUED, DocumentStatus.PROCESSING):
        raise HTTPException(status.HTTP_409_CONFLICT, "The document is being processed; wait until it finishes")
    audit.record(db, org_id=admin.org_id, actor_id=admin.id, action="document_deleted", entity_type="document",
                 entity_id=doc.id, details={"reason": reason.strip(), "status": doc.status.value,
                                            "sha256": doc.sha256, "size": doc.size_bytes})
    key = doc.storage_key
    db.delete(doc)
    db.commit()  # the rows are gone first; a missing file is harmless, a missing row with a file is not
    try:
        _storage(request).delete(key)
    except (OSError, StorageError):  # an unremovable file must not turn a completed deletion into an error
        logger.warning("stored file could not be removed after deletion", extra={"ctx": {"document_id": str(document_id)}})
    return Response(status_code=status.HTTP_204_NO_CONTENT)


dup_router = APIRouter(prefix="/duplicates", tags=["duplicates"])


@dup_router.get("", response_model=list[DuplicateOut])
def list_duplicates(user: CurrentUser, db: DbDep,
                    status_: Annotated[DuplicateStatus | None, Query(alias="status")] = DuplicateStatus.OPEN
                    ) -> list[DuplicateOut]:
    q = (select(DuplicateCandidate, Document.original_filename)
         .join(Document, Document.id == DuplicateCandidate.document_id)
         .options(selectinload(DuplicateCandidate.candidate))
         .where(Document.org_id == user.org_id).order_by(DuplicateCandidate.created_at.desc()).limit(200))
    if status_:
        q = q.where(DuplicateCandidate.status == status_)
    return [DuplicateOut.model_validate(d).model_copy(update={"candidate_filename": d.candidate.original_filename,
                                                              "document_filename": name})
            for d, name in db.execute(q).all()]


@dup_router.post("/{dup_id}/resolve", response_model=DuplicateOut)
def resolve_duplicate(dup_id: uuid.UUID, body: DuplicateResolveRequest, user: ReviewerUser, db: DbDep
                      ) -> DuplicateOut:
    new_status = body.status
    doc_id = db.scalar(select(DuplicateCandidate.document_id).join(Document, Document.id == DuplicateCandidate.document_id)
                       .where(DuplicateCandidate.id == dup_id, Document.org_id == user.org_id))
    if doc_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Duplicate candidate not found")
    # Lock order: document first (same as reviews and processing), then the candidate.
    doc = db.get(Document, doc_id, with_for_update={"key_share": True})
    dup = db.scalar(select(DuplicateCandidate).where(DuplicateCandidate.id == dup_id)
                    .with_for_update().execution_options(populate_existing=True))
    if dup is None:  # replaced by a concurrent correction
        raise HTTPException(status.HTTP_409_CONFLICT, "The duplicate candidates changed; reload and try again")
    if doc is None or doc.status is not DocumentStatus.NEEDS_REVIEW:
        raise HTTPException(status.HTTP_409_CONFLICT, "Duplicates can only be resolved while the document awaits review")
    if dup.status is not DuplicateStatus.OPEN:
        raise HTTPException(status.HTTP_409_CONFLICT, "This duplicate candidate has already been resolved")
    comment = body.comment.strip()
    if new_status == "dismissed" and not comment:
        raise HTTPException(422, "A comment is required to dismiss a possible duplicate")
    dup.status = DuplicateStatus(new_status)
    dup.resolved_by_id = user.id
    doc.updated_at = utcnow()  # bump optimistic-lock version: blocking issues changed
    audit.record(db, org_id=user.org_id, actor_id=user.id, action=f"duplicate_{new_status}",
                 entity_type="document", entity_id=dup.document_id,
                 details={"candidate_document_id": str(dup.candidate_document_id), "score": dup.score,
                          "comment": comment[:1000]})
    db.commit()
    return DuplicateOut.model_validate(dup).model_copy(update={"candidate_filename": dup.candidate.original_filename})
