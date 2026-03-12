"""
Project path: main.py

R75 Automated Trading System — Main Entry Point
=================================================
Month 2 deliverable: data integrity validation integrated into bootstrap,
reconnection with candle handler reset and re-bootstrap.

Startup sequence (Section 9.1 — Month 2 scope):
  1. Load and validate configuration
  2. Configure structured logging
  3. Initialise candle handler and PO3 session calculator
  4. Connect to Deriv WebSocket
  5. Authorize and validate account type
  6. Subscribe to all streams — triggers historical batch delivery
  7. Validate data integrity on each historical batch (Section 7.4)
     Halt if any critical issue is found
  8. Enter receive loop — log all events
  On reconnect: reset candle handler, re-bootstrap, re-validate integrity

Logging architecture (Section 5.6):
  structlog is bridged through Python stdlib logging so two handlers
  run simultaneously:
    - FileHandler  -> logs/structured/bot.log  (JSON, one event per line)
    - StreamHandler -> stdout                   (ConsoleRenderer, human-readable)

  The JSON file is the permanent record used for trade review and debugging.
  The console output is for live monitoring only.

Usage:
    source venv/bin/activate
    python3 main.py
"""

import asyncio
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml
import structlog
from dotenv import load_dotenv

from src.connection.deriv_client   import DerivClient
from src.connection.candle_handler import CandleHandler, GRAN_TO_LABEL
from src.connection.po3_session    import PO3SessionCalculator
from src.data.integrity            import validate_candle_data, has_critical_issues, format_issues

# ── Load environment ──────────────────────────────────────────────────────────
load_dotenv()


# ── Configure logging — file + console (Section 5.6) ─────────────────────────

def configure_logging():
    """
    Configure structlog to write simultaneously to:
      - logs/structured/bot_<date>.log  : JSON format, permanent record
      - stdout                          : JSON on Railway, ConsoleRenderer locally

    Log level is INFO throughout. DEBUG events are suppressed — they produce
    thousands of lines per hour from websockets and asyncio internals and add
    no operational value in production.

    Third-party library loggers are capped at WARNING so their internal
    debug/info traffic does not appear in bot logs.

    Railway detection: if the RAILWAY_ENVIRONMENT env var is present the bot
    is running on Railway. In that case stdout uses JSON (Railway captures
    stdout as structured logs and ANSI colour codes corrupt the output).
    The file handler is omitted on Railway — Railway's filesystem is ephemeral
    and the log would be lost on every deploy.

    logs/structured/ is created if it does not exist (local runs only).
    """
    import os

    on_railway = os.environ.get("RAILWAY_ENVIRONMENT") is not None

    # ── Shared processors — run on every event ────────────────────────────────
    shared_processors = [
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.stdlib.PositionalArgumentsFormatter(),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.ExceptionRenderer(),
    ]

    structlog.configure(
        processors=shared_processors + [
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
    )

    # ── Root logger — INFO threshold ──────────────────────────────────────────
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    root_logger.handlers.clear()

    # ── Silence noisy third-party loggers ─────────────────────────────────────
    # websockets emits one debug line per frame at DEBUG — hundreds per minute.
    # asyncio emits internal scheduling noise at DEBUG level.
    # Neither adds operational value; WARNING is sufficient to catch real errors.
    logging.getLogger("websockets").setLevel(logging.WARNING)
    logging.getLogger("asyncio").setLevel(logging.WARNING)

    # ── Console handler ───────────────────────────────────────────────────────
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.INFO)

    if on_railway:
        # Railway captures stdout — output JSON so logs are machine-parseable
        # ANSI colour codes from ConsoleRenderer corrupt Railway's log viewer
        console_formatter = structlog.stdlib.ProcessorFormatter(
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                structlog.processors.JSONRenderer(),
            ],
            foreign_pre_chain=shared_processors,
        )
    else:
        # Local development — human-readable with colours
        console_formatter = structlog.stdlib.ProcessorFormatter(
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                structlog.dev.ConsoleRenderer(),
            ],
            foreign_pre_chain=shared_processors,
        )

    console_handler.setFormatter(console_formatter)
    root_logger.addHandler(console_handler)

    # ── File handler — local runs only ────────────────────────────────────────
    # On Railway the filesystem is ephemeral — file logs are lost on redeploy.
    # Railway's log viewer captures stdout instead, so no file handler is needed.
    if not on_railway:
        log_dir = Path("logs/structured")
        log_dir.mkdir(parents=True, exist_ok=True)
        today = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d")
        log_file = log_dir / f"bot_{today}.log"

        file_handler = logging.FileHandler(log_file, mode="a", encoding="utf-8")
        file_handler.setLevel(logging.INFO)
        file_formatter = structlog.stdlib.ProcessorFormatter(
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                structlog.processors.JSONRenderer(),
            ],
            foreign_pre_chain=shared_processors,
        )
        file_handler.setFormatter(file_formatter)
        root_logger.addHandler(file_handler)
    else:
        log_file = None

    # ── Confirm setup ─────────────────────────────────────────────────────────
    log = structlog.get_logger()
    log.info(
        "logging_configured",
        environment="railway" if on_railway else "local",
        log_file=str(log_file) if log_file else "stdout_only",
        level="INFO",
    )


# ── Configuration loader ──────────────────────────────────────────────────────

def load_config() -> dict:
    """
    Load and validate config.yaml.
    Section 8.3: any missing required value halts the bot with a specific error.
    """
    config_path = Path("config/config.yaml")
    log = structlog.get_logger()

    if not config_path.exists():
        log.error("config_not_found", path=str(config_path))
        sys.exit(1)

    with open(config_path) as f:
        config = yaml.safe_load(f)

    errors = _validate_config(config)
    if errors:
        for err in errors:
            log.error("config_validation_failed", error=err)
        sys.exit(1)

    log.info("config_loaded", path=str(config_path))
    return config


def _validate_config(config: dict) -> list[str]:
    """
    Validate all required config keys and value ranges.
    Returns list of error strings. Empty = config is valid.
    """
    errors = []

    # Account section
    if "account" not in config:
        errors.append("Missing required section: account")
        return errors

    acc_type = config["account"].get("type", "")
    if acc_type not in ("demo", "real"):
        errors.append(f"account.type must be 'demo' or 'real', got: '{acc_type}'")

    # Risk section
    risk = config.get("risk", {})
    required_risk = {
        "risk_per_trade_max": (0.001, 0.05),
        "risk_per_trade_min": (0.001, 0.05),
        "daily_loss_limit":   (0.01,  0.20),
        "max_drawdown":       (0.05,  0.50),
        "min_rr":             (1.0,   5.0),
        "max_concurrent":     (1,     10),
    }
    for key, (lo, hi) in required_risk.items():
        val = risk.get(key)
        if val is None:
            errors.append(f"Missing required risk parameter: {key}")
        elif not (lo <= val <= hi):
            errors.append(f"risk.{key} = {val} is outside valid range [{lo}, {hi}]")

    # Strategy section
    strategy = config.get("strategy", {})
    required_strategy = [
        "swing_n", "sweep_min_wick", "atr_period", "atr_buffer_mult",
        "order_expiry_min", "sweep_recency_candles", "choch_timeout_candles",
        "ote_min_fib", "ote_max_fib", "ote_sweet_spot", "zone_reaction_candles",
    ]
    for key in required_strategy:
        if strategy.get(key) is None:
            errors.append(f"Missing required strategy parameter: {key}")

    # PO3 section
    po3 = config.get("po3", {})
    for key in ["asian_session_start", "asian_session_end", "require_range_break"]:
        if po3.get(key) is None:
            errors.append(f"Missing required po3 parameter: {key}")

    # Candles section
    candles = config.get("candles", {})
    for tf in ["4h", "1h", "15m", "5m", "1m"]:
        if candles.get(tf) is None:
            errors.append(f"Missing required candles count: candles.{tf}")

    return errors


# ── Tick handler ──────────────────────────────────────────────────────────────

async def handle_tick(tick: dict, po3: PO3SessionCalculator):
    """
    Process incoming tick data.
    Routes to PO3 session calculator for Asian range tracking.
    In later months also routes to zone touch detection.
    """
    price = float(tick.get("quote", 0))
    epoch = int(tick.get("epoch", 0))

    if price <= 0 or epoch <= 0:
        return

    await po3.on_tick(price, epoch)


# ── Candle closed handler — Section 7.1 ─────────────────────────────────────

async def handle_candle_closed(
    label: str,
    candle: dict,
    po3: PO3SessionCalculator
):
    """
    Called by CandleHandler when a candle is confirmed closed.
    Section 7.4: processing order 4H > 1H > 15m > 5m > 1m enforced.

    In Month 1 this logs the event and routes 4H closes to PO3 calculator.
    In later months this triggers structural analysis.
    """
    log = structlog.get_logger()

    # Route 4H close to PO3 calculator — Section 7.2
    if label == "4h":
        await po3.on_4h_candle_close(candle)

    log.info(
        "candle_closed_received",
        timeframe=label,
        epoch=candle["epoch"],
        open=candle["open"],
        high=candle["high"],
        low=candle["low"],
        close=candle["close"],
    )


# ── Main ──────────────────────────────────────────────────────────────────────

async def main():
    # Step 1 — Configure logging before anything else so all startup
    # events are captured in the log file
    configure_logging()

    log = structlog.get_logger()
    log.info("r75_bot_starting", version="month_2")

    # Step 2 — Load and validate configuration
    config = load_config()
    log.info(
        "configuration_validated",
        account_type=config["account"]["type"],
        risk_max=config["risk"]["risk_per_trade_max"],
        risk_min=config["risk"]["risk_per_trade_min"],
    )

    # Step 3 — Initialise PO3 session calculator (Section 7.2)
    # Redis client is None in Month 1 — added in Month 5
    po3 = PO3SessionCalculator(redis_client=None)

    # Step 4 — Initialise candle handler (Section 7.1)
    async def _on_candle_closed(label: str, candle: dict):
        await handle_candle_closed(label, candle, po3)

    candle_handler = CandleHandler(on_candle_closed=_on_candle_closed)

    # Step 5 — Define message routing callbacks for DerivClient
    async def _on_tick(tick: dict):
        await handle_tick(tick, po3)

    async def _on_candle(ohlc: dict):
        await candle_handler.handle(ohlc)

    async def _on_candle_historical_batch(candles: list, granularity: int):
        """
        Section 7.2: historical batch from Deriv's initial candles response.
        Routes to handle_historical_batch() — does NOT fire on_candle_closed.

        Section 7.4 + Section 9.1 Step 7: run all six integrity checks on
        the loaded DataFrame. Halt if any critical issue is found.
        """
        await candle_handler.handle_historical_batch(candles, granularity)

        label = GRAN_TO_LABEL.get(granularity)
        df    = candle_handler.get_dataframe(label)

        if df is not None and label is not None:
            issues = validate_candle_data(df, granularity)

            if issues:
                for issue in issues:
                    level = "error" if issue["severity"] == "critical" else "warning"
                    getattr(log, level)(
                        "integrity_issue",
                        timeframe=label,
                        check=issue["check"],
                        severity=issue["severity"],
                        description=issue["description"],
                        count=issue["count"],
                        examples=issue["examples"],
                    )

                if has_critical_issues(issues):
                    log.error(
                        "integrity_critical_halt",
                        timeframe=label,
                        summary=format_issues(issues),
                    )
                    sys.exit(1)
            else:
                log.info(
                    "integrity_passed",
                    timeframe=label,
                    rows=len(df),
                )

    async def _on_reconnect():
        """
        Section 9.3 step d: called after every successful reconnect.
        Resets candle handler state so the fresh historical batches from
        the re-subscription replace stale pre-disconnect data cleanly.
        """
        candle_handler.reset()

    # Step 6 — Initialise Deriv client
    client = DerivClient(
        config=config,
        on_tick=_on_tick,
        on_candle=_on_candle,
        on_candle_historical_batch=_on_candle_historical_batch,
        on_reconnect=_on_reconnect,
    )

    # Step 7 — Status logger — logs candle handler and PO3 status every 5 minutes
    # log_status() calls structlog which now routes to both file and console
    async def _status_loop():
        while True:
            await asyncio.sleep(300)
            candle_handler.log_status()
            po3.log_status()

    # Run client and status logger concurrently
    await asyncio.gather(
        client.run(),
        _status_loop(),
    )


if __name__ == "__main__":
    asyncio.run(main())
