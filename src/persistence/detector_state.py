from __future__ import annotations

LATEST_ONLY_OBSERVATION_TYPES = frozenset(
    {
        "bias_snapshot",
        "pool_snapshot",
        "fvg_snapshot",
        "ob_snapshot",
        "dol_snapshot",
        "pool_score",
        "sweep_detected",
    }
)


def compact_observation_key(observation_type: str, observation_key: str) -> str:
    """Keep high-frequency detector writes bounded to one latest row per state type."""
    normalized_type = str(observation_type or "").strip().lower()
    if normalized_type in LATEST_ONLY_OBSERVATION_TYPES:
        return "latest"
    return str(observation_key or "latest").strip() or "latest"
