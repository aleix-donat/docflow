"""Registry of supported document types and the fields extracted for each.

To support a new type: add a ``DocumentType`` value, register a ``DocTypeSpec``
here and (optionally) add rules in ``validation.py``. The LLM schema, the
extraction normaliser and the UI all derive their field lists from this table.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from app.models import DocumentType


class FieldKind(StrEnum):
    TEXT = "text"
    AMOUNT = "amount"
    DATE = "date"
    CURRENCY = "currency"
    PERCENT = "percent"


@dataclass(frozen=True)
class FieldSpec:
    name: str
    kind: FieldKind
    label: str
    description: str


FIELDS: dict[str, FieldSpec] = {
    f.name: f
    for f in [
        FieldSpec("supplier_name", FieldKind.TEXT, "Supplier", "Legal or trading name of the issuer/seller"),
        FieldSpec("supplier_tax_id", FieldKind.TEXT, "Supplier tax ID", "VAT/tax identification number of the issuer"),
        FieldSpec("customer_name", FieldKind.TEXT, "Customer", "Name of the buyer/recipient"),
        FieldSpec("document_number", FieldKind.TEXT, "Document number", "Invoice/receipt/contract identifier"),
        FieldSpec("document_date", FieldKind.DATE, "Document date", "Issue date (YYYY-MM-DD)"),
        FieldSpec("due_date", FieldKind.DATE, "Due date", "Payment due date (YYYY-MM-DD)"),
        FieldSpec("currency", FieldKind.CURRENCY, "Currency", "ISO 4217 code, e.g. EUR, USD"),
        FieldSpec("subtotal", FieldKind.AMOUNT, "Subtotal", "Total before tax, plain decimal number"),
        FieldSpec("tax_amount", FieldKind.AMOUNT, "Tax", "Total tax amount, plain decimal number"),
        FieldSpec("tax_rate", FieldKind.PERCENT, "Tax rate %", "Tax rate as a percentage number, e.g. 21"),
        FieldSpec("total_amount", FieldKind.AMOUNT, "Total", "Grand total, plain decimal number"),
        FieldSpec("payment_terms", FieldKind.TEXT, "Payment terms", "Payment terms as written"),
        FieldSpec("parties", FieldKind.TEXT, "Parties", "Contracting parties, separated by ';'"),
        FieldSpec("effective_date", FieldKind.DATE, "Effective date", "Contract start date (YYYY-MM-DD)"),
        FieldSpec("expiration_date", FieldKind.DATE, "Expiration date", "Contract end date (YYYY-MM-DD)"),
        FieldSpec("contract_value", FieldKind.AMOUNT, "Contract value", "Total contract value, plain decimal"),
        FieldSpec("title", FieldKind.TEXT, "Title", "Document title"),
        FieldSpec("period", FieldKind.TEXT, "Period", "Reporting period covered"),
        FieldSpec("author", FieldKind.TEXT, "Author", "Author or issuing department"),
        FieldSpec("summary", FieldKind.TEXT, "Summary", "One or two sentence factual summary"),
    ]
}


@dataclass(frozen=True)
class DocTypeSpec:
    type: DocumentType
    fields: tuple[str, ...]
    mandatory: tuple[str, ...]


DOC_TYPES: dict[DocumentType, DocTypeSpec] = {
    DocumentType.INVOICE: DocTypeSpec(
        DocumentType.INVOICE,
        (
            "supplier_name", "supplier_tax_id", "customer_name", "document_number", "document_date",
            "due_date", "currency", "subtotal", "tax_amount", "tax_rate", "total_amount", "payment_terms",
        ),
        ("supplier_name", "document_number", "document_date", "currency", "total_amount"),
    ),
    DocumentType.RECEIPT: DocTypeSpec(
        DocumentType.RECEIPT,
        ("supplier_name", "supplier_tax_id", "document_number", "document_date", "currency",
         "subtotal", "tax_amount", "tax_rate", "total_amount"),
        ("supplier_name", "document_date", "currency", "total_amount"),
    ),
    DocumentType.CONTRACT: DocTypeSpec(
        DocumentType.CONTRACT,
        ("title", "parties", "document_number", "document_date", "effective_date", "expiration_date",
         "currency", "contract_value", "payment_terms", "summary"),
        ("parties", "effective_date"),
    ),
    DocumentType.REPORT: DocTypeSpec(
        DocumentType.REPORT,
        ("title", "author", "period", "document_date", "summary"),
        ("title",),
    ),
    DocumentType.OTHER: DocTypeSpec(DocumentType.OTHER, ("title", "document_date", "summary"), ()),
}

FINANCIAL_TYPES = frozenset({DocumentType.INVOICE, DocumentType.RECEIPT})
