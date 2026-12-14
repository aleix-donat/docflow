"""Multi-signal duplicate detection.

A document is flagged only when there is one *strong* signal or at least two
*medium* ones, so a single weak coincidence (e.g. the same total) never marks
two legitimate documents as duplicates. Every candidate stores the signals
that produced it.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Document, DocumentStatus
from app.services.history import current_field_values
from app.services.normalize import NormalizedField, normalize_identifier, normalize_party, to_decimal
from app.services.pdf import hamming

STRONG, MEDIUM = "strong", "medium"
SIMHASH_MAX_DISTANCE = 3


@dataclass
class DuplicateFinding:
    candidate_id: uuid.UUID
    score: float
    signals: list[dict[str, Any]]
    reason: str


def _score(signals: list[dict[str, Any]]) -> float:
    remaining = 1.0
    for s in signals:
        remaining *= 1 - float(s["weight"])
    return round(1 - remaining, 3)


def detect(
    db: Session,
    *,
    org_id: uuid.UUID,
    document_id: uuid.UUID,
    sha256: str,
    simhash: int | None,
    fields: dict[str, NormalizedField],
) -> list[DuplicateFinding]:
    signals: dict[uuid.UUID, list[dict[str, Any]]] = {}

    def add(cid: uuid.UUID, code: str, strength: str, weight: float, desc: str) -> None:
        signals.setdefault(cid, []).append({"code": code, "strength": strength, "weight": weight, "description": desc})

    live = [s for s in DocumentStatus if s is not DocumentStatus.FAILED]
    base = select(Document.id, Document.sha256, Document.text_simhash).where(
        Document.org_id == org_id, Document.id != document_id, Document.status.in_(live))

    for cid, _sha, _ in db.execute(base.where(Document.sha256 == sha256)).all():
        add(cid, "identical_file", STRONG, 1.0, "Byte-identical file (same SHA-256)")

    if simhash is not None:
        recent = db.execute(base.where(Document.text_simhash.is_not(None))
                            .order_by(Document.created_at.desc()).limit(2000)).all()
        for cid, _sha, other in recent:
            if other is not None and hamming(simhash, other) <= SIMHASH_MAX_DISTANCE:
                add(cid, "near_identical_text", MEDIUM, 0.5, "Text content is nearly identical")

    def v(name: str) -> str | None:
        f = fields.get(name)
        return f.value if f else None

    number = normalize_identifier(v("document_number"))
    supplier = normalize_party(v("supplier_name"))
    total = to_decimal(v("total_amount"))
    doc_date = v("document_date")
    if number or (supplier and total is not None):
        hist = current_field_values(
            db, org_id, ["document_number", "supplier_name", "total_amount", "document_date"],
            exclude=document_id, statuses=live)
        for cid, ofields in hist.items():
            o_number = normalize_identifier(ofields.get("document_number"))
            o_supplier = normalize_party(ofields.get("supplier_name"))
            o_total = to_decimal(ofields.get("total_amount"))
            same_number = number is not None and number == o_number
            same_supplier = supplier is not None and supplier == o_supplier
            same_total = total is not None and o_total is not None and total == o_total
            if same_number and same_supplier:
                add(cid, "same_supplier_and_number", STRONG, 0.9, "Same supplier and document number")
            elif same_number and same_total:
                add(cid, "same_number_and_total", STRONG, 0.8, "Same document number and total amount")
            elif same_number:
                add(cid, "same_number", MEDIUM, 0.35, "Same document number (different supplier)")
            if same_supplier and same_total and doc_date and doc_date == ofields.get("document_date"):
                add(cid, "same_supplier_amount_date", MEDIUM, 0.6, "Same supplier, total and date")

    out: list[DuplicateFinding] = []
    for cid, sigs in signals.items():
        strong = sum(1 for s in sigs if s["strength"] == STRONG)
        medium = sum(1 for s in sigs if s["strength"] == MEDIUM)
        if strong >= 1 or medium >= 2:
            out.append(DuplicateFinding(cid, _score(sigs), sigs, "; ".join(s["description"] for s in sigs)))
    out.sort(key=lambda d: d.score, reverse=True)
    return out[:20]
