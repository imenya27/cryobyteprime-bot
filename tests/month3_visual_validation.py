"""
Project path: tests/month3_visual_validation.py

Month 3 Visual Chart Validation — Blueprint v4.1 Compliant
============================================================
Blueprint Section 12 Month 3:
    'Visual chart validation on 50 random windows.'
Blueprint Section 10.3 Month 3 Gate:
    'Plot swing points, BOS, CHoCH, and Causing OBs on 50 random
    5-min chart windows from the 3-month dataset. All detections must
    be visually correct. Investigate any that look wrong before
    proceeding.'

Generates 50 random chart windows of the 5m dev dataset showing:
  - Candlestick price action (OHLC bars)
  - Detected swing highs (yellow triangles above bars)
  - Detected swing lows (yellow triangles below bars)
  - BOS events (blue vertical dashed lines)
  - CHoCH events (orange vertical dashed lines)
  - Causing OB zones (shaded rectangles)
  - Bias background shading (teal=bullish, red=bearish)

Output: tests/month3_chart_validation.pdf  (50 pages, one per window)

Design note — streaming approach mirrors gate validation:
    A single persistent StructureClassifier runs across the full
    dataset with a growing-window update pattern, matching the gate
    validation _stream_classifier exactly. Fresh-classifier-per-step
    is NOT used — bias is NEUTRAL at detection time in that approach,
    so no events fire.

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
from matplotlib.backends.backend_pdf import PdfPages
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.strategy.swing_detector import detect_swings, warmup_swing_detector
from src.strategy.structure_classifier import (
    StructureClassifier, BULLISH, BEARISH, NEUTRAL, BIAS_LABEL
)

OUTPUT_PATH    = Path("tests/month3_chart_validation.pdf")
NUM_WINDOWS    = 50
WINDOW_CANDLES = 200
WARMUP         = 300
RANDOM_SEED    = 42


def load_dev_5m() -> pd.DataFrame:
    path = Path("data/dev/5m.csv")
    df   = pd.read_csv(path)
    df.columns = [c.lower() for c in df.columns]
    df["epoch"] = df["epoch"].astype("int64")
    for col in ["open", "high", "low", "close"]:
        df[col] = df[col].astype("float64")
    return df.sort_values("epoch").reset_index(drop=True)


def run_classifier_streaming(df: pd.DataFrame, swing_n: int = 3, warmup: int = 300):
    """
    Run a single persistent classifier in streaming mode, mirroring
    the exact pattern used by the gate validation _stream_classifier.

    One persistent StructureClassifier is created and kept alive for
    the entire dataset run. A fresh-classifier-per-step approach always
    produces zero events because self.state.bias is NEUTRAL at the
    point _detect_structure_break runs.

    Warmup pass: clf.update(df.iloc[:warmup]) establishes initial bias.
    Sample pass: growing window df.iloc[:i+1], one candle at a time.
    clf.state.events is cumulative — new events sliced via prev_count.

    Returns:
        all_sh       dict: global_candle_index -> SwingPoint
        all_sl       dict: global_candle_index -> SwingPoint
        all_events   list: (global_candle_index, StructureEvent)
        bias_series  np.ndarray: per-candle bias value
    """
    warmup_swing_detector()

    all_sh      = {}
    all_sl      = {}
    all_events  = []
    bias_series = np.zeros(len(df), dtype=int)

    epoch_to_idx = {int(epoch): idx for idx, epoch in enumerate(df["epoch"])}

    clf = StructureClassifier(label="vis", swing_n=swing_n, atr_period=14,
                              min_choch_gap=30)

    clf.update(df.iloc[:warmup])
    for i in range(warmup):
        bias_series[i] = clf.state.bias

    prev_count = len(clf.state.events)

    for i in range(warmup, len(df)):
        current_epoch = int(df.iloc[i]["epoch"])
        clf.update(df.iloc[:i + 1])

        bias_series[i] = clf.state.bias

        new_evs    = clf.state.events[prev_count:]
        prev_count = len(clf.state.events)

        for ev in new_evs:
            if ev.close_epoch == current_epoch:
                all_events.append((i, ev))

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


def draw_window(df, all_sh, all_sl, all_events, bias_series,
                start, end, window_num, ax):
    """
    Draw one chart window covering df[start:end] onto the provided axes.
    Shows swing points, BOS/CHoCH events, Causing OB boxes, and bias shading.
    """
    sub = df.iloc[start:end].reset_index(drop=True)
    n   = len(sub)
    x   = np.arange(n)

    ax.set_facecolor("#0d0d0d")

    # Candlestick bars
    for i in range(n):
        row      = sub.iloc[i]
        color    = "#26a69a" if row["close"] >= row["open"] else "#ef5350"
        body_bot = min(row["open"], row["close"])
        body_top = max(row["open"], row["close"])
        ax.bar(x[i], body_top - body_bot, bottom=body_bot,
               color=color, width=0.6, linewidth=0)
        ax.plot([x[i], x[i]], [row["low"], row["high"]],
                color=color, linewidth=0.7)

    # Bias background shading
    prev_bias   = NEUTRAL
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
            prev_bias   = cur_bias

    # Swing highs
    price_range = sub["high"].max() - sub["low"].min()
    offset      = price_range * 0.005
    sh_x, sh_y  = [], []
    for global_idx, sh in all_sh.items():
        local = global_idx - start
        if 0 <= local < n:
            sh_x.append(local)
            sh_y.append(sub.iloc[local]["high"] + offset)
    if sh_x:
        ax.scatter(sh_x, sh_y, marker="v", color="#ffeb3b", s=22, zorder=5)

    # Swing lows
    sl_x, sl_y = [], []
    for global_idx, sl in all_sl.items():
        local = global_idx - start
        if 0 <= local < n:
            sl_x.append(local)
            sl_y.append(sub.iloc[local]["low"] - offset)
    if sl_x:
        ax.scatter(sl_x, sl_y, marker="^", color="#ffeb3b", s=22, zorder=5)

    # Structure events — vertical lines and Causing OB boxes
    bos_count   = 0
    choch_count = 0
    for (global_i, ev) in all_events:
        local = global_i - start
        if not (0 <= local < n):
            continue

        if ev.event_type == "BOS":
            color = "#2196f3"
            lw    = 0.8
            bos_count += 1
        else:
            color = "#ff9800"
            lw    = 1.2
            choch_count += 1

        ax.axvline(local, color=color, linewidth=lw, linestyle="--", alpha=0.7)
        ax.text(local + 0.3,
                sub.iloc[local]["high"] * 1.0003,
                ev.event_type,
                color=color, fontsize=4, rotation=90, va="bottom", alpha=0.9)

        if ev.ob_high is not None and ev.ob_epoch is not None:
            ob_matches = sub.index[sub["epoch"] == ev.ob_epoch].tolist()
            if ob_matches:
                ob_x = ob_matches[0]
                box  = mpatches.FancyBboxPatch(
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

    # Axes formatting
    ax.set_ylim(sub["low"].min()  - price_range * 0.02,
                sub["high"].max() + price_range * 0.05)
    ax.set_xlim(-1, n)

    tick_step = max(1, n // 15)
    tick_idx  = list(range(0, n, tick_step))
    ax.set_xticks(tick_idx)
    ax.set_xticklabels(
        [str(sub.iloc[i]["epoch"]) for i in tick_idx],
        rotation=45, ha="right", fontsize=5, color="#aaaaaa"
    )
    ax.yaxis.tick_right()
    ax.tick_params(axis="y", colors="#aaaaaa", labelsize=6)
    ax.tick_params(axis="x", colors="#aaaaaa")

    for spine in ax.spines.values():
        spine.set_edgecolor("#333333")

    sh_count_w = sum(1 for gi in all_sh if start <= gi < end)
    sl_count_w = sum(1 for gi in all_sl if start <= gi < end)

    ax.set_title(
        f"Window {window_num}/{NUM_WINDOWS}  |  Candles {start}-{end}  |  "
        f"SH:{sh_count_w}  SL:{sl_count_w}  "
        f"BOS:{bos_count}  CHoCH:{choch_count}",
        color="#dddddd", fontsize=7, pad=5
    )

    # Legend on first window only
    if window_num == 1:
        handles = [
            mpatches.Patch(color="#ffeb3b",            label="Swing High / Low"),
            mpatches.Patch(color="#2196f3",            label="BOS"),
            mpatches.Patch(color="#ff9800",            label="CHoCH"),
            mpatches.Patch(color="#ff9800", alpha=0.3, label="Causing OB (CHoCH)"),
            mpatches.Patch(color="#2196f3", alpha=0.3, label="Causing OB (BOS)"),
            mpatches.Patch(color="#26a69a", alpha=0.3, label="Bullish bias"),
            mpatches.Patch(color="#ef5350", alpha=0.3, label="Bearish bias"),
        ]
        ax.legend(handles=handles, loc="upper left", framealpha=0.3,
                  fontsize=6, labelcolor="#dddddd",
                  facecolor="#1a1a1a", edgecolor="#333333")


def main():
    print("Month 3 Visual Chart Validation — Blueprint v4.1")
    print("=" * 55)

    df = load_dev_5m()
    print(f"  Loaded 5m dev dataset: {len(df)} candles")

    print("  Running classifier in streaming mode (full dataset)...")
    all_sh, all_sl, all_events, bias_series = run_classifier_streaming(
        df, swing_n=3, warmup=WARMUP
    )

    sh_count    = len(all_sh)
    sl_count    = len(all_sl)
    bos_count   = sum(1 for _, ev in all_events if ev.event_type == "BOS")
    choch_count = sum(1 for _, ev in all_events if ev.event_type == "CHoCH")
    ob_count    = sum(1 for _, ev in all_events if ev.ob_high is not None)
    total_ev    = bos_count + choch_count

    print(f"  Swing highs detected:   {sh_count}")
    print(f"  Swing lows detected:    {sl_count}")
    print(f"  BOS events:             {bos_count}")
    print(f"  CHoCH events:           {choch_count}")
    print(f"  Events with Causing OB: {ob_count}/{total_ev}")

    # Select 50 random window start positions
    # Windows must start at least WARMUP candles in (events populated)
    # and leave WINDOW_CANDLES space before end of dataset
    rng       = np.random.default_rng(RANDOM_SEED)
    min_start = WARMUP
    max_start = len(df) - WINDOW_CANDLES - 1

    if max_start <= min_start:
        print("  FAIL  dataset too short for 50 windows")
        return

    starts = sorted(rng.choice(
        np.arange(min_start, max_start + 1),
        size=NUM_WINDOWS,
        replace=False
    ).tolist())

    print(f"  Generating {NUM_WINDOWS} random windows of "
          f"{WINDOW_CANDLES} candles each...")

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)

    with PdfPages(str(OUTPUT_PATH)) as pdf:
        for w_num, start in enumerate(starts, 1):
            end = start + WINDOW_CANDLES

            fig, ax = plt.subplots(figsize=(20, 6))
            fig.patch.set_facecolor("#0d0d0d")

            draw_window(df, all_sh, all_sl, all_events, bias_series,
                        start, end, w_num, ax)

            pdf.savefig(fig, dpi=120, bbox_inches="tight",
                        facecolor="#0d0d0d")
            plt.close(fig)

            if w_num % 10 == 0:
                print(f"    {w_num}/{NUM_WINDOWS} windows saved...")

        meta          = pdf.infodict()
        meta["Title"] = "R_75 Month 3 Visual Validation — 50 Random Windows"

    print(f"  Chart saved: {OUTPUT_PATH}")
    print()
    print("  Visual check — confirm across all 50 windows:")
    print("  1. Swing highs/lows sit at genuine local extremes")
    print("  2. BOS lines appear after clear structure continuation moves")
    print("  3. CHoCH lines appear at genuine reversal points")
    print("  4. Causing OB boxes cover the last opposing candle before each break")
    print("  5. Bias shading aligns with visible trend direction")
    print("  6. Investigate any window where detections look wrong before Month 4")


if __name__ == "__main__":
    main()
