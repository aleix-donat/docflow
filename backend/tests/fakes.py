"""A fake Anthropic client that records requests and returns scripted responses."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

GOOD_INVOICE: dict[str, Any] = {
    "document_type": "invoice",
    "classification_confidence": 0.97,
    "classification_rationale": "Contains invoice number, totals and due date",
    "fields": [
        {"name": "supplier_name", "value": "Northwind Office Supplies Ltd", "confidence": 0.98},
        {"name": "document_number", "value": "INV-2026-0042", "confidence": 0.99},
        {"name": "document_date", "value": "2026-11-03", "confidence": 0.97},
        {"name": "due_date", "value": "2026-12-03", "confidence": 0.95},
        {"name": "currency", "value": "EUR", "confidence": 0.99},
        {"name": "subtotal", "value": "1000.00", "confidence": 0.97},
        {"name": "tax_amount", "value": "210.00", "confidence": 0.96},
        {"name": "tax_rate", "value": "21", "confidence": 0.9},
        {"name": "total_amount", "value": "1210.00", "confidence": 0.99},
        {"name": "customer_name", "value": "Contoso Analytics SL", "confidence": 0.9},
    ],
    "suspicious_instructions_detected": False,
    "notes": "",
}


def message(payload: Any, *, stop_reason: str = "end_turn", raw: str | None = None) -> SimpleNamespace:
    text = raw if raw is not None else json.dumps(payload)
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text)], stop_reason=stop_reason, model="claude-opus-5-5",
        usage=SimpleNamespace(input_tokens=1234, output_tokens=321), _request_id="req_test")


@dataclass
class FakeClient:
    responses: list[Any] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.messages = SimpleNamespace(create=self._create)
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        item = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(item, BaseException):
            raise item
        return item
