from __future__ import annotations

import io
from pathlib import Path

import pytest
from pypdf import PdfWriter

from app.samples import invoice_lines, make_pdf
from app.services import pdf as pdf_module
from app.services.pdf import (
    ParseLimits,
    PdfValidationError,
    check_extension,
    check_magic,
    extract_text,
    hamming,
    inspect_pdf,
    simhash64,
)
from app.services.storage import LocalStorage, StorageError, UploadTooLarge, safe_display_filename


def _write(tmp_path: Path, data: bytes, name: str = "f.pdf") -> Path:
    p = tmp_path / name
    p.write_bytes(data)
    return p


def test_magic_bytes_required() -> None:
    check_magic(b"%PDF-1.7\n...")
    for bad in (b"MZ\x90\x00", b"<html>", b"  %PDF-1.4", b""):
        with pytest.raises(PdfValidationError):
            check_magic(bad)


def test_parser_timeout_rejects_file(tmp_path: Path) -> None:
    # A file that keeps the isolated parser busy past the limit is rejected, not waited on.
    with pytest.raises(PdfValidationError, match="too long"):
        inspect_pdf(_write(tmp_path, make_pdf(invoice_lines())), 5, ParseLimits(timeout_seconds=0.01))


@pytest.mark.parametrize("child_code", [
    "import sys; sys.exit(9)",                                   # killed / crashed (e.g. memory limit)
    "print('not json')",                                          # garbage on stdout
    "import json; print(json.dumps({'ok': False, 'error': 'x'}))",  # parser reported failure
])
def test_parser_process_failure_rejects_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                             child_code: str) -> None:
    fake = tmp_path / "child.py"
    fake.write_text(child_code)
    monkeypatch.setattr(pdf_module, "_CHILD", fake)
    with pytest.raises(PdfValidationError):
        inspect_pdf(_write(tmp_path, make_pdf(invoice_lines())), 5)


def test_parser_output_over_limit_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = tmp_path / "child.py"
    fake.write_text("import json; print(json.dumps({'ok': True, 'pages': ['a' * 50, 'b' * 50]}))")
    monkeypatch.setattr(pdf_module, "_CHILD", fake)
    with pytest.raises(PdfValidationError):
        extract_text(_write(tmp_path, make_pdf(invoice_lines())), max_chars=60, scanned_threshold=1)


def test_extension_check() -> None:
    check_extension("Invoice.PDF")
    with pytest.raises(PdfValidationError):
        check_extension("invoice.pdf.exe")


def test_inspect_valid_pdf(tmp_path: Path) -> None:
    info = inspect_pdf(_write(tmp_path, make_pdf(invoice_lines())), max_pages=5)
    assert info.page_count == 1


def test_inspect_malformed_pdf(tmp_path: Path) -> None:
    with pytest.raises(PdfValidationError, match="malformed"):
        inspect_pdf(_write(tmp_path, b"%PDF-1.4\n garbage garbage \n%%EOF"), max_pages=5)


def test_inspect_truncated_pdf(tmp_path: Path) -> None:
    data = make_pdf(invoice_lines())
    with pytest.raises(PdfValidationError):
        inspect_pdf(_write(tmp_path, data[: len(data) // 3]), max_pages=5)


def test_page_limit(tmp_path: Path) -> None:
    w = PdfWriter()
    for _ in range(3):
        w.add_blank_page(200, 200)
    buf = io.BytesIO()
    w.write(buf)
    with pytest.raises(PdfValidationError, match="limit"):
        inspect_pdf(_write(tmp_path, buf.getvalue()), max_pages=2)


def test_encrypted_pdf_rejected(tmp_path: Path) -> None:
    w = PdfWriter()
    w.add_blank_page(200, 200)
    w.encrypt("secret")
    buf = io.BytesIO()
    w.write(buf)
    with pytest.raises(PdfValidationError, match="Encrypted"):
        inspect_pdf(_write(tmp_path, buf.getvalue()), max_pages=5)


def test_text_extraction_and_scanned_detection(tmp_path: Path) -> None:
    text = extract_text(_write(tmp_path, make_pdf(invoice_lines())), max_chars=10_000, scanned_threshold=40)
    assert "INV-2026-0042" in text.joined()
    assert not text.is_scanned
    scanned = extract_text(_write(tmp_path, make_pdf([], image_only=True), "s.pdf"), 10_000, 40)
    assert scanned.is_scanned and scanned.total_chars == 0


def test_text_truncation(tmp_path: Path) -> None:
    text = extract_text(_write(tmp_path, make_pdf(invoice_lines())), max_chars=50, scanned_threshold=1)
    assert text.truncated and text.total_chars == 50


def test_simhash_similarity() -> None:
    filler = " ".join(f"line item {i} delivered to warehouse {i % 7} under order {1000 + i}" for i in range(40))
    a = " ".join(invoice_lines()) + " " + filler
    b = a + " copy sent again"
    c = "Completely different quarterly operations report about logistics volumes and staffing changes"
    ha, hb, hc = simhash64(a), simhash64(b), simhash64(c)
    assert ha is not None and hb is not None and hc is not None
    assert hamming(ha, hb) <= 3
    assert hamming(ha, hc) > 10
    assert simhash64("too short") is None


@pytest.mark.parametrize("name,expected", [
    ("../../etc/passwd", "passwd"),
    ("C:\\Windows\\evil.pdf", "evil.pdf"),
    ("<script>.pdf", "_script_.pdf"),
    ("", "document.pdf"),
    ("a" * 300 + ".pdf", "a" * 196 + ".pdf"),
])
def test_safe_display_filename(name: str, expected: str) -> None:
    assert safe_display_filename(name) == expected


def test_storage_roundtrip_and_traversal(tmp_path: Path) -> None:
    import uuid

    st = LocalStorage(tmp_path / "store")
    staged = st.stage(io.BytesIO(b"%PDF-1.4 data"), max_bytes=1000)
    assert staged.size == 13 and staged.head.startswith(b"%PDF")
    key = st.commit(staged, uuid.uuid4())
    assert st.path_for(key).read_bytes() == b"%PDF-1.4 data"
    for bad in ("../secret.pdf", "x/../../a.pdf", "/etc/passwd"):
        with pytest.raises(StorageError):
            st.path_for(bad)


def test_storage_size_limit_cleans_up(tmp_path: Path) -> None:
    st = LocalStorage(tmp_path / "store")
    with pytest.raises(UploadTooLarge):
        st.stage(io.BytesIO(b"x" * 5000), max_bytes=1000)
    assert list((tmp_path / "store" / ".staging").iterdir()) == []
