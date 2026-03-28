"""
Project path: src/data/integrity.py

Data Integrity Validation
==========================
Implements all six integrity checks from blueprint Section 7.4.

Blueprint rule (Section 9.1 Step 7):
  Run all six integrity checks on every fetched candle batch before
  any analysis. Halt if critical errors are found. Bad data produces
  results that look real but are meaningless.

Severity levels:
  critical — data is structurally broken. Analysis must not proceed.
             Examples: high < low, negative prices, epoch disorder.
  warning  — data has gaps or anomalies but is not structurally corrupt.
             Examples: time gaps from weekends or API outages.

Return value:
  A list of issue dicts. Empty list = data is clean.
  Each dict contains: check, severity, description, count.

Usage:
    from src.data.integrity import validate_candle_data, has_critical_issues

    issues = validate_candle_data(df, granularity_seconds=300)
    if has_critical_issues(issues):
        log.error("integrity_failed", issues=issues)
        sys.exit(1)
"""

import pandas as pd

# ── Severity constants ────────────────────────────────────────────────────────

CRITICAL = "critical"
WARNING  = "warning"

# Gap threshold — Section 7.4 Check 1.
# A gap larger than this multiple of the expected interval is flagged.
# 1.5x allows for the occasional dropped candle without false alarms.
GAP_THRESHOLD_MULTIPLIER = 1.5


def validate_candle_data(df: pd.DataFrame, granularity_seconds: int) -> list[dict]:
    """
    Run all six integrity checks from Section 7.4 on a candle DataFrame.

    Args:
        df:                   DataFrame with columns epoch, open, high, low, close.
                              epoch must be integer seconds (Unix timestamp).
        granularity_seconds:  Expected interval between candles in seconds.
                              e.g. 300 for 5-min, 900 for 15-min.

    Returns:
        List of issue dicts. Empty list = data is clean.
        Each dict:
          check       (str)  — check number and name
          severity    (str)  — 'critical' or 'warning'
          description (str)  — human-readable explanation
          count       (int)  — number of affected rows
          examples    (list) — up to 3 affected epoch values
    """
    issues = []

    if df is None or df.empty:
        issues.append({
            "check":       "0_empty_dataframe",
            "severity":    CRITICAL,
            "description": "DataFrame is empty — no candle data to validate",
            "count":       0,
            "examples":    [],
        })
        return issues

    # Ensure epoch column is integer for arithmetic
    df = df.copy()
    df["epoch"] = df["epoch"].astype("int64")

    # ── Check 1: No time gaps larger than 1.5x expected interval ─────────────
    # Gaps can occur from API outages, weekends (not applicable to R_75 which
    # trades 24/7), or missed data. A gap > 1.5x the expected interval flags
    # a missing candle range that could corrupt structural analysis.
    epoch_diffs = df["epoch"].diff().dropna()
    expected_interval = granularity_seconds
    gap_threshold = expected_interval * GAP_THRESHOLD_MULTIPLIER
    large_gaps = epoch_diffs[epoch_diffs > gap_threshold]

    if not large_gaps.empty:
        gap_epochs = df.loc[large_gaps.index, "epoch"].tolist()
        issues.append({
            "check":       "1_time_gaps",
            "severity":    WARNING,
            "description": (
                f"{len(large_gaps)} gap(s) larger than {GAP_THRESHOLD_MULTIPLIER}x "
                f"the expected {expected_interval}s interval. "
                f"Largest gap: {int(large_gaps.max())}s "
                f"({large_gaps.max() / expected_interval:.1f}x expected)."
            ),
            "count":    len(large_gaps),
            "examples": gap_epochs[:3],
        })

    # ── Check 2: No OHLCV candles where high < low ────────────────────────────
    # Structurally impossible. Any candle where high < low is corrupt data.
    bad_hl = df[df["high"] < df["low"]]
    if not bad_hl.empty:
        issues.append({
            "check":       "2_high_less_than_low",
            "severity":    CRITICAL,
            "description": (
                f"{len(bad_hl)} candle(s) where high < low. "
                "Structurally impossible — data is corrupt."
            ),
            "count":    len(bad_hl),
            "examples": bad_hl["epoch"].tolist()[:3],
        })

    # ── Check 3: No candles where open or close is outside [low, high] ───────
    # Open and close must both be within the candle's high-low range.
    # Violations indicate a corrupt or misaligned candle record.
    bad_open  = df[(df["open"]  < df["low"]) | (df["open"]  > df["high"])]
    bad_close = df[(df["close"] < df["low"]) | (df["close"] > df["high"])]
    bad_oc = pd.concat([bad_open, bad_close]).drop_duplicates()

    if not bad_oc.empty:
        issues.append({
            "check":       "3_open_close_outside_range",
            "severity":    CRITICAL,
            "description": (
                f"{len(bad_oc)} candle(s) where open or close is outside "
                "[low, high] range. Data is corrupt."
            ),
            "count":    len(bad_oc),
            "examples": bad_oc["epoch"].tolist()[:3],
        })

    # ── Check 4: No zero or negative price values ─────────────────────────────
    # R_75 is a synthetic index — all prices must be strictly positive.
    # Zero or negative values indicate missing data or API errors.
    price_cols = ["open", "high", "low", "close"]
    bad_prices = df[(df[price_cols] <= 0).any(axis=1)]

    if not bad_prices.empty:
        issues.append({
            "check":       "4_zero_or_negative_prices",
            "severity":    CRITICAL,
            "description": (
                f"{len(bad_prices)} candle(s) with zero or negative price "
                "values. R_75 prices must be strictly positive."
            ),
            "count":    len(bad_prices),
            "examples": bad_prices["epoch"].tolist()[:3],
        })

    # ── Check 5: No duplicate epoch entries ──────────────────────────────────
    # Each candle must have a unique epoch (open time). Duplicates would
    # cause structural analysis to process the same candle twice.
    duplicates = df[df.duplicated(subset=["epoch"], keep=False)]

    if not duplicates.empty:
        issues.append({
            "check":       "5_duplicate_epochs",
            "severity":    CRITICAL,
            "description": (
                f"{len(duplicates)} duplicate epoch entries found. "
                "Each candle must have a unique open time."
            ),
            "count":    len(duplicates),
            "examples": duplicates["epoch"].unique().tolist()[:3],
        })

    # ── Check 6: Monotonically increasing epoch (no out-of-order candles) ────
    # Candles must arrive in chronological order. Out-of-order epochs would
    # corrupt swing point detection and all downstream structural analysis.
    non_monotonic = epoch_diffs[epoch_diffs < 0]

    if not non_monotonic.empty:
        bad_epochs = df.loc[non_monotonic.index, "epoch"].tolist()
        issues.append({
            "check":       "6_non_monotonic_epochs",
            "severity":    CRITICAL,
            "description": (
                f"{len(non_monotonic)} out-of-order candle(s) detected. "
                "Epochs must be strictly increasing."
            ),
            "count":    len(non_monotonic),
            "examples": bad_epochs[:3],
        })

    return issues


def has_critical_issues(issues: list[dict]) -> bool:
    """
    Return True if any issue in the list has severity 'critical'.
    Used to decide whether to halt startup (Section 9.1 Step 7).
    """
    return any(i["severity"] == CRITICAL for i in issues)


def format_issues(issues: list[dict]) -> str:
    """
    Format issue list as a human-readable string for logging.
    """
    if not issues:
        return "no issues"
    lines = []
    for issue in issues:
        lines.append(
            f"[{issue['severity'].upper()}] {issue['check']}: "
            f"{issue['description']}"
        )
    return " | ".join(lines)
