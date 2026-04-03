"""Validation helpers for runtime symbol configuration."""

from __future__ import annotations


def validate_runtime_symbol(raw: str | None) -> str:
    symbol = (raw or "R_75").strip().upper()
    if not symbol:
        return "R_75"
    if symbol in {"75", "R75"}:
        raise RuntimeError(
            "Invalid SYMBOL configuration. Use 'R_75', not '75' or 'R75'."
        )
    if symbol.startswith("R") and "_" not in symbol and symbol[1:].isdigit():
        raise RuntimeError(
            "Invalid SYMBOL configuration. Use 'R_75' format, not compact form."
        )
    return symbol
