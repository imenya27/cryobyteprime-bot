"""Helpers for normalizing runtime trading symbols."""

from __future__ import annotations

import re


def normalize_runtime_symbol(raw: str | None, default: str = "R_75") -> str:
    """
    Normalize common Railway/env aliases for the synthetic symbol used by v1.

    Examples:
      - "R_75" -> "R_75"
      - "R75"  -> "R_75"
      - "75"   -> "R_75"
    """
    value = (raw or default).strip().upper()
    if not value:
        return default

    if value in {"R_75", "R75", "75"}:
        return "R_75"

    numeric_match = re.fullmatch(r"R?_?(\d+)", value)
    if numeric_match:
        return f"R_{numeric_match.group(1)}"

    return value
