from __future__ import annotations

from datetime import date

import pytest

from app.models import DocumentType, FieldStatus, Severity
from app.services.normalize import normalize_field, normalize_party, normalize_value
from app.services.validation import validate

T = 0.75


def fields(doc_type: DocumentType, **values: str | None) -> dict:  # type: ignore[type-arg]
    from app.services.doc_types import DOC_TYPES

    return {n: normalize_field(n, values.get(n), 0.95, T) for n in DOC_TYPES[doc_type].fields}


def codes(findings: list) -> set[str]:  # type: ignore[type-arg]
    return {f.rule_code for f in findings}


GOOD = dict(supplier_name="Northwind", document_number="INV-1", document_date="2026-11-03",
            due_date="2026-12-03", currency="EUR", subtotal="1000.00", tax_amount="210.00", tax_rate="21",
            total_amount="1210.00")


def test_clean_invoice_has_no_findings() -> None:
    assert validate(DocumentType.INVOICE, fields(DocumentType.INVOICE, **GOOD), today=date(2026, 12, 1)) == []


def test_missing_mandatory_fields() -> None:
    f = validate(DocumentType.INVOICE, fields(DocumentType.INVOICE), today=date(2026, 12, 1))
    missing = {x.field for x in f if x.rule_code == "missing_mandatory_field"}
    assert missing == {"supplier_name", "document_number", "document_date", "currency", "total_amount"}
    assert all(x.severity is Severity.ERROR for x in f)


def test_total_mismatch_is_error_and_not_corrected() -> None:
    data = fields(DocumentType.INVOICE, **{**GOOD, "total_amount": "1250.00"})
    f = validate(DocumentType.INVOICE, data, today=date(2026, 12, 1))
    assert "total_mismatch" in codes(f)
    assert data["total_amount"].value == "1250.00"  # never silently corrected


def test_tolerance_allows_rounding() -> None:
    f = validate(DocumentType.INVOICE, fields(DocumentType.INVOICE, **{**GOOD, "total_amount": "1210.01"}),
                 today=date(2026, 12, 1))
    assert "total_mismatch" not in codes(f)


def test_tax_rate_mismatch_warning() -> None:
    f = validate(DocumentType.INVOICE, fields(DocumentType.INVOICE, **{**GOOD, "tax_rate": "10"}),
                 today=date(2026, 12, 1))
    w = [x for x in f if x.rule_code == "tax_rate_mismatch"]
    assert w and w[0].severity is Severity.WARNING


def test_negative_amount_and_dates() -> None:
    f = validate(DocumentType.INVOICE, fields(DocumentType.INVOICE, **{
        **GOOD, "subtotal": "-1000.00", "tax_amount": "-210.00", "total_amount": "-1210.00",
        "due_date": "2026-10-01", "document_date": "2027-06-01"}), today=date(2026, 12, 1))
    c = codes(f)
    assert {"negative_amount", "due_before_issue", "date_in_future"} <= c


@pytest.mark.parametrize("name,raw", [
    ("document_date", "03/11/2026"), ("document_date", "2026-02-30"), ("currency", "EURO"),
    ("currency", "XYZ"), ("total_amount", "1,210.00"), ("total_amount", "€1210"), ("tax_rate", "150"),
])
def test_invalid_formats_are_errors(name: str, raw: str) -> None:
    f = validate(DocumentType.INVOICE, fields(DocumentType.INVOICE, **{**GOOD, name: raw}), today=date(2026, 12, 1))
    assert any(x.rule_code == "invalid_format" and x.field == name for x in f)


def test_low_confidence_is_uncertain_warning() -> None:
    nf = normalize_field("supplier_name", "Northwind", 0.4, T)
    assert nf.status is FieldStatus.UNCERTAIN
    data = fields(DocumentType.INVOICE, **GOOD) | {"supplier_name": nf}
    f = validate(DocumentType.INVOICE, data, today=date(2026, 12, 1))
    assert any(x.rule_code == "low_confidence" and x.severity is Severity.WARNING for x in f)


def test_missing_vs_uncertain_vs_extracted() -> None:
    assert normalize_field("total_amount", None, None, T).status is FieldStatus.MISSING
    assert normalize_field("total_amount", "abc", 0.99, T).status is FieldStatus.UNCERTAIN
    assert normalize_field("total_amount", "10.5", 0.99, T).status is FieldStatus.EXTRACTED


def test_contract_rules() -> None:
    f = validate(DocumentType.CONTRACT, fields(DocumentType.CONTRACT, parties="A; B", effective_date="2026-05-01",
                                               expiration_date="2026-01-01", contract_value="-5"),
                 today=date(2026, 12, 1))
    assert {"expiration_before_effective", "negative_amount"} <= codes(f)


def test_normalizers() -> None:
    assert normalize_value("currency", "eur") == ("EUR", None)
    assert normalize_value("total_amount", "1210.50") == ("1210.50", None)
    assert normalize_party("Northwind Office Supplies Ltd.") == normalize_party("NORTHWIND office supplies, LTD")
