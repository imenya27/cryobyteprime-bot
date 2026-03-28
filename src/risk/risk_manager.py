"""
Project path: src/risk/risk_manager.py

Risk Manager — Position Sizing and Circuit Breakers
=====================================================
Base Layer Sections 5.1, 5.2, 5.3 — R75_Base_Layer_v1.0

Responsibilities:
  - Fixed fractional position sizing (Section 4.1)
  - Daily loss circuit breaker at 6% (Section 4.3)
  - Maximum drawdown pause at 15% of HWM (Section 4.3)
  - Base-layer flat risk percentage (1.0% per trade)
  - Account balance tracking with HWM maintenance
  - Redis persistence of all risk counters

Fixed Fractional Model (Section 4.1):
  position_size = (account_balance × risk_pct) / (entry_price - stop_loss_price)

Base-layer risk:
  Flat 1.0% risk per trade (no confluence tiering at this phase).

Circuit Breakers (Section 4.3):
  Daily loss 6%:   → HALTED_DAILY (auto-lifts next calendar day)
  Max drawdown 15%: → PAUSED_DRAWDOWN (requires manual review)
"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from typing import Optional

try:
    import structlog
except ModuleNotFoundError:
    structlog = None

if structlog is None:
    _fallback_logger = logging.getLogger("risk_manager")
    if not _fallback_logger.handlers:
        _fallback_logger.addHandler(logging.NullHandler())
    _fallback_logger.setLevel(logging.CRITICAL)

    class _FallbackBoundLogger:
        def __init__(self, logger: logging.Logger, context: Optional[dict] = None):
            self._logger = logger
            self._context = context or {}

        def bind(self, **kwargs):
            return _FallbackBoundLogger(self._logger, {**self._context, **kwargs})

        def _emit(self, level: int, event: str, **kwargs):
            payload = {**self._context, **kwargs}
            if payload:
                self._logger.log(level, "%s | %s", event, payload)
            else:
                self._logger.log(level, event)

        def info(self, event: str, **kwargs):
            self._emit(logging.INFO, event, **kwargs)

        def warning(self, event: str, **kwargs):
            self._emit(logging.WARNING, event, **kwargs)

        def error(self, event: str, **kwargs):
            self._emit(logging.ERROR, event, **kwargs)

    log = _FallbackBoundLogger(_fallback_logger)
else:
    log = structlog.get_logger()

# ── Base-layer flat risk map (kept keyed for backward compatibility) ─────────

BASE_RISK_PCT = 0.010
RANK_RISK_PCT = {k: BASE_RISK_PCT for k in range(1, 9)}

# Circuit breaker thresholds (Section 4.3)
DAILY_LOSS_LIMIT    = 0.06   # 6%
MAX_DRAWDOWN_LIMIT  = 0.15   # 15%


class RiskManager:
    """
    Risk manager for the R75 trading bot.

    Tracks account balance, HWM, daily P&L.
    Evaluates both circuit breakers on every candle close.
    Calculates position sizes using fixed fractional model.

    Usage:
        rm = RiskManager(config, redis_client)
        await rm.initialise(opening_balance=10000.0)
        size = rm.calculate_position_size(entry=1500, sl=1490, rank=1)
        triggered, halt_type = await rm.check_circuit_breakers()
    """

    def __init__(self, config: dict, redis_client=None):
        self._config = config
        self._rc     = redis_client
        self._log    = log.bind(component="risk_manager")

        # Live state
        self._balance:         float = 0.0
        self._opening_balance: float = 0.0   # balance at start of current day
        self._hwm:             float = 0.0   # high water mark
        self._daily_pnl:       float = 0.0   # cumulative P&L today

        # Config overrides
        self._daily_loss_limit   = config.get("daily_loss_limit",   DAILY_LOSS_LIMIT)
        self._max_drawdown_limit = config.get("max_drawdown",        MAX_DRAWDOWN_LIMIT)
        self._min_rr             = config.get("min_rr",              2.0)
        self._max_concurrent     = config.get("max_concurrent",      3)

    # ── Initialisation ─────────────────────────────────────────────────────────

    async def initialise(self, opening_balance: float) -> None:
        """
        Set opening balance for the session.
        Restore HWM and daily_pnl from Redis if available.
        Called after authorization confirms account balance.
        """
        self._balance         = opening_balance
        self._opening_balance = opening_balance

        if self._rc:
            # Restore HWM from Redis
            hwm = await self._rc.get_hwm()
            if hwm and hwm > opening_balance:
                self._hwm = hwm
            else:
                self._hwm = opening_balance
                await self._rc.set_hwm(opening_balance)

            # Restore daily loss from Redis
            self._daily_pnl = -(await self._rc.get_daily_loss() * opening_balance)
        else:
            self._hwm = opening_balance

        self._log.info(
            "risk_manager_initialised",
            balance=opening_balance,
            hwm=self._hwm,
            daily_loss_limit=f"{self._daily_loss_limit:.0%}",
            max_drawdown=f"{self._max_drawdown_limit:.0%}",
        )

    # ── Position sizing (Section 4.1) ──────────────────────────────────────────

    def calculate_position_size(
        self,
        entry:         float,
        stop_loss:     float,
        confluence_rank: int,
    ) -> tuple[float, float, float]:
        """
        Fixed fractional position sizing.

        Blueprint Section 4.1:
          risk_amount   = account_balance × risk_pct
          position_size = risk_amount / stop_distance

        Args:
            entry           : entry price
            stop_loss       : stop loss price
            confluence_rank : 1-8 determines risk_pct (Section 2.11)

        Returns:
            (position_size, risk_amount, risk_pct)
        """
        risk_pct    = RANK_RISK_PCT.get(confluence_rank, BASE_RISK_PCT)
        stop_dist   = abs(entry - stop_loss)

        if stop_dist <= 0 or self._balance <= 0:
            return 0.0, 0.0, risk_pct

        risk_amount   = self._balance * risk_pct
        position_size = risk_amount / stop_dist

        self._log.info(
            "position_sized",
            balance=self._balance,
            risk_pct=f"{risk_pct:.2%}",
            risk_amount=round(risk_amount, 4),
            stop_dist=round(stop_dist, 4),
            position_size=round(position_size, 4),
            rank=confluence_rank,
        )
        return position_size, risk_amount, risk_pct

    def risk_pct_for_rank(self, rank: int) -> float:
        """Return risk percentage for a confluence rank."""
        return RANK_RISK_PCT.get(rank, BASE_RISK_PCT)

    # ── Circuit breakers (Section 4.3) ─────────────────────────────────────────

    async def check_circuit_breakers(self) -> tuple[bool, str]:
        """
        Check both circuit breakers.

        Returns (triggered: bool, halt_type: str).
        halt_type: "HALTED_DAILY", "PAUSED_DRAWDOWN", or ""
        """
        # Daily loss circuit breaker
        daily_loss_fraction = self._get_daily_loss_fraction()
        if daily_loss_fraction >= self._daily_loss_limit:
            self._log.error(
                "daily_circuit_breaker_triggered",
                daily_loss=f"{daily_loss_fraction:.1%}",
                limit=f"{self._daily_loss_limit:.0%}",
            )
            return True, "HALTED_DAILY"

        # Max drawdown pause
        if self._hwm > 0 and self._balance > 0:
            drawdown = (self._hwm - self._balance) / self._hwm
            if drawdown >= self._max_drawdown_limit:
                self._log.error(
                    "max_drawdown_pause_triggered",
                    drawdown=f"{drawdown:.1%}",
                    limit=f"{self._max_drawdown_limit:.0%}",
                    hwm=self._hwm,
                    balance=self._balance,
                )
                return True, "PAUSED_DRAWDOWN"

        return False, ""

    def _get_daily_loss_fraction(self) -> float:
        """Return today's cumulative loss as fraction of opening balance."""
        if self._opening_balance <= 0:
            return 0.0
        loss = max(0.0, self._opening_balance - self._balance)
        return loss / self._opening_balance

    # ── Balance updates ────────────────────────────────────────────────────────

    async def update_balance(self, new_balance: float) -> None:
        """
        Update current balance. Recalculates HWM and daily P&L.
        Called after every trade close and on reconnect balance update.
        """
        old_balance    = self._balance
        self._balance  = new_balance
        self._daily_pnl += (new_balance - old_balance)

        # Update HWM if new balance exceeds it
        if new_balance > self._hwm:
            self._hwm = new_balance
            if self._rc:
                await self._rc.set_hwm(new_balance)
            self._log.info("hwm_updated", hwm=new_balance)

        # Persist daily loss fraction to Redis
        daily_loss_fraction = self._get_daily_loss_fraction()
        if self._rc:
            await self._rc.set_daily_loss(daily_loss_fraction)

        self._log.info(
            "balance_updated",
            balance=new_balance,
            daily_pnl=round(self._daily_pnl, 4),
            daily_loss=f"{daily_loss_fraction:.1%}",
            hwm=self._hwm,
        )

    async def reset_daily_counters(self) -> None:
        """
        Reset daily loss counter. Called at start of new calendar day.
        HALTED_DAILY auto-lifts when this is called.
        """
        self._opening_balance = self._balance
        self._daily_pnl       = 0.0
        if self._rc:
            await self._rc.set_daily_loss(0.0)
        self._log.info(
            "daily_counters_reset",
            new_opening_balance=self._balance,
        )

    # ── RR validation ──────────────────────────────────────────────────────────

    def validate_risk_reward(
        self,
        entry:       float,
        stop_loss:   float,
        take_profit: float,
        min_rr:      Optional[float] = None,
    ) -> tuple[bool, float]:
        """
        Validate that RR meets minimum threshold.
        Base layer minimum RR = 2.0.

        Returns: (valid, actual_rr)
        """
        floor = min_rr if min_rr is not None else self._min_rr
        stop_dist = abs(entry - stop_loss)
        tp_dist   = abs(take_profit - entry)
        if stop_dist <= 0:
            return False, 0.0
        rr = tp_dist / stop_dist
        return rr >= floor, rr

    def can_open_trade(self, open_trade_count: int) -> tuple[bool, str]:
        """
        Check max concurrent trade limit (Section 4.2).
        """
        if open_trade_count >= self._max_concurrent:
            return False, (
                f"max_concurrent={self._max_concurrent} reached "
                f"(open={open_trade_count})"
            )
        return True, f"open={open_trade_count} < max={self._max_concurrent}"

    # ── Status ─────────────────────────────────────────────────────────────────

    @property
    def balance(self) -> float:
        return self._balance

    @property
    def hwm(self) -> float:
        return self._hwm

    @property
    def daily_loss_fraction(self) -> float:
        return self._get_daily_loss_fraction()

    def log_status(self) -> None:
        self._log.info(
            "risk_status",
            balance=self._balance,
            hwm=self._hwm,
            daily_pnl=round(self._daily_pnl, 4),
            daily_loss=f"{self._get_daily_loss_fraction():.1%}",
            daily_limit=f"{self._daily_loss_limit:.0%}",
            drawdown=f"{(self._hwm - self._balance) / self._hwm:.1%}" if self._hwm > 0 else "0%",
        )
