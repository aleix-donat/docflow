"""Normalisation of extracted values into canonical string forms.

Values are never "fixed": if a value cannot be parsed unambiguously it is kept
verbatim (``raw_value``), marked ``uncertain`` and annotated, so a human decides.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from app.models import FieldStatus
from app.services.doc_types import FIELDS, FieldKind

# Active ISO 4217 codes most relevant for business documents (extend as needed).
ISO_CURRENCIES = frozenset([
    "AED", "ARS", "AUD", "BGN", "BRL", "CAD", "CHF", "CLP", "CNY", "COP", "CZK", "DKK", "EGP", "EUR", "GBP",
    "HKD", "HUF", "IDR", "ILS", "INR", "ISK", "JPY", "KES", "KRW", "MAD", "MXN", "MYR", "NGN", "NOK", "NZD",
    "PEN", "PHP", "PKR", "PLN", "QAR", "RON", "RSD", "SAR", "SEK", "SGD", "THB", "TRY", "TWD", "UAH", "USD",
    "UYU", "VND", "ZAR",
])

INVALID_FORMAT = "invalid_format"
_DECIMAL_RE = re.compile(r"^-?\d{1,15}(\.\d{1,6})?$")


@dataclass
class NormalizedField:
    name: str
    value: str | None
    raw_value: str | None
    confidence: float | None
    status: FieldStatus
    note: str | None = None


def _clean_text(s: str) -> str:
    s = "".join(ch for ch in s if unicodedata.category(ch)[0] != "C" or ch in "\n\t")
    return re.sub(r"\s+", " ", s).strip()[:2000]


def normalize_value(name: str, raw: str | None) -> tuple[str | None, str | None]:
    """Return (normalized_value, error_note). normalized is None when missing or invalid."""
    if raw is None or not raw.strip():
        return None, None
    kind = FIELDS[name].kind
    raw = raw.strip()
    if kind in (FieldKind.AMOUNT, FieldKind.PERCENT):
        if not _DECIMAL_RE.match(raw):
            return None, INVALID_FORMAT
        try:
            d = Decimal(raw)
        except InvalidOperation:
            return None, INVALID_FORMAT
        if kind is FieldKind.PERCENT and not (0 <= d <= 100):
            return None, INVALID_FORMAT
        return format(d, "f"), None
    if kind is FieldKind.DATE:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
            return None, INVALID_FORMAT
        try:
            return date.fromisoformat(raw).isoformat(), None
        except ValueError:
            return None, INVALID_FORMAT
    if kind is FieldKind.CURRENCY:
        code = raw.upper()
        return (code, None) if code in ISO_CURRENCIES else (None, INVALID_FORMAT)
    cleaned = _clean_text(raw)
    return (cleaned or None), None


def normalize_field(name: str, raw: str | None, confidence: float | None, threshold: float) -> NormalizedField:
    value, err = normalize_value(name, raw)
    if raw is None or not str(raw).strip():
        return NormalizedField(name, None, None, confidence, FieldStatus.MISSING)
    if err:
        return NormalizedField(name, None, raw, confidence, FieldStatus.UNCERTAIN, err)
    if confidence is not None and confidence < threshold:
        return NormalizedField(name, value, raw, confidence, FieldStatus.UNCERTAIN, "low_confidence")
    return NormalizedField(name, value, raw, confidence, FieldStatus.EXTRACTED)


def to_decimal(v: str | None) -> Decimal | None:
    if v is None:
        return None
    try:
        return Decimal(v)
    except InvalidOperation:
        return None


def to_date(v: str | None) -> date | None:
    if v is None:
        return None
    try:
        return date.fromisoformat(v)
    except ValueError:
        return None


_SUFFIXES = re.compile(r"\b(inc|incorporated|ltd|limited|llc|plc|gmbh|ag|sa|sl|srl|bv|nv|corp|corporation|co|company)\b")


def normalize_party(name: str | None) -> str | None:
    if not name:
        return None
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^\w\s]", " ", s)
    s = _SUFFIXES.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s or None


def normalize_identifier(v: str | None) -> str | None:
    if not v:
        return None
    s = re.sub(r"[\s\-_/.]", "", v).upper()
    return s or None
