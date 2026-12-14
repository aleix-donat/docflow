"""Pydantic request/response models for the HTTP API."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.models import (
    AnomalyLevel,
    DocumentStatus,
    DocumentType,
    DuplicateStatus,
    FieldStatus,
    JobStatus,
    ReviewDecision,
    Role,
    Severity,
    Source,
)


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---- auth / users
class LoginRequest(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=256)


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105 - not a secret
    expires_in: int


class UserOut(ORM):
    id: uuid.UUID
    email: str
    full_name: str
    role: Role
    is_active: bool
    org_id: uuid.UUID


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=12, max_length=256)


class ResetPasswordRequest(BaseModel):
    new_password: str = Field(min_length=12, max_length=256)


class UserCreate(BaseModel):
    email: EmailStr
    full_name: str = Field(default="", max_length=200)
    password: str = Field(min_length=12, max_length=256)
    role: Role


# ---- documents
class DocumentSummary(ORM):
    id: uuid.UUID
    original_filename: str
    status: DocumentStatus
    document_type: DocumentType | None
    size_bytes: int
    page_count: int | None
    review_reasons: list[str]
    failure_reason: str | None
    created_at: datetime
    updated_at: datetime
    version: int
    # Key values from the current extraction, for lists (read-only, filled by the list endpoints).
    supplier_name: str | None = None
    total_amount: str | None = None
    currency: str | None = None
    document_date: str | None = None


class DocumentPage(BaseModel):
    items: list[DocumentSummary]
    total: int
    page: int
    page_size: int


class ClassificationOut(ORM):
    id: uuid.UUID
    document_type: DocumentType
    confidence: float
    rationale: str
    source: Source
    is_current: bool
    created_at: datetime


class FieldOut(ORM):
    name: str
    label: str = ""
    value: str | None
    raw_value: str | None
    confidence: float | None
    status: FieldStatus
    note: str | None


class ExtractionOut(ORM):
    id: uuid.UUID
    version: int
    source: Source
    model: str | None
    input_tokens: int | None
    output_tokens: int | None
    llm_notes: str | None
    created_at: datetime
    fields: list[FieldOut]


class ValidationOut(ORM):
    id: uuid.UUID
    rule_code: str
    severity: Severity
    field: str | None
    message: str


class AnomalyOut(ORM):
    id: uuid.UUID
    kind: str
    level: AnomalyLevel
    explanation: str
    details: dict[str, Any]


class DuplicateOut(ORM):
    id: uuid.UUID
    document_id: uuid.UUID
    candidate_document_id: uuid.UUID
    candidate_filename: str | None = None
    document_filename: str | None = None
    score: float
    signals: list[dict[str, Any]]
    reason: str
    status: DuplicateStatus
    created_at: datetime


class ReviewOut(ORM):
    id: uuid.UUID
    decision: ReviewDecision
    comment: str
    corrections: dict[str, Any]
    acknowledged_issues: bool
    reviewer_email: str | None = None
    created_at: datetime


class JobOut(ORM):
    id: uuid.UUID
    status: JobStatus
    attempts: int
    max_attempts: int
    last_error: str | None
    run_after: datetime
    created_at: datetime


class DocumentDetail(DocumentSummary):
    sha256: str
    is_scanned: bool
    text_chars: int | None
    uploaded_by_email: str | None = None
    classification: ClassificationOut | None = None
    classification_history: list[ClassificationOut] = []
    extraction: ExtractionOut | None = None
    extraction_versions: int = 0
    validation_results: list[ValidationOut] = []
    anomalies: list[AnomalyOut] = []
    duplicates: list[DuplicateOut] = []
    reviews: list[ReviewOut] = []
    jobs: list[JobOut] = []
    blocking_issues: list[str] = []
    expected_fields: list[str] = []


class ReviewRequest(BaseModel):
    action: Literal["approve", "reject", "save"]
    expected_version: int
    comment: str = Field(default="", max_length=2000)
    corrections: dict[str, str | None] | None = None
    document_type: DocumentType | None = None
    acknowledge_issues: bool = False

    @field_validator("corrections")
    @classmethod
    def _limit(cls, v: dict[str, str | None] | None) -> dict[str, str | None] | None:
        if v is not None:
            if len(v) > 40:
                raise ValueError("too many corrections")
            for val in v.values():
                if val is not None and len(val) > 2000:
                    raise ValueError("correction value too long")
        return v


class DuplicateResolveRequest(BaseModel):
    status: Literal["confirmed", "dismissed"]
    comment: str = Field(default="", max_length=1000)


class AuditOut(ORM):
    id: uuid.UUID
    action: str
    entity_type: str
    entity_id: uuid.UUID | None
    actor_type: Source
    actor_email: str | None = None
    details: dict[str, Any]
    correlation_id: str | None
    created_at: datetime


class StatsOut(BaseModel):
    total_documents: int
    by_status: dict[str, int]
    by_type: dict[str, int]
    needs_review: int
    failed: int
    validation_errors: int
    validation_warnings: int
    open_anomalies_by_level: dict[str, int]
    open_duplicates: int
    uploads_last_14_days: list[dict[str, Any]]
    tokens_used: dict[str, int]
    # Per day: documents approved / rejected by reviewers (same 14-day window as uploads).
    decisions_last_14_days: list[dict[str, Any]] = []
    # Sum of extracted totals per currency, for documents awaiting review and approved documents.
    value_by_currency: list[dict[str, Any]] = []


class FieldSpecOut(BaseModel):
    name: str
    label: str
    kind: str
    description: str


class DocTypeOut(BaseModel):
    type: DocumentType
    fields: list[str]
    mandatory: list[str]
