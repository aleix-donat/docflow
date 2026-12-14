"""Human review: corrections, approval and rejection.

Rules
- Only documents in NEEDS_REVIEW can be reviewed.
- Corrections never overwrite AI output: they create a new extraction version
  (source=human) and re-run deterministic validation on it.
- Approval is refused while blocking problems remain (validation errors, open
  strong or confirmed duplicate candidates, high-severity anomalies) unless the
  reviewer explicitly acknowledges them and gives a comment. Nothing is ever
  approved implicitly.
- Separation of duties: the uploader cannot approve their own document unless
  ``ALLOW_SELF_APPROVAL`` is set.
- ``expected_version`` implements optimistic locking: if the document changed
  since the reviewer loaded it, the review is rejected with a conflict.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from sqlalchemy import delete, select, update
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
    Review,
    ReviewDecision,
    Severity,
    Source,
    User,
    ValidationResult,
    utcnow,
)
from app.services import audit
from app.services.doc_types import DOC_TYPES, FIELDS, FINANCIAL_TYPES
from app.services.normalize import NormalizedField, normalize_value
from app.services.pipeline import refresh_field_anomalies, replace_validation, store_duplicates
from app.services.validation import validate


class ReviewError(Exception):
    """``keep_changes``: the caller must commit (not roll back) before reporting the error."""

    def __init__(self, message: str, code: Literal["conflict", "invalid"] = "invalid", *,
                 keep_changes: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.keep_changes = keep_changes


@dataclass
class ReviewInput:
    action: Literal["approve", "reject", "save"]
    expected_version: int
    comment: str = ""
    corrections: dict[str, str | None] | None = None
    document_type: DocumentType | None = None
    acknowledge_issues: bool = False


def current_extraction(db: Session, doc_id: uuid.UUID) -> Extraction | None:
    return db.scalar(select(Extraction).where(Extraction.document_id == doc_id, Extraction.is_current.is_(True)))


def blocking_issues(db: Session, doc: Document) -> list[str]:
    issues: list[str] = []
    n_errors = len(db.scalars(select(ValidationResult.id).where(
        ValidationResult.document_id == doc.id, ValidationResult.severity == Severity.ERROR)).all())
    if n_errors:
        issues.append(f"{n_errors} validation error(s)")
    dups = db.scalars(select(DuplicateCandidate).where(DuplicateCandidate.document_id == doc.id)).all()
    if any(d.status is DuplicateStatus.CONFIRMED for d in dups):
        issues.append("confirmed duplicate (reject it instead)")
    if any(d.status is DuplicateStatus.OPEN and is_strong(d) for d in dups):
        issues.append("unresolved likely duplicate")
    high = db.scalars(select(Anomaly.kind).where(Anomaly.document_id == doc.id,
                                                 Anomaly.level == AnomalyLevel.HIGH)).all()
    if high:
        issues.append("high-severity anomaly: " + ", ".join(sorted(set(high))))
    return issues


def is_strong(dup: DuplicateCandidate) -> bool:
    return any(s.get("strength") == "strong" for s in dup.signals)


def _apply_corrections(db: Session, doc: Document, user: User, data: ReviewInput, settings: Settings) -> bool:
    tolerance = Decimal(str(settings.amount_tolerance))
    corrections = {k: v for k, v in (data.corrections or {}).items()}
    type_changed = data.document_type is not None and data.document_type != doc.document_type
    if not corrections and not type_changed:
        return False
    new_type = data.document_type or doc.document_type or DocumentType.OTHER
    spec = DOC_TYPES[new_type]
    unknown = [k for k in corrections if k not in FIELDS or k not in spec.fields]
    if unknown:
        raise ReviewError(f"Fields not valid for type '{new_type.value}': {', '.join(sorted(unknown))}")
    normalized_corrections: dict[str, str | None] = {}
    for name, raw in corrections.items():
        raw = raw.strip() if isinstance(raw, str) else None
        value, err = normalize_value(name, raw)
        if err:
            raise ReviewError(f"Invalid value for {FIELDS[name].label}")
        normalized_corrections[name] = value

    old_type = doc.document_type
    if type_changed:
        db.execute(update(Classification).where(Classification.document_id == doc.id).values(is_current=False))
        db.add(Classification(document_id=doc.id, document_type=new_type, confidence=1.0,
                              rationale="Corrected by reviewer", source=Source.HUMAN, is_current=True,
                              created_by_id=user.id))
        doc.document_type = new_type

    prev = current_extraction(db, doc.id)
    prev_fields = {f.name: f for f in (prev.fields if prev else [])}
    db.execute(update(Extraction).where(Extraction.document_id == doc.id).values(is_current=False))
    new = Extraction(document_id=doc.id, version=(prev.version + 1) if prev else 1, source=Source.HUMAN,
                     is_current=True, model=None, created_by_id=user.id, fields=[])
    normalized: dict[str, NormalizedField] = {}
    for name in spec.fields:
        if name in normalized_corrections:
            value = normalized_corrections[name]
            status = FieldStatus.CORRECTED if value is not None else FieldStatus.MISSING
            nf = NormalizedField(name, value, corrections[name], 1.0, status, "corrected_by_reviewer")
        elif name in prev_fields:
            p = prev_fields[name]
            nf = NormalizedField(name, p.value, p.raw_value, p.confidence, p.status, p.note)
        else:
            nf = NormalizedField(name, None, None, None, FieldStatus.MISSING)
        normalized[name] = nf
        new.fields.append(ExtractedField(name=name, value=nf.value, raw_value=nf.raw_value,
                                         confidence=nf.confidence, status=nf.status, note=nf.note))
    db.add(new)
    db.flush()
    replace_validation(db, doc, new, validate(new_type, normalized, tolerance=tolerance))
    # Corrected values get the same scrutiny as AI values: amount and supplier checks and duplicate
    # detection run again, so a correction cannot quietly create a duplicate or an outlier.
    refresh_field_anomalies(db, doc, new, new_type, normalized, settings)
    store_duplicates(db, doc, normalized)
    if type_changed and new_type in FINANCIAL_TYPES:  # moved back: the warning no longer applies
        db.execute(delete(Anomaly).where(Anomaly.document_id == doc.id, Anomaly.kind.in_(
            ("financial_type_removed", "financial_terms_in_non_financial_document"))))
    already_flagged = db.scalar(select(Anomaly.id).where(Anomaly.document_id == doc.id,
                                                         Anomaly.kind == "financial_type_removed"))
    if type_changed and old_type in FINANCIAL_TYPES and new_type not in FINANCIAL_TYPES and not already_flagged:
        # Moving a bill out of the financial types switches off every amount check: make that visible
        # and blocking, so it needs an explicit, audited acknowledgement.
        db.add(Anomaly(document_id=doc.id, extraction_id=new.id, kind="financial_type_removed", level=AnomalyLevel.HIGH,
                       explanation=f"A reviewer changed the type from '{old_type.value}' to '{new_type.value}', "
                                   "so financial validation no longer applies.",
                       details={"from": old_type.value, "to": new_type.value}))
    db.flush()
    return True


# Fields whose change by one person must be checked by another: amounts, and everything duplicate
# detection relies on (changing them could hide a duplicate). A type change is treated the same way.
SENSITIVE_FIELDS = frozenset({"subtotal", "tax_amount", "tax_rate", "total_amount", "currency", "contract_value",
                              "supplier_name", "supplier_tax_id", "document_number", "document_date",
                              "document_type"})


def _open_candidates(db: Session, doc: Document) -> set[tuple[uuid.UUID, bool]]:
    """(candidate, is strong) for every open candidate: a candidate that became strong counts as new."""
    return {(d.candidate_document_id, is_strong(d)) for d in db.scalars(select(DuplicateCandidate).where(
        DuplicateCandidate.document_id == doc.id, DuplicateCandidate.status == DuplicateStatus.OPEN)).all()}


def _fields_of(ext: Extraction) -> dict[str, NormalizedField]:
    return {f.name: NormalizedField(f.name, f.value, f.raw_value, f.confidence, f.status, f.note) for f in ext.fields}


def _corrected_sensitive(db: Session, doc: Document, user: User, data: ReviewInput) -> bool:
    """Did this user change amounts, identity fields or the type of this document (now or earlier)?"""
    if SENSITIVE_FIELDS & set(data.corrections or {}) or (
            data.document_type is not None and data.document_type != doc.document_type):
        return True
    earlier = db.scalars(select(Review.corrections).where(
        Review.document_id == doc.id, Review.reviewer_id == user.id,
        Review.decision == ReviewDecision.CORRECTED)).all()
    return any(SENSITIVE_FIELDS & set(c or {}) for c in earlier)


def apply_review(db: Session, doc: Document, user: User, data: ReviewInput, settings: Settings) -> Review:
    if doc.version != data.expected_version:
        raise ReviewError("The document was modified by someone else; reload and try again", "conflict")
    if doc.status is not DocumentStatus.NEEDS_REVIEW:
        raise ReviewError(f"Document is '{doc.status.value}' and cannot be reviewed", "conflict")
    comment = data.comment.strip()
    if data.action == "reject" and not comment:
        raise ReviewError("A comment is required when rejecting a document")
    approving = data.action == "approve"
    if approving and not settings.allow_self_approval:
        if doc.uploaded_by_id is not None and doc.uploaded_by_id == user.id:
            raise ReviewError("Separation of duties: a document must be approved by someone other than its uploader")
        if _corrected_sensitive(db, doc, user, data):
            raise ReviewError("Four-eyes rule: amounts, identifiers or the type you corrected must be approved "
                              "by another reviewer")
    if approving and (data.corrections or (data.document_type is not None
                                            and data.document_type != doc.document_type)):
        # Corrections can create new issues (a duplicate, an outlier, a new error): the approver must see the
        # corrected document and its issues before approving it, so saving and approving are separate steps.
        raise ReviewError("Save corrections first and check the resulting issues, then approve")

    old_type = doc.document_type
    corrected = _apply_corrections(db, doc, user, data, settings)

    if approving:
        # Re-check duplicates at the moment of approval: another copy may have been processed since.
        ext_now = current_extraction(db, doc.id)
        if ext_now is not None:
            open_before = _open_candidates(db, doc)
            store_duplicates(db, doc, _fields_of(ext_now))
            db.flush()
            new_candidates = _open_candidates(db, doc) - open_before
            if new_candidates:
                # The reviewer has not seen this one: no acknowledgement can cover it. Keep the new candidate
                # (and bump the version) so it shows up when the reviewer reloads.
                audit.record(db, org_id=doc.org_id, actor_id=user.id, action="duplicate_found_at_approval",
                             entity_type="document", entity_id=doc.id,
                             details={"candidates": sorted(f"{c} ({'strong' if s else 'possible'})"
                                                           for c, s in new_candidates)})
                doc.updated_at = utcnow()
                raise ReviewError("A new possible duplicate was found just now; reload the document and check it",
                                  "conflict", keep_changes=True)
        if db.scalar(select(DuplicateCandidate.id).where(DuplicateCandidate.document_id == doc.id,
                                                         DuplicateCandidate.status == DuplicateStatus.CONFIRMED)):
            raise ReviewError("This document is a confirmed duplicate and cannot be approved; reject it instead")
        issues = blocking_issues(db, doc)
        if issues and not (data.acknowledge_issues and comment):
            raise ReviewError(
                "Cannot approve while blocking issues remain (" + "; ".join(issues) + "). Correct them, or "
                "acknowledge them explicitly with a comment.")
        ext = current_extraction(db, doc.id)
        for f in ext.fields if ext else []:
            if f.status in (FieldStatus.EXTRACTED, FieldStatus.CORRECTED, FieldStatus.UNCERTAIN):
                f.status = FieldStatus.VALIDATED
        doc.status = DocumentStatus.APPROVED
        decision = ReviewDecision.APPROVED
    elif data.action == "reject":
        doc.status = DocumentStatus.REJECTED
        decision = ReviewDecision.REJECTED
    else:
        if not corrected:
            raise ReviewError("Nothing to save: no corrections were provided")
        decision = ReviewDecision.CORRECTED

    review = Review(document_id=doc.id, reviewer_id=user.id, decision=decision, comment=comment,
                    corrections=dict(data.corrections or {}) | (
                        {"document_type": data.document_type.value} if data.document_type
                        and data.document_type != old_type else {}),
                    acknowledged_issues=data.acknowledge_issues)
    db.add(review)
    audit.record(db, org_id=doc.org_id, actor_id=user.id, action=f"review_{decision.value}",
                 entity_type="document", entity_id=doc.id,
                 details={"corrected_fields": sorted((data.corrections or {}).keys()),
                          "acknowledged_issues": data.acknowledge_issues,
                          "type_changed": data.document_type is not None and data.document_type != old_type})
    # Always dirty the document row so the optimistic-lock version is bumped on
    # flush, even when only child rows (a new extraction) changed.
    doc.updated_at = utcnow()
    return review
