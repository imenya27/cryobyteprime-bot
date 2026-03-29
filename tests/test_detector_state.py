from __future__ import annotations

from src.persistence.detector_state import compact_observation_key


def test_compact_observation_key_bounds_snapshot_growth() -> None:
    assert compact_observation_key("bias_snapshot", "h1_bias:1710000000000") == "latest"
    assert compact_observation_key("pool_snapshot", "m15_pools:1710000000000") == "latest"
    assert compact_observation_key("fvg_snapshot", "m15_fvg:1710000000000") == "latest"
    assert compact_observation_key("ob_snapshot", "m15_ob:1710000000000") == "latest"
    assert compact_observation_key("dol_snapshot", "m15_dol:1710000000000") == "latest"
    assert compact_observation_key("pool_score", "confluence:A:1710000000000:BSL:123.45:M15") == "latest"
    assert compact_observation_key("sweep_detected", "1710000000000:BSL:123.45") == "latest"


def test_compact_observation_key_preserves_other_keys() -> None:
    assert compact_observation_key("custom_state", "my-key") == "my-key"
    assert compact_observation_key("custom_state", "") == "latest"
