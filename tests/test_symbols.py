from src.symbols import normalize_runtime_symbol


def test_normalize_runtime_symbol_accepts_expected_aliases() -> None:
    assert normalize_runtime_symbol("R_75") == "R_75"
    assert normalize_runtime_symbol("R75") == "R_75"
    assert normalize_runtime_symbol("75") == "R_75"


def test_normalize_runtime_symbol_preserves_unknown_symbols() -> None:
    assert normalize_runtime_symbol("RDBULL") == "RDBULL"
