from __future__ import annotations

import asyncio
import json
import os
import random
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

import yaml
from dotenv import load_dotenv

from execution.deriv_client import DerivClient
from src.persistence.postgres_store import PostgresStore


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _as_int(value: Any, default: int, minimum: int = 0) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = int(default)
    return max(minimum, parsed)


def _load_account_type() -> str:
    env_type = os.getenv("ACCOUNT_TYPE")
    if env_type:
        return env_type.strip().lower()
    candidates = [
        Path("config/config.yaml"),
        Path("config_base.yaml"),
        Path("config/config_base.yaml"),
    ]
    for path in candidates:
        if not path.exists():
            continue
        with path.open("r", encoding="utf-8") as handle:
            payload = yaml.safe_load(handle) or {}
        account = payload.get("account") or {}
        if isinstance(account, dict) and account.get("type"):
            return str(account["type"]).strip().lower()
    return "demo"


def _calc_limit_amounts(stake: float) -> tuple[float, float, float]:
    multiplier = _as_float(os.getenv("DEMO_TEST_MULTIPLIER"), 50.0)
    risk_pct = _as_float(os.getenv("DEMO_TEST_RISK_PCT"), 0.1)
    raw_sl = _as_float(os.getenv("DEMO_TEST_STOP_LOSS_AMOUNT"), stake * risk_pct)
    sl_amount = max(0.01, raw_sl)
    tp_amount = max(0.01, sl_amount * 3.0)
    return multiplier, tp_amount, sl_amount


async def _get_last_tick(client: DerivClient, symbol: str) -> float:
    tick = await client.get_tick(symbol)
    price = tick.get("quote") or tick.get("price")
    try:
        return float(price)
    except (TypeError, ValueError):
        return 0.0


async def run_demo_trade() -> None:
    load_dotenv()

    stake = _as_float(os.getenv("DEMO_TEST_TRADE_STAKE"), 1.0)
    duration_min = _as_int(os.getenv("DEMO_TEST_TRADE_DURATION_MIN"), 15, minimum=1)
    symbol = (
        os.getenv("DEMO_TEST_TRADE_SYMBOL")
        or os.getenv("SYMBOL")
        or os.getenv("DASHBOARD_SYMBOL")
        or "R_75"
    ).strip().upper()
    strategy_code = (
        os.getenv("DEMO_TEST_STRATEGY_CODE")
        or os.getenv("DASHBOARD_STRATEGY_CODE")
        or "main_strategy_live"
    ).strip()

    direction = (os.getenv("DEMO_TEST_TRADE_DIRECTION") or "RANDOM").strip().upper()
    if direction in {"RANDOM", "RAND", "AUTO"}:
        direction = random.choice(["BUY", "SELL"])

    account_type = _load_account_type()
    if account_type != "demo":
        raise RuntimeError(f"Demo test trades require a demo account (found {account_type}).")

    postgres_url = os.getenv("POSTGRES_URL", "")
    if not postgres_url:
        raise RuntimeError("POSTGRES_URL is required for trade logging.")

    client = DerivClient()
    await client.connect()
    try:
        contract_type = "MULTUP" if direction == "BUY" else "MULTDOWN"
        min_stake = await client.get_minimum_stake(
            symbol=symbol,
            contract_type=contract_type,
        )
        max_stake = await client.get_maximum_stake(
            symbol=symbol,
            contract_type=contract_type,
        )
        if max_stake is None:
            env_max = os.getenv("DERIV_MAX_STAKE")
            try:
                if env_max:
                    max_stake = float(env_max)
            except (TypeError, ValueError):
                max_stake = None
        if min_stake is not None and stake < min_stake:
            print(
                json.dumps(
                    {
                        "event": "demo_test_stake_adjusted",
                        "requested_stake": stake,
                        "minimum_stake": min_stake,
                        "symbol": symbol,
                        "contract_type": contract_type,
                    }
                )
            )
            stake = min_stake
        if max_stake is not None and stake > max_stake:
            print(
                json.dumps(
                    {
                        "event": "demo_test_stake_capped",
                        "requested_stake": stake,
                        "maximum_stake": max_stake,
                        "symbol": symbol,
                        "contract_type": contract_type,
                    }
                )
            )
            stake = max_stake

        multiplier, tp_amount, sl_amount = _calc_limit_amounts(stake)
        print(
            json.dumps(
                {
                    "event": "demo_test_trade_start",
                    "symbol": symbol,
                    "direction": direction,
                    "stake": stake,
                    "duration_min": duration_min,
                    "strategy_code": strategy_code,
                    "multiplier": multiplier,
                    "take_profit": tp_amount,
                    "stop_loss": sl_amount,
                }
            )
        )

        entry_price = await _get_last_tick(client, symbol)
        limit_order = {"take_profit": tp_amount, "stop_loss": sl_amount}
        result = await client.buy(
            contract_type=contract_type,
            amount=stake,
            duration=None,
            symbol=symbol,
            multiplier=multiplier,
            limit_order=limit_order,
        )
        if "error" in result:
            raise RuntimeError(str(result["error"]))
        contract_id = str(
            result.get("buy", {}).get("contract_id")
            or result.get("buy", {}).get("transaction_id")
            or result.get("echo_req", {}).get("buy", "unknown")
        )
        sl_update = await client.update_stop_loss(contract_id, sl_amount)
        if "error" in sl_update:
            print(json.dumps({"event": "demo_test_stop_loss_update_failed", "error": sl_update["error"]}))
        tp_update = await client.update_take_profit(contract_id, tp_amount)
        if "error" in tp_update:
            print(json.dumps({"event": "demo_test_take_profit_update_failed", "error": tp_update["error"]}))
    except Exception:
        await client.disconnect()
        raise

    signal_id = f"demo-test-{uuid4()}"
    entry_ts_ms = int(time.time() * 1000)
    meta = {
        "test_trade": True,
        "direction": direction,
        "stake_amount": stake,
        "duration_min": duration_min,
        "contract_type": contract_type,
        "multiplier": multiplier,
        "take_profit": tp_amount,
        "stop_loss": sl_amount,
        "symbol": symbol,
        "note": "demo_test_trade",
    }

    pg = PostgresStore(dsn=postgres_url)
    await pg.connect()
    await pg.ensure_schema()
    await pg.bootstrap_metadata(
        symbol=symbol,
        strategy_code=strategy_code,
        account_type=account_type,
    )
    await pg.upsert_trade_open(
        signal_id=signal_id,
        model="demo_test",
        direction=direction,
        entry_ts_ms=entry_ts_ms,
        entry_price=entry_price,
        contract_id=contract_id,
        metadata=meta,
        mode="demo_test",
        strategy_id=strategy_code,
        symbol=symbol,
        source="demo_test",
    )
    await pg.close()

    print(
        json.dumps(
            {
                "event": "demo_test_trade_opened",
                "signal_id": signal_id,
                "contract_id": contract_id,
                "multiplier": multiplier,
                "take_profit": tp_amount,
                "stop_loss": sl_amount,
            }
        )
    )

    await asyncio.sleep(duration_min * 60 + 5)
    response = await client.send({"proposal_open_contract": 1, "contract_id": contract_id})
    details = response.get("proposal_open_contract", {})
    sell_price = details.get("sell_price") or details.get("bid_price") or 0.0
    buy_price = details.get("buy_price") or 0.0
    profit = details.get("profit")
    pnl_cash = _as_float(profit, _as_float(sell_price, 0.0) - _as_float(buy_price, 0.0))
    exit_price = _as_float(sell_price, 0.0)
    exit_ts_ms = int(time.time() * 1000)

    meta_close = {
        **meta,
        "exit_reason": "demo_test_timeout",
        "contract_snapshot": details,
    }

    pg = PostgresStore(dsn=postgres_url)
    await pg.connect()
    await pg.ensure_schema()
    await pg.close_trade(
        signal_id=signal_id,
        status="CLOSED",
        exit_ts_ms=exit_ts_ms,
        exit_price=exit_price,
        pnl_cash=pnl_cash,
        contract_id=contract_id,
        metadata=meta_close,
        mode="demo_test",
    )
    await pg.close()

    await client.disconnect()
    print(json.dumps({"event": "demo_test_trade_closed", "signal_id": signal_id, "pnl_cash": pnl_cash}))


if __name__ == "__main__":
    asyncio.run(run_demo_trade())
