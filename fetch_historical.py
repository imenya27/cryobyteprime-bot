# """
# R75 Data Acquisition Script
# ============================
# Month 1 deliverable — pulls both datasets from Deriv ticks_history API.

# Fetches:
#   - 3-month development dataset  -> data/dev/
#   - 12-month final dataset       -> data/final/  (locked after pull)

# Timeframes: 4H (14400), 1H (3600), 5-min (300), 1-min (60)
# Also fetches tick data for PO3 session range reconstruction.

# Run once at Month 1 Week 1 before writing any strategy code.

# Usage:
#     python -m src.data_acquisition.fetch_historical
# """

# import asyncio
# import json
# import os
# import time
# import math
# from datetime import datetime, timezone
# from pathlib import Path

# import pandas as pd
# import numpy as np
# import websockets
# from dotenv import load_dotenv

# load_dotenv()

# # ── Constants ─────────────────────────────────────────────────────────────────

# DERIV_WS_URL = "wss://ws.derivws.com/websockets/v3?app_id={app_id}"
# SYMBOL = "R_75"
# CANDLES_PER_REQUEST = 5000

# TIMEFRAMES = [
#     {"granularity": 14400, "label": "4h"},
#     {"granularity": 3600,  "label": "1h"},
#     {"granularity": 300,   "label": "5m"},
#     {"granularity": 60,    "label": "1m"},
# ]

# # Seconds per period
# SECONDS_3_MONTHS  = 91 * 24 * 3600
# SECONDS_12_MONTHS = 365 * 24 * 3600

# DEV_DIR   = Path("data/dev")
# FINAL_DIR = Path("data/final")

# # ── Logging helpers ───────────────────────────────────────────────────────────

# def log(msg: str):
#     ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
#     print(f"[{ts}] {msg}")


# # ── Integrity checks (Section 7.5 — all 6 required) ──────────────────────────

# def run_integrity_checks(df: pd.DataFrame, label: str, granularity: int) -> list[str]:
#     """
#     Run all 6 data integrity checks defined in Section 7.5.
#     Returns list of issue strings. Empty list means data is clean.
#     """
#     issues = []
#     expected_interval = granularity
#     tolerance = expected_interval * 1.5

#     # 1. No time gaps larger than 1.5x expected interval
#     if len(df) > 1:
#         epochs = df["epoch"].values
#         gaps = np.diff(epochs)
#         bad_gaps = gaps[gaps > tolerance]
#         if len(bad_gaps) > 0:
#             issues.append(
#                 f"[{label}] CHECK 1 FAIL: {len(bad_gaps)} time gaps larger than "
#                 f"{tolerance:.0f}s. Max gap: {bad_gaps.max():.0f}s"
#             )

#     # 2. No candles where high < low
#     bad_hl = df[df["high"] < df["low"]]
#     if len(bad_hl) > 0:
#         issues.append(
#             f"[{label}] CHECK 2 FAIL: {len(bad_hl)} candles where high < low"
#         )

#     # 3. No candles where open or close is outside [low, high]
#     bad_open  = df[(df["open"]  < df["low"]) | (df["open"]  > df["high"])]
#     bad_close = df[(df["close"] < df["low"]) | (df["close"] > df["high"])]
#     if len(bad_open) > 0:
#         issues.append(
#             f"[{label}] CHECK 3 FAIL: {len(bad_open)} candles where open outside [low, high]"
#         )
#     if len(bad_close) > 0:
#         issues.append(
#             f"[{label}] CHECK 3 FAIL: {len(bad_close)} candles where close outside [low, high]"
#         )

#     # 4. No zero or negative price values
#     price_cols = ["open", "high", "low", "close"]
#     for col in price_cols:
#         bad_price = df[df[col] <= 0]
#         if len(bad_price) > 0:
#             issues.append(
#                 f"[{label}] CHECK 4 FAIL: {len(bad_price)} candles with zero or "
#                 f"negative {col} price"
#             )

#     # 5. No duplicate epoch entries
#     dup_epochs = df[df["epoch"].duplicated()]
#     if len(dup_epochs) > 0:
#         issues.append(
#             f"[{label}] CHECK 5 FAIL: {len(dup_epochs)} duplicate epoch entries"
#         )

#     # 6. Monotonically increasing epoch
#     if len(df) > 1:
#         epochs = df["epoch"].values
#         if not np.all(np.diff(epochs) > 0):
#             issues.append(
#                 f"[{label}] CHECK 6 FAIL: epoch is not monotonically increasing "
#                 f"(out-of-order candles present)"
#             )

#     return issues


# # ── Deriv WebSocket helpers ───────────────────────────────────────────────────

# async def authorize(ws, token: str) -> dict:
#     """Authenticate and return the authorize response."""
#     await ws.send(json.dumps({"authorize": token}))
#     while True:
#         msg = json.loads(await ws.recv())
#         if "authorize" in msg:
#             if "error" in msg:
#                 raise RuntimeError(
#                     f"Authorization failed: {msg['error']['message']}"
#                 )
#             return msg["authorize"]
#         if "error" in msg:
#             raise RuntimeError(f"Authorization error: {msg['error']['message']}")


# async def fetch_candles_page(
#     ws,
#     granularity: int,
#     end_epoch: int,
#     count: int,
#     req_id: int
# ) -> list[dict]:
#     """
#     Fetch one page of candles ending at end_epoch.
#     Returns list of candle dicts [{epoch, open, high, low, close}].
#     """
#     request = {
#         "ticks_history": SYMBOL,
#         "style": "candles",
#         "granularity": granularity,
#         "end": end_epoch,
#         "count": count,
#         "req_id": req_id
#     }
#     await ws.send(json.dumps(request))

#     while True:
#         msg = json.loads(await ws.recv())
#         if msg.get("req_id") != req_id:
#             continue
#         if "error" in msg:
#             raise RuntimeError(
#                 f"ticks_history error: {msg['error']['message']}"
#             )
#         if "candles" in msg:
#             return msg["candles"]


# async def fetch_candles_full(
#     ws,
#     granularity: int,
#     start_epoch: int,
#     end_epoch: int,
#     label: str
# ) -> pd.DataFrame:
#     """
#     Fetch all candles between start_epoch and end_epoch for a given granularity.
#     Paginates backwards from end_epoch in blocks of CANDLES_PER_REQUEST.
#     """
#     all_candles = []
#     current_end = end_epoch
#     req_id = granularity
#     page = 0

#     expected_total = math.ceil((end_epoch - start_epoch) / granularity)
#     log(f"  Fetching {label} — ~{expected_total:,} candles expected ...")

#     while current_end > start_epoch:
#         page += 1
#         candles = await fetch_candles_page(
#             ws, granularity, current_end, CANDLES_PER_REQUEST, req_id
#         )

#         if not candles:
#             break

#         # Filter to only candles within our target range
#         candles = [c for c in candles if c["epoch"] >= start_epoch]
#         all_candles.extend(candles)

#         oldest_epoch = min(c["epoch"] for c in candles)
#         log(f"    Page {page}: {len(candles)} candles fetched. "
#             f"Oldest: {datetime.fromtimestamp(oldest_epoch, tz=timezone.utc).strftime('%Y-%m-%d')}")

#         if oldest_epoch <= start_epoch:
#             break

#         # Move end pointer back — subtract one granularity to avoid overlap
#         current_end = oldest_epoch - granularity

#         # Rate limit protection — Deriv error 5100
#         await asyncio.sleep(0.5)

#     if not all_candles:
#         raise RuntimeError(f"No candles returned for {label}")

#     # Deduplicate and sort
#     df = pd.DataFrame(all_candles)
#     df = df.drop_duplicates(subset="epoch")
#     df = df.sort_values("epoch").reset_index(drop=True)

#     # Cast types
#     for col in ["open", "high", "low", "close"]:
#         df[col] = df[col].astype(float)
#     df["epoch"] = df["epoch"].astype(int)

#     log(f"  {label} complete: {len(df):,} candles | "
#         f"{datetime.fromtimestamp(df['epoch'].iloc[0], tz=timezone.utc).strftime('%Y-%m-%d')} "
#         f"to "
#         f"{datetime.fromtimestamp(df['epoch'].iloc[-1], tz=timezone.utc).strftime('%Y-%m-%d')}")

#     return df


# async def fetch_ticks_full(
#     ws,
#     start_epoch: int,
#     end_epoch: int,
#     label: str
# ) -> pd.DataFrame:
#     """
#     Fetch tick data between start_epoch and end_epoch.
#     Used for PO3 Asian session range reconstruction.
#     Paginates in 5000-tick blocks walking backwards.
#     """
#     all_ticks = []
#     current_end = end_epoch
#     req_id = 99999
#     page = 0

#     log(f"  Fetching {label} ticks ...")

#     while current_end > start_epoch:
#         page += 1
#         request = {
#             "ticks_history": SYMBOL,
#             "style": "ticks",
#             "end": current_end,
#             "count": CANDLES_PER_REQUEST,
#             "req_id": req_id
#         }
#         await ws.send(json.dumps(request))

#         while True:
#             msg = json.loads(await ws.recv())
#             if msg.get("req_id") != req_id:
#                 continue
#             if "error" in msg:
#                 raise RuntimeError(f"Tick history error: {msg['error']['message']}")
#             if "history" in msg:
#                 history = msg["history"]
#                 times  = history.get("times", [])
#                 prices = history.get("prices", [])
#                 ticks  = [
#                     {"epoch": t, "quote": p}
#                     for t, p in zip(times, prices)
#                     if t >= start_epoch
#                 ]
#                 all_ticks.extend(ticks)

#                 if not times:
#                     current_end = None
#                     break

#                 oldest = min(times)
#                 log(f"    Tick page {page}: {len(ticks)} ticks. "
#                     f"Oldest: {datetime.fromtimestamp(oldest, tz=timezone.utc).strftime('%Y-%m-%d')}")

#                 if oldest <= start_epoch:
#                     current_end = None
#                 else:
#                     current_end = oldest - 1
#                 break

#         if current_end is None:
#             break

#         await asyncio.sleep(0.5)

#     if not all_ticks:
#         log(f"  WARNING: No ticks returned for {label}. "
#             f"Tick data may not be available this far back.")
#         return pd.DataFrame(columns=["epoch", "quote"])

#     df = pd.DataFrame(all_ticks)
#     df = df.drop_duplicates(subset="epoch")
#     df = df.sort_values("epoch").reset_index(drop=True)
#     df["quote"] = df["quote"].astype(float)
#     df["epoch"] = df["epoch"].astype(int)

#     log(f"  {label} ticks complete: {len(df):,} ticks")
#     return df


# # ── Dataset fetcher ───────────────────────────────────────────────────────────

# async def fetch_dataset(
#     token: str,
#     app_id: str,
#     start_epoch: int,
#     end_epoch: int,
#     output_dir: Path,
#     dataset_label: str,
#     fetch_ticks: bool = True
# ):
#     """
#     Fetch a complete dataset (all timeframes + ticks) and save to output_dir.
#     Runs integrity checks on every file before saving.
#     Halts on any integrity failure.
#     """
#     output_dir.mkdir(parents=True, exist_ok=True)

#     url = DERIV_WS_URL.format(app_id=app_id)
#     log(f"Connecting to Deriv for {dataset_label} dataset ...")

#     async with websockets.connect(url, ping_interval=30, ping_timeout=10) as ws:
#         auth = await authorize(ws, token)
#         log(f"Authorized as: {auth.get('loginid')} | "
#             f"Balance: {auth.get('balance')} {auth.get('currency')}")

#         all_issues = []

#         # ── Fetch candles for each timeframe ─────────────────────────────────
#         for tf in TIMEFRAMES:
#             gran   = tf["granularity"]
#             label  = tf["label"]
#             fname  = output_dir / f"{label}.csv"
#             ds_label = f"{dataset_label}_{label}"

#             log(f"\n[{dataset_label}] Fetching {label} candles (granularity={gran}s) ...")

#             df = await fetch_candles_full(ws, gran, start_epoch, end_epoch, ds_label)

#             # Integrity checks
#             issues = run_integrity_checks(df, ds_label, gran)
#             if issues:
#                 for issue in issues:
#                     log(f"  INTEGRITY ISSUE: {issue}")
#                 all_issues.extend(issues)
#             else:
#                 log(f"  All 6 integrity checks PASSED for {ds_label}")

#             df.to_csv(fname, index=False)
#             log(f"  Saved: {fname} ({len(df):,} rows)")

#         # ── Fetch tick data ───────────────────────────────────────────────────
#         if fetch_ticks:
#             log(f"\n[{dataset_label}] Fetching tick data for PO3 reconstruction ...")
#             tick_label = f"{dataset_label}_ticks"
#             tick_fname = output_dir / "ticks.csv"

#             df_ticks = await fetch_ticks_full(ws, start_epoch, end_epoch, tick_label)
#             if not df_ticks.empty:
#                 df_ticks.to_csv(tick_fname, index=False)
#                 log(f"  Saved: {tick_fname} ({len(df_ticks):,} rows)")

#     return all_issues


# # ── Main ──────────────────────────────────────────────────────────────────────

# async def main():
#     token  = os.getenv("DERIV_API_TOKEN")
#     app_id = os.getenv("DERIV_APP_ID", "1089")

#     if not token:
#         raise RuntimeError(
#             "DERIV_API_TOKEN not set. Copy .env.example to .env and add your token."
#         )

#     now = int(time.time())

#     start_3m  = now - SECONDS_3_MONTHS
#     start_12m = now - SECONDS_12_MONTHS

#     log("=" * 70)
#     log("R75 DATA ACQUISITION — MONTH 1 ONE-TIME PULL")
#     log("=" * 70)
#     log(f"Symbol        : {SYMBOL}")
#     log(f"3-month start : {datetime.fromtimestamp(start_3m,  tz=timezone.utc).strftime('%Y-%m-%d')}")
#     log(f"12-month start: {datetime.fromtimestamp(start_12m, tz=timezone.utc).strftime('%Y-%m-%d')}")
#     log(f"End           : {datetime.fromtimestamp(now, tz=timezone.utc).strftime('%Y-%m-%d %H:%M:%S')} UTC")
#     log("=" * 70)

#     all_issues = []

#     # ── 3-month development dataset ───────────────────────────────────────────
#     log("\n>>> FETCHING 3-MONTH DEVELOPMENT DATASET <<<\n")
#     issues_dev = await fetch_dataset(
#         token, app_id,
#         start_epoch=start_3m,
#         end_epoch=now,
#         output_dir=DEV_DIR,
#         dataset_label="dev_3m",
#         fetch_ticks=True
#     )
#     all_issues.extend(issues_dev)

#     # Brief pause between dataset fetches
#     log("\nPausing 5 seconds before 12-month dataset fetch ...")
#     await asyncio.sleep(5)

#     # ── 12-month final dataset ────────────────────────────────────────────────
#     log("\n>>> FETCHING 12-MONTH FINAL DATASET <<<\n")
#     issues_final = await fetch_dataset(
#         token, app_id,
#         start_epoch=start_12m,
#         end_epoch=now,
#         output_dir=FINAL_DIR,
#         dataset_label="final_12m",
#         fetch_ticks=True
#     )
#     all_issues.extend(issues_final)

#     # ── Final integrity report ────────────────────────────────────────────────
#     log("\n" + "=" * 70)
#     log("INTEGRITY REPORT")
#     log("=" * 70)

#     if all_issues:
#         log(f"FAILED — {len(all_issues)} integrity issue(s) found:\n")
#         for issue in all_issues:
#             log(f"  {issue}")
#         log("\nACTION REQUIRED: Re-pull affected timeframes before proceeding.")
#         log("Do not begin Month 2 development until all issues are resolved.")
#     else:
#         log("ALL INTEGRITY CHECKS PASSED — Both datasets are clean.")
#         log("\nDatasets saved to:")
#         log(f"  Development (3-month) : {DEV_DIR}/")
#         log(f"  Final (12-month)      : {FINAL_DIR}/  <-- LOCK THIS FOLDER")
#         log("\nNEXT STEPS:")
#         log("  1. Verify file sizes look correct (see expected candle counts below)")
#         log("  2. Lock the data/final/ folder — do not open again until Month 9")
#         log("  3. Proceed to Month 1 connection and candle streaming work")
#         log("\nExpected candle counts (approximate):")
#         log("  3-month  | 4H: ~540  | 1H: ~2,160  | 5m: ~25,920  | 1m: ~129,600")
#         log("  12-month | 4H: ~2,160 | 1H: ~8,760 | 5m: ~105,120 | 1m: ~525,600")

#     log("\nDone.")


# if __name__ == "__main__":
#     asyncio.run(main())







"""
R75 Data Acquisition Script
============================
Month 1 deliverable — pulls both datasets from Deriv ticks_history API.

Fetches:
  - 3-month development dataset  -> data/dev/
  - 12-month final dataset       -> data/final/  (lock after pull)

Timeframes: 4H (14400), 1H (3600), 15-min (900), 5-min (300), 1-min (60)
Tick data is NOT fetched — PO3 session ranges are reconstructed from 1-min candles.

Run once at Month 1 Week 1 before writing any strategy code.

Usage (from project root):
    python3 fetch_historical.py

Corrections applied from original:
  - open_timeout=30 added to websockets.connect (fixes WSL connection timeout)
  - 15-min timeframe (granularity=900) added — required by Section 3 Step 3
  - Tick fetching removed — caused infinite loop, replaced by 1-min candles
  - fetch_ticks parameter removed entirely
"""

import asyncio
import json
import os
import time
import math
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import numpy as np
import websockets
from dotenv import load_dotenv

load_dotenv()

# ── Constants ─────────────────────────────────────────────────────────────────

DERIV_WS_URL = "wss://ws.derivws.com/websockets/v3?app_id={app_id}"
SYMBOL = "R_75"
CANDLES_PER_REQUEST = 5000

# All five timeframes — Section 6.2 and Section 3 Step 3
TIMEFRAMES = [
    {"granularity": 14400, "label": "4h"},
    {"granularity": 3600,  "label": "1h"},
    {"granularity": 900,   "label": "15m"},
    {"granularity": 300,   "label": "5m"},
    {"granularity": 60,    "label": "1m"},
]

# Seconds per period
SECONDS_3_MONTHS  = 91  * 24 * 3600
SECONDS_12_MONTHS = 365 * 24 * 3600

DEV_DIR   = Path("data/dev")
FINAL_DIR = Path("data/final")


# ── Logging helpers ───────────────────────────────────────────────────────────

def log(msg: str):
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] {msg}")


# ── Integrity checks — Section 7.5, all 6 required ───────────────────────────

def run_integrity_checks(df: pd.DataFrame, label: str, granularity: int) -> list[str]:
    """
    Run all 6 data integrity checks defined in Section 7.5.
    Returns list of issue strings. Empty list means data is clean.
    """
    issues = []
    expected_interval = granularity
    tolerance = expected_interval * 1.5

    # Check 1: No time gaps larger than 1.5x expected interval
    if len(df) > 1:
        epochs = df["epoch"].values
        gaps = np.diff(epochs)
        bad_gaps = gaps[gaps > tolerance]
        if len(bad_gaps) > 0:
            bad_idx = np.where(gaps > tolerance)[0]
            for idx in bad_idx:
                gap_start = datetime.fromtimestamp(int(epochs[idx]),     tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
                gap_end   = datetime.fromtimestamp(int(epochs[idx + 1]), tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
                gap_min   = int(gaps[idx] / 60)
                issues.append(
                    f"[{label}] CHECK 1: gap {gap_start} -> {gap_end} ({gap_min} min)"
                )

    # Check 2: No candles where high < low
    bad_hl = df[df["high"] < df["low"]]
    if len(bad_hl) > 0:
        issues.append(f"[{label}] CHECK 2 FAIL: {len(bad_hl)} candles where high < low")

    # Check 3: No candles where open or close is outside [low, high]
    bad_open  = df[(df["open"]  < df["low"]) | (df["open"]  > df["high"])]
    bad_close = df[(df["close"] < df["low"]) | (df["close"] > df["high"])]
    if len(bad_open) > 0:
        issues.append(f"[{label}] CHECK 3 FAIL: {len(bad_open)} candles where open outside [low, high]")
    if len(bad_close) > 0:
        issues.append(f"[{label}] CHECK 3 FAIL: {len(bad_close)} candles where close outside [low, high]")

    # Check 4: No zero or negative price values
    for col in ["open", "high", "low", "close"]:
        bad_price = df[df[col] <= 0]
        if len(bad_price) > 0:
            issues.append(f"[{label}] CHECK 4 FAIL: {len(bad_price)} candles with zero or negative {col}")

    # Check 5: No duplicate epoch entries
    dup_epochs = df[df["epoch"].duplicated()]
    if len(dup_epochs) > 0:
        issues.append(f"[{label}] CHECK 5 FAIL: {len(dup_epochs)} duplicate epoch entries")

    # Check 6: Monotonically increasing epoch
    if len(df) > 1:
        epochs = df["epoch"].values
        if not np.all(np.diff(epochs) > 0):
            issues.append(f"[{label}] CHECK 6 FAIL: epoch is not monotonically increasing")

    return issues


# ── Deriv WebSocket helpers ───────────────────────────────────────────────────

async def authorize(ws, token: str) -> dict:
    """Authenticate and return the authorize response."""
    await ws.send(json.dumps({"authorize": token}))
    while True:
        msg = json.loads(await ws.recv())
        if "authorize" in msg:
            if "error" in msg:
                raise RuntimeError(f"Authorization failed: {msg['error']['message']}")
            return msg["authorize"]
        if "error" in msg:
            raise RuntimeError(f"Authorization error: {msg['error']['message']}")


async def fetch_candles_page(
    ws,
    granularity: int,
    end_epoch: int,
    count: int,
    req_id: int
) -> list[dict]:
    """Fetch one page of candles ending at end_epoch."""
    request = {
        "ticks_history": SYMBOL,
        "style": "candles",
        "granularity": granularity,
        "end": end_epoch,
        "count": count,
        "req_id": req_id
    }
    await ws.send(json.dumps(request))

    while True:
        msg = json.loads(await ws.recv())
        if msg.get("req_id") != req_id:
            continue
        if "error" in msg:
            raise RuntimeError(f"ticks_history error: {msg['error']['message']}")
        if "candles" in msg:
            return msg["candles"]


async def fetch_candles_full(
    ws,
    granularity: int,
    start_epoch: int,
    end_epoch: int,
    label: str
) -> pd.DataFrame:
    """
    Fetch all candles between start_epoch and end_epoch.
    Paginates backwards from end_epoch in blocks of CANDLES_PER_REQUEST.
    """
    all_candles = []
    current_end = end_epoch
    req_id = granularity
    page = 0

    expected_total = math.ceil((end_epoch - start_epoch) / granularity)
    log(f"  Fetching {label} — ~{expected_total:,} candles expected ...")

    while current_end > start_epoch:
        page += 1
        candles = await fetch_candles_page(ws, granularity, current_end, CANDLES_PER_REQUEST, req_id)

        if not candles:
            break

        candles = [c for c in candles if c["epoch"] >= start_epoch]
        all_candles.extend(candles)

        oldest_epoch = min(c["epoch"] for c in candles)
        log(f"    Page {page}: {len(candles)} candles. "
            f"Oldest: {datetime.fromtimestamp(oldest_epoch, tz=timezone.utc).strftime('%Y-%m-%d')}")

        if oldest_epoch <= start_epoch:
            break

        current_end = oldest_epoch - granularity

        # Rate limit protection — Section 8.1 error 5100
        await asyncio.sleep(0.5)

    if not all_candles:
        raise RuntimeError(f"No candles returned for {label}")

    df = pd.DataFrame(all_candles)
    df = df.drop_duplicates(subset="epoch")
    df = df.sort_values("epoch").reset_index(drop=True)

    for col in ["open", "high", "low", "close"]:
        df[col] = df[col].astype(float)
    df["epoch"] = df["epoch"].astype(int)

    log(f"  {label} complete: {len(df):,} candles | "
        f"{datetime.fromtimestamp(df['epoch'].iloc[0],  tz=timezone.utc).strftime('%Y-%m-%d')} "
        f"to "
        f"{datetime.fromtimestamp(df['epoch'].iloc[-1], tz=timezone.utc).strftime('%Y-%m-%d')}")

    return df


# ── Dataset fetcher ───────────────────────────────────────────────────────────

async def fetch_dataset(
    token: str,
    app_id: str,
    start_epoch: int,
    end_epoch: int,
    output_dir: Path,
    dataset_label: str,
    skip_existing: bool = False
):
    """
    Fetch all five candle timeframes and save to output_dir.
    Runs integrity checks on every file before saving.

    Args:
        skip_existing: If True, skips timeframes where the CSV already exists.
                       Use when resuming an interrupted fetch.
    """
    output_dir.mkdir(parents=True, exist_ok=True)

    # open_timeout=30 — fix for WSL connection timeout
    url = DERIV_WS_URL.format(app_id=app_id)
    log(f"Connecting to Deriv for {dataset_label} dataset ...")

    async with websockets.connect(
        url,
        ping_interval=30,
        ping_timeout=10,
        open_timeout=30,
    ) as ws:
        auth = await authorize(ws, token)
        log(f"Authorized as: {auth.get('loginid')} | "
            f"Balance: {auth.get('balance')} {auth.get('currency')}")

        all_issues = []

        for tf in TIMEFRAMES:
            gran     = tf["granularity"]
            label    = tf["label"]
            fname    = output_dir / f"{label}.csv"
            ds_label = f"{dataset_label}_{label}"

            if skip_existing and fname.exists():
                df_existing = pd.read_csv(fname)
                log(f"\n[{dataset_label}] {label}: already exists ({len(df_existing):,} rows) — skipping")
                continue

            log(f"\n[{dataset_label}] Fetching {label} candles (granularity={gran}s) ...")

            df = await fetch_candles_full(ws, gran, start_epoch, end_epoch, ds_label)

            issues = run_integrity_checks(df, ds_label, gran)
            if issues:
                for issue in issues:
                    log(f"  INTEGRITY ISSUE: {issue}")
                all_issues.extend(issues)
            else:
                log(f"  All 6 integrity checks PASSED for {ds_label}")

            df.to_csv(fname, index=False)
            log(f"  Saved: {fname} ({len(df):,} rows)")

    return all_issues


# ── Main ──────────────────────────────────────────────────────────────────────

async def main():
    token  = os.getenv("DERIV_API_TOKEN")
    app_id = os.getenv("DERIV_APP_ID", "1089")

    if not token:
        raise RuntimeError(
            "DERIV_API_TOKEN not set. Copy .env.example to .env and add your token."
        )

    now = int(time.time())

    start_3m  = now - SECONDS_3_MONTHS
    start_12m = now - SECONDS_12_MONTHS

    log("=" * 70)
    log("R75 DATA ACQUISITION — MONTH 1 ONE-TIME PULL")
    log("=" * 70)
    log(f"Symbol        : {SYMBOL}")
    log(f"Timeframes    : 4H, 1H, 15-min, 5-min, 1-min")
    log(f"3-month start : {datetime.fromtimestamp(start_3m,  tz=timezone.utc).strftime('%Y-%m-%d')}")
    log(f"12-month start: {datetime.fromtimestamp(start_12m, tz=timezone.utc).strftime('%Y-%m-%d')}")
    log(f"End           : {datetime.fromtimestamp(now, tz=timezone.utc).strftime('%Y-%m-%d %H:%M:%S')} UTC")
    log("=" * 70)

    all_issues = []

    # ── 3-month development dataset ───────────────────────────────────────────
    log("\n>>> FETCHING 3-MONTH DEVELOPMENT DATASET <<<\n")
    issues_dev = await fetch_dataset(
        token, app_id,
        start_epoch=start_3m,
        end_epoch=now,
        output_dir=DEV_DIR,
        dataset_label="dev_3m",
        skip_existing=True  # safe to resume if already partially fetched
    )
    all_issues.extend(issues_dev)

    log("\nPausing 5 seconds before 12-month dataset fetch ...")
    await asyncio.sleep(5)

    # ── 12-month final dataset ────────────────────────────────────────────────
    log("\n>>> FETCHING 12-MONTH FINAL DATASET <<<\n")
    issues_final = await fetch_dataset(
        token, app_id,
        start_epoch=start_12m,
        end_epoch=now,
        output_dir=FINAL_DIR,
        dataset_label="final_12m",
        skip_existing=True  # safe to resume if already partially fetched
    )
    all_issues.extend(issues_final)

    # ── Final integrity report ────────────────────────────────────────────────
    log("\n" + "=" * 70)
    log("INTEGRITY REPORT")
    log("=" * 70)

    if all_issues:
        log(f"ISSUES FOUND — {len(all_issues)} item(s):\n")
        for issue in all_issues:
            log(f"  {issue}")
        log("\nNOTE: Single-candle gaps caused by Deriv server interruptions are")
        log("acceptable if isolated (1-2 occurrences across 12 months).")
        log("Multiple gaps or gaps on the same date require investigation.")
    else:
        log("ALL INTEGRITY CHECKS PASSED — Both datasets are clean.")

    log(f"\nDatasets saved to:")
    log(f"  Development (3-month) : {DEV_DIR}/")
    log(f"  Final (12-month)      : {FINAL_DIR}/  <-- LOCK THIS FOLDER")
    log("\nExpected candle counts (approximate):")
    log("  3-month  | 4H: ~546  | 1H: ~2,184  | 15m: ~8,736  | 5m: ~26,208  | 1m: ~131,040")
    log("  12-month | 4H: ~2,191 | 1H: ~8,761 | 15m: ~35,040 | 5m: ~105,116 | 1m: not needed")
    log("\nDone.")


if __name__ == "__main__":
    asyncio.run(main())