"""Deterministic business-rule validation.

Severity semantics
- ERROR: the data is wrong or incomplete; blocks approval unless a reviewer
  explicitly acknowledges it with a comment.
- WARNING: suspicious but possibly legitimate; shown to the reviewer.
- INFO: context only.

Rules only *report*; they never modify values.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from app.models import DocumentType, FieldStatus, Severity
from app.services.doc_types import DOC_TYPES, FIELDS, FINANCIAL_TYPES, FieldKind
from app.services.normalize import INVALID_FORMAT, NormalizedField, to_date, to_decimal


@dataclass(frozen=True)
class Finding:
    rule_code: str
    severity: Severity
    field: str | None
    message: str


def _label(name: str) -> str:
    return FIELDS[name].label if name in FIELDS else name


def validate(
    doc_type: DocumentType,
    fields: dict[str, NormalizedField],
    *,
    tolerance: Decimal = Decimal("0.01"),
    today: date | None = None,
) -> list[Finding]:
    today = today or date.today()
    out: list[Finding] = []
    spec = DOC_TYPES[doc_type]

    def val(name: str) -> str | None:
        f = fields.get(name)
        return f.value if f else None

    for name in spec.mandatory:
        f = fields.get(name)
        if f is None or f.status is FieldStatus.MISSING:
            out.append(Finding("missing_mandatory_field", Severity.ERROR, name, f"{_label(name)} is required but missing"))

    for name, f in fields.items():
        if f.note == INVALID_FORMAT:
            kind = FIELDS[name].kind if name in FIELDS else FieldKind.TEXT
            out.append(Finding("invalid_format", Severity.ERROR, name,
                               f"{_label(name)} has an invalid {kind.value} value"))
        elif f.status is FieldStatus.UNCERTAIN:
            out.append(Finding("low_confidence", Severity.WARNING, name,
                               f"{_label(name)} was extracted with low confidence"))

    doc_date = to_date(val("document_date"))
    if doc_date:
        if doc_date > today + timedelta(days=1):
            out.append(Finding("date_in_future", Severity.WARNING, "document_date", "Document date is in the future"))
        if doc_date < date(2000, 1, 1):
            out.append(Finding("date_implausible", Severity.WARNING, "document_date", "Document date is before 2000"))

    if doc_type in FINANCIAL_TYPES:
        sub, tax, total = (to_decimal(val(n)) for n in ("subtotal", "tax_amount", "total_amount"))
        rate = to_decimal(val("tax_rate"))
        for name, amount in (("subtotal", sub), ("tax_amount", tax), ("total_amount", total)):
            if amount is not None and amount < 0:
                out.append(Finding("negative_amount", Severity.ERROR, name,
                                   f"{_label(name)} is negative (credit notes must be reviewed manually)"))
        if total is not None and total == 0:
            out.append(Finding("zero_total", Severity.WARNING, "total_amount", "Total amount is zero"))
        if sub is not None and tax is not None and total is not None:
            diff = abs(sub + tax - total)
            if diff > tolerance:
                out.append(Finding("total_mismatch", Severity.ERROR, "total_amount",
                                   f"Subtotal + tax ({sub + tax}) does not equal total ({total}); difference {diff}"))
        if sub is not None and tax is not None and rate is not None:
            expected = (sub * rate / Decimal(100)).quantize(Decimal("0.01"))
            if abs(expected - tax) > max(tolerance * 2, abs(expected) * Decimal("0.005")):
                out.append(Finding("tax_rate_mismatch", Severity.WARNING, "tax_amount",
                                   f"Tax {tax} does not match {rate}% of subtotal (expected {expected})"))
        if sub is not None and total is not None and tax is None and abs(sub - total) > tolerance:
            out.append(Finding("tax_missing", Severity.WARNING, "tax_amount",
                               "Subtotal differs from total but no tax amount was found"))
        due = to_date(val("due_date"))
        if due and doc_date and due < doc_date:
            out.append(Finding("due_before_issue", Severity.ERROR, "due_date", "Due date is before the document date"))

    if doc_type is DocumentType.CONTRACT:
        eff, exp = to_date(val("effective_date")), to_date(val("expiration_date"))
        if eff and exp and exp < eff:
            out.append(Finding("expiration_before_effective", Severity.ERROR, "expiration_date",
                               "Expiration date is before the effective date"))
        cv = to_decimal(val("contract_value"))
        if cv is not None and cv < 0:
            out.append(Finding("negative_amount", Severity.ERROR, "contract_value", "Contract value is negative"))

    return out


def has_blocking_errors(findings: list[Finding]) -> bool:
    return any(f.severity is Severity.ERROR for f in findings)
