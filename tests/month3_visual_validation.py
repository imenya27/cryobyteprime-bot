"""
Project path: tests/month3_visual_validation.py

Month 3 Visual Chart Validation
=================================
Blueprint Section 12 Month 3: 'Visual chart validation.'
Blueprint Section 10.2 Unit Test 1: 'Adjust N parameter, re-test visually.'

Generates a matplotlib chart of the 5m dev dataset showing:
  - Candlestick price action (OHLC bars)
  - Detected swing highs (triangles above bars)
  - Detected swing lows (triangles below bars)
  - BOS events (blue vertical dashed lines)
  - CHoCH events (orange vertical dashed lines)
  - Causing OB zones (shaded rectangles on the chart)
  - Bias colouring on the price panel background

Output: tests/month3_chart_validation.png

Usage:
    cd /path/to/r75_automation_trading
    python3 tests/month3_visual_validation.py
"""

import sys
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.strategy.swing_detector import detect_swings, warmup_swing_detector
from src.strategy.structure_classifier import (
    StructureClassifier, BULLISH, BEARISH, NEUTRAL, BIAS_LABEL
)

OUTPUT_PATH = Path("tests/month3_chart_validation.png")


def load_dev_5m() -> pd.DataFrame:
    path = Path("data/dev/5m.csv")
    df   = pd.read_csv(path)
    df.columns = [c.lower() for c in df.columns]
    df["epoch"] = df["epoch"].astype("int64")
    for col in ["open", "high", "low", "close"]:
        df[col] = df[col].astype("float64")
    return df.sort_values("epoch").reset_index(drop=True)


def run_classifier_streaming(df: pd.DataFrame, swing_n: int = 3, window: int = 300):
    """
    Run a single persistent classifier in streaming mode, mirroring the
    exact pattern used by the gate validation script's _stream_classifier.

    Key rules (from gate validation design note):
      - ONE persistent StructureClassifier is created and kept alive for
        the entire run. A fresh-classifier-per-step approach means
        self.state.bias is always NEUTRAL when _detect_structure_break runs
        so no events ever fire.
      - Warmup pass: clf.update(df.iloc[:window]) establishes an initial
        non-NEUTRAL bias so detection works from the first sample step.
      - Sample pass: for each candle i the classifier receives a GROWING
        window df.iloc[:i+1]. clf.state.events is cumulative, so new events
        are isolated by slicing from prev_count.
      - The epoch filter ev.close_epoch == current_epoch is correct here
        because each loop step adds exactly one candle, so any new event
        genuinely belongs to that step.

    Bias is recorded per candle from clf.state.bias after each update call.
    Swing points are collected from the final state and mapped to global
    indices via epoch lookup.
    """
    warmup_swing_detector()

    all_sh      = {}   # global_candle_index -> SwingPoint
    all_sl      = {}
    all_events  = []   # (global_candle_index, StructureEvent)
    bias_series = np.zeros(len(df), dtype=int)

    # Build epoch -> global index lookup for swing point placement
    epoch_to_idx = {int(epoch): idx for idx, epoch in enumerate(df["epoch"])}

    clf = StructureClassifier(label="vis", swing_n=swing_n, atr_period=14)

    # Warmup pass — establishes initial bias; events from warmup are discarded
    clf.update(df.iloc[:window])
    for i in range(window):
        bias_series[i] = clf.state.bias

    prev_count = len(clf.state.events)

    # Sample pass — growing window, one candle at a time
    for i in range(window, len(df)):
        current_epoch = int(df.iloc[i]["epoch"])
        clf.update(df.iloc[:i + 1])

        bias_series[i] = clf.state.bias

        new_evs    = clf.state.events[prev_count:]
        prev_count = len(clf.state.events)

        for ev in new_evs:
            if ev.close_epoch == current_epoch:
                all_events.append((i, ev))

    # Collect final swing point state and map to global indices via epoch
    for sh in clf.state.swing_highs:
        global_idx = epoch_to_idx.get(int(sh.epoch)) if hasattr(sh, "epoch") else None
        if global_idx is None:
            global_idx = sh.index
        all_sh[global_idx] = sh

    for sl in clf.state.swing_lows:
        global_idx = epoch_to_idx.get(int(sl.epoch)) if hasattr(sl, "epoch") else None
        if global_idx is None:
            global_idx = sl.index
        all_sl[global_idx] = sl

    return all_sh, all_sl, all_events, bias_series


def draw_chart(df: pd.DataFrame, all_sh, all_sl, all_events, bias_series,
               start: int, end: int):
    """
    Draw one chart panel covering df[start:end].
    """
    sub      = df.iloc[start:end].reset_index(drop=True)
    n        = len(sub)
    x        = np.arange(n)

    fig, ax = plt.subplots(figsize=(20, 8))
    ax.set_facecolor("#0d0d0d")
    fig.patch.set_facecolor("#0d0d0d")

    # Candlestick bars
    for i in range(n):
        row   = sub.iloc[i]
        color = "#26a69a" if row["close"] >= row["open"] else "#ef5350"
        # Body
        body_bot = min(row["open"], row["close"])
        body_top = max(row["open"], row["close"])
        ax.bar(x[i], body_top - body_bot, bottom=body_bot,
               color=color, width=0.6, linewidth=0)
        # Wick
        ax.plot([x[i], x[i]], [row["low"], row["high"]],
                color=color, linewidth=0.7)

    # Bias background shading
    prev_bias = NEUTRAL
    shade_start = 0
    for i in range(n):
        global_i = start + i
        cur_bias = int(bias_series[global_i]) if global_i < len(bias_series) else NEUTRAL
        if cur_bias != prev_bias or i == n - 1:
            if prev_bias == BULLISH:
                ax.axvspan(shade_start, i, alpha=0.05, color="#26a69a", linewidth=0)
            elif prev_bias == BEARISH:
                ax.axvspan(shade_start, i, alpha=0.05, color="#ef5350", linewidth=0)
            shade_start = i
            prev_bias = cur_bias

    # Swing highs
    sh_x = []
    sh_y = []
    for global_idx, sh in all_sh.items():
        local = global_idx - start
        if 0 <= local < n:
            sh_x.append(local)
            sh_y.append(sub.iloc[local]["high"] + (sub["high"].max() - sub["low"].min()) * 0.005)
    if sh_x:
        ax.scatter(sh_x, sh_y, marker="v", color="#ffeb3b", s=30, zorder=5, label="Swing High")

    # Swing lows
    sl_x = []
    sl_y = []
    for global_idx, sl in all_sl.items():
        local = global_idx - start
        if 0 <= local < n:
            sl_x.append(local)
            sl_y.append(sub.iloc[local]["low"] - (sub["high"].max() - sub["low"].min()) * 0.005)
    if sl_x:
        ax.scatter(sl_x, sl_y, marker="^", color="#ffeb3b", s=30, zorder=5, label="Swing Low")

    # Structure events — vertical lines + Causing OB boxes
    for (global_i, ev) in all_events:
        local = global_i - start
        if not (0 <= local < n):
            continue

        if ev.event_type == "BOS":
            color = "#2196f3"
            lw    = 0.8
        else:
            color = "#ff9800"
            lw    = 1.2

        ax.axvline(local, color=color, linewidth=lw, linestyle="--", alpha=0.7)
        ax.text(local + 0.3,
                sub.iloc[local]["high"] * 1.0003,
                ev.event_type,
                color=color, fontsize=5, rotation=90, va="bottom", alpha=0.9)

        # Causing OB shaded box
        if ev.ob_high is not None and ev.ob_epoch is not None:
            # Find the local x position of the OB epoch
            ob_matches = sub.index[sub["epoch"] == ev.ob_epoch].tolist()
            if ob_matches:
                ob_x = ob_matches[0]
                rect = mpatches.FancyArrowPatch(
                    posA=(ob_x - 0.5, ev.ob_low),
                    posB=(local + 0.5, ev.ob_high),
                    arrowstyle="simple,head_width=0,tail_width=0",
                    color="none",
                )
                box = mpatches.FancyBboxPatch(
                    (ob_x - 0.5, ev.ob_low),
                    local - ob_x + 1,
                    ev.ob_high - ev.ob_low,
                    boxstyle="square,pad=0",
                    linewidth=0.5,
                    edgecolor=color,
                    facecolor=color,
                    alpha=0.12,
                    zorder=3,
                )
                ax.add_patch(box)

    # Axes
    price_range = sub["high"].max() - sub["low"].min()
    ax.set_ylim(sub["low"].min() - price_range * 0.02,
                sub["high"].max() + price_range * 0.05)
    ax.set_xlim(-1, n)

    tick_step = max(1, n // 20)
    tick_idx  = list(range(0, n, tick_step))
    ax.set_xticks(tick_idx)
    ax.set_xticklabels(
        [str(sub.iloc[i]["epoch"]) for i in tick_idx],
        rotation=45, ha="right", fontsize=6, color="#aaaaaa"
    )
    ax.yaxis.tick_right()
    ax.tick_params(axis="y", colors="#aaaaaa", labelsize=7)
    ax.tick_params(axis="x", colors="#aaaaaa")

    for spine in ax.spines.values():
        spine.set_edgecolor("#333333")

    # Legend
    handles = [
        mpatches.Patch(color="#ffeb3b", label="Swing High / Low"),
        mpatches.Patch(color="#2196f3", label="BOS"),
        mpatches.Patch(color="#ff9800", label="CHoCH"),
        mpatches.Patch(color="#ff9800", alpha=0.3, label="Causing OB (CHoCH)"),
        mpatches.Patch(color="#2196f3", alpha=0.3, label="Causing OB (BOS)"),
        mpatches.Patch(color="#26a69a", alpha=0.3, label="Bullish bias"),
        mpatches.Patch(color="#ef5350", alpha=0.3, label="Bearish bias"),
    ]
    ax.legend(handles=handles, loc="upper left", framealpha=0.3,
              fontsize=7, labelcolor="#dddddd",
              facecolor="#1a1a1a", edgecolor="#333333")

    ax.set_title(
        f"R_75 5m — Swing Points + Structure Events (candles {start}-{end})",
        color="#dddddd", fontsize=9, pad=8
    )

    return fig


def main():
    print("Month 3 Visual Chart Validation")
    print("=" * 50)

    df = load_dev_5m()
    print(f"  Loaded 5m dev dataset: {len(df)} candles")

    print("  Running classifier in streaming mode...")
    all_sh, all_sl, all_events, bias_series = run_classifier_streaming(
        df, swing_n=3, window=300
    )

    sh_count     = len(all_sh)
    sl_count     = len(all_sl)
    bos_count    = sum(1 for _, ev in all_events if ev.event_type == "BOS")
    choch_count  = sum(1 for _, ev in all_events if ev.event_type == "CHoCH")
    ob_count     = sum(1 for _, ev in all_events if ev.ob_high is not None)

    print(f"  Swing highs detected: {sh_count}")
    print(f"  Swing lows detected:  {sl_count}")
    print(f"  BOS events:           {bos_count}")
    print(f"  CHoCH events:         {choch_count}")
    print(f"  Events with Causing OB: {ob_count}/{bos_count + choch_count}")

    # Draw chart over first 600 candles of the streaming output
    chart_start = 300
    chart_end   = min(900, len(df))
    print(f"  Drawing chart: candles {chart_start} to {chart_end}...")

    fig = draw_chart(df, all_sh, all_sl, all_events, bias_series,
                     chart_start, chart_end)

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUTPUT_PATH, dpi=150, bbox_inches="tight",
                facecolor="#0d0d0d")
    plt.close(fig)

    print(f"  Chart saved: {OUTPUT_PATH}")
    print()
    print("  Visual check — confirm the following on the chart:")
    print("  1. Swing highs/lows sit at genuine local extremes")
    print("  2. BOS lines appear after clear structure continuation moves")
    print("  3. CHoCH lines appear at genuine reversal points")
    print("  4. Causing OB boxes cover the last opposing candle before each break")
    print("  5. Bullish/bearish bias shading aligns with visible trend direction")


if __name__ == "__main__":
    main()
    
    