# """
# main.py
# ─────────────────────────────────────────────────────────────────────────────
# R75 Automated Trading Bot — Entry Point  (Month 7 + Month 8)

# Month 7 wiring (blueprint §12 Month 7):
#   - OrderExecutor fully integrated into the message loop
#   - buy/sell/proposal_open_contract/balance messages routed to executor
#   - Breakeven checked on every tick
#   - Structural exit fired on 5m CHoCH against open trade
#   - Pending order placed when coordinator reaches AWAITING_RETRACEMENT

# Month 8 (blueprint §8):
#   §8.1  Error handling — every error category has explicit handler;
#         processing exceptions skip the candle but never crash the loop
#   §8.2  Kill switch — checked on every candle close; emergency halt
#         cancels pending orders, closes open positions, transitions to halt
#   §8.3  Config validation — all YAML values validated at startup;
#         missing/out-of-range values cause immediate halt with clear message
#   §8.4  Trade journal — SQLite database records every completed trade
#   §8.5  Zone pruning — distance/age/status/swept pruning on every 15m close

# Startup sequence (blueprint §9.1):
#   1.  Load config.yaml
#   2.  Validate all config values (§8.3) — halt on error
#   3.  Setup structured logging
#   4.  Pre-compile Numba JIT functions
#   5.  Connect Redis — halt if unreachable
#   6.  Check kill switch key at startup — halt if set
#   7.  Restore state machine from Redis (orphan detection)
#   8.  Initialise SQLite trade journal
#   9.  Connect Deriv WebSocket and authorize
#  10.  Validate account type — halt on mismatch
#  11.  Bootstrap candle handlers from historical data
#  12.  Begin live processing loop

# Shutdown (blueprint §9.2):
#   SIGINT/SIGTERM → cancel pending order → save Redis snapshot
#   → close WebSocket → exit cleanly
# """

# import asyncio
# import signal
# import sys
# from typing import Dict, Optional

# from core.bootstrap import BootstrapManager
# from core.candle_handler import CandleHandler, parse_ohlc_message, parse_tick_message
# from core.config_loader import load_config
# from core.config_validator import ConfigValidator, ConfigValidationError
# from core.connection import DerivConnection
# from core.logger import get_logger, setup_logging
# from core.mtf_coordinator import MTFCoordinator
# from core.order_executor import OrderExecutor, OpenTrade
# from core.reconnection import ReconnectionManager
# from core.redis_store import RedisStore
# from core.trade_journal import TradeJournal, TradeJournalEntry
# from strategy.atr import warm_up_atr_numba
# from strategy.coordinator import Coordinator
# from strategy.engine import StrategyEngine
# from strategy.entry_logic import EntryDecision, EntryLogic, EntryResult
# from strategy.fvg import warm_up_fvg_numba
# from strategy.risk_manager import RiskManager
# from strategy.state_machine import MachineState, OrderContext, TradingStateMachine
# from strategy.swing_detector import warm_up_numba
# from strategy.zone_pruner import ZonePruner

# log = get_logger(__name__)


# # ─────────────────────────────────────────────────────────────────────────────
# # Bot orchestrator
# # ─────────────────────────────────────────────────────────────────────────────

# class R75Bot:
#     """
#     Top-level orchestrator — wires every layer from WebSocket to trade journal.
#     """

#     def __init__(self, cfg):
#         self.cfg = cfg

#         # ── Shared message queue ─────────────────────────────────────────────
#         self._msg_queue: asyncio.Queue = asyncio.Queue(maxsize=1000)

#         # ── Candle handlers (one per timeframe) ──────────────────────────────
#         self._handlers: Dict[int, CandleHandler] = {
#             cfg.timeframes.htf.granularity: CandleHandler(
#                 granularity=cfg.timeframes.htf.granularity,
#                 name="15m",
#                 max_candles=cfg.timeframes.htf.bootstrap_candles + 100,
#             ),
#             cfg.timeframes.setup.granularity: CandleHandler(
#                 granularity=cfg.timeframes.setup.granularity,
#                 name="5m",
#                 max_candles=cfg.timeframes.setup.bootstrap_candles + 100,
#             ),
#             cfg.timeframes.entry.granularity: CandleHandler(
#                 granularity=cfg.timeframes.entry.granularity,
#                 name="1m",
#                 max_candles=cfg.timeframes.entry.bootstrap_candles + 100,
#             ),
#         }

#         # ── Bootstrap & reconnection ─────────────────────────────────────────
#         self._bootstrap    = BootstrapManager(cfg, self._handlers)
#         self._reconnection = ReconnectionManager(cfg, self._handlers)

#         # ── Redis (raw client created in start()) ────────────────────────────
#         self._redis_client = None
#         self._store: Optional[RedisStore] = None

#         # ── Trade journal (SQLite) ────────────────────────────────────────────
#         db_path = getattr(getattr(cfg, "journal", None), "db_path",
#                           "data/trade_journal.db")
#         self._journal = TradeJournal(db_path)

#         # ── Strategy layer ────────────────────────────────────────────────────
#         self._strategy    = StrategyEngine(cfg)
#         self._entry_logic = EntryLogic(cfg)

#         # State machine, risk, coordinator initialised after Redis client ready
#         self._sm:          Optional[TradingStateMachine] = None
#         self._risk_mgr:    Optional[RiskManager]         = None
#         self._coordinator: Optional[Coordinator]         = None
#         self._pruner:      Optional[ZonePruner]          = None

#         # ── WebSocket connection ──────────────────────────────────────────────
#         self._connection = DerivConnection(
#             cfg=cfg,
#             message_queue=self._msg_queue,
#             on_authorized=self._on_authorized,
#         )

#         # ── OrderExecutor — set after Redis ready ────────────────────────────
#         self._executor: Optional[OrderExecutor] = None

#         # ── MTF coordinator ───────────────────────────────────────────────────
#         self._mtf = MTFCoordinator()
#         self._mtf.register_htf_callback(self._on_htf_closed)
#         self._mtf.register_setup_callback(self._on_setup_closed)
#         self._mtf.register_entry_callback(self._on_entry_closed)

#         # ── Runtime state ─────────────────────────────────────────────────────
#         self._shutdown_event        = asyncio.Event()
#         self._tasks: list           = []
#         self._tick_count            = 0
#         self._current_balance       = 0.0
#         self._last_tick_price       = 0.0
#         self._pending_gap_reports   = {}
#         self._error_streak          = 0
#         self._MAX_ERROR_STREAK      = 10

#     # ── Lifecycle ─────────────────────────────────────────────────────────────

#     async def start(self) -> None:
#         """Full startup sequence then block until shutdown is requested."""
#         log.info("bot_starting", symbol=self.cfg.deriv.symbol,
#                   account_type=self.cfg.account.type, version="month_8")

#         # Step 1: Redis — halt if unreachable
#         await self._init_redis()

#         # Step 2: Kill switch check at startup (§8.2)
#         if await self._store.is_kill_switch_set():
#             log.error("kill_switch_set_at_startup")
#             sys.exit("[STARTUP BLOCKED] Kill switch is active. "
#                      "Run: redis-cli DEL control:kill_switch  then restart.")

#         # Step 3: Restore state machine from Redis
#         await self._sm.restore_from_redis()
#         state = self._sm.state
#         if state in (MachineState.IN_TRADE, MachineState.ORDER_PLACED):
#             log.warning("orphaned_trade_state_at_startup", state=state.value,
#                          note="Will reconcile after authorization")

#         # Step 4: Trade journal
#         await self._journal.initialise()

#         # Step 5: Connect, process, block
#         connection_task = asyncio.create_task(
#             self._connection.start(), name="connection"
#         )
#         processor_task = asyncio.create_task(
#             self._process_messages(), name="message_processor"
#         )
#         self._tasks = [connection_task, processor_task]

#         await self._shutdown_event.wait()
#         await self._graceful_shutdown()

#     async def shutdown(self) -> None:
#         """Signal graceful shutdown (called from signal handler)."""
#         self._shutdown_event.set()

#     # ── Init helpers ──────────────────────────────────────────────────────────

#     async def _init_redis(self) -> None:
#         """Connect Redis client, build RedisStore and all dependant objects."""
#         try:
#             import redis.asyncio as aioredis
#             self._redis_client = aioredis.Redis(
#                 host=self.cfg.redis.host,
#                 port=self.cfg.redis.port,
#                 db=self.cfg.redis.db,
#                 socket_connect_timeout=3,
#                 decode_responses=False,
#             )
#             await self._redis_client.ping()
#             log.info("redis_connected",
#                       host=self.cfg.redis.host, port=self.cfg.redis.port)
#         except Exception as e:
#             log.error("redis_connection_failed", error=str(e))
#             sys.exit(f"[STARTUP ERROR] Cannot connect to Redis: {e}")

#         self._store = RedisStore(self._redis_client)

#         # Build components that depend on the store
#         self._sm       = TradingStateMachine(self._redis_client, self.cfg)
#         self._risk_mgr = RiskManager(self.cfg, self._store)
#         self._coordinator = Coordinator(
#             engine=self._strategy,
#             sm=self._sm,
#             risk_mgr=self._risk_mgr,
#             store=self._store,
#             cfg=self.cfg,
#         )
#         self._pruner = ZonePruner(self._store, self._journal, self.cfg)
#         self._executor = OrderExecutor(
#             cfg=self.cfg,
#             connection=self._connection,
#             state_machine=self._sm,
#             redis_store=self._store,
#         )

#     async def _on_authorized(self, account_info: dict) -> None:
#         """Called by DerivConnection after every successful authorization."""
#         balance  = float(account_info.get("balance", 0))
#         loginid  = account_info.get("loginid", "")
#         currency = account_info.get("currency", "USD")

#         self._current_balance = balance
#         await self._risk_mgr.initialise(balance)
#         await self._store.set_risk_counters(balance=balance)

#         log.info("bot_authorized",
#                   loginid=loginid, balance=balance, currency=currency)

#         if self._bootstrap.is_complete:
#             # Reconnect path — analyse gap
#             log.info("reconnect_detected",
#                       reconnect_count=self._reconnection.reconnect_count + 1)
#             reports = self._reconnection.analyse_gaps()
#             if any(r.requires_full_rebootstrap for r in reports):
#                 log.info("reconnect_full_rebootstrap")
#                 self._bootstrap.reset()
#                 self._strategy.reset()
#             else:
#                 self._pending_gap_reports = {r.granularity: r for r in reports}
#                 self._bootstrap.reset()
#         else:
#             self._pending_gap_reports = {}

#     # ── Main message loop ─────────────────────────────────────────────────────

#     async def _process_messages(self) -> None:
#         """
#         §8.1: Consume all WebSocket messages.  Every exception is caught and
#         logged — one bad message must never crash the loop.
#         10 consecutive exceptions triggers emergency shutdown.
#         """
#         log.info("message_processor_started")

#         while not self._shutdown_event.is_set():
#             try:
#                 msg = await asyncio.wait_for(
#                     self._msg_queue.get(), timeout=1.0
#                 )
#             except asyncio.TimeoutError:
#                 continue

#             msg_type = _msg_type(msg)
#             try:
#                 if msg_type == "candles":
#                     self._bootstrap.handle_message(msg)

#                 elif msg_type == "ohlc":
#                     await self._handle_ohlc(msg)

#                 elif msg_type == "tick":
#                     await self._handle_tick(msg)

#                 elif msg_type in ("buy", "sell",
#                                   "proposal_open_contract",
#                                   "balance",
#                                   "contract_update"):
#                     # §8.1 order category — routed to OrderExecutor
#                     await self._executor.handle_message(msg)

#                     # After buy response closes → journal the trade
#                     await self._journal_closed_trades()

#                 elif msg_type == "error":
#                     # §8.1 API errors already logged in connection.py
#                     # Re-log at bot level for alerting hook
#                     err = msg.get("error", {})
#                     log.error("api_error_bot_level",
#                                code=err.get("code"),
#                                message=err.get("message"))

#                 self._error_streak = 0   # reset on any successful iteration

#             except Exception as exc:
#                 self._error_streak += 1
#                 log.error(
#                     "message_processing_exception",
#                     msg_type=msg_type,
#                     error=str(exc),
#                     streak=self._error_streak,
#                     exc_info=True,   # §8.1: log full traceback
#                 )
#                 # §8.1: skip candle and alert if recurring
#                 if self._error_streak >= self._MAX_ERROR_STREAK:
#                     log.error("fatal_error_streak_exceeded",
#                                streak=self._error_streak)
#                     await self.shutdown()
#                     break

#     # ── Candle routing ────────────────────────────────────────────────────────

#     async def _handle_ohlc(self, msg: dict) -> None:
#         ohlc = parse_ohlc_message(msg)
#         if ohlc is None:
#             return

#         # Reconnect gap-patch mode
#         if ohlc.granularity in self._pending_gap_reports:
#             self._reconnection.patch_handler(
#                 self._pending_gap_reports[ohlc.granularity], ohlc
#             )
#             if all(h.is_seeded for h in self._handlers.values()):
#                 self._pending_gap_reports.clear()
#             return

#         handler = self._handlers.get(ohlc.granularity)
#         if handler is None or not handler.is_seeded:
#             return

#         result = handler.update(ohlc)
#         if result.is_new_candle:
#             await self._mtf.dispatch(
#                 granularity=ohlc.granularity,
#                 candle_update=result,
#                 handler=handler,
#             )

#     async def _handle_tick(self, msg: dict) -> None:
#         """
#         Every tick: update price, check breakeven, check operator commands.
#         """
#         tick = parse_tick_message(msg)
#         if tick is None:
#             return

#         self._tick_count += 1
#         price = float(tick.get("quote", 0))
#         if price > 0:
#             self._last_tick_price = price
#             # §3.3 breakeven on every tick
#             await self._executor.check_breakeven(price)

#         # §8.2 manual close by contract ID
#         cid = await self._store.get_manual_close_contract()
#         if cid:
#             await self._executor.close_for_structural_exit(cid)
#             await self._store.clear_manual_close()
#             log.info("manual_close_executed", contract_id=cid)

#         if self._tick_count % 100 == 0:
#             log.debug("tick_heartbeat",
#                        quote=price,
#                        tick_count=self._tick_count,
#                        open_trades=len(self._executor.open_trades))

#     # ── MTF candle callbacks ──────────────────────────────────────────────────

#     async def _on_htf_closed(self, result, handler: CandleHandler) -> None:
#         """
#         15m candle closed:
#           1. Update HTF structure
#           2. Coordinator HTF step
#           3. §8.2 kill switch check
#           4. §8.5 zone pruning
#         """
#         closes = handler.get_closes()
#         close_price = float(closes[-1]) if closes is not None and len(closes) > 0 else 0.0

#         log.info("candle_confirmed_closed", timeframe="15m",
#                   epoch=result.closed_epoch, close=round(close_price, 4))

#         if not self._bootstrap.is_complete:
#             return

#         # §8.2 kill switch
#         if await self._store.is_kill_switch_set():
#             await self._emergency_halt("kill_switch_on_15m")
#             return

#         try:
#             await self._strategy.update_htf(handler, result.closed_epoch)
#             await self._coordinator.on_htf_candle(handler, result.closed_epoch)
#         except Exception as exc:
#             log.error("htf_processing_error", error=str(exc), exc_info=True)
#             return   # §8.1 skip candle, do not crash

#         # §8.5 zone pruning on every 15m close
#         atr = self._strategy.current_atr if self._strategy.current_atr > 0 else 1.0
#         try:
#             report = await self._pruner.run(
#                 current_price=close_price,
#                 current_atr=atr,
#                 current_epoch=result.closed_epoch,
#             )
#             if report.total_removed > 0:
#                 log.info("zone_pruning_complete",
#                           total=report.total_removed,
#                           distance=report.distance_pruned,
#                           age=report.age_pruned,
#                           archived=report.status_archived,
#                           liquidity=report.liquidity_cleaned)
#         except Exception as exc:
#             log.error("zone_pruning_error", error=str(exc), exc_info=True)

#     async def _on_setup_closed(self, result, handler: CandleHandler) -> None:
#         """
#         5m candle closed:
#           1. Strategy engine update
#           2. Coordinator (steps 4-7)
#           3. §8.2 kill switch / pause check
#           4. Place order if coordinator reached AWAITING_RETRACEMENT
#           5. §3.3 structural exit if IN_TRADE and opposing CHoCH
#         """
#         closes = handler.get_closes()
#         close_price = float(closes[-1]) if closes is not None and len(closes) > 0 else 0.0

#         log.info("candle_confirmed_closed", timeframe="5m",
#                   epoch=result.closed_epoch, close=round(close_price, 4))

#         if not self._bootstrap.is_complete:
#             return

#         # §8.2 kill switch
#         if await self._store.is_kill_switch_set():
#             await self._emergency_halt("kill_switch_on_5m")
#             return

#         # §8.2 pause flag — stop new entries, leave open trades
#         if await self._store.is_pause_set():
#             log.info("pause_active_skipping_setup_candle")
#             return

#         try:
#             await self._strategy.update_setup(handler, result.closed_epoch)
#             await self._coordinator.on_setup_candle(
#                 handler, result.closed_epoch, close_price
#             )
#         except Exception as exc:
#             log.error("setup_processing_error", error=str(exc), exc_info=True)
#             return   # §8.1 skip candle

#         # ── Month 7 wiring: place order when coordinator approves ────────────
#         if self._sm.state == MachineState.AWAITING_RETRACEMENT:
#             ctx = self._sm.order_ctx
#             if ctx and not self._executor.has_pending_buy:
#                 sl_dist = abs(ctx.entry_price - ctx.stop_loss)
#                 tp_dist = abs(ctx.take_profit - ctx.entry_price)
#                 rr = tp_dist / sl_dist if sl_dist > 0 else 0.0

#                 decision = EntryDecision(
#                     result=EntryResult.PROCEED,
#                     reason="coordinator_approved_all_7_steps",
#                     direction=ctx.direction,
#                     entry_price=ctx.entry_price,
#                     stop_loss=ctx.stop_loss,
#                     take_profit=ctx.take_profit,
#                     risk_pct=ctx.risk_pct,
#                     zone_type=ctx.zone_type,
#                     rr=rr,
#                 )
#                 await self._executor.place_order(
#                     decision=decision,
#                     balance=self._current_balance,
#                     current_epoch=result.closed_epoch,
#                 )

#         # ── §3.3 Structural exit: close trade on opposing 5m CHoCH ──────────
#         if self._sm.state == MachineState.IN_TRADE:
#             choch = getattr(self._strategy, "_last_aligning_choch", None)
#             for trade in list(self._executor.open_trades):
#                 if self._entry_logic.check_structural_exit(
#                     direction=trade.direction,
#                     choch_event=choch,
#                 ):
#                     log.info("structural_exit_firing",
#                               contract_id=trade.contract_id,
#                               direction=trade.direction)
#                     await self._executor.close_for_structural_exit(
#                         trade.contract_id
#                     )

#     async def _on_entry_closed(self, result, handler: CandleHandler) -> None:
#         """1m candle closed — logged only; entry refinement Month 11+."""
#         closes = handler.get_closes()
#         close_price = float(closes[-1]) if closes is not None and len(closes) > 0 else 0.0
#         log.debug("candle_confirmed_closed", timeframe="1m",
#                    epoch=result.closed_epoch, close=round(close_price, 4))

#     # ── §8.4 Trade journal helper ─────────────────────────────────────────────

#     async def _journal_closed_trades(self) -> None:
#         """
#         After each executor message cycle, check for newly-closed trades
#         and write them to the SQLite journal.
#         """
#         for cid, trade in list(self._executor._trades.items()):
#             from core.order_executor import TradeStatus
#             if trade.status != TradeStatus.CLOSED:
#                 continue
#             # Only journal once (exit_price is set when closed)
#             if trade.exit_price is None:
#                 continue

#             # Check if already journaled by querying sqlite would be expensive;
#             # use INSERT OR IGNORE in the journal for idempotency instead
#             sl_dist = abs(trade.entry_price - trade.stop_loss)
#             pnl_r = (trade.current_pnl / (trade.stake * 0.015)) if trade.stake > 0 else 0.0

#             outcome = "WIN" if trade.current_pnl >= 0 else "LOSS"
#             if trade.exit_reason in ("EXPIRED", "INVALIDATED"):
#                 outcome = trade.exit_reason

#             entry = TradeJournalEntry(
#                 contract_id=cid,
#                 trade_id=cid,
#                 direction=trade.direction,
#                 htf_bias=str(self._strategy.htf_bias.value)
#                          if self._strategy.htf_bias else "",
#                 zone_type=getattr(self._sm.order_ctx, "zone_type", "")
#                           if self._sm.order_ctx else "",
#                 confluence_rank=0,
#                 entry_intended=trade.entry_price,
#                 entry_actual=trade.entry_price,
#                 stop_loss=trade.stop_loss,
#                 take_profit=trade.take_profit,
#                 exit_price=trade.exit_price,
#                 stake=trade.stake,
#                 risk_pct=trade.risk_pct,
#                 risk_amount=trade.stake * trade.risk_pct,
#                 outcome=outcome,
#                 exit_reason=trade.exit_reason or "",
#                 pnl_r=pnl_r,
#                 pnl_currency=trade.current_pnl,
#                 atr_at_entry=self._strategy.current_atr,
#                 breakeven_was_set=trade.breakeven_set,
#                 order_placed_epoch=trade.placed_epoch,
#                 fill_epoch=trade.placed_epoch,
#                 close_epoch=trade.placed_epoch,   # updated when poc fires
#             )
#             await self._journal.record_trade(entry)

#     # ── §8.2 Emergency halt ───────────────────────────────────────────────────

#     async def _emergency_halt(self, trigger: str) -> None:
#         """
#         Kill switch activated:
#         cancel pending → close open positions → transition to halt.
#         Blueprint §8.2.
#         """
#         log.error("emergency_halt_triggered", trigger=trigger)

#         await self._executor.cancel_pending(reason="kill_switch")

#         for trade in list(self._executor.open_trades):
#             log.warning("emergency_closing_position",
#                           contract_id=trade.contract_id)
#             await self._executor.close_for_structural_exit(trade.contract_id)

#         if not self._sm.is_halted:
#             await self._sm.transition(
#                 MachineState.HALTED_DAILY,
#                 reason="kill_switch_activated",
#                 epoch=0,
#             )

#         log.error("bot_emergency_halted",
#                    instruction="redis-cli DEL control:kill_switch then restart")

#     # ── §9.2 Graceful shutdown ────────────────────────────────────────────────

#     async def _graceful_shutdown(self) -> None:
#         """
#         Ordered shutdown sequence (blueprint §9.2):
#           1. Cancel pending limit order
#           2. Save Redis snapshot
#           3. Close WebSocket
#           4. Cancel asyncio tasks
#         """
#         log.info("bot_shutdown_starting")

#         # 1. Cancel pending order (do NOT close open positions — Deriv SL/TP protects them)
#         if self._executor:
#             await self._executor.cancel_pending(reason="graceful_shutdown")
#             open_count = len(self._executor.open_trades)
#             if open_count:
#                 log.info("shutdown_open_positions_protected_by_deriv_sl_tp",
#                           count=open_count)

#         # 2. Redis snapshot
#         if self._store:
#             try:
#                 await self._store.save_snapshot({
#                     "state":   self._sm.state.value if self._sm else "SCANNING",
#                     "balance": str(self._current_balance),
#                 })
#             except Exception as exc:
#                 log.error("redis_snapshot_failed", error=str(exc))

#         # 3. WebSocket
#         await self._connection.shutdown()

#         # 4. Tasks
#         for task in self._tasks:
#             if not task.done():
#                 task.cancel()
#                 try:
#                     await task
#                 except asyncio.CancelledError:
#                     pass

#         log.info("bot_shutdown_complete",
#                   ticks_processed=self._tick_count,
#                   reconnects=self._reconnection.reconnect_count)


# # ─────────────────────────────────────────────────────────────────────────────
# # Helpers
# # ─────────────────────────────────────────────────────────────────────────────

# def _msg_type(msg: dict) -> str:
#     for key in ("candles", "ohlc", "tick", "authorize", "balance",
#                 "buy", "sell", "proposal_open_contract",
#                 "contract_update", "transaction", "error"):
#         if key in msg:
#             return key
#     return "unknown"


# # ─────────────────────────────────────────────────────────────────────────────
# # Entry point
# # ─────────────────────────────────────────────────────────────────────────────

# async def main() -> None:
#     # Step 1: Load config
#     cfg = load_config("config.yaml")

#     # Step 2: §8.3 validate ALL parameters — halt on first error batch
#     try:
#         ConfigValidator().validate(cfg)
#     except ConfigValidationError as exc:
#         print(str(exc), file=sys.stderr)
#         sys.exit(1)

#     # Step 3: Logging
#     setup_logging(
#         log_level=cfg.logging.level,
#         log_dir=cfg.logging.log_dir,
#         log_file=cfg.logging.log_file,
#     )
#     log = get_logger(__name__)
#     log.info("r75_bot_startup", version="month_8",
#               symbol=cfg.deriv.symbol, account_type=cfg.account.type)

#     # Step 4: Pre-compile Numba JIT
#     warm_up_numba()
#     warm_up_atr_numba()
#     warm_up_fvg_numba()

#     # Step 5: Launch bot
#     bot = R75Bot(cfg)
#     loop = asyncio.get_running_loop()

#     def _signal_handler():
#         log.info("shutdown_signal_received")
#         asyncio.create_task(bot.shutdown())

#     for sig in (signal.SIGINT, signal.SIGTERM):
#         loop.add_signal_handler(sig, _signal_handler)

#     try:
#         await bot.start()
#     except KeyboardInterrupt:
#         await bot.shutdown()
#     except Exception as exc:
#         log.error("fatal_unhandled_error", error=str(exc), exc_info=True)
#         sys.exit(1)


# if __name__ == "__main__":
#     asyncio.run(main())













# """
# Project path: main.py

# R75 Automated Trading System — Main Entry Point
# =================================================
# Month 3 deliverable: swing point detector and BOS/CHoCH classifier
# integrated into candle close handlers. Numba warmup at startup.

# Startup sequence (Section 9.1 — Month 3 scope):
#   1. Load and validate configuration
#   2. Configure structured logging
#   3. Numba warmup — pre-compile all @njit functions (Section 9.1 Step 9)
#   4. Initialise candle handler, PO3 calculator, and structure classifiers
#   5. Connect to Deriv WebSocket
#   6. Authorize and validate account type
#   7. Subscribe to all streams — triggers historical batch delivery
#   8. Validate data integrity on each historical batch (Section 7.4)
#   9. On each candle close: run swing detection + BOS/CHoCH classification
#      in MTF order (15m before 5m) using analysis locks (Section 7.3)
#   On reconnect: reset candle handler and classifiers, re-bootstrap

# Logging architecture (Section 5.6):
#   structlog bridges through Python stdlib logging — two handlers run:
#     - FileHandler  -> logs/structured/bot_<date>.log  (JSON)
#     - StreamHandler -> stdout  (ConsoleRenderer local, JSON on Railway)

# Usage:
#     source venv/bin/activate
#     python3 main.py
# """

# import asyncio
# import logging
# import os
# import sys
# from datetime import datetime, timezone
# from pathlib import Path

# import yaml
# import structlog
# from dotenv import load_dotenv

# from src.connection.deriv_client      import DerivClient
# from src.connection.candle_handler    import CandleHandler, GRAN_TO_LABEL
# from src.connection.po3_session       import PO3SessionCalculator
# from src.data.integrity               import validate_candle_data, has_critical_issues, format_issues
# from src.strategy.swing_detector      import warmup_swing_detector
# from src.strategy.structure_classifier import StructureClassifier

# # ── Load environment ──────────────────────────────────────────────────────────
# load_dotenv()


# # ── Configure logging — file + console (Section 5.6) ─────────────────────────

# def configure_logging():
#     """
#     Configure structlog to write simultaneously to:
#       - logs/structured/bot_<date>.log  : JSON format, permanent record
#       - stdout                          : JSON on Railway, ConsoleRenderer locally

#     Log level is INFO throughout. DEBUG events are suppressed — they produce
#     thousands of lines per hour from websockets and asyncio internals and add
#     no operational value in production.

#     Third-party library loggers are capped at WARNING so their internal
#     debug/info traffic does not appear in bot logs.

#     Railway detection: if the RAILWAY_ENVIRONMENT env var is present the bot
#     is running on Railway. In that case stdout uses JSON (Railway captures
#     stdout as structured logs and ANSI colour codes corrupt the output).
#     The file handler is omitted on Railway — Railway's filesystem is ephemeral
#     and the log would be lost on every deploy.

#     logs/structured/ is created if it does not exist (local runs only).
#     """
#     import os

#     on_railway = os.environ.get("RAILWAY_ENVIRONMENT") is not None

#     # ── Shared processors — run on every event ────────────────────────────────
#     shared_processors = [
#         structlog.stdlib.add_log_level,
#         structlog.stdlib.add_logger_name,
#         structlog.processors.TimeStamper(fmt="iso"),
#         structlog.stdlib.PositionalArgumentsFormatter(),
#         structlog.processors.StackInfoRenderer(),
#         structlog.processors.ExceptionRenderer(),
#     ]

#     structlog.configure(
#         processors=shared_processors + [
#             structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
#         ],
#         wrapper_class=structlog.stdlib.BoundLogger,
#         context_class=dict,
#         logger_factory=structlog.stdlib.LoggerFactory(),
#     )

#     # ── Root logger — INFO threshold ──────────────────────────────────────────
#     root_logger = logging.getLogger()
#     root_logger.setLevel(logging.INFO)
#     root_logger.handlers.clear()

#     # ── Silence noisy third-party loggers ─────────────────────────────────────
#     # websockets emits one debug line per frame at DEBUG — hundreds per minute.
#     # asyncio emits internal scheduling noise at DEBUG level.
#     # Neither adds operational value; WARNING is sufficient to catch real errors.
#     logging.getLogger("websockets").setLevel(logging.WARNING)
#     logging.getLogger("asyncio").setLevel(logging.WARNING)

#     # ── Console handler ───────────────────────────────────────────────────────
#     console_handler = logging.StreamHandler(sys.stdout)
#     console_handler.setLevel(logging.INFO)

#     if on_railway:
#         # Railway captures stdout — output JSON so logs are machine-parseable
#         # ANSI colour codes from ConsoleRenderer corrupt Railway's log viewer
#         console_formatter = structlog.stdlib.ProcessorFormatter(
#             processors=[
#                 structlog.stdlib.ProcessorFormatter.remove_processors_meta,
#                 structlog.processors.JSONRenderer(),
#             ],
#             foreign_pre_chain=shared_processors,
#         )
#     else:
#         # Local development — human-readable with colours
#         console_formatter = structlog.stdlib.ProcessorFormatter(
#             processors=[
#                 structlog.stdlib.ProcessorFormatter.remove_processors_meta,
#                 structlog.dev.ConsoleRenderer(),
#             ],
#             foreign_pre_chain=shared_processors,
#         )

#     console_handler.setFormatter(console_formatter)
#     root_logger.addHandler(console_handler)

#     # ── File handler — local runs only ────────────────────────────────────────
#     # On Railway the filesystem is ephemeral — file logs are lost on redeploy.
#     # Railway's log viewer captures stdout instead, so no file handler is needed.
#     if not on_railway:
#         log_dir = Path("logs/structured")
#         log_dir.mkdir(parents=True, exist_ok=True)
#         today = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d")
#         log_file = log_dir / f"bot_{today}.log"

#         file_handler = logging.FileHandler(log_file, mode="a", encoding="utf-8")
#         file_handler.setLevel(logging.INFO)
#         file_formatter = structlog.stdlib.ProcessorFormatter(
#             processors=[
#                 structlog.stdlib.ProcessorFormatter.remove_processors_meta,
#                 structlog.processors.JSONRenderer(),
#             ],
#             foreign_pre_chain=shared_processors,
#         )
#         file_handler.setFormatter(file_formatter)
#         root_logger.addHandler(file_handler)
#     else:
#         log_file = None

#     # ── Confirm setup ─────────────────────────────────────────────────────────
#     log = structlog.get_logger()
#     log.info(
#         "logging_configured",
#         environment="railway" if on_railway else "local",
#         log_file=str(log_file) if log_file else "stdout_only",
#         level="INFO",
#     )


# # ── Configuration loader ──────────────────────────────────────────────────────

# def load_config() -> dict:
#     """
#     Load and validate config.yaml.
#     Section 8.3: any missing required value halts the bot with a specific error.
#     """
#     config_path = Path("config/config.yaml")
#     log = structlog.get_logger()

#     if not config_path.exists():
#         log.error("config_not_found", path=str(config_path))
#         sys.exit(1)

#     with open(config_path) as f:
#         config = yaml.safe_load(f)

#     errors = _validate_config(config)
#     if errors:
#         for err in errors:
#             log.error("config_validation_failed", error=err)
#         sys.exit(1)

#     log.info("config_loaded", path=str(config_path))
#     return config


# def _validate_config(config: dict) -> list[str]:
#     """
#     Validate all required config keys and value ranges.
#     Returns list of error strings. Empty = config is valid.
#     """
#     errors = []

#     # Account section
#     if "account" not in config:
#         errors.append("Missing required section: account")
#         return errors

#     acc_type = config["account"].get("type", "")
#     if acc_type not in ("demo", "real"):
#         errors.append(f"account.type must be 'demo' or 'real', got: '{acc_type}'")

#     # Risk section
#     risk = config.get("risk", {})
#     required_risk = {
#         "risk_per_trade_max": (0.001, 0.05),
#         "risk_per_trade_min": (0.001, 0.05),
#         "daily_loss_limit":   (0.01,  0.20),
#         "max_drawdown":       (0.05,  0.50),
#         "min_rr":             (1.0,   5.0),
#         "max_concurrent":     (1,     10),
#     }
#     for key, (lo, hi) in required_risk.items():
#         val = risk.get(key)
#         if val is None:
#             errors.append(f"Missing required risk parameter: {key}")
#         elif not (lo <= val <= hi):
#             errors.append(f"risk.{key} = {val} is outside valid range [{lo}, {hi}]")

#     # Strategy section
#     strategy = config.get("strategy", {})
#     required_strategy = [
#         "swing_n", "sweep_min_wick", "atr_period", "atr_buffer_mult",
#         "order_expiry_min", "sweep_recency_candles", "choch_timeout_candles",
#         "ote_min_fib", "ote_max_fib", "ote_sweet_spot", "zone_reaction_candles",
#     ]
#     for key in required_strategy:
#         if strategy.get(key) is None:
#             errors.append(f"Missing required strategy parameter: {key}")

#     # PO3 section
#     po3 = config.get("po3", {})
#     for key in ["asian_session_start", "asian_session_end", "require_range_break"]:
#         if po3.get(key) is None:
#             errors.append(f"Missing required po3 parameter: {key}")

#     # Candles section
#     candles = config.get("candles", {})
#     for tf in ["4h", "1h", "15m", "5m", "1m"]:
#         if candles.get(tf) is None:
#             errors.append(f"Missing required candles count: candles.{tf}")

#     return errors


# # ── Tick handler ──────────────────────────────────────────────────────────────

# async def handle_tick(tick: dict, po3: PO3SessionCalculator):
#     """
#     Process incoming tick data.
#     Routes to PO3 session calculator for Asian range tracking.
#     In later months also routes to zone touch detection.
#     """
#     price = float(tick.get("quote", 0))
#     epoch = int(tick.get("epoch", 0))

#     if price <= 0 or epoch <= 0:
#         return

#     await po3.on_tick(price, epoch)


# # ── Main ──────────────────────────────────────────────────────────────────────

# async def main():
#     # Step 1 — Configure logging before anything else so all startup
#     # events are captured in the log file
#     configure_logging()

#     log = structlog.get_logger()
#     log.info("r75_bot_starting", version="month_3")

#     # Step 2 — Load and validate configuration
#     config = load_config()
#     log.info(
#         "configuration_validated",
#         account_type=config["account"]["type"],
#         risk_max=config["risk"]["risk_per_trade_max"],
#         risk_min=config["risk"]["risk_per_trade_min"],
#     )

#     # Step 3 — Numba warmup (Section 9.1 Step 9)
#     # Pre-compile all @njit functions before live data arrives.
#     # First call triggers JIT compilation (1-3 seconds). All subsequent
#     # calls return immediately. Must complete before any structural analysis.
#     log.info("numba_warmup_started")
#     warmup_swing_detector()
#     log.info("numba_warmup_complete")

#     # Step 4 — Initialise structure classifiers — one per analysis timeframe
#     # 15m: HTF bias (Section 2.1 — major swing points, premium/discount, draw)
#     # 5m:  Setup timeframe (Section 2.1 — sweep, CHoCH, zone identification)
#     swing_n    = config["strategy"]["swing_n"]
#     atr_period = config["strategy"]["atr_period"]

#     clf_15m = StructureClassifier(label="15m", swing_n=swing_n, atr_period=atr_period)
#     clf_5m  = StructureClassifier(label="5m",  swing_n=swing_n, atr_period=atr_period)

#     log.info(
#         "classifiers_initialised",
#         swing_n=swing_n,
#         atr_period=atr_period,
#         timeframes=["15m", "5m"],
#     )

#     # Step 5 — Initialise PO3 session calculator (Section 7.2)
#     po3 = PO3SessionCalculator(redis_client=None)

#     # Step 6 — Candle close handler (Section 7.1 / 7.3)
#     # Defined as a closure inside main() so it can capture candle_handler,
#     # clf_15m, clf_5m, and log — all of which are local to main().
#     async def _on_candle_closed(label: str, candle: dict):
#         """
#         Called by CandleHandler when a candle is confirmed closed.
#         MTF ordering 4H > 1H > 15m > 5m > 1m is enforced by the drain debounce
#         in CandleHandler — higher timeframes are always emitted before lower.

#         Section 7.3: 15m acquires its own analysis lock before running.
#         5m acquires the 15m lock first (waits for any concurrent 15m update
#         to complete), then acquires its own 5m lock before running.
#         """
#         # Route 4H close to PO3 calculator
#         if label == "4h":
#             await po3.on_4h_candle_close(candle)

#         log.info(
#             "candle_closed_received",
#             timeframe=label,
#             epoch=candle["epoch"],
#             open=candle["open"],
#             high=candle["high"],
#             low=candle["low"],
#             close=candle["close"],
#         )

#         # ── 15m structural analysis — HTF bias ───────────────────────────────
#         if label == "15m":
#             async with candle_handler.get_analysis_lock("15m"):
#                 df = candle_handler.get_dataframe("15m")
#                 clf_15m.update(df)

#         # ── 5m structural analysis — setup timeframe ─────────────────────────
#         # Acquires 15m lock first so any concurrent 15m update finishes before
#         # the 5m classifier runs (Section 7.3 HTF-before-LTF guarantee).
#         elif label == "5m":
#             async with candle_handler.get_analysis_lock("15m"):
#                 pass
#             async with candle_handler.get_analysis_lock("5m"):
#                 df = candle_handler.get_dataframe("5m")
#                 clf_5m.update(df)

#     candle_handler = CandleHandler(on_candle_closed=_on_candle_closed)

#     async def _on_tick(tick: dict):
#         await handle_tick(tick, po3)

#     async def _on_candle(ohlc: dict):
#         await candle_handler.handle(ohlc)

#     async def _on_candle_historical_batch(candles: list, granularity: int):
#         """
#         Section 7.2: historical batch from Deriv's initial candles response.
#         Routes to handle_historical_batch() — does NOT fire on_candle_closed.

#         Section 7.4 + Section 9.1 Step 7: run all six integrity checks on
#         the loaded DataFrame. Halt if any critical issue is found.
#         """
#         await candle_handler.handle_historical_batch(candles, granularity)

#         label = GRAN_TO_LABEL.get(granularity)
#         df    = candle_handler.get_dataframe(label)

#         if df is not None and label is not None:
#             issues = validate_candle_data(df, granularity)

#             if issues:
#                 for issue in issues:
#                     level = "error" if issue["severity"] == "critical" else "warning"
#                     getattr(log, level)(
#                         "integrity_issue",
#                         timeframe=label,
#                         check=issue["check"],
#                         severity=issue["severity"],
#                         description=issue["description"],
#                         count=issue["count"],
#                         examples=issue["examples"],
#                     )

#                 if has_critical_issues(issues):
#                     log.error(
#                         "integrity_critical_halt",
#                         timeframe=label,
#                         summary=format_issues(issues),
#                     )
#                     sys.exit(1)
#             else:
#                 log.info(
#                     "integrity_passed",
#                     timeframe=label,
#                     rows=len(df),
#                 )

#     async def _on_reconnect():
#         """
#         Section 9.3 step d: called after every successful reconnect.
#         Resets candle handler and structure classifiers so the fresh
#         historical batches replace stale pre-disconnect state cleanly.
#         """
#         candle_handler.reset()
#         clf_15m.reset()
#         clf_5m.reset()

#     # Step 6 — Initialise Deriv client
#     client = DerivClient(
#         config=config,
#         on_tick=_on_tick,
#         on_candle=_on_candle,
#         on_candle_historical_batch=_on_candle_historical_batch,
#         on_reconnect=_on_reconnect,
#     )

#     # Step 7 — Status logger — logs candle handler and PO3 status every 5 minutes
#     # log_status() calls structlog which now routes to both file and console
#     async def _status_loop():
#         while True:
#             await asyncio.sleep(300)
#             candle_handler.log_status()
#             po3.log_status()

#     # Run client and status logger concurrently
#     await asyncio.gather(
#         client.run(),
#         _status_loop(),
#     )


# if __name__ == "__main__":
#     asyncio.run(main())




"""
Project path: main.py

R75 Automated Trading System — Main Entry Point
=================================================
Month 3 deliverable: swing point detector and BOS/CHoCH classifier
integrated into candle close handlers. Numba warmup at startup.

Startup sequence (Section 9.1 — Month 3 scope):
  1. Load and validate configuration
  2. Configure structured logging
  3. Numba warmup — pre-compile all @njit functions (Section 9.1 Step 9)
  4. Initialise candle handler, PO3 calculator, and structure classifiers
  5. Connect to Deriv WebSocket
  6. Authorize and validate account type
  7. Subscribe to all streams — triggers historical batch delivery
  8. Validate data integrity on each historical batch (Section 7.4)
  9. On each candle close: run swing detection + BOS/CHoCH classification
     in MTF order (15m before 5m) using analysis locks (Section 7.3)
  On reconnect: reset candle handler and classifiers, re-bootstrap

Logging architecture (Section 5.6):
  structlog bridges through Python stdlib logging — two handlers run:
    - FileHandler  -> logs/structured/bot_<date>.log  (JSON)
    - StreamHandler -> stdout  (ConsoleRenderer local, JSON on Railway)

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

from src.connection.deriv_client      import DerivClient
from src.connection.candle_handler    import CandleHandler, GRAN_TO_LABEL
from src.connection.po3_session       import PO3SessionCalculator
from src.data.integrity               import validate_candle_data, has_critical_issues, format_issues
from src.strategy.swing_detector      import warmup_swing_detector
from src.strategy.structure_classifier import StructureClassifier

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


# ── Main ──────────────────────────────────────────────────────────────────────

async def main():
    # Step 1 — Configure logging before anything else so all startup
    # events are captured in the log file
    configure_logging()

    log = structlog.get_logger()
    log.info("r75_bot_starting", version="month_3")

    # Step 2 — Load and validate configuration
    config = load_config()
    log.info(
        "configuration_validated",
        account_type=config["account"]["type"],
        risk_max=config["risk"]["risk_per_trade_max"],
        risk_min=config["risk"]["risk_per_trade_min"],
    )

    # Step 3 — Numba warmup (Section 9.1 Step 9)
    # Pre-compile all @njit functions before live data arrives.
    # First call triggers JIT compilation (1-3 seconds). All subsequent
    # calls return immediately. Must complete before any structural analysis.
    log.info("numba_warmup_started")
    warmup_swing_detector()
    log.info("numba_warmup_complete")

    # Step 4 — Initialise structure classifiers — one per analysis timeframe
    # 15m: HTF bias (Section 2.1 — major swing points, premium/discount, draw)
    # 5m:  Setup timeframe (Section 2.1 — sweep, CHoCH, zone identification)
    swing_n    = config["strategy"]["swing_n"]
    atr_period = config["strategy"]["atr_period"]

    clf_4h  = StructureClassifier(label="4h",  swing_n=swing_n, atr_period=atr_period)
    clf_1h  = StructureClassifier(label="1h",  swing_n=swing_n, atr_period=atr_period)
    clf_15m = StructureClassifier(label="15m", swing_n=swing_n, atr_period=atr_period)
    clf_5m  = StructureClassifier(label="5m",  swing_n=swing_n, atr_period=atr_period)

    log.info(
        "classifiers_initialised",
        swing_n=swing_n,
        atr_period=atr_period,
        timeframes=["4h", "1h", "15m", "5m"],
    )

    # Step 5 — Initialise PO3 session calculator (Section 7.2)
    po3 = PO3SessionCalculator(redis_client=None)

    # Step 6 — Candle close handler (Section 7.1 / 7.3)
    # Defined as a closure inside main() so it can capture candle_handler,
    # clf_15m, clf_5m, and log — all of which are local to main().
    async def _on_candle_closed(label: str, candle: dict):
        """
        Called by CandleHandler when a candle is confirmed closed.
        MTF ordering 4H > 1H > 15m > 5m > 1m is enforced by the drain debounce
        in CandleHandler — higher timeframes are always emitted before lower.

        Section 7.3 lock chain:
          4H  acquires its own lock.
          1H  waits for any concurrent 4H update, then acquires 1H lock.
          15m waits for any concurrent 1H update, then acquires 15m lock.
          5m  waits for any concurrent 15m update, then acquires 5m lock.
        This guarantees every higher-timeframe bias is fully written before any
        lower-timeframe analysis that depends on it begins.
        """
        # Route 4H close to PO3 calculator first (updates h4 range keys in Redis)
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

        # ── 4H structural analysis — master trend (Section 7.3 Processing Order 1) ─
        # Acquires its own lock. 1H/15m/5m all wait on this indirectly through
        # the chained lock acquisition below.
        if label == "4h":
            async with candle_handler.get_analysis_lock("4h"):
                df = candle_handler.get_dataframe("4h")
                clf_4h.update(df)

        # ── 1H structural analysis — institutional context (Processing Order 2) ────
        # Waits for any concurrent 4H update to complete before running.
        elif label == "1h":
            async with candle_handler.get_analysis_lock("4h"):
                pass
            async with candle_handler.get_analysis_lock("1h"):
                df = candle_handler.get_dataframe("1h")
                clf_1h.update(df)

        # ── 15m structural analysis — HTF bias (Processing Order 3) ─────────────
        # Waits for any concurrent 1H update (which itself waited for 4H).
        elif label == "15m":
            async with candle_handler.get_analysis_lock("1h"):
                pass
            async with candle_handler.get_analysis_lock("15m"):
                df = candle_handler.get_dataframe("15m")
                clf_15m.update(df)

        # ── 5m structural analysis — setup timeframe (Processing Order 4) ────────
        # Waits for any concurrent 15m update (which itself waited for 1H and 4H).
        elif label == "5m":
            async with candle_handler.get_analysis_lock("15m"):
                pass
            async with candle_handler.get_analysis_lock("5m"):
                df = candle_handler.get_dataframe("5m")
                clf_5m.update(df)

    candle_handler = CandleHandler(on_candle_closed=_on_candle_closed)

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

        Section 7.2 Step 2 + Section 9.1 Step 8: run full structural analysis
        on bootstrap data so classifiers have historical context before the
        first live candle arrives. 15m acquires its own lock. 5m waits for
        the 15m lock first (Section 7.3 MTF ordering).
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

            # Section 9.1 Step 8 / Section 7.2 Step 2:
            # Run structural analysis on bootstrap data before live data arrives.
            # Full MTF lock chain: 4H → 1H → 15m → 5m (Section 7.3).
            if label == "4h":
                async with candle_handler.get_analysis_lock("4h"):
                    clf_4h.update(df)
                    log.info(
                        "bootstrap_analysis_complete",
                        timeframe="4h",
                        rows=len(df),
                        bias=clf_4h.state.bias,
                        swing_highs=len(clf_4h.state.swing_highs),
                        swing_lows=len(clf_4h.state.swing_lows),
                    )

            elif label == "1h":
                # Wait for any concurrent 4H bootstrap to complete first
                async with candle_handler.get_analysis_lock("4h"):
                    pass
                async with candle_handler.get_analysis_lock("1h"):
                    clf_1h.update(df)
                    log.info(
                        "bootstrap_analysis_complete",
                        timeframe="1h",
                        rows=len(df),
                        bias=clf_1h.state.bias,
                        swing_highs=len(clf_1h.state.swing_highs),
                        swing_lows=len(clf_1h.state.swing_lows),
                    )

            elif label == "15m":
                # Wait for any concurrent 1H bootstrap to complete first
                async with candle_handler.get_analysis_lock("1h"):
                    pass
                async with candle_handler.get_analysis_lock("15m"):
                    clf_15m.update(df)
                    log.info(
                        "bootstrap_analysis_complete",
                        timeframe="15m",
                        rows=len(df),
                        bias=clf_15m.state.bias,
                        swing_highs=len(clf_15m.state.swing_highs),
                        swing_lows=len(clf_15m.state.swing_lows),
                    )

            elif label == "5m":
                # Wait for any concurrent 15m bootstrap to complete first
                async with candle_handler.get_analysis_lock("15m"):
                    pass
                async with candle_handler.get_analysis_lock("5m"):
                    clf_5m.update(df)
                    log.info(
                        "bootstrap_analysis_complete",
                        timeframe="5m",
                        rows=len(df),
                        bias=clf_5m.state.bias,
                        swing_highs=len(clf_5m.state.swing_highs),
                        swing_lows=len(clf_5m.state.swing_lows),
                    )

    async def _on_reconnect():
        """
        Section 9.3 step d: called after every successful reconnect.
        Resets candle handler and all four structure classifiers so the
        fresh historical batches replace stale pre-disconnect state cleanly.
        Full MTF lock chain (4H → 1H → 15m → 5m) re-established after
        bootstrap completes.
        """
        candle_handler.reset()
        clf_4h.reset()
        clf_1h.reset()
        clf_15m.reset()
        clf_5m.reset()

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