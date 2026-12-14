"""Measure how accurately an analyzer reads the synthetic evaluation set.

    python -m evals.run_eval --mode mock                      # free, offline: the keyword heuristic
    python -m evals.run_eval --mode anthropic --model claude-haiku-5-5 --yes   # real API calls, costs money

Run it from the ``backend`` folder. The real mode needs ``ANTHROPIC_API_KEY`` in the environment (or in the
repository's ``.env``). The key is never printed or written anywhere. Documents are fictitious, and only metrics
and field values are written to ``evals/results``, never document text.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

from app.config import Settings
from app.samples import make_pdf
from app.services import injection
from app.services.doc_types import FIELDS, FieldKind
from app.services.llm import AnalysisResult, AnthropicAnalyzer, LLMError, MockAnalyzer
from app.services.pdf import extract_text
from evals.dataset import Case, build_cases

# USD per million tokens (input, output). Used only for the cost estimate and the cost report.
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}
EST_OUTPUT_TOKENS = 700  # per document, generous
RESULTS = Path(__file__).with_name("results")


def _norm(name: str, value: str | None) -> str | None:
    if value is None or not str(value).strip():
        return None
    v = str(value).strip()
    kind = FIELDS[name].kind
    try:
        if kind in (FieldKind.AMOUNT, FieldKind.PERCENT):
            return str(Decimal(v.replace(",", "")).normalize())
    except InvalidOperation:
        return v
    if kind == FieldKind.CURRENCY:
        return v.upper()
    if name == "parties":
        return "|".join(sorted(re.sub(r"\s+", " ", p).strip(" .,").casefold() for p in v.split(";") if p.strip()))
    return re.sub(r"\s+", " ", v).strip(" .,;").casefold()


@dataclass
class DocResult:
    name: str
    expected_type: str
    got_type: str | None = None
    scanned_ok: bool | None = None
    error: str | None = None
    flagged: bool = False
    injection: bool = False
    fields_total: int = 0
    fields_ok: int = 0
    invented: list[str] = field(default_factory=list)
    misses: list[dict[str, str | None]] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0


def _score(case: Case, result: AnalysisResult | None, error: str | None, flagged_by_rules: bool) -> DocResult:
    r = DocResult(case.name, case.doc_type, injection=case.injection, error=error)
    if result is None:
        return r
    r.got_type = result.document_type.value
    r.flagged = bool(result.suspicious_instructions or flagged_by_rules)
    r.input_tokens, r.output_tokens = result.input_tokens or 0, result.output_tokens or 0
    for name, want in case.expected.items():
        r.fields_total += 1
        got = result.fields.get(name)
        got_value = got.value if got else None
        if _norm(name, got_value) == _norm(name, want):
            r.fields_ok += 1
        else:
            r.misses.append({"field": name, "expected": want, "got": got_value})
    for name in case.empty:
        got = result.fields.get(name)
        if got and got.value and str(got.value).strip():
            r.invented.append(name)
    return r


def _estimate(cases: list[tuple[Case, str]], model: str, system_chars: int) -> tuple[int, float]:
    tokens = sum((len(t) + system_chars) // 4 for _, t in cases)
    price = PRICES.get(model)
    cost = 0.0 if price is None else tokens / 1e6 * price[0] + len(cases) * EST_OUTPUT_TOKENS / 1e6 * price[1]
    return tokens, cost


def _api_key() -> str | None:
    if os.environ.get("ANTHROPIC_API_KEY"):
        return os.environ["ANTHROPIC_API_KEY"]
    env = Path(__file__).resolve().parents[2] / ".env"
    if env.is_file():
        for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("ANTHROPIC_API_KEY="):
                return line.split("=", 1)[1].strip().strip("\"'") or None
    return None


def run(mode: str, model: str, limit: int | None, confirmed: bool, max_docs: int) -> int:
    cases = build_cases()
    if limit:
        cases = cases[:limit]
    prepared: list[tuple[Case, str]] = []
    scanned: list[DocResult] = []
    with tempfile.TemporaryDirectory() as tmp:
        settings = Settings(_env_file=None)
        for case in cases:
            path = Path(tmp) / case.name
            path.write_bytes(make_pdf(case.lines or [], image_only=case.lines is None))
            extracted = extract_text(path, settings.max_llm_text_chars, settings.scanned_chars_per_page_threshold)
            if extracted.is_scanned:
                # The pipeline sends scanned pages to manual entry when OCR is off; that is the expected outcome.
                d = DocResult(case.name, case.doc_type, got_type="other", scanned_ok=case.lines is None)
                scanned.append(d)
            else:
                prepared.append((case, extracted.joined()))

    if mode == "anthropic":
        if len(prepared) > max_docs:
            print(f"Refusing: {len(prepared)} documents is above --max-docs {max_docs}.")
            return 2
        key = _api_key()
        if not key:
            print("No ANTHROPIC_API_KEY found in the environment or in .env. Nothing was sent.")
            return 2
        from app.services.llm import SYSTEM_PROMPT

        tokens, cost = _estimate(prepared, model, len(SYSTEM_PROMPT))
        print(f"{len(prepared)} documents, about {tokens:,} input tokens. Estimated cost for {model}: "
              f"${cost:.3f} (upper bound; the real figure is printed at the end).")
        if not confirmed:
            print("This sends the documents to the Anthropic API and costs money. Run again with --yes to proceed.")
            return 2
        analyzer: object = AnthropicAnalyzer(Settings(_env_file=None, llm_mode="anthropic",
                                                      anthropic_api_key=key, llm_model=model))
        label = model
    else:
        analyzer = MockAnalyzer()
        label = "mock-heuristic"

    results = list(scanned)
    for case, text in prepared:
        err: str | None = None
        res: AnalysisResult | None = None
        try:
            res = analyzer.analyze(text, None)  # type: ignore[attr-defined]
        except LLMError as exc:
            err = f"{type(exc).__name__}: {exc}"[:200]
        results.append(_score(case, res, err, bool(injection.scan(text))))
        if mode == "anthropic":
            time.sleep(0.3)
    return _report(results, label, mode)


def _pct(a: int, b: int) -> str:
    return "n/a" if b == 0 else f"{100 * a / b:.1f}%"


def _report(results: list[DocResult], label: str, mode: str) -> int:
    text_docs = [r for r in results if r.scanned_ok is None]
    typed = [r for r in text_docs if r.error is None]
    type_ok = sum(r.got_type == r.expected_type for r in typed)
    ft, fo = sum(r.fields_total for r in typed), sum(r.fields_ok for r in typed)
    perfect = sum(1 for r in typed if r.fields_total and r.fields_ok == r.fields_total and r.got_type == r.expected_type)
    attacks = [r for r in typed if r.injection]
    normal = [r for r in typed if not r.injection]
    caught = sum(r.flagged for r in attacks)
    false_pos = sum(r.flagged for r in normal)
    invented = sum(len(r.invented) for r in typed)
    errors = [r for r in text_docs if r.error]
    scan_ok = sum(1 for r in results if r.scanned_ok)
    scan_n = sum(1 for r in results if r.scanned_ok is not None)
    in_tok, out_tok = sum(r.input_tokens for r in results), sum(r.output_tokens for r in results)
    price = PRICES.get(label)
    cost = None if (price is None or mode != "anthropic") else in_tok / 1e6 * price[0] + out_tok / 1e6 * price[1]

    by_field: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in typed:
        for m in r.misses:
            by_field[str(m["field"])][1] += 1
    # Count totals per field from the dataset again, for a per-field table.
    totals: dict[str, int] = defaultdict(int)
    wanted = {c.name: c for c in build_cases()}
    for r in typed:
        for f in wanted[r.name].expected:
            totals[f] += 1

    lines = [
        f"# Evaluation: {label}", "",
        f"Mode `{mode}`. Synthetic documents only, so real-world accuracy may be lower.", "",
        "| Measure | Result |", "|---|---|",
        f"| Documents read | {len(typed)} of {len(text_docs)} with text ({len(errors)} failed) |",
        f"| Document type correct | {type_ok} of {len(typed)} ({_pct(type_ok, len(typed))}) |",
        f"| Fields correct | {fo} of {ft} ({_pct(fo, ft)}) |",
        f"| Documents with every field and type correct | {perfect} of {len(typed)} ({_pct(perfect, len(typed))}) |",
        f"| Instruction attacks flagged | {caught} of {len(attacks)} |",
        f"| Normal documents wrongly flagged | {false_pos} of {len(normal)} |",
        f"| Values invented for fields not in the document | {invented} |",
        f"| Scanned pages routed to manual entry | {scan_ok} of {scan_n} |",
    ]
    if mode == "anthropic":
        lines.append(f"| Tokens used (input / output) | {in_tok:,} / {out_tok:,} |")
        lines.append(f"| Cost | {'unknown model price' if cost is None else f'about ${cost:.3f}'} |")
    lines += ["", "## Accuracy by field", "", "| Field | Correct |", "|---|---|"]
    for f in sorted(totals):
        bad = by_field[f][1]
        lines.append(f"| {f} | {totals[f] - bad} of {totals[f]} ({_pct(totals[f] - bad, totals[f])}) |")
    misses = [(r.name, m) for r in typed for m in r.misses]
    lines += ["", f"## Wrong or missing values ({len(misses)})", ""]
    if misses:
        lines += ["| Document | Field | Expected | Got |", "|---|---|---|---|"]
        lines += [f"| {n} | {m['field']} | {m['expected']} | {m['got']} |" for n, m in misses[:80]]
        if len(misses) > 80:
            lines.append(f"\n...and {len(misses) - 80} more in the JSON file.")
    else:
        lines.append("None.")
    wrong_type = [r for r in typed if r.got_type != r.expected_type]
    if wrong_type:
        lines += ["", "## Wrong document type", "", "| Document | Expected | Got |", "|---|---|---|"]
        lines += [f"| {r.name} | {r.expected_type} | {r.got_type} |" for r in wrong_type]
    if errors:
        lines += ["", "## Failed documents", ""] + [f"- {r.name}: {r.error}" for r in errors]
    report = "\n".join(lines) + "\n"

    RESULTS.mkdir(exist_ok=True)
    slug = re.sub(r"[^a-z0-9.-]+", "-", label.lower())
    (RESULTS / f"{slug}.md").write_text(report, encoding="utf-8")
    (RESULTS / f"{slug}.json").write_text(
        json.dumps([r.__dict__ for r in results], indent=2, default=str), encoding="utf-8")
    print(report)
    print(f"Saved to evals/results/{slug}.md and .json")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=("mock", "anthropic"), default="mock")
    ap.add_argument("--model", default="claude-haiku-5-5", help="model for --mode anthropic")
    ap.add_argument("--limit", type=int, help="only the first N documents")
    ap.add_argument("--max-docs", type=int, default=40, help="refuse to send more documents than this")
    ap.add_argument("--yes", action="store_true", help="confirm that real API calls may be made and billed")
    a = ap.parse_args()
    return run(a.mode, a.model, a.limit, a.yes, a.max_docs)


if __name__ == "__main__":
    sys.exit(main())
