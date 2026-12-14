"""PDF inspection and text extraction.

Content-based checks only: client-supplied MIME types and extensions are
advisory and never trusted on their own.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class PdfValidationError(Exception):
    """The upload is not an acceptable PDF. The message is safe to show to users."""


@dataclass
class PdfInfo:
    page_count: int


@dataclass
class ExtractedText:
    pages: list[str]
    total_chars: int
    truncated: bool
    is_scanned: bool
    failed_pages: list[int] = field(default_factory=list)

    def joined(self) -> str:
        return "\n\n".join(f"[Page {i + 1}]\n{t}" for i, t in enumerate(self.pages) if t)


def check_extension(filename: str) -> None:
    if not filename.lower().endswith(".pdf"):
        raise PdfValidationError("Only .pdf files are accepted")


def check_magic(head: bytes) -> None:
    # The PDF header must appear at the very start (we do not accept the
    # lenient "within first 1024 bytes" rule, which enables polyglot files).
    if not head.startswith(b"%PDF-1.") and not head.startswith(b"%PDF-2."):
        raise PdfValidationError("File content is not a PDF")


@dataclass(frozen=True)
class ParseLimits:
    """Limits for the isolated parser process (memory/CPU limits apply on POSIX only)."""

    timeout_seconds: float = 30.0
    memory_mb: int = 512


_CHILD = Path(__file__).with_name("_pdf_child.py")
_MALFORMED = "The PDF is malformed or corrupted and cannot be read"


def _run_child(op: str, path: Path, limit: int, limits: ParseLimits) -> dict[str, Any]:
    """Run pypdf in a separate process so a hostile file cannot hang or crash the caller."""
    # Worst case output: every kept character escaped as a \uXXXX\uXXXX surrogate pair (12 bytes) plus overhead.
    max_output = limit * 12 + 64 * 1024 if op == "extract" else 4096
    cmd = [sys.executable, "-I", str(_CHILD), op, str(path), str(limit), str(limits.memory_mb),
           str(max(1, int(limits.timeout_seconds))), str(max_output)]
    # The child gets no secrets: only what the interpreter needs to start.
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "LANG")}
    with tempfile.TemporaryFile() as out:
        try:
            proc = subprocess.run(cmd, stdout=out, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,  # noqa: S603
                                  env=env, timeout=limits.timeout_seconds, check=False)
        except subprocess.TimeoutExpired as exc:
            logger.warning("pdf parsing timed out", extra={"ctx": {"op": op, "timeout": limits.timeout_seconds}})
            raise PdfValidationError("The PDF took too long to process and was rejected") from exc
        size = out.tell()
        out.seek(0)
        raw = out.read(max_output + 1) if size <= max_output else None
    try:
        if raw is None:
            raise ValueError("parser output too large")
        result: dict[str, Any] = json.loads(raw.decode("ascii"))
        if not isinstance(result, dict):
            raise ValueError("unexpected parser output")
    except (UnicodeDecodeError, ValueError) as exc:  # JSONDecodeError is a ValueError
        # Killed by a resource limit, crashed, or produced garbage.
        logger.warning("pdf parser process failed", extra={"ctx": {"op": op, "returncode": proc.returncode}})
        raise PdfValidationError("The PDF could not be processed safely and was rejected") from exc
    if not result.get("ok"):
        if result.get("error") == "encrypted":
            raise PdfValidationError("Encrypted or password-protected PDFs are not supported")
        logger.info("pdf rejected as malformed", extra={"ctx": {"op": op}})
        raise PdfValidationError(_MALFORMED)
    return result


def inspect_pdf(path: Path, max_pages: int, limits: ParseLimits | None = None) -> PdfInfo:
    result = _run_child("inspect", path, max_pages, limits or ParseLimits())
    count = result.get("page_count")
    if not isinstance(count, int) or isinstance(count, bool) or count < 0:
        raise PdfValidationError(_MALFORMED)
    if count == 0:
        raise PdfValidationError("The PDF contains no pages")
    if count > max_pages:
        raise PdfValidationError(f"The PDF has {count} pages; the limit is {max_pages}")
    return PdfInfo(page_count=count)


def extract_text(path: Path, max_chars: int, scanned_threshold: int, limits: ParseLimits | None = None
                 ) -> ExtractedText:
    """Extract text page by page (in the isolated process), capping total characters."""
    result = _run_child("extract", path, max_chars, limits or ParseLimits())
    raw_pages, raw_failed = result.get("pages"), result.get("failed_pages", [])
    if (not isinstance(raw_pages, list) or not all(isinstance(p, str) for p in raw_pages)
            or not isinstance(raw_failed, list) or not all(isinstance(i, int) for i in raw_failed)):
        raise PdfValidationError(_MALFORMED)
    pages: list[str] = raw_pages
    total = sum(len(p) for p in pages)
    if total > max_chars:  # defensive: never trust the child's own accounting
        raise PdfValidationError(_MALFORMED)
    n = max(len(pages), 1)
    is_scanned = (total / n) < scanned_threshold
    return ExtractedText(pages=pages, total_chars=total, truncated=bool(result.get("truncated")),
                         is_scanned=is_scanned, failed_pages=list(raw_failed))


def simhash64(text: str) -> int | None:
    """64-bit SimHash over word 3-shingles, returned as a signed int (fits BIGINT).

    Near-identical texts produce hashes with a small Hamming distance. Returns
    None when there is too little text to be meaningful.
    """
    words = re.findall(r"\w+", text.lower())
    if len(words) < 8:
        return None
    vec = [0] * 64
    for i in range(len(words) - 2):
        h = int.from_bytes(hashlib.blake2b(" ".join(words[i : i + 3]).encode(), digest_size=8).digest(), "big")
        for b in range(64):
            vec[b] += 1 if (h >> b) & 1 else -1
    value = sum(1 << b for b in range(64) if vec[b] > 0)
    return value - (1 << 64) if value >= (1 << 63) else value


def hamming(a: int, b: int) -> int:
    return bin((a ^ b) & ((1 << 64) - 1)).count("1")
