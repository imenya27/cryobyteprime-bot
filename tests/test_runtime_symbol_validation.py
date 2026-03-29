import pytest

from src.runtime_symbol import validate_runtime_symbol


def test_validate_runtime_symbol_accepts_expected_symbol() -> None:
    assert validate_runtime_symbol("R_75") == "R_75"


@pytest.mark.parametrize("value", ["75", "R75"])
def test_validate_runtime_symbol_rejects_unprefixed_aliases(value: str) -> None:
    with pytest.raises(RuntimeError, match="Use 'R_75'"):
        validate_runtime_symbol(value)
