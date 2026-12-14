"""Anomaly detection: signals that something is unusual and needs a human look.

Unlike validation errors, anomalies are not necessarily wrong data.
"""

from __future__ import annotations

import statistics
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.models import AnomalyLevel, DocumentStatus, DocumentType
from app.services.doc_types import FINANCIAL_TYPES
from app.services.history import current_field_values
from app.services.normalize import NormalizedField, normalize_party, to_decimal

MIN_HISTORY = 5


@dataclass
class AnomalyFinding:
    kind: str
    level: AnomalyLevel
    explanation: str
    details: dict[str, Any] = field(default_factory=dict)


def detect(
    db: Session,
    *,
    org_id: uuid.UUID,
    document_id: uuid.UUID,
    doc_type: DocumentType,
    classification_confidence: float,
    fields: dict[str, NormalizedField],
    injection_labels: list[str],
    model_flagged_injection: bool,
    is_scanned: bool,
    truncated: bool,
    ai_issues: list[str],
    high_amount_threshold: float,
    classification_threshold: float,
) -> list[AnomalyFinding]:
    out: list[AnomalyFinding] = []

    if injection_labels or model_flagged_injection:
        out.append(AnomalyFinding(
            "possible_prompt_injection", AnomalyLevel.HIGH,
            "The document contains text that looks like instructions aimed at an automated system. "
            "It was treated as data only; verify the extracted values against the original.",
            {"patterns": injection_labels, "flagged_by_model": model_flagged_injection}))
    if classification_confidence < classification_threshold:
        out.append(AnomalyFinding(
            "low_classification_confidence", AnomalyLevel.MEDIUM,
            f"Document type '{doc_type.value}' was assigned with low confidence ({classification_confidence:.2f}).",
            {"confidence": classification_confidence}))
    if is_scanned:
        out.append(AnomalyFinding(
            "scanned_document", AnomalyLevel.LOW,
            "Little or no machine-readable text was found; the document appears to be scanned.", {}))
    if truncated:
        out.append(AnomalyFinding(
            "text_truncated", AnomalyLevel.LOW,
            "The document text exceeded the analysis limit and was truncated; later pages were not analysed.", {}))
    if ai_issues:
        out.append(AnomalyFinding(
            "ai_output_issues", AnomalyLevel.LOW,
            "The AI output contained irregularities that were discarded.", {"issues": ai_issues}))

    if doc_type in FINANCIAL_TYPES:
        total = to_decimal(fields["total_amount"].value) if "total_amount" in fields else None
        currency = fields["currency"].value if "currency" in fields else None
        supplier = normalize_party(fields["supplier_name"].value) if "supplier_name" in fields else None
        if total is not None and total >= Decimal(str(high_amount_threshold)):
            out.append(AnomalyFinding(
                "high_amount", AnomalyLevel.MEDIUM,
                f"Total {total} is at or above the review threshold ({high_amount_threshold:g}).",
                {"total": str(total), "threshold": high_amount_threshold}))
        if supplier and (total is not None or currency):
            hist = current_field_values(
                db, org_id, ["supplier_name", "total_amount", "currency"],
                exclude=document_id, statuses=[DocumentStatus.APPROVED])
            same = [v for v in hist.values() if normalize_party(v.get("supplier_name")) == supplier]
            totals = [d for d in (to_decimal(v.get("total_amount")) for v in same) if d is not None]
            if total is not None and len(totals) >= MIN_HISTORY:
                mean = statistics.fmean(float(t) for t in totals)
                stdev = statistics.pstdev(float(t) for t in totals)
                spread = max(stdev, abs(mean) * 0.05, 1.0)
                z = (float(total) - mean) / spread
                if abs(z) > 3:
                    out.append(AnomalyFinding(
                        "amount_outlier_for_supplier", AnomalyLevel.HIGH,
                        f"Total {total} is unusual for this supplier (mean of {len(totals)} approved "
                        f"documents: {mean:.2f}).",
                        {"mean": round(mean, 2), "stdev": round(stdev, 2), "z_score": round(z, 2),
                         "history_count": len(totals)}))
            currencies = {v.get("currency") for v in same if v.get("currency")}
            if currency and currencies and currency not in currencies:
                out.append(AnomalyFinding(
                    "supplier_currency_change", AnomalyLevel.MEDIUM,
                    f"Currency {currency} differs from this supplier's previous documents "
                    f"({', '.join(sorted(c for c in currencies if c))}).",
                    {"previous": sorted(c for c in currencies if c)}))
    return out
