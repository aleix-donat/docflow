"""Document processing pipeline.

Phases:
1. Mark the document PROCESSING (short transaction).
2. Extract text and call the analyzer. No database transaction is held open
   during this potentially slow step.
3. Persist classification, extraction, validation, anomalies and duplicate
   candidates, and decide the next status, in ONE transaction: either all
   results are stored or none are.

Failures are classified as transient (retried with exponential backoff up to
``max_attempts``) or permanent (document marked FAILED with a safe reason).
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import (
    Anomaly,
    AnomalyLevel,
    Classification,
    Document,
    DocumentStatus,
    DocumentType,
    DuplicateCandidate,
    DuplicateStatus,
    ExtractedField,
    Extraction,
    FieldStatus,
    JobStatus,
    ProcessingJob,
    Review,
    ReviewDecision,
    Severity,
    Source,
    ValidationResult,
    utcnow,
)
from app.services import anomalies as anomaly_svc
from app.services import audit, injection
from app.services import duplicates as dup_svc
from app.services.doc_types import DOC_TYPES, FINANCIAL_TYPES
from app.services.llm import AnalysisResult, Analyzer, LLMError
from app.services.normalize import NormalizedField, normalize_field
from app.services.pdf import ParseLimits, PdfValidationError, extract_text, inspect_pdf, simhash64
from app.services.storage import LocalStorage, StorageError
from app.services.validation import Finding, validate

logger = logging.getLogger(__name__)


class PermanentError(Exception):
    pass


@dataclass
class Outcome:
    status: DocumentStatus
    reasons: list[str]


def normalize_all(result: AnalysisResult, threshold: float) -> dict[str, NormalizedField]:
    spec = DOC_TYPES[result.document_type]
    out: dict[str, NormalizedField] = {}
    for name in spec.fields:
        raw = result.fields.get(name)
        out[name] = normalize_field(name, raw.value if raw else None, raw.confidence if raw else None, threshold)
    return out


def replace_validation(db: Session, doc: Document, extraction: Extraction, findings: list[Finding]) -> None:
    db.execute(delete(ValidationResult).where(ValidationResult.document_id == doc.id))
    for f in findings:
        db.add(ValidationResult(document_id=doc.id, extraction_id=extraction.id, rule_code=f.rule_code,
                                severity=f.severity, field=f.field, message=f.message))


def review_reasons(
    findings: list[Finding], anomalies: list[anomaly_svc.AnomalyFinding], dup_count: int,
    fields: dict[str, NormalizedField],
) -> list[str]:
    reasons: list[str] = []
    if any(f.severity is Severity.ERROR for f in findings):
        reasons.append("validation_errors")
    if any(f.severity is Severity.WARNING for f in findings):
        reasons.append("validation_warnings")
    if anomalies:
        reasons.append("anomalies")
    if dup_count:
        reasons.append("possible_duplicate")
    if any(f.status is FieldStatus.UNCERTAIN for f in fields.values()):
        reasons.append("uncertain_fields")
    return reasons


FIELD_ANOMALY_KINDS = frozenset({"high_amount", "amount_outlier_for_supplier", "supplier_currency_change"})

# Deterministic cross-check on the AI classification: a document whose own text reads like a bill
# must not silently escape the financial rules by being classified as something else.
_FINANCIAL_KEYWORDS = re.compile(
    r"\b(invoice\s+(?:no|number|date|#)|total\s+due|amount\s+due|balance\s+due|factura|rechnung|facture|"
    r"bill\s+to)\b", re.IGNORECASE)


def financial_keywords(text: str) -> list[str]:
    return sorted({m.group(0).lower() for m in _FINANCIAL_KEYWORDS.finditer(text)})[:5]


def store_duplicates(db: Session, doc: Document, fields: dict[str, NormalizedField]) -> int:
    """Recompute duplicate candidates for ``doc``. Resolved candidates are kept; open ones are replaced.

    On PostgreSQL a per-organisation advisory lock (held until commit) serialises detection, so two
    copies of the same invoice processed at the same moment still see each other.
    """
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"dedup:{doc.org_id}"})
    dups = dup_svc.detect(db, org_id=doc.org_id, document_id=doc.id, sha256=doc.sha256, simhash=doc.text_simhash,
                          fields=fields)
    db.execute(delete(DuplicateCandidate).where(DuplicateCandidate.document_id == doc.id,
                                                DuplicateCandidate.status == DuplicateStatus.OPEN))
    resolved = {c.candidate_document_id: c for c in db.scalars(
        select(DuplicateCandidate).where(DuplicateCandidate.document_id == doc.id)).all()}
    for d in dups:
        prior = resolved.get(d.candidate_id)
        if prior is None:
            db.add(DuplicateCandidate(document_id=doc.id, candidate_document_id=d.candidate_id, score=d.score,
                                      signals=d.signals, reason=d.reason, status=DuplicateStatus.OPEN))
        elif (prior.status is DuplicateStatus.DISMISSED and _strong(d.signals) and not _strong(prior.signals)):
            # The pair was dismissed on weak evidence; the evidence is strong now, so it needs a fresh decision.
            audit.record(db, org_id=doc.org_id, actor_id=None, action="duplicate_reopened",
                         entity_type="duplicate", entity_id=prior.id,
                         details={"previous_score": prior.score, "score": d.score})
            prior.status, prior.resolved_by_id = DuplicateStatus.OPEN, None
            prior.score, prior.signals, prior.reason = d.score, d.signals, d.reason
    return len(dups)


def _strong(signals: list[dict[str, Any]]) -> bool:
    return any(s.get("strength") == "strong" for s in signals)


def refresh_field_anomalies(
    db: Session, doc: Document, extraction: Extraction, doc_type: DocumentType,
    fields: dict[str, NormalizedField], settings: Settings,
) -> None:
    """After a human correction: recompute the anomalies that depend on field values; keep the others."""
    found = anomaly_svc.detect(
        db, org_id=doc.org_id, document_id=doc.id, doc_type=doc_type, classification_confidence=1.0,
        fields=fields, injection_labels=[], model_flagged_injection=False, is_scanned=False, truncated=False,
        ai_issues=[], high_amount_threshold=settings.high_amount_threshold,
        classification_threshold=settings.classification_confidence_threshold)
    db.execute(delete(Anomaly).where(Anomaly.document_id == doc.id, Anomaly.kind.in_(FIELD_ANOMALY_KINDS)))
    for a in found:
        if a.kind in FIELD_ANOMALY_KINDS:
            db.add(Anomaly(document_id=doc.id, extraction_id=extraction.id, kind=a.kind, level=a.level,
                           explanation=a.explanation, details=a.details))


def _analyze(doc: Document, settings: Settings, analyzer: Analyzer, storage: LocalStorage) -> tuple[
    AnalysisResult, list[str], bool, bool, int | None, int, int, list[str]
]:
    try:
        path = storage.path_for(doc.storage_key)
    except StorageError as exc:
        raise PermanentError("Stored file is missing") from exc
    try:
        limits = ParseLimits(settings.pdf_parse_timeout_seconds, settings.pdf_parse_memory_mb)
        info = inspect_pdf(path, settings.max_pdf_pages, limits)
        text = extract_text(path, settings.max_llm_text_chars, settings.scanned_chars_per_page_threshold, limits)
    except PdfValidationError as exc:
        raise PermanentError(str(exc)) from exc
    joined = text.joined()
    labels = injection.scan(joined)
    keywords = financial_keywords(joined)
    vision_path = None
    if text.is_scanned:
        if settings.llm_allow_pdf_vision and doc.size_bytes <= settings.llm_vision_max_bytes:
            vision_path = path
        elif not joined.strip():
            result = AnalysisResult(
                document_type=DocumentType.OTHER,
                classification_confidence=0.0, rationale="No machine-readable text and OCR is disabled",
                fields={}, suspicious_instructions=False, notes="Manual data entry required", model="none")
            return result, labels, True, text.truncated, None, info.page_count, text.total_chars, keywords
    result = analyzer.analyze(joined, vision_path)
    return (result, labels, text.is_scanned, text.truncated, simhash64(joined), info.page_count, text.total_chars,
            keywords)


def process_job(
    session_factory: Callable[[], Session],
    job_id: uuid.UUID,
    settings: Settings,
    analyzer: Analyzer,
    storage: LocalStorage,
) -> DocumentStatus:
    # ---- phase 1
    with session_factory() as db:
        job = db.get(ProcessingJob, job_id)
        if job is None or job.status is not JobStatus.RUNNING:
            raise ValueError("job is not running")
        doc = db.get(Document, job.document_id)
        assert doc is not None
        doc.status = DocumentStatus.PROCESSING
        doc.failure_reason = None
        audit.record(db, org_id=doc.org_id, action="processing_started", entity_type="document",
                     entity_id=doc.id, actor_type=Source.SYSTEM, details={"attempt": job.attempts})
        db.commit()
        doc_id, attempts, max_attempts = doc.id, job.attempts, job.max_attempts
        db.expunge(doc)

    # ---- phase 2
    try:
        analysis, labels, is_scanned, truncated, simhash, pages, chars, keywords = _analyze(
            doc, settings, analyzer, storage)
    except Exception as exc:  # classified below; unexpected errors are retried as transient
        known = isinstance(exc, (PermanentError, LLMError))
        transient = exc.transient if isinstance(exc, LLMError) else not known
        safe_msg = str(exc) if known else "Internal processing error"
        if not known:
            logger.exception("unexpected processing error", extra={"ctx": {"document_id": str(doc_id)}})
        else:
            logger.warning("processing failed", extra={"ctx": {
                "document_id": str(doc_id), "reason": safe_msg, "transient": transient, "attempt": attempts}})
        return _record_failure(session_factory, job_id, doc_id, safe_msg, transient and attempts < max_attempts,
                               attempts)

    # ---- phase 3 (one transaction; any failure is recorded instead of leaving the job stuck)
    def persist() -> DocumentStatus:
        with session_factory() as db:
            job, doc = _owned(db, job_id, doc_id, attempts)
            if job is None or doc is None:
                return _abandon(db, doc_id, attempts)
            fields = normalize_all(analysis, settings.confidence_threshold)
            findings = validate(analysis.document_type, fields, tolerance=Decimal(str(settings.amount_tolerance)))

            db.execute(update(Classification).where(Classification.document_id == doc.id).values(is_current=False))
            db.add(Classification(document_id=doc.id, document_type=analysis.document_type,
                                  confidence=analysis.classification_confidence, rationale=analysis.rationale,
                                  source=Source.AI, is_current=True))
            db.execute(update(Extraction).where(Extraction.document_id == doc.id).values(is_current=False))
            next_version = (db.scalar(select(Extraction.version).where(Extraction.document_id == doc.id)
                                      .order_by(Extraction.version.desc()).limit(1)) or 0) + 1
            extraction = Extraction(
                document_id=doc.id, version=next_version, source=Source.AI, is_current=True, model=analysis.model,
                input_tokens=analysis.input_tokens, output_tokens=analysis.output_tokens, llm_notes=analysis.notes,
                fields=[ExtractedField(name=f.name, value=f.value, raw_value=f.raw_value, confidence=f.confidence,
                                       status=f.status, note=f.note) for f in fields.values()],
            )
            db.add(extraction)
            db.flush()
            replace_validation(db, doc, extraction, findings)

            found_anomalies = anomaly_svc.detect(
                db, org_id=doc.org_id, document_id=doc.id, doc_type=analysis.document_type,
                classification_confidence=analysis.classification_confidence, fields=fields,
                injection_labels=labels, model_flagged_injection=analysis.suspicious_instructions,
                is_scanned=is_scanned, truncated=truncated, ai_issues=analysis.issues,
                high_amount_threshold=settings.high_amount_threshold,
                classification_threshold=settings.classification_confidence_threshold)
            if keywords and analysis.document_type not in FINANCIAL_TYPES:
                found_anomalies.append(anomaly_svc.AnomalyFinding(
                    "financial_terms_in_non_financial_document", AnomalyLevel.MEDIUM,
                    f"The text contains billing terms ({', '.join(keywords)}) but the document was classified as "
                    f"'{analysis.document_type.value}', so financial checks did not run. Verify the document type.",
                    {"keywords": keywords}))
            db.execute(delete(Anomaly).where(Anomaly.document_id == doc.id))
            for a in found_anomalies:
                db.add(Anomaly(document_id=doc.id, extraction_id=extraction.id, kind=a.kind, level=a.level,
                               explanation=a.explanation, details=a.details))

            doc.text_simhash = simhash
            dup_count = store_duplicates(db, doc, fields)

            reasons = review_reasons(findings, found_anomalies, dup_count, fields)
            if analysis.model == "mock-heuristic":
                reasons.append("mock_analyzer")
            doc.document_type = analysis.document_type
            doc.page_count, doc.text_chars, doc.is_scanned = pages, chars, is_scanned
            doc.review_reasons = reasons
            # Auto-approval (off by default) only ever applies to text-based financial documents, where every
            # deterministic rule ran, with no issues of any kind.
            if (settings.auto_approve_clean_documents and not reasons and not is_scanned
                    and analysis.document_type in FINANCIAL_TYPES):
                doc.status = DocumentStatus.APPROVED
                db.add(Review(document_id=doc.id, reviewer_id=None, decision=ReviewDecision.APPROVED,
                              comment="Auto-approved: no validation issues, anomalies or duplicates"))
                for f in extraction.fields:
                    if f.status is FieldStatus.EXTRACTED:
                        f.status = FieldStatus.VALIDATED
            else:
                doc.status = DocumentStatus.NEEDS_REVIEW

            job.status = JobStatus.SUCCEEDED
            job.last_error = None
            job.locked_by = None
            audit.record(db, org_id=doc.org_id, action="processing_completed", entity_type="document",
                         entity_id=doc.id, actor_type=Source.SYSTEM, details={
                             "document_type": analysis.document_type.value, "status": doc.status.value,
                             "model": analysis.model, "errors": sum(f.severity is Severity.ERROR for f in findings),
                             "anomalies": len(found_anomalies), "duplicates": dup_count,
                             "input_tokens": analysis.input_tokens, "output_tokens": analysis.output_tokens})
            db.commit()
            logger.info("document processed", extra={"ctx": {
                "document_id": str(doc.id), "status": doc.status.value, "type": analysis.document_type.value}})
            return doc.status

    try:
        return persist()
    except Exception as exc:  # must never leave the job RUNNING / document PROCESSING
        logger.exception("failed to store processing results", extra={"ctx": {"document_id": str(doc_id)}})
        transient = isinstance(exc, OperationalError)
        return _record_failure(session_factory, job_id, doc_id, "Internal error while saving results",
                               transient and attempts < max_attempts, attempts)


def _owned(
    db: Session, job_id: uuid.UUID, doc_id: uuid.UUID, attempts: int,
) -> tuple[ProcessingJob | None, Document | None]:
    """Lock and return the job and document only if this run still owns them.

    A run loses ownership when its job was re-queued as stale (and possibly re-claimed, which
    increments ``attempts``) or the document left PROCESSING. A late run must then write nothing,
    or it could overwrite a newer result or a document a reviewer has already approved.
    """
    job = db.get(ProcessingJob, job_id, with_for_update=True)
    # FOR NO KEY UPDATE (not FOR UPDATE): foreign-key checks from other transactions inserting duplicate
    # candidates that point at this document take FOR KEY SHARE, which this does not block -> no deadlock
    # with the duplicate-detection advisory lock.
    doc = db.get(Document, doc_id, with_for_update={"key_share": True})
    if (job is None or doc is None or job.status is not JobStatus.RUNNING or job.attempts != attempts
            or doc.status is not DocumentStatus.PROCESSING):
        return None, None
    return job, doc


def _abandon(db: Session, doc_id: uuid.UUID, attempts: int) -> DocumentStatus:
    db.rollback()
    logger.warning("processing result discarded: job ownership lost", extra={"ctx": {
        "document_id": str(doc_id), "attempt": attempts}})
    doc = db.get(Document, doc_id)
    return doc.status if doc else DocumentStatus.FAILED


def _record_failure(
    session_factory: Callable[[], Session], job_id: uuid.UUID, doc_id: uuid.UUID, reason: str, retry: bool,
    attempts: int,
) -> DocumentStatus:
    with session_factory() as db:
        job, doc = _owned(db, job_id, doc_id, attempts)
        if job is None or doc is None:
            return _abandon(db, doc_id, attempts)
        job.last_error = reason[:500]
        job.locked_by = None
        if retry:
            job.status = JobStatus.QUEUED
            job.run_after = utcnow() + timedelta(seconds=min(30 * 2 ** (attempts - 1), 900))
            doc.status = DocumentStatus.QUEUED
            doc.failure_reason = f"Retry scheduled after error: {reason}"[:500]
        else:
            job.status = JobStatus.FAILED
            doc.status = DocumentStatus.FAILED
            doc.failure_reason = reason[:500]
        audit.record(db, org_id=doc.org_id, action="processing_retry_scheduled" if retry else "processing_failed",
                     entity_type="document", entity_id=doc.id, actor_type=Source.SYSTEM,
                     details={"reason": reason, "attempt": attempts})
        db.commit()
        return doc.status
