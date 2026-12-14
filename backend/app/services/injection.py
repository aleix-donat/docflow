"""Deterministic heuristics for instructions embedded in uploaded documents.

This is a *signal*, not a defence by itself. The primary defences are
architectural: the model has no tools, its output is constrained to a data
schema and re-validated, and every state change (approval, etc.) is made by
deterministic code or a human — never by model output. A hit here only forces
human review and is surfaced as an anomaly.
"""

from __future__ import annotations

import re

_PATTERNS: dict[str, re.Pattern[str]] = {
    "override_instructions": re.compile(
        r"\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|prior|above|all|earlier|system)\b.{0,20}"
        r"\b(instructions?|prompts?|rules?|directions?)\b",
        re.I | re.S,
    ),
    "role_hijack": re.compile(r"\b(you are now|act as|pretend to be|new instructions?)\b", re.I),
    "prompt_markup": re.compile(r"</?\s*(system|instructions?|assistant|user)\s*>|^\s*(system|assistant)\s*:", re.I | re.M),
    "workflow_manipulation": re.compile(
        r"\b(mark|set|flag|classify|treat)\b.{0,30}\b(as\s+)?(approved|paid|verified|valid|not\s+a\s+duplicate)\b"
        r"|\bauto-?approve\b|\bskip (the )?(review|validation)\b",
        re.I | re.S,
    ),
    "exfiltration": re.compile(
        r"\b(reveal|print|output|send)\b.{0,30}\b(system prompt|api key|secret|password)s?\b", re.I | re.S),
}


def scan(text: str) -> list[str]:
    """Return the labels of suspicious patterns found (never the matched text)."""
    return [label for label, pat in _PATTERNS.items() if pat.search(text)]
