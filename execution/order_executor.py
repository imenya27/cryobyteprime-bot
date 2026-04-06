"""Order execution helpers for trade signals."""

from __future__ import annotations

import os

from entry.signal import TradeSignal
from risk.trade_manager import TradeAction
from utils.logger import get_logger

from .deriv_client import DerivClient


logger = get_logger(__name__)


class ExecutionError(RuntimeError):
    """Raised when broker execution returns an explicit error."""


class OrderExecutor:
    """Translate trade signals/actions into Deriv API operations."""

    @staticmethod
    async def execute_signal(signal: TradeSignal, client: DerivClient) -> str:
        """Submit the initial order for a signal and return contract id."""
        logger.info(
            "execute_signal",
            signal_id=signal.signal_id,
            model=signal.model,
            direction=signal.direction,
            entry=signal.entry_price,
            sl=signal.stop_loss,
        )
        contract_type = "CALL" if signal.direction.upper() == "BUY" else "PUT"
        amount = signal.lot_size
        min_stake = await client.get_minimum_stake(
            symbol=signal.symbol,
            contract_type=contract_type,
        )
        max_stake = await client.get_maximum_stake(
            symbol=signal.symbol,
            contract_type=contract_type,
        )
        if max_stake is None:
            env_max = os.getenv("DERIV_MAX_STAKE")
            try:
                if env_max:
                    max_stake = float(env_max)
            except (TypeError, ValueError):
                max_stake = None
        requested_stake = amount
        if min_stake is not None and amount < min_stake:
            logger.warning(
                "execution_min_stake_adjusted",
                signal_id=signal.signal_id,
                symbol=signal.symbol,
                contract_type=contract_type,
                requested_stake=amount,
                minimum_stake=min_stake,
            )
            amount = min_stake
        if max_stake is not None and amount > max_stake:
            logger.warning(
                "execution_max_stake_adjusted",
                signal_id=signal.signal_id,
                symbol=signal.symbol,
                contract_type=contract_type,
                requested_stake=amount,
                maximum_stake=max_stake,
            )
            amount = max_stake

        if amount != requested_stake:
            signal.lot_size = amount
            setattr(signal, "requested_lot_size", requested_stake)
            setattr(signal, "executed_lot_size", amount)
        result = await client.buy(
            contract_type=contract_type,
            amount=amount,
            duration=5,
            symbol=signal.symbol,
        )
        if "error" in result:
            raise ExecutionError(str(result["error"]))
        contract_id = str(
            result.get("buy", {}).get("contract_id")
            or result.get("buy", {}).get("transaction_id")
            or result.get("echo_req", {}).get("buy", "unknown")
        )
        return contract_id

    @staticmethod
    async def execute_trade_action(
        action: TradeAction, contract_id: str, client: DerivClient
    ) -> None:
        """Apply partial close / management actions."""
        if action.close_pct > 0:
            await client.sell(contract_id=contract_id, price=action.close_pct)
        if action.new_sl is not None:
            await client.update_stop_loss(contract_id=contract_id, stop_loss=action.new_sl)
        if action.new_tp is not None and action.trail_active:
            await client.update_take_profit(contract_id=contract_id, take_profit=action.new_tp)
        logger.info(
            "execute_trade_action",
            contract_id=contract_id,
            action=action.action_type,
            close_pct=action.close_pct,
            new_sl=action.new_sl,
            new_tp=action.new_tp,
            trail_active=action.trail_active,
        )

    @staticmethod
    async def cancel_pending(contract_id: str, client: DerivClient) -> None:
        """Cancel a pending contract/order."""
        await client.sell(contract_id=contract_id, price=0)
        logger.info("cancel_pending_order", contract_id=contract_id)
