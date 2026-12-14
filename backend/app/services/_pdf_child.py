"""Parse an untrusted PDF in a separate, resource-limited process.

Run by ``app.services.pdf`` as ``python -I _pdf_child.py <op> <path> <limit> <mem_mb> <cpu_s> <max_output>``.
It deliberately imports nothing from the application (``-I`` keeps the working directory and
environment out of the import path): only the standard library and pypdf. A hostile PDF that
hangs the parser, exhausts memory or crashes it takes down this process, not the API or worker.

Output: one JSON object on stdout.
  inspect -> {"ok": true, "page_count": N} | {"ok": false, "error": "encrypted" | "malformed"}
  extract -> {"ok": true, "pages": [...], "failed_pages": [...], "truncated": bool} | {"ok": false, ...}
"""

from __future__ import annotations

import json
import re
import sys

_WS = re.compile(r"[ \t\f\v]+")


def _apply_limits(mem_mb: int, cpu_s: int, max_output: int) -> None:
    if sys.platform == "win32":  # no rlimits on Windows: only the parent's wall-clock timeout applies
        return
    import resource

    def lower(which: int, value: int) -> None:
        # Never ask for more than the current hard limit (that raises ValueError): clamp instead.
        _, hard = resource.getrlimit(which)
        if hard != resource.RLIM_INFINITY:
            value = min(value, hard)
        resource.setrlimit(which, (value, value))

    lower(resource.RLIMIT_AS, mem_mb * 1024 * 1024)
    lower(resource.RLIMIT_CPU, cpu_s)
    lower(resource.RLIMIT_FSIZE, max_output + 1)  # caps the output file too
    if hasattr(resource, "RLIMIT_NPROC"):  # an exploited parser cannot start other programs
        lower(resource.RLIMIT_NPROC, 0)


def _inspect(path: str) -> dict[str, object]:
    from pypdf import PdfReader

    reader = PdfReader(path, strict=False)
    if reader.is_encrypted:
        return {"ok": False, "error": "encrypted"}
    return {"ok": True, "page_count": len(reader.pages)}


def _extract(path: str, max_chars: int) -> dict[str, object]:
    from pypdf import PdfReader

    reader = PdfReader(path, strict=False)
    pages: list[str] = []
    failed: list[int] = []
    total, truncated = 0, False
    for i, page in enumerate(reader.pages):
        if total >= max_chars:
            truncated = True
            pages.append("")
            continue
        try:
            txt = page.extract_text() or ""
        except Exception:  # noqa: BLE001 - pypdf raises many types on hostile content; skip the page
            failed.append(i + 1)
            txt = ""
        txt = _WS.sub(" ", txt).replace("\x00", "").strip()
        if total + len(txt) > max_chars:
            txt = txt[: max_chars - total]
            truncated = True
        total += len(txt)
        pages.append(txt)
    return {"ok": True, "pages": pages, "failed_pages": failed, "truncated": truncated}


def main(argv: list[str]) -> int:
    op, path, limit, mem_mb, cpu_s = argv[1], argv[2], int(argv[3]), int(argv[4]), int(argv[5])
    _apply_limits(mem_mb, cpu_s, int(argv[6]))
    try:
        result = _inspect(path) if op == "inspect" else _extract(path, limit)
    except Exception:  # noqa: BLE001 - any parser failure (incl. MemoryError, RecursionError) means "malformed"
        result = {"ok": False, "error": "malformed"}
    sys.stdout.write(json.dumps(result, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
