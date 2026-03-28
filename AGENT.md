# r75_bot — CODEX MASTER BUILD PROMPT
═══════════════════════════════════════════════════════════════════
CODEX MASTER BUILD PROMPT — r75_bot
Deriv Volatility 75 Index | ICT/SMC Automated Trading System
WSL + Windows VSCode + Existing Repository Edition
═══════════════════════════════════════════════════════════════════

═══════════════════════════════════════════════════════════════════
SECTION 00 — ENVIRONMENT DECLARATION (READ FIRST — ALWAYS)
═══════════════════════════════════════════════════════════════════

You are running inside Windows VSCode with the Codex extension.
The project lives inside WSL (Windows Subsystem for Linux).
All code executes inside a Python virtual environment (venv)
that lives inside WSL — NOT in the Windows Python installation.

  ┌─────────────────────────────────────────────────────────────┐
  │ WHERE YOU ARE     │ Windows VSCode + Codex extension        │
  │ WHERE CODE RUNS   │ WSL (Ubuntu) — Linux subsystem          │
  │ PYTHON ENV        │ venv inside WSL project folder          │
  │ PATH SEPARATOR    │ Linux forward slash /  (not Windows \)  │
  │ FILE ACCESS       │ /mnt/c/... or ~/project/... in WSL      │
  └─────────────────────────────────────────────────────────────┘

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STEP 00-A — LOCATE THE WSL ENVIRONMENT BEFORE ANYTHING ELSE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Run these commands first. Study every line of output carefully.

  # 1. Confirm you are in WSL (not Windows CMD or PowerShell)
  uname -a
  echo $SHELL

  # 2. Find the active Python and pip
  which python3
  which pip
  python3 --version

  # 3. Find the venv — may be named .venv, venv, env, or custom
  find . -name "pyvenv.cfg" 2>/dev/null
  find . -name "activate" -path "*/bin/activate" 2>/dev/null

  # 4. Confirm venv is active (look for (venv) or (.venv) prefix)
  echo $VIRTUAL_ENV
  pip list

  # 5. If venv is NOT active — activate it:
  #    Replace <venv_folder> with actual name found above
  source <venv_folder>/bin/activate
  echo $VIRTUAL_ENV    # must now show the venv path

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STEP 00-B — VERIFY INSTALLED LIBRARIES IN THE VENV
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

DO NOT ASSUME any library is installed just because it appears in
requirements.txt. Codex may not see the venv's site-packages from
the Windows side. Always verify explicitly.

  # Check what is actually installed in the active venv
  pip list

  # Check each critical library individually
  python3 -c "import pandas;           print('pandas OK',        pandas.__version__)"
  python3 -c "import numpy;            print('numpy OK',         numpy.__version__)"
  python3 -c "import websockets;       print('websockets OK',    websockets.__version__)"
  python3 -c "import dotenv;           print('dotenv OK')"
  python3 -c "import pytest;           print('pytest OK',        pytest.__version__)"
  python3 -c "import loguru;           print('loguru OK')"
  python3 -c "import dataclasses_json; print('dataclasses_json OK')"

  # Note any that fail — install them in step 00-C below

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STEP 00-C — INSTALL MISSING LIBRARIES (INSIDE WSL VENV ONLY)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

CRITICAL RULES FOR INSTALLATION:
  - ALWAYS install inside the active venv (check $VIRTUAL_ENV first)
  - NEVER use sudo pip — installs to system Python, not venv
  - NEVER install to Windows Python — not found by WSL
  - Use pip install NOT pip3 install (venv pip is already Python 3)
  - If pip install fails with "externally-managed-environment":
    venv is NOT active — activate it first then retry

  # Install all at once (pip skips already-installed packages)
  pip install \
    pandas>=2.0 \
    numpy>=1.26 \
    websockets>=12.0 \
    python-dotenv>=1.0 \
    pytest>=8.0 \
    pytest-asyncio>=0.23 \
    dataclasses-json>=0.6 \
    loguru>=0.7

  # Verify after install
  pip list | grep -E "pandas|numpy|websockets|dotenv|pytest|loguru"

  # Save state to requirements.txt
  pip freeze > requirements.txt

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STEP 00-D — CONFIRM VSCODE IS USING THE WSL VENV INTERPRETER
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

This is the most common failure point. VSCode on Windows may
default to Windows Python instead of the WSL venv.

  # Find the exact venv Python binary path
  which python3
  python3 -c "import sys; print(sys.executable)"

  # MUST point to:    .../<venv_name>/bin/python3      ← CORRECT
  # Must NOT be:      /mnt/c/Windows/...               ← Windows Python
  # Must NOT be:      /usr/bin/python3                 ← WSL system Python

  IF the path is wrong:
    - In WSL terminal: source <venv>/bin/activate
    - In VSCode: Ctrl+Shift+P → "Python: Select Interpreter"
      → Choose the WSL venv path found above
    - Rerun: python3 -c "import sys; print(sys.executable)"
      Confirm venv path before proceeding.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STEP 00-E — PATH AND FILE ACCESS RULES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

All file paths inside code must be Linux-style (WSL):

  CORRECT  →  /home/user/r75_bot/data/r75_1h.csv
  CORRECT  →  /mnt/c/Users/Edet Nya/Documents/project/r75_bot/data/
  WRONG    →  C:\Users\Edet Nya\Documents\project\r75_bot\data\
  WRONG    →  C:/Users/...   (Windows style — fails in WSL Python)

In all Python files — use os.path for portability:

  import os
  PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
  DATA_DIR     = os.path.join(PROJECT_ROOT, "data")
  LOG_DIR      = os.path.join(PROJECT_ROOT, "logs")
  os.makedirs(LOG_DIR, exist_ok=True)

Confirm the project root:
  pwd        # run in WSL terminal
  ls -la     # list all files including hidden

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STEP 00-F — HOW TO RUN COMMANDS IN THIS ENVIRONMENT
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

All terminal commands run in the WSL terminal — NOT PowerShell.

  # Always check venv is active before running anything
  echo $VIRTUAL_ENV      # must be non-empty

  # Run Python scripts
  python3 main.py
  python3 run_backtest.py
  python3 check_env.py

  # Run tests — always use python3 -m to guarantee venv Python
  python3 -m pytest tests/ -v

  # NEVER run:
  python main.py         # may resolve to Windows Python
  py main.py             # Windows py launcher — wrong
  pip3 install ...       # use pip inside active venv instead

  # If Codex cannot reach WSL directly — write commands to a
  # shell script and instruct the user to run it:
    bash run_setup.sh

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STEP 00-G — COMMON WSL/VENV ERRORS AND FIXES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

ERROR: ModuleNotFoundError: No module named 'pandas'
  CAUSE:  Python running outside venv
  FIX:    source <venv>/bin/activate && python3 -m pytest tests/ -v

ERROR: ModuleNotFoundError: No module named 'pytest_asyncio'
  CAUSE:  pytest-asyncio not installed in venv
  FIX:    pip install pytest-asyncio>=0.23

ERROR: asyncio.run() cannot be called from a running event loop
  CAUSE:  pytest-asyncio version mismatch or missing asyncio_mode
  FIX:    Add to pytest.ini or pyproject.toml:
            [pytest]
            asyncio_mode = auto
          OR add to conftest.py:
            import pytest
            pytest_plugins = ['pytest_asyncio']

ERROR: externally-managed-environment
  CAUSE:  venv not active, installing to system Python
  FIX:    source <venv>/bin/activate first

ERROR: No such file or directory: 'data/r75_1h.csv'
  CAUSE:  Relative path resolving from wrong working directory
  FIX:    Use PROJECT_ROOT-based absolute paths via os.path

ERROR: SyntaxError or import fails on Windows-style path
  CAUSE:  Backslash in hardcoded path string
  FIX:    Use os.path.join() everywhere

ERROR: permission denied on venv/bin/activate
  CAUSE:  venv created on Windows FS mounted in WSL with noexec
  FIX:    Recreate venv inside WSL home directory:
            cd ~
            python3 -m venv r75_venv
            source r75_venv/bin/activate
            cd /mnt/c/Users/Edet\ Nya/Documents/project/r75_bot
            pip install -r requirements.txt

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STEP 00-H — CREATE AND RUN check_env.py FIRST
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Create this file at project root. Run it at the start of every
session before writing or running any other code.

# check_env.py
import sys
import os

print("=" * 55)
print("  R75_BOT ENVIRONMENT CHECK")
print("=" * 55)

print(f"\n[Python]")
print(f"  Executable : {sys.executable}")
print(f"  Version    : {sys.version.split()[0]}")
print(f"  Platform   : {sys.platform}")

venv = os.environ.get("VIRTUAL_ENV", "")
print(f"\n[Virtual Env]")
print(f"  VIRTUAL_ENV: {venv if venv else 'NOT ACTIVE ← FIX THIS'}")
if not venv:
    print("  WARNING: venv is not active.")
    print("  Run: source <venv>/bin/activate")

print(f"\n[Working Directory]")
print(f"  CWD: {os.getcwd()}")

print(f"\n[Required Libraries]")
libs = [
    "pandas", "numpy", "websockets",
    "dotenv", "pytest", "loguru",
    "dataclasses_json"
]
all_ok = True
for lib in libs:
    try:
        mod = __import__(lib)
        ver = getattr(mod, "__version__", "installed")
        print(f"  OK  {lib:<20} {ver}")
    except ImportError:
        print(f"  XX  {lib:<20} MISSING <- pip install required")
        all_ok = False

print(f"\n[Data Files]")
data_dir = os.path.join(os.path.dirname(__file__), "data")
if os.path.isdir(data_dir):
    csvs = [f for f in os.listdir(data_dir) if f.endswith(".csv")]
    if csvs:
        for f in csvs:
            fpath = os.path.join(data_dir, f)
            size  = os.path.getsize(fpath)
            print(f"  OK  {f:<30} {size/1024:.1f} KB")
    else:
        print("  WARNING: No CSV files found in data/")
else:
    print(f"  WARNING: data/ directory not found at {data_dir}")

print(f"\n[.env File]")
env_path = os.path.join(os.path.dirname(__file__), ".env")
if os.path.isfile(env_path):
    print(f"  OK  .env found")
else:
    print(f"  XX  .env NOT found — copy .env.example and fill values")

print("\n" + "=" * 55)
if all_ok:
    print("  ALL CHECKS PASSED — safe to proceed with build")
else:
    print("  ISSUES FOUND — fix above before building")
print("=" * 55)


═══════════════════════════════════════════════════════════════════
SECTION 0 — REPOSITORY AUDIT (CRITICAL — BEFORE ANY CODE)
═══════════════════════════════════════════════════════════════════

This is an EXISTING repository. Before writing a single line of
code you must fully read and understand what already exists.
Follow these steps in strict order.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STEP 0-A — MAP THE ENTIRE REPOSITORY
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  find . -type f -name "*.py"   | sort
  find . -type f -name "*.csv"  | sort
  find . -type f -name "*.json" | sort
  find . -type f -name "*.env*" | sort
  find . -type f -name "requirements*.txt" | sort
  find . -type f \( -name "*.cfg" -o -name "*.ini" -o -name "*.toml" \) | sort
  ls -la

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STEP 0-B — READ EVERY EXISTING PYTHON FILE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

For each .py file found:
  - Read its full contents
  - Identify: class names, function names, imports, constants
  - Note: what it does, what it connects to, what it returns

Pay special attention to any file containing:
  - "deriv", "websocket", "API", "token", "app_id"
  - "connect", "client", "auth", "subscribe"
  - "config", "settings", "constants"
  - "candle", "ohlc", "tick", "bar"

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STEP 0-C — READ ALL CSV FILES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

For each .csv file found, inspect structure and epoch format:

  import pandas as pd
  df = pd.read_csv('<filename>', nrows=10)
  print(df.head(10))
  print(df.dtypes)
  print(df.columns.tolist())
  print("Total rows:", len(pd.read_csv('<filename>')))

Identify for each file:
  - Exact column names (epoch? time? open? high? low? close? volume?)
  - Epoch format: seconds (10 digits) or milliseconds (13 digits)
  - Timeframe from filename or column interval
  - Any missing values, gaps, or anomalies
  - Approximate row count

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STEP 0-D — OUTPUT REPOSITORY AUDIT SUMMARY
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Before writing any code, output this structured report:

  REPOSITORY AUDIT
  ────────────────────────────────────────────────
  Existing .py files    : [list each with its purpose]
  CSV files found       : [list each: name, TF, epoch format, rows]
  Deriv config found    : [filename, credentials/constants present]
  WebSocket client      : [filename, class name, methods available]
  Existing Candle model : [dataclass or dict structure if found]
  Existing venv path    : [path to venv found in step 00-A]
  Conflicts to resolve  : [anything clashing with new modules]
  Reuse decisions       : [KEEP vs REPLACE vs EXTEND per file]

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STEP 0-E — RECONCILE WITH TARGET STRUCTURE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - DO NOT rewrite working Deriv connection code. Wrap or extend it.
  - DO NOT duplicate config values that already exist.
  - DO NOT create a new Candle model if one already exists — extend it.
  - DO import from existing modules rather than rebuilding from scratch.
  - DO flag any existing code that conflicts with new modules.

IF an existing WebSocket client exists:
  Create execution/deriv_client.py as a thin WRAPPER:
    from <existing_module> import <ExistingClient>
    class DerivClient(ExistingClient):
        """Extended with r75_bot order execution methods."""
        async def buy(...): ...
        async def sell(...): ...
        async def get_balance(...): ...

IF existing config.py exists:
  Import it first, then add ONLY missing constants:
    from <existing_config> import *
    # New additions only below:
    EQH_EQL_TOLERANCE = 0.0003
    ...

IF existing Candle/OHLCV model exists:
  Extend rather than replace:
    @dataclass
    class Candle(ExistingCandle):
        timeframe: str = ""

IF .env or credentials file exists:
  Read the variable names (not values).
  Use the SAME names in .env.example.


═══════════════════════════════════════════════════════════════════
SECTION 1 — PROJECT STRUCTURE
═══════════════════════════════════════════════════════════════════

Target structure. Preserve ALL existing files — only add new ones.
If a file already exists, extend it. Never overwrite without reading.

r75_bot/
├── check_env.py                   # Created in Section 00
├── main.py                        # Extend if exists, create if not
├── run_backtest.py                # New — convenience backtest runner
├── config.py                      # Extend existing, never overwrite
├── requirements.txt               # Merge with existing deps
├── .env.example                   # Merge — keep existing var names
├── README.md                      # Append new sections, keep existing
│
├── data/                          # WHERE CSV FILES LIVE (auto-detect)
│   ├── r75_4h.csv                 # (actual filenames may differ)
│   ├── r75_1h.csv
│   ├── r75_15m.csv
│   ├── r75_5m.csv
│   └── r75_1m.csv
│
├── core/
│   ├── __init__.py
│   ├── candle.py                  # Extend existing if found
│   ├── market_data.py             # Extend existing if found
│   ├── timeframe.py               # New
│   ├── data_loader.py             # New — CSV ingestion + epoch transform
│   └── data_aligner.py            # New — multi-TF time alignment
│
├── analysis/
│   ├── __init__.py
│   ├── structure.py               # BOS, CHoCH, HH/HL/LH/LL detection
│   ├── liquidity.py               # BSL, SSL, EQH, EQL pool mapping
│   ├── imbalance.py               # FVG detection and scoring
│   ├── order_blocks.py            # OB detection and mitigation tracking
│   ├── draw_on_liquidity.py       # DOL / ERL / IRL identification
│   ├── sweep_detector.py          # Real-time sweep detection logic
│   └── confluence.py              # Confluence scorer (6-factor system)
│
├── entry/
│   ├── __init__.py
│   ├── model_a.py                 # Pre-sweep limit entry (AT sweep)
│   ├── model_b.py                 # Post-sweep FVG/OB entry (AFTER sweep)
│   └── signal.py                  # TradeSignal dataclass + validation
│
├── risk/
│   ├── __init__.py
│   ├── position_sizer.py          # % risk → lot size calculator
│   ├── stop_loss.py               # SL placement logic per model
│   ├── take_profit.py             # TP1/TP2/TP3 layered target calculator
│   └── trade_manager.py           # Move SL to BE, trail, partial close
│
├── execution/
│   ├── __init__.py
│   ├── deriv_client.py            # Wrapper around existing Deriv client
│   ├── order_executor.py          # Place, modify, cancel orders
│   └── order_tracker.py           # Track open orders and positions
│
├── backtest/
│   ├── __init__.py
│   ├── engine.py                  # Replay CSV data through full pipeline
│   └── report.py                  # Trade results summary
│
├── utils/
│   ├── __init__.py
│   ├── logger.py                  # Structured logging setup
│   ├── math_utils.py              # Fibonacci, pip value, RR calculator
│   └── timer.py                   # Session timer utility
│
└── tests/
    ├── __init__.py
    ├── conftest.py                 # Shared fixtures — loads real CSV data
    ├── fixtures/
    │   └── sample_candles.py       # Synthetic candle builder for tests
    ├── test_data_loader.py
    ├── test_data_aligner.py
    ├── test_structure.py
    ├── test_liquidity.py
    ├── test_imbalance.py
    ├── test_order_blocks.py
    ├── test_sweep_detector.py
    ├── test_confluence.py
    ├── test_model_a.py
    ├── test_model_b.py
    ├── test_position_sizer.py
    ├── test_take_profit.py
    └── test_trade_manager.py


═══════════════════════════════════════════════════════════════════
SECTION 2 — CONFIG (config.py) — EXTEND, DO NOT OVERWRITE
═══════════════════════════════════════════════════════════════════

Read the existing config first. Then append ONLY what is missing.

  # At top of config.py — preserve all existing content, then add:

  import os

  # ── DATA PATHS ──────────────────────────────────────────────────
  PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
  DATA_DIR     = os.path.join(PROJECT_ROOT, "data")
  LOG_DIR      = os.path.join(PROJECT_ROOT, "logs")
  os.makedirs(LOG_DIR, exist_ok=True)

  CSV_TIMEFRAME_MAP = {
      "H4":  ["4h", "4H", "240", "h4"],
      "H1":  ["1h", "1H", "60",  "h1"],
      "M15": ["15m", "15", "m15"],
      "M5":  ["5m",  "5",  "m5"],
      "M1":  ["1m",  "1",  "m1"],
  }

  # ── TIMEFRAMES ───────────────────────────────────────────────────
  HTF           = "H1"
  MTF           = "M15"
  LTF           = "M1"
  CANDLE_HISTORY = 500

  # ── LIQUIDITY DETECTION ──────────────────────────────────────────
  EQH_EQL_TOLERANCE  = 0.0003
  SWEEP_WICK_BUFFER  = 4
  OB_LOOKBACK        = 50

  # ── IMBALANCE ────────────────────────────────────────────────────
  FVG_MIN_SIZE_PIPS  = 2.0

  # ── CONFLUENCE ───────────────────────────────────────────────────
  CONFLUENCE_MIN     = 3

  # ── MODEL B — CHoCH WINDOW ───────────────────────────────────────
  CHOCH_WINDOW_MIN   = 5    # earliest LTF candle after sweep to accept CHoCH
  CHOCH_WINDOW_MAX   = 10   # latest  LTF candle after sweep to accept CHoCH

  # ── RISK ─────────────────────────────────────────────────────────
  MODEL_A_MAX_RISK   = 0.01
  MODEL_B_MAX_RISK   = 0.02
  SL_BUFFER_PIPS_A   = 3
  SL_BUFFER_PIPS_B   = 5
  TP1_CLOSE_PCT      = 0.50   # Close 50% at nearest IRL
  TP2_CLOSE_PCT      = 0.25   # Close 25% at second IRL
  TP3_CLOSE_PCT      = 0.15   # Close 15% at ERL
  TP4_CLOSE_PCT      = 0.10   # Close residual 10% at weekly/monthly pool

  # ── INSTRUMENT ───────────────────────────────────────────────────
  SYMBOL             = "R_75"
  PIP_VALUE          = 0.01
  ACCOUNT_CURRENCY   = "USD"


═══════════════════════════════════════════════════════════════════
SECTION 3 — DATA LAYER: CSV INGESTION + EPOCH TRANSFORMATION
═══════════════════════════════════════════════════════════════════

This is the FOUNDATION. Every analysis module depends on clean
candle data. Build this before all analysis modules.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
core/candle.py — Candle Dataclass
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

If a Candle model already exists in the repo: extend it.
If it does not exist: create it with these fields and properties.

  @dataclass
  class Candle:
      open:       float
      high:       float
      low:        float
      close:      float
      volume:     float
      timestamp:  int       # always milliseconds (epoch_to_ms applied)
      timeframe:  str       # "H4", "H1", "M15", "M5", "M1"

  Properties:
    body_size()      → abs(close - open)
    upper_wick()     → high - max(open, close)
    lower_wick()     → min(open, close) - low
    is_bullish()     → close > open
    is_bearish()     → close < open
    midpoint()       → (high + low) / 2
    body_midpoint()  → (open + close) / 2

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
core/timeframe.py — Timeframe Enum
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  Timeframe enum: M1, M5, M15, H1, H4
  seconds_map: M1=60, M5=300, M15=900, H1=3600, H4=14400
  classmethod from_seconds(s: int) → Timeframe
  classmethod to_label(tf: Timeframe) → str  e.g. "15m", "1H"

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
core/data_loader.py — CSV Ingestion + Epoch Transform
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Implement CSVDataLoader class.

EPOCH DETECTION (auto-detect — never hardcode):

  def detect_epoch_format(epoch_value: int | float) -> str:
    """
    Deriv epoch timestamps are either:
      Seconds      → 10-digit integer  (e.g. 1704067200)
      Milliseconds → 13-digit integer  (e.g. 1704067200000)
    Auto-detect by magnitude.
    """
    if epoch_value > 1e12:
        return "milliseconds"
    return "seconds"

  def epoch_to_datetime(epoch_value, fmt: str) -> datetime:
    if fmt == "milliseconds":
        return datetime.utcfromtimestamp(epoch_value / 1000)
    return datetime.utcfromtimestamp(epoch_value)

  def epoch_to_ms(epoch_value) -> int:
    """Normalise any epoch to milliseconds for internal use."""
    if epoch_value > 1e12:
        return int(epoch_value)
    return int(epoch_value * 1000)

COLUMN NAME NORMALISATION:

  COLUMN_MAP = {
      "epoch":       "timestamp",
      "time":        "timestamp",
      "open_time":   "timestamp",
      "date":        "timestamp",
      "open":        "open",
      "high":        "high",
      "low":         "low",
      "close":       "close",
      "volume":      "volume",
      "vol":         "volume",
      "tick_volume": "volume",
  }

  def normalise_columns(df: pd.DataFrame) -> pd.DataFrame:
    """
    Lowercase all column names. Rename using COLUMN_MAP.
    Raise ValueError if open/high/low/close/timestamp cannot
    be resolved after mapping.
    """

FULL LOAD PIPELINE:

  def load_csv(filepath: str, timeframe: str) -> list[Candle]:
    """
    1.  Read CSV with pandas
    2.  Lowercase + normalise column names via COLUMN_MAP
    3.  Detect epoch format from first non-null timestamp value
    4.  Convert all timestamps → int milliseconds (epoch_to_ms)
    5.  Add human-readable datetime column (UTC) for logging only
    6.  Validate: drop rows where any OHLCV value is NaN or <= 0
    7.  Validate: high >= max(open,close), low <= min(open,close)
        Log and drop rows failing this check
    8.  Sort ascending by timestamp
    9.  Check for duplicate timestamps → keep last
    10. Convert each row → Candle object with timeframe set
    11. Log: filename, row count, date range, epoch format detected
    12. Return list[Candle]
    """

  def load_all(data_dir: str) -> dict[str, list[Candle]]:
    """
    Scan data_dir for .csv files.
    Auto-detect timeframe from filename using CSV_TIMEFRAME_MAP.
    Call load_csv() for each file.
    Return: { "H4": [...], "H1": [...], "M15": [...],
               "M5": [...], "M1": [...] }
    Log summary table of all loaded timeframes and candle counts.
    """

  def print_data_report(candles_by_tf: dict[str, list[Candle]]) -> None:
    """
    Print a structured report:
    ┌──────────┬────────┬────────────────┬────────────────────┐
    │ TF       │ Rows   │ Start (UTC)    │ End (UTC)          │
    ├──────────┼────────┼────────────────┼────────────────────┤
    │ H4       │  548   │ 2024-01-01     │ 2024-03-31         │
    ...
    Also warn if any timeframe has gaps > 2x expected interval.
    """

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
core/data_aligner.py — Multi-Timeframe Time Alignment
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Implement DataAligner:

  def get_htf_candles_at(timestamp_ms: int,
                          htf_candles: list[Candle],
                          lookback: int = 500) -> list[Candle]:
    """
    Return the last `lookback` HTF candles whose
    timestamp <= timestamp_ms.
    Simulates what HTF data would have been visible at that moment.
    """

  def get_candles_window(candles: list[Candle],
                          end_ts_ms: int,
                          lookback: int) -> list[Candle]:
    """
    Generic windowed slice: candles with timestamp <= end_ts_ms,
    return last `lookback` of them.
    """

  def align_all_timeframes(
          timestamp_ms: int,
          candles_by_tf: dict[str, list[Candle]],
          lookbacks: dict[str, int]) -> dict[str, list[Candle]]:
    """
    For each timeframe return the correctly windowed candle list
    as it would appear at timestamp_ms.
    lookbacks: {"H4": 200, "H1": 300, "M15": 500, "M1": 200}
    """

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
core/market_data.py — Live WebSocket Feed (extend existing)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Read the existing market_data or WebSocket file first.
Extend or wrap it to expose:

  async connect()
  async subscribe_candles(timeframe: str)
  get_candles(timeframe: str) → list[Candle]
  async disconnect()

  - Connects to wss://ws.binaryws.com/websockets/v3
  - Subscribes to R_75 candle history on HTF, MTF, LTF
  - Maintains rolling deque of Candle objects per timeframe
    (max length = CANDLE_HISTORY)
  - On each new candle tick: updates deque and emits event
  - Uses python-dotenv to load DERIV_APP_ID and DERIV_API_TOKEN


═══════════════════════════════════════════════════════════════════
SECTION 4 — UTILITIES
═══════════════════════════════════════════════════════════════════

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
utils/logger.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Configure structured logging using loguru:
  - File handler: logs/r75_bot.log (rotating, max 5MB, 3 backups)
  - Console handler: INFO level only
  - Log format: [TIMESTAMP] [LEVEL] [MODULE] message
  - get_logger(name) → Logger

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
utils/math_utils.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  fibonacci_levels(swing_low, swing_high) → dict[str, float]
    Returns: {"0.0": ..., "0.236": ..., "0.382": ...,
              "0.5": ..., "0.618": ..., "0.705": ...,
              "0.786": ..., "1.0": ...}

  ote_zone(swing_low, swing_high) → tuple[float, float]
    Returns (62% level, 79% level) — OTE entry zone.

  calculate_rr(entry, sl, tp) → float
    Returns abs(tp - entry) / abs(entry - sl)

  pips_to_price(pips: float) → float
    Returns pips * PIP_VALUE

  price_to_pips(price_diff: float) → float
    Returns price_diff / PIP_VALUE


═══════════════════════════════════════════════════════════════════
SECTION 5 — MARKET STRUCTURE ANALYSIS
═══════════════════════════════════════════════════════════════════

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
analysis/structure.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Implement StructureAnalyzer:

  detect_swing_highs(candles, lookback=5) → list[SwingPoint]
    Swing high: candle where high > all candles within lookback
    on both sides.

  detect_swing_lows(candles, lookback=5) → list[SwingPoint]
    Mirror of above for lows.

  classify_structure(swing_points) → TrendBias
    BULLISH if HH + HL sequence detected.
    BEARISH if LH + LL sequence detected.
    RANGING if neither for 3+ consecutive swings.

  detect_bos(candles, swing_points) → list[BOS]
    BOS occurs when price closes beyond the last significant
    swing high (bullish BOS) or swing low (bearish BOS).
    Returns list with: price, index, direction, strength.

  detect_choch(candles, swing_points, trend_bias) → list[CHoCH]
    CHoCH is a BOS in the OPPOSITE direction to trend_bias.
    Returns list with: price, index, confirming_candle_index,
    prior_trend.

  Dataclasses:
    SwingPoint: price, index, type (HIGH/LOW), timeframe
    BOS:        level, index, direction, candle_index, strength
    CHoCH:      level, index, direction, candle_index, prior_trend
    TrendBias enum: BULLISH, BEARISH, RANGING

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
analysis/liquidity.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Implement LiquidityMapper:

  map_equal_highs(candles, tolerance=EQH_EQL_TOLERANCE)
      → list[LiquidityPool]
    Group swing highs within tolerance % of each other.
    Pool stronger if 3+ touches. Unswept if price has not
    closed beyond it since forming.

  map_equal_lows(candles, tolerance) → list[LiquidityPool]
    Mirror of above for swing lows.

  map_bsl_pools(candles) → list[LiquidityPool]
    All significant unswept highs above current price.
    Sorted by proximity (nearest first).

  map_ssl_pools(candles) → list[LiquidityPool]
    All significant unswept lows below current price.
    Sorted by proximity.

  is_swept(pool: LiquidityPool, candles) → bool
    Returns True if any candle wick has exceeded pool level.

  mark_swept(pool: LiquidityPool) → LiquidityPool
    Updates pool status to SWEPT with sweep_timestamp.

  LiquidityPool dataclass:
    level (float), type (BSL/SSL), strength (int = touch count),
    formed_index (int), is_swept (bool), sweep_index (int | None),
    timeframe (str)

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
analysis/imbalance.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Implement FVGDetector:

  detect_fvgs(candles) → list[FVG]
    Bullish FVG: candle[i+1].low  > candle[i-1].high
    Bearish FVG: candle[i+1].high < candle[i-1].low
    Only qualify FVGs where gap >= FVG_MIN_SIZE_PIPS.

  is_mitigated(fvg: FVG, candles) → bool
    Mitigated when price trades into the 50% level.

  get_fvg_midpoint(fvg: FVG) → float
    Returns (fvg.top + fvg.bottom) / 2

  get_nearest_fvg(fvgs, price, direction) → FVG | None
    Returns closest unmitigated FVG in the given direction.

  FVG dataclass:
    top (float), bottom (float), midpoint (float),
    direction (BULLISH/BEARISH), candle_index (int),
    is_mitigated (bool), size_pips (float), timeframe (str)

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
analysis/order_blocks.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Implement OrderBlockDetector:

  detect_obs(candles) → list[OrderBlock]
    Bullish OB: last bearish candle before strong bullish
                impulse creating a BOS.
    Bearish OB: last bullish candle before strong bearish
                impulse creating a BOS.

  is_mitigated(ob: OrderBlock, candles) → bool
    Mitigated when price trades into OB 50% level (body mid).

  score_ob(ob: OrderBlock, candles) → float
    Score 0.0–1.0 based on:
      - Size of impulse move after OB
      - Number of unmitigated FVGs in the impulse
      - Whether OB is on a higher timeframe
      - Times price respected OB without closing through

  OrderBlock dataclass:
    top (float), bottom (float), midpoint (float),
    direction (BULLISH/BEARISH), candle_index (int),
    is_mitigated (bool), strength_score (float), timeframe (str)

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
analysis/draw_on_liquidity.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Implement DOLAnalyzer:

  identify_erl(candles, bias: TrendBias) → LiquidityPool | None
    External Range Liquidity = most significant unswept pool
    in direction of trend bias on HTF.
    Bullish: highest unswept BSL above current price.
    Bearish: lowest unswept SSL below current price.

  identify_irl(candles, bias: TrendBias, erl: LiquidityPool)
      → list[LiquidityPool]
    Internal Range Liquidity = all unswept pools between
    current price and the ERL. Sorted nearest first.

  get_draw_direction(htf_candles) → TrendBias
    Uses structure.py to determine HTF trend bias.

  is_price_between(price, pool_a, pool_b) → bool
    Utility: is price between two pool levels?

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
analysis/sweep_detector.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Implement SweepDetector:

  detect_sweep(candle: Candle,
               pool: LiquidityPool) → SweepEvent | None
    Valid sweep:
      - Candle wick exceeds pool level by >= SWEEP_WICK_BUFFER pips
      - Candle BODY closes back on opposite side of pool level
    Returns None if body also closes beyond (structural break,
    not a sweep).

  is_valid_sweep(candle, pool) → bool
    True only if wick exceeds AND body closes back inside.

  detect_sweep_on_bar_close(candles, pools) → list[SweepEvent]
    Check most recent closed candle against all unswept pools.

  classify_sweep_strength(sweep: SweepEvent, candles) → str
    "STRONG"  → large body, closes well away from pool
    "MEDIUM"  → body closes near pool level
    "WEAK"    → small wick, barely exceeded pool

  SweepEvent dataclass:
    pool (LiquidityPool), sweep_candle_index (int),
    sweep_low (float), sweep_high (float),
    wick_size_pips (float), body_close (float),
    strength (str), timestamp (int)

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
analysis/confluence.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Implement ConfluenceScorer:

  score_pool(pool, htf_candles, mtf_candles, ltf_candles,
             fvgs, obs, irl_list, erl) → ConfluenceResult

  The 6 detectors — each returns True/False:

  1. htf_draw_confirmed(pool, erl, htf_bias)
     Pool sits between current price and ERL on HTF.

  2. imbalance_on_other_side(pool, fvgs)
     Unmitigated FVG or OB exists just beyond pool level
     within 10 pips on the far side.

  3. is_inducement(pool, irl_list)
     Pool is the smallest/shallowest in the IRL list.
     A smaller pool already swept before this one.

  4. mss_with_unmitigated_ob(pool, obs, candles)
     Market Structure Shift (MSS) has occurred AND an unmitigated
     OB was left behind on the rejection leg; the retracement then
     runs through the pool on the way back toward that OB.
     True when: (a) a MSS is confirmed on LTF after the swing that
     formed the pool, AND (b) an unmitigated OB exists between the
     MSS point and current price in the direction of the trade.

  5. power_of_three_context(candles)
     Price in consolidation range for >= 10 MTF candles
     before approaching pool (Range = Asia/accumulation phase).

  6. ote_zone_alignment(pool, swing_low, swing_high)
     Pool level falls within 62–79% Fibonacci retracement
     of most recent major swing on MTF.

  ConfluenceResult dataclass:
    score (int 0–6), breakdown (dict[str, bool]),
    pool (LiquidityPool), recommendation (str):
      score >= 5 → "STRONG — Model A full size"
      score == 4 → "GOOD — Model A half size"
      score == 3 → "MINIMUM — Model A quarter size or Model B"
      score <  3 → "SKIP — wait for Model B post-sweep"


═══════════════════════════════════════════════════════════════════
SECTION 6 — ENTRY MODELS
═══════════════════════════════════════════════════════════════════

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
entry/signal.py — TradeSignal Dataclass
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  @dataclass
  class TradeSignal:
    signal_id           : str    # auto UUID
    model               : str    # "A" or "B"
    direction           : str    # "BUY" or "SELL"
    entry_price         : float
    stop_loss           : float
    tp1                 : float
    tp2                 : float
    tp3                 : float
    tp4                 : float   # Weekly/Monthly liquidity pool — residual runner
    risk_pct            : float
    lot_size            : float
    confluence_score    : int
    confluence_breakdown: dict
    pool                : LiquidityPool
    fvg                 : FVG | None
    ob                  : OrderBlock | None
    timestamp           : int
    status              : str    # PENDING | ACTIVE | TP1_HIT |
                                 # TP2_HIT | TP3_HIT | TP4_HIT |
                                 # CANCELLED | STOPPED
    rr_ratio            : float  # (tp4 - entry) / (entry - sl)

  validate() → bool
    Checks: entry != 0, SL != 0, TP1 in correct direction,
    RR >= 2.0, lot_size > 0.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
entry/model_a.py — Pre-Sweep Entry (AT the pool)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Implement ModelAEngine:

  evaluate(pool, confluence_result, htf_candles,
           mtf_candles, account_balance) → TradeSignal | None

  Logic:
    1. Check confluence_result.score >= CONFLUENCE_MIN
       → else return None
    2. Determine direction:
         SSL pool → BUY  (sweep down → reversal up)
         BSL pool → SELL (sweep up  → reversal down)
    3. entry_price = pool.level
    4. SL via stop_loss.compute_sl_model_a(pool, direction)
    5. TP1/TP2/TP3 via take_profit.compute_tp_levels()
    6. Lot size via position_sizer at MODEL_A_MAX_RISK
    7. Build + validate TradeSignal
    8. Return signal or None if validation fails

  Risk parameters:
    Entry   : Limit order AT pool level
    SL      : 2–4 pips beyond pool (SL_BUFFER_PIPS_A)
    Risk    : MODEL_A_MAX_RISK (0.5–1% of balance)
    RR      : Target 5:1 – 15:1

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
entry/model_b.py — Post-Sweep Entry (AFTER confirmation)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Implement ModelBEngine:

  evaluate(sweep_event, ltf_candles, mtf_candles,
           htf_candles, account_balance) → TradeSignal | None

  Logic:
    1. Verify sweep_event.is_valid_sweep = True
    2. On LTF: detect CHoCH after the sweep candle index
       If no CHoCH within CHOCH_WINDOW_MIN–CHOCH_WINDOW_MAX LTF
       candles (default 5–10, configurable) → return None
    3. Find FVG or OB on initial rejection leg
       (candles between sweep and CHoCH)
    4. entry_price = FVG midpoint or OB midpoint
    5. SL via stop_loss.compute_sl_model_b(sweep_event, direction)
    6. TP1/TP2/TP3 via take_profit.compute_tp_levels()
    7. Lot size via position_sizer at MODEL_B_MAX_RISK
    8. Build + validate TradeSignal
    9. Return signal or None

  Risk parameters:
    Entry   : Limit at FVG 50% or OB body
    SL      : 3–5 pips beyond sweep wick (SL_BUFFER_PIPS_B)
    Risk    : MODEL_B_MAX_RISK (1–2% of balance)
    RR      : Target 3:1 – 6:1


═══════════════════════════════════════════════════════════════════
SECTION 7 — RISK MANAGEMENT
═══════════════════════════════════════════════════════════════════

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
risk/position_sizer.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  calculate_lot_size(account_balance, risk_pct,
                     entry, stop_loss) → float
    risk_amount  = account_balance * risk_pct
    pip_distance = abs(entry - stop_loss) / PIP_VALUE
    lot_size     = risk_amount / (pip_distance * pip_value_per_lot)
    Round down to 2 decimal places.
    Minimum lot = 0.01 — raise ValueError if result < 0.01.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
risk/stop_loss.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  compute_sl_model_a(pool, direction) → float
    BUY:  pool.level - (SL_BUFFER_PIPS_A * PIP_VALUE)
    SELL: pool.level + (SL_BUFFER_PIPS_A * PIP_VALUE)

  compute_sl_model_b(sweep_event, direction) → float
    BUY:  sweep_event.sweep_low  - (SL_BUFFER_PIPS_B * PIP_VALUE)
    SELL: sweep_event.sweep_high + (SL_BUFFER_PIPS_B * PIP_VALUE)

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
risk/take_profit.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  compute_tp_levels(entry, direction, irl_list,
                    erl, weekly_monthly_pool=None
                    ) → tuple[float, float, float, float]
    TP1 = nearest IRL pool level in direction of trade
    TP2 = second nearest IRL or 50% between TP1 and TP3
    TP3 = ERL level
    TP4 = Weekly/Monthly liquidity pool level (widest draw);
          if weekly_monthly_pool is None, default to ERL * 1.5
          as an approximation until a higher-TF pool is mapped.
    Validate: all TPs in correct direction from entry.
    Return: (tp1, tp2, tp3, tp4)

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
risk/trade_manager.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Implement TradeManager:

  on_tp1_hit(signal: TradeSignal) → TradeAction
    Close 50% (TP1_CLOSE_PCT).
    Move SL to entry price (Break Even).
    Update status = "TP1_HIT".
    Return TradeAction(close_pct=0.50, new_sl=signal.entry_price)

  on_tp2_hit(signal: TradeSignal, ltf_candles: list[Candle]) → TradeAction
    Close 25% (TP2_CLOSE_PCT).
    Trail SL dynamically to the most recent LTF swing low (for BUY)
    or swing high (for SELL) — NOT a static move to TP1.
    The swing is identified from ltf_candles at the time of the call.
    Update status = "TP2_HIT".
    Return TradeAction(close_pct=0.25, new_sl=<ltf_swing_level>,
                       trail_active=True)

  on_tp3_hit(signal: TradeSignal) → TradeAction
    Close 15% (TP3_CLOSE_PCT).
    Continue trailing SL to most recent LTF swing.
    Update status = "TP3_HIT".
    Return TradeAction(close_pct=0.15, new_sl=None, trail_active=True)

  on_tp4_hit(signal: TradeSignal) → TradeAction
    Close final residual 10% (TP4_CLOSE_PCT).
    Update status = "TP4_HIT".
    Return TradeAction(close_pct=0.10, new_sl=None, trail_active=False)

  check_invalidation(signal, latest_candle) → bool
    Returns True if latest candle CLOSES beyond SL level.
    Wick-only through SL is tolerated — only a close triggers.

  TradeAction dataclass:
    close_pct (float), new_sl (float | None),
    action_type (str), trail_active (bool = False)


═══════════════════════════════════════════════════════════════════
SECTION 8 — EXECUTION LAYER
═══════════════════════════════════════════════════════════════════

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
execution/deriv_client.py — Wrapper around existing client
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Read existing Deriv connection code first. Then wrap it:

  from <existing_module> import <ExistingClient>
  class DerivClient(ExistingClient):

  async connect() → None
    Connect to wss://ws.binaryws.com/websockets/v3?app_id={APP_ID}
    Authorize with API token on connect.

  async send(payload: dict) → dict
    Send JSON, await matching response by req_id.

  async buy(contract_type, amount, duration, symbol) → dict
    contract_type: "CALL" or "PUT"

  async sell(contract_id, price) → dict

  async get_open_contracts() → list[dict]

  async get_balance() → float

  async subscribe_ticks(symbol) → AsyncGenerator

  async disconnect() → None

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
execution/order_executor.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Implement OrderExecutor:

  async execute_signal(signal: TradeSignal,
                        client: DerivClient) → str
    Convert TradeSignal into Deriv buy order.
    Return contract_id on success.
    Log full signal before execution.
    Raise ExecutionError if client returns error.

  async execute_trade_action(action: TradeAction,
                              contract_id: str,
                              client: DerivClient) → None
    Apply partial close or SL modification.

  async cancel_pending(contract_id, client) → None

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
execution/order_tracker.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Implement OrderTracker:
  Maintains dict of {contract_id: TradeSignal}

  add(contract_id, signal) → None
  get(contract_id) → TradeSignal | None
  update_status(contract_id, new_status) → None
  get_all_active() → list[TradeSignal]
  remove(contract_id) → None


═══════════════════════════════════════════════════════════════════
SECTION 9 — BACKTEST ENGINE
═══════════════════════════════════════════════════════════════════

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
backtest/engine.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Implement BacktestEngine:

  def __init__(self, candles_by_tf: dict[str, list[Candle]],
               initial_balance: float = 10000.0)

  def run(self) -> BacktestResult:
    """
    Iterate MTF (M15) candles chronologically as the clock.
    For each M15 candle at timestamp T:

    1. Align all timeframes at T:
         htf = DataAligner.get_htf_candles_at(T, H1_candles, 300)
         mtf = DataAligner.get_candles_window(M15_candles, T, 500)
         ltf = DataAligner.get_candles_window(M1_candles, T, 200)

    2. Run full analysis pipeline:
         bias     = StructureAnalyzer.classify_structure(htf)
         bsl      = LiquidityMapper.map_bsl_pools(mtf)
         ssl      = LiquidityMapper.map_ssl_pools(mtf)
         fvgs     = FVGDetector.detect_fvgs(mtf)
         obs      = OrderBlockDetector.detect_obs(mtf)
         erl      = DOLAnalyzer.identify_erl(htf, bias)
         irls     = DOLAnalyzer.identify_irl(mtf, bias, erl)

    3. Score each pool — Model A signals:
         for pool in bsl + ssl:
             result = ConfluenceScorer.score_pool(...)
             if result.score >= CONFLUENCE_MIN:
                 signal = ModelAEngine.evaluate(...)
                 if signal: track signal

    4. Detect sweeps — Model B signals:
         sweeps = SweepDetector.detect_sweep_on_bar_close(mtf, pools)
         for sweep in sweeps:
             signal = ModelBEngine.evaluate(...)
             if signal: track signal

    5. Manage open trades:
         for trade in open_trades:
             apply TradeManager TP/SL actions vs current candle

    6. Advance to next candle.

    Return BacktestResult with full trade log and stats.
    """

  TradeResult dataclass:
    signal (TradeSignal), entry_ts (int), exit_ts (int),
    entry_price (float), exit_price (float),
    pnl (float), pnl_pct (float), outcome (str),
    model (str), confluence_score (int)

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
backtest/report.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Implement BacktestReport.generate(result: BacktestResult):

  Print and save to logs/backtest_report.txt:

  ╔══════════════════════════════════════════════════════╗
  ║         R_75 ICT/SMC BACKTEST REPORT                 ║
  ╠══════════════════════════════════════════════════════╣
  ║ Period         : <start> → <end>                     ║
  ║ Total Signals  : <n>                                 ║
  ║ Model A        : <n> signals  Win Rate: <x>%         ║
  ║ Model B        : <n> signals  Win Rate: <x>%         ║
  ╠══════════════════════════════════════════════════════╣
  ║ TP1 Hit Rate   : <x>%                                ║
  ║ TP2 Hit Rate   : <x>%                                ║
  ║ TP3 Hit Rate   : <x>%                                ║
  ║ TP4 Hit Rate   : <x>%                                ║
  ║ Stop Hit Rate  : <x>%                                ║
  ╠══════════════════════════════════════════════════════╣
  ║ Total PnL      : $<x>   (<x>%)                       ║
  ║ Max Drawdown   : $<x>   (<x>%)                       ║
  ║ Best Trade     : $<x>   (RR: <x>:1)                  ║
  ║ Worst Trade    : $<x>                                ║
  ║ Avg RR         : <x>:1                               ║
  ╠══════════════════════════════════════════════════════╣
  ║ Confluence 3   : <n> trades   Win: <x>%              ║
  ║ Confluence 4   : <n> trades   Win: <x>%              ║
  ║ Confluence 5+  : <n> trades   Win: <x>%              ║
  ╚══════════════════════════════════════════════════════╝


═══════════════════════════════════════════════════════════════════
SECTION 10 — TESTS
═══════════════════════════════════════════════════════════════════

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
tests/conftest.py
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  import pytest
  from core.data_loader import CSVDataLoader
  from config import DATA_DIR

  pytest_plugins = ['pytest_asyncio']

  # asyncio_mode must be set here or in pytest.ini
  # Add to pytest.ini:
  #   [pytest]
  #   asyncio_mode = auto

  @pytest.fixture(scope="session")
  def real_candles():
      """Load actual CSV files once per test session."""
      loader = CSVDataLoader()
      return loader.load_all(DATA_DIR)

  @pytest.fixture(scope="session")
  def h4_candles(real_candles):  return real_candles["H4"]

  @pytest.fixture(scope="session")
  def h1_candles(real_candles):  return real_candles["H1"]

  @pytest.fixture(scope="session")
  def m15_candles(real_candles): return real_candles["M15"]

  @pytest.fixture(scope="session")
  def m5_candles(real_candles):  return real_candles["M5"]

  @pytest.fixture(scope="session")
  def m1_candles(real_candles):  return real_candles["M1"]

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
tests/fixtures/sample_candles.py — Synthetic Candle Builder
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  make_candle(open, high, low, close, timestamp_ms=None,
              timeframe="M15") → Candle
    timestamp_ms auto-increments if not provided.

  make_bullish_sequence(n=10, start_price=100.0,
                         step=0.5) → list[Candle]
    n ascending bullish candles (HH/HL structure).

  make_bearish_sequence(n=10, start_price=200.0,
                         step=0.5) → list[Candle]
    n descending bearish candles (LH/LL structure).

  make_equal_lows(price=100.0, n=3, gap=5) → list[Candle]
    n swing lows at same price level (SSL pool).

  make_equal_highs(price=200.0, n=3, gap=5) → list[Candle]
    n swing highs at same price level (BSL pool).

  make_fvg_sequence(direction="bullish") → list[Candle]
    Exactly 3 candles with a valid FVG gap.

  make_sweep_candle(pool_level, direction="bullish",
                    wick_pips=6) → Candle
    Wick exceeds pool_level, body closes back inside
    (valid sweep candle).

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
tests/test_data_loader.py — CSV + Epoch Tests (use real CSVs)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  test_load_all_timeframes(real_candles)
    All 5 TF keys present, each list non-empty.

  test_epoch_detection_seconds()
    detect_epoch_format(1704067200) == "seconds"

  test_epoch_detection_milliseconds()
    detect_epoch_format(1704067200000) == "milliseconds"

  test_epoch_to_ms_seconds()
    epoch_to_ms(1704067200) == 1704067200000

  test_epoch_to_ms_milliseconds()
    epoch_to_ms(1704067200000) == 1704067200000

  test_all_timestamps_are_ms(real_candles)
    Every Candle.timestamp > 1e12 across all timeframes.

  test_candles_sorted_ascending(real_candles)
    Timestamps are in ascending order for every TF.

  test_no_negative_prices(real_candles)
    open, high, low, close > 0 for every candle.

  test_high_gte_low(real_candles)
    high >= low for every candle.

  test_candle_count_reasonable(real_candles)
    Minimum rows per TF for 3 months:
      H4: 400, H1: 1500, M15: 6000, M5: 18000, M1: 90000

  test_column_normalisation()
    DataFrame with "epoch" column → normalise_columns
    returns "timestamp" column.

  test_invalid_rows_dropped()
    Row where high < low → dropped by load_csv.

  test_duplicate_timestamps_handled()
    Two rows at same timestamp → only one Candle returned.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Remaining Test Files — Use BOTH real_candles + sample_candles
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

test_structure.py
  - detect_swing_highs returns correct indices
  - classify_structure returns BULLISH on HH/HL sequence
  - detect_bos fires on valid close beyond swing
  - detect_choch fires only on counter-trend BOS

test_liquidity.py
  - map_equal_highs groups within tolerance
  - is_swept True only on wick exceedance
  - BSL pools above price, SSL pools below

test_imbalance.py
  - detect_fvgs catches bullish and bearish gaps
  - Rejects gaps smaller than FVG_MIN_SIZE_PIPS
  - is_mitigated True after price hits 50%

test_order_blocks.py
  - Detects last bearish candle before bullish impulse
  - score_ob higher for larger impulse moves

test_sweep_detector.py
  - Returns SweepEvent on valid wick + close back
  - Returns None when body closes through pool
  - classify_sweep_strength returns STRONG/MEDIUM/WEAK

test_confluence.py
  - Each of 6 detectors returns True/False independently
  - score() correctly counts True detectors
  - Recommendation string matches score thresholds

test_model_a.py
  - Returns None when confluence < CONFLUENCE_MIN
  - Correct direction for SSL pool (BUY)
  - SL below pool for BUY signal
  - TP1 < TP2 < TP3 for BUY

test_model_b.py
  - Returns None when no CHoCH after sweep
  - Entry at FVG midpoint
  - SL beyond sweep wick

test_position_sizer.py
  - Correct lot size for known inputs
  - Raises ValueError for sub-minimum lot

test_take_profit.py
  - TP1 is nearest IRL
  - TP3 equals ERL level
  - TP4 equals weekly/monthly pool level (or fallback approximation)
  - All four TPs in correct direction from entry

test_trade_manager.py
  - on_tp1_hit closes 50%, SL moves to entry (BE)
  - on_tp2_hit closes 25%, new_sl is an LTF swing level (not TP1), trail_active=True
  - on_tp3_hit closes 15%, trail_active=True
  - on_tp4_hit closes 10%, trade fully closed, status = TP4_HIT
  - check_invalidation True on candle CLOSE beyond SL
  - check_invalidation False on wick-only through SL


═══════════════════════════════════════════════════════════════════
SECTION 11 — MAIN ENTRY POINTS
═══════════════════════════════════════════════════════════════════

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
main.py — Live + Backtest Mode Switch
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  import os, asyncio
  from dotenv import load_dotenv
  load_dotenv()

  MODE = os.getenv("BOT_MODE", "live")   # "live" or "backtest"

  if MODE == "backtest":
      from core.data_loader   import CSVDataLoader
      from backtest.engine    import BacktestEngine
      from backtest.report    import BacktestReport
      from config             import DATA_DIR
      loader = CSVDataLoader()
      candles = loader.load_all(DATA_DIR)
      engine  = BacktestEngine(candles)
      result  = engine.run()
      BacktestReport.generate(result)
  else:
      async def run():
        # 1. Initialize DerivClient → connect and authorize
        # 2. Initialize MarketData → fetch HTF, MTF, LTF history
        # 3. Initialize all analyzers
        # 4. Initialize ConfluenceScorer, SweepDetector
        # 5. Initialize ModelAEngine, ModelBEngine
        # 6. Initialize TradeManager, OrderExecutor, OrderTracker

        # On each new MTF candle close:
        #   a. Re-run structure analysis on HTF → bias
        #   b. Map BSL/SSL pools on MTF
        #   c. Score each unswept pool with ConfluenceScorer
        #   d. Model A signals → place limit orders
        #   e. Run SweepDetector on latest MTF candle
        #   f. Model B signals → execute at FVG on CHoCH

        # On each new LTF candle close:
        #   g. For each active signal:
        #        Check TP1/TP2/TP3/TP4 hit → apply TradeManager
        #        Check invalidation → cancel if SL closed through

        # Run forever with reconnection logic.
        # Log every signal, execution, and TP event.
        pass

      asyncio.run(run())

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
run_backtest.py — Convenience Script
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  #!/usr/bin/env python3
  """Run: python3 run_backtest.py"""
  from core.data_loader  import CSVDataLoader
  from backtest.engine   import BacktestEngine
  from backtest.report   import BacktestReport
  from config            import DATA_DIR

  if __name__ == "__main__":
      loader  = CSVDataLoader()
      candles = loader.load_all(DATA_DIR)
      engine  = BacktestEngine(candles, initial_balance=10000.0)
      result  = engine.run()
      BacktestReport.generate(result)


═══════════════════════════════════════════════════════════════════
SECTION 12 — REQUIREMENTS (MERGE WITH EXISTING)
═══════════════════════════════════════════════════════════════════

Read existing requirements.txt first. Add only what is missing.
Never downgrade an existing pinned version.

  pandas>=2.0
  numpy>=1.26
  websockets>=12.0
  python-dotenv>=1.0
  pytest>=8.0
  pytest-asyncio>=0.23
  dataclasses-json>=0.6
  loguru>=0.7

After merging: pip freeze > requirements.txt


═══════════════════════════════════════════════════════════════════
GLOBAL CODING RULES — APPLY IN EVERY FILE
═══════════════════════════════════════════════════════════════════

1.  READ BEFORE WRITE. Never overwrite an existing file without
    reading it fully first.

2.  EXTEND, DON'T DUPLICATE. If a class or function already exists
    that does what you need — import and extend it.

3.  EPOCH RULE. Internally all timestamps are int milliseconds.
    Every Candle.timestamp from data_loader.py is in ms.
    No analysis module ever converts timestamps —
    data_loader handles all transformation upstream.

4.  NO MAGIC NUMBERS. All constants from config.py only.

5.  FULL IMPLEMENTATIONS. No TODOs, no stubs, no bare pass
    statements in production code.

6.  DOCSTRINGS. Every public function: purpose, params,
    returns, edge cases.

7.  LOGGING. Use loguru from utils/logger.py. Never print().

8.  ASYNC. All async functions properly awaited. Never mix
    sync and async without explicit executor delegation.

9.  DEFAULT MUTABLE ARGS.
    def fn(x: list | None = None): items = x or []
    Never def fn(x: list = []).

10. WSL PATHS. All file paths use os.path.join() relative to
    PROJECT_ROOT. Never hardcode Windows backslashes.

11. PYTEST. Always run as: python3 -m pytest tests/ -v
    This guarantees venv Python is used regardless of PATH.

12. ASYNCIO MODE. asyncio_mode = auto in pytest.ini or
    conftest.py so async tests run without per-test decorators.

13. EACH MODULE'S __init__.py exports its primary classes.

14. NO EXTERNAL TRADING LIBRARIES. No ccxt, no ta-lib.
    All analysis implemented from scratch per specs above.

15. SUBPROCESS CALLS (if any) must use:
    subprocess.run(["python3", "script.py"], check=True)
    Never os.system() — resolves to wrong Python.


═══════════════════════════════════════════════════════════════════
STRICT BUILD ORDER — FOLLOW EXACTLY
═══════════════════════════════════════════════════════════════════

  PHASE 00 — ENVIRONMENT
    Run check_env.py (create it first if it doesn't exist).
    Confirm: venv active, all libraries present, CSVs found.
    Fix any issues before proceeding.

  PHASE 0 — REPOSITORY AUDIT
    Run all find/ls commands.
    Read every .py file.
    Inspect every .csv file (columns, epoch format, row count).
    Output the full REPOSITORY AUDIT summary.
    Confirm reconciliation decisions (KEEP / REPLACE / EXTEND).

  PHASE 1 — FOUNDATION
    config.py        (extend — never overwrite)
    requirements.txt (merge — never downgrade)
    .env.example     (merge — keep existing var names)
    utils/logger.py
    utils/math_utils.py
    utils/timer.py

  PHASE 2 — DATA LAYER
    core/candle.py         (extend or create)
    core/timeframe.py      (new)
    core/data_loader.py    (new — epoch transform lives here)
    core/data_aligner.py   (new — multi-TF alignment)
    core/market_data.py    (extend or create)

  PHASE 3 — ANALYSIS
    analysis/structure.py
    analysis/liquidity.py
    analysis/imbalance.py
    analysis/order_blocks.py
    analysis/draw_on_liquidity.py
    analysis/sweep_detector.py
    analysis/confluence.py

  PHASE 4 — ENTRY MODELS
    entry/signal.py
    entry/model_a.py
    entry/model_b.py

  PHASE 5 — RISK
    risk/position_sizer.py
    risk/stop_loss.py
    risk/take_profit.py
    risk/trade_manager.py

  PHASE 6 — EXECUTION
    execution/deriv_client.py    (wrap existing client)
    execution/order_executor.py
    execution/order_tracker.py

  PHASE 7 — BACKTEST
    backtest/engine.py
    backtest/report.py
    run_backtest.py

  PHASE 8 — TESTS
    tests/fixtures/sample_candles.py
    tests/conftest.py
    tests/test_data_loader.py
    tests/test_data_aligner.py
    tests/test_structure.py
    tests/test_liquidity.py
    tests/test_imbalance.py
    tests/test_order_blocks.py
    tests/test_sweep_detector.py
    tests/test_confluence.py
    tests/test_model_a.py
    tests/test_model_b.py
    tests/test_position_sizer.py
    tests/test_take_profit.py
    tests/test_trade_manager.py

  PHASE 9 — MAIN
    main.py    (extend or create with MODE switch)

  PHASE 10 — VERIFY (do not skip)
    python3 check_env.py              # all checks green
    python3 run_backtest.py           # backtest report printed
    python3 -m pytest tests/ -v       # all tests green

    If any test fails: fix the module, re-run tests.
    Build is NOT complete until all 3 commands pass cleanly.

═══════════════════════════════════════════════════════════════════
END OF PROMPT
═══════════════════════════════════════════════════════════════════
```
