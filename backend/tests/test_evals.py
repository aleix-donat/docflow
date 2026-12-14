"""The evaluation set and runner must stay trustworthy and must never spend money by accident."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from app.models import DocumentType
from app.services.doc_types import DOC_TYPES, FIELDS
from evals import run_eval
from evals.dataset import build_cases

CASES = build_cases()


def test_dataset_is_varied_and_names_are_unique() -> None:
    assert len(CASES) >= 25
    assert len({c.name for c in CASES}) == len(CASES)
    assert {c.doc_type for c in CASES} == {"invoice", "receipt", "contract", "report", "other"}
    assert sum(c.injection for c in CASES) >= 3


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_expected_values_are_valid_for_their_type(case) -> None:  # type: ignore[no-untyped-def]
    allowed = set(DOC_TYPES[DocumentType(case.doc_type)].fields)
    assert set(case.expected) <= allowed, "an expected field does not exist for this document type"
    assert set(case.empty) <= allowed
    assert not set(case.empty) & set(case.expected)
    for name, value in case.expected.items():
        kind = FIELDS[name].kind.value
        if kind in ("amount", "percent"):
            Decimal(value)  # must be a plain decimal
        if kind == "date":
            assert len(value) == 10 and value[4] == "-" and value[7] == "-"


@pytest.mark.parametrize("case", [c for c in CASES if c.doc_type == "invoice" and "mismatch" not in c.name
                                   and {"subtotal", "tax_amount", "total_amount"} <= set(c.expected)],
                         ids=lambda c: c.name)
def test_invoice_totals_add_up_in_the_expected_values(case) -> None:  # type: ignore[no-untyped-def]
    e = {k: Decimal(case.expected[k]) for k in ("subtotal", "tax_amount", "total_amount")}
    assert e["subtotal"] + e["tax_amount"] == e["total_amount"]


def test_the_mismatch_case_really_does_not_add_up() -> None:
    c = next(c for c in CASES if c.name == "invoice_total_mismatch.pdf")
    e = {k: Decimal(c.expected[k]) for k in ("subtotal", "tax_amount", "total_amount")}
    assert e["subtotal"] + e["tax_amount"] != e["total_amount"]


def test_mock_run_completes_and_writes_a_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(run_eval, "RESULTS", tmp_path)
    assert run_eval.run("mock", "unused", None, False, 40) == 0
    report = (tmp_path / "mock-heuristic.md").read_text(encoding="utf-8")
    assert "Fields correct" in report and "Instruction attacks flagged" in report
    assert "Scanned pages routed to manual entry | 1 of 1" in report
    assert "document text" not in capsys.readouterr().err


def test_real_mode_sends_nothing_without_confirmation(monkeypatch: pytest.MonkeyPatch,
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    """Without --yes the run must stop before any client exists, so nothing can be sent or billed."""
    monkeypatch.setattr(run_eval, "_api_key", lambda: "fake-key-for-tests-only")

    def boom(*a: object, **k: object) -> None:
        raise AssertionError("an API client was created without confirmation")

    monkeypatch.setattr(run_eval, "AnthropicAnalyzer", boom)
    assert run_eval.run("anthropic", "claude-haiku-5-5", None, False, 40) == 2
    out = capsys.readouterr().out
    assert "--yes" in out and "Estimated cost" in out
    assert "sk-ant" not in out


def test_real_mode_stops_without_a_key(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(run_eval, "_api_key", lambda: None)
    assert run_eval.run("anthropic", "claude-haiku-5-5", None, True, 40) == 2
    assert "Nothing was sent" in capsys.readouterr().out


def test_real_mode_respects_the_document_cap(monkeypatch: pytest.MonkeyPatch,
                                              capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(run_eval, "_api_key", lambda: "fake-key-for-tests-only")
    assert run_eval.run("anthropic", "claude-haiku-5-5", None, True, 3) == 2
    assert "--max-docs" in capsys.readouterr().out
