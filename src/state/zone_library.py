"""
Project path: src/state/zone_library.py

Zone Library — Redis Zone Storage, Retrieval, and Pruning
==========================================================
Blueprint Sections 7.3 Step 4, 8.5, 15.3 — Month 5: State Machine + Redis

Responsibilities:
  - Write all active zones (OBs with CAUSING flags, FVGs, IFVGs) to Redis
    after every bootstrap and zone detection cycle
  - Read active zones from Redis for state machine evaluation
  - Prune zones on every 15-minute candle close per Section 8.5 rules
  - Downgrade Causing OB status when 15m CHoCH flips the bias

Zone storage format in Redis (hash per zone):
  Key:   zone:{zone_id}
  Fields:
    type          — OB / FVG / IFVG / BREAKER
    direction     — BULLISH / BEARISH
    top           — upper boundary (float string)
    bottom        — lower boundary (float string)
    midpoint      — (top+bottom)/2 (float string)
    is_causing    — "1" or "0" (OB only)
    status        — FRESH / MITIGATED / INVALID / BREAKER
    origin_epoch  — epoch of the origin candle (int string)
    created_ts    — unix timestamp when added to library (int string)

Active zone index:
  Key:   zone:active
  Type:  Redis SET — contains all active zone IDs

Pruning rules (Section 8.5) — run on every 15m close:
  1. Distance: remove if nearest boundary > 3x daily ATR from current price
  2. Age:      remove if in library > 48 hours without mitigation
  3. Status:   archive MITIGATED/INVALID zones (move from Redis to PostgreSQL)
  4. Causing OB downgrade: downgrade CAUSING flag when 15m CHoCH flips bias

Note: The bot never writes directly to PostgreSQL during live operation.
      Zone archival records are emitted to the Redis Stream via emit_event.py
      and consumed by the PG Writer Service (Section 15.1).
"""

from __future__ import annotations

import time
import uuid
from typing import Optional, TYPE_CHECKING

import structlog

from src.state.redis_client import RedisClient
from src.persistence.emit_event import EV_ZONE_ARCHIVED

if TYPE_CHECKING:
    from src.persistence.emit_event import EventEmitter

log = structlog.get_logger()


class ZoneLibrary:
    """
    Manages the active zone library in Redis.

    One instance used per bot session. Stateless between calls — all
    persistent state lives in Redis. The in-memory cache of active zone IDs
    is rebuilt from Redis at bootstrap and kept in sync on every update.

    Usage:
        zl = ZoneLibrary(redis_client=rc)
        await zl.bootstrap()
        zone_id = await zl.add_zone(zone_dict)
        active = await zl.get_active_zones()
        await zl.prune(current_price=1500.0, daily_atr=200.0)
    """

    ACTIVE_INDEX_KEY = "zone:active"

    def __init__(self, redis_client: RedisClient, emitter: "EventEmitter | None" = None):
        self._rc  = redis_client
        self._log = log.bind(component="zone_library")
        self._emitter = emitter

    async def _emit_zone_archived(self, zone: dict, status: str, reason: str) -> None:
        if self._emitter is None:
            return
        payload = {
            "zone_id": zone.get("zone_id"),
            "type": zone.get("type"),
            "direction": zone.get("direction"),
            "top": zone.get("top"),
            "bottom": zone.get("bottom"),
            "midpoint": zone.get("midpoint"),
            "is_causing": zone.get("is_causing"),
            "origin_epoch": zone.get("origin_epoch"),
            "created_ts": zone.get("created_ts"),
            "status": status,
            "reason": reason,
            "ts": int(time.time()),
        }
        try:
            await self._emitter.emit(EV_ZONE_ARCHIVED, payload)
        except Exception as exc:  # pragma: no cover - telemetry only
            self._log.warning(
                "zone_archive_emit_failed",
                zone_id=zone.get("zone_id"),
                error=str(exc),
            )

    # ── Bootstrap ──────────────────────────────────────────────────────────────

    async def clear_all(self) -> None:
        """
        Clear all zones from Redis. Called at bootstrap (Section 7.3 Step 4)
        before repopulating from fresh structural analysis.
        """
        zone_ids = await self._rc.client.smembers(self.ACTIVE_INDEX_KEY)
        if zone_ids:
            pipe = self._rc.pipeline()
            for zid in zone_ids:
                pipe.delete(f"zone:{zid}")
            pipe.delete(self.ACTIVE_INDEX_KEY)
            await pipe.execute()
        self._log.info("zone_library_cleared")

    # ── Add zone ───────────────────────────────────────────────────────────────

    async def add_zone(self, zone: dict) -> str:
        """
        Add a zone to the Redis library.

        Args:
            zone: dict with keys:
                type        — "OB" / "FVG" / "IFVG" / "BREAKER"
                direction   — "BULLISH" / "BEARISH"
                top         — float
                bottom      — float
                is_causing  — bool (OB only, default False)
                status      — "FRESH" (default)
                origin_epoch— int
                zone_id     — str (optional — generated if absent)

        Returns:
            zone_id string.
        """
        zone_id   = zone.get("zone_id") or str(uuid.uuid4())[:8]
        top       = float(zone["top"])
        bottom    = float(zone["bottom"])
        midpoint  = (top + bottom) / 2.0

        mapping = {
            "type":         zone.get("type",      "FVG"),
            "direction":    zone.get("direction",  "BULLISH"),
            "top":          str(top),
            "bottom":       str(bottom),
            "midpoint":     str(midpoint),
            "is_causing":   "1" if zone.get("is_causing", False) else "0",
            "status":       zone.get("status", "FRESH"),
            "origin_epoch": str(zone.get("origin_epoch", 0)),
            "created_ts":   str(int(time.time())),
            "swept":        "0",       # set to "1" when liquidity is confirmed swept
            "swept_ts":     "0",       # epoch when swept=1 was set
            "candles_since_swept": "0",# incremented on every 5m close after swept
        }

        pipe = self._rc.pipeline()
        pipe.hset(f"zone:{zone_id}", mapping=mapping)
        pipe.sadd(self.ACTIVE_INDEX_KEY, zone_id)
        await pipe.execute()

        self._log.info(
            "zone_added",
            zone_id=zone_id,
            type=mapping["type"],
            direction=mapping["direction"],
            top=top,
            bottom=bottom,
            is_causing=mapping["is_causing"],
        )
        return zone_id

    # ── Read zones ─────────────────────────────────────────────────────────────

    async def get_active_zones(self) -> list[dict]:
        """
        Return all active (FRESH and BREAKER) zones as a list of dicts.
        Each dict includes the zone_id field.
        """
        zone_ids = await self._rc.client.smembers(self.ACTIVE_INDEX_KEY)
        if not zone_ids:
            return []

        pipe = self._rc.pipeline()
        for zid in zone_ids:
            pipe.hgetall(f"zone:{zid}")
        results = await pipe.execute()

        zones = []
        for zid, fields in zip(zone_ids, results):
            if not fields:
                continue
            if fields.get("status") not in ("FRESH", "BREAKER"):
                continue
            zone = dict(fields)
            zone["zone_id"]              = zid
            zone["top"]                  = float(zone["top"])
            zone["bottom"]               = float(zone["bottom"])
            zone["midpoint"]             = float(zone["midpoint"])
            zone["origin_epoch"]         = int(zone["origin_epoch"])
            zone["created_ts"]           = int(zone["created_ts"])
            zone["is_causing"]           = zone["is_causing"] == "1"
            zone["swept"]                = zone.get("swept", "0") == "1"
            zone["candles_since_swept"]  = int(zone.get("candles_since_swept", "0"))
            zones.append(zone)
        return zones

    async def get_causing_ob(self, direction: str) -> Optional[dict]:
        """
        Return the Causing OB for the given direction, or None.
        Used by the state machine (Month 6) to find the entry zone.
        """
        zones = await self.get_active_zones()
        for z in zones:
            if (z["type"] == "OB"
                    and z["is_causing"]
                    and z["direction"] == direction
                    and z["status"] == "FRESH"):
                return z
        return None

    async def get_zone(self, zone_id: str) -> Optional[dict]:
        """Return a single zone by ID, or None if not found."""
        fields = await self._rc.hgetall(f"zone:{zone_id}")
        if not fields:
            return None
        zone = dict(fields)
        zone["zone_id"]      = zone_id
        zone["top"]          = float(zone["top"])
        zone["bottom"]       = float(zone["bottom"])
        zone["midpoint"]     = float(zone["midpoint"])
        zone["origin_epoch"] = int(zone["origin_epoch"])
        zone["created_ts"]   = int(zone["created_ts"])
        zone["is_causing"]   = zone["is_causing"] == "1"
        return zone

    # ── Update zone status ─────────────────────────────────────────────────────

    async def update_zone_status(self, zone_id: str, status: str) -> None:
        """
        Update zone status (FRESH → MITIGATED / INVALID / BREAKER).
        MITIGATED and INVALID zones are removed from the active index
        — they are archived via emit_event to PostgreSQL by the PG Writer.
        """
        await self._rc.client.hset(f"zone:{zone_id}", "status", status)
        if status in ("MITIGATED", "INVALID"):
            await self._rc.client.srem(self.ACTIVE_INDEX_KEY, zone_id)
            self._log.info("zone_archived", zone_id=zone_id, status=status)
            zone = await self.get_zone(zone_id)
            if zone is not None:
                await self._emit_zone_archived(zone, status=status, reason="status_update")

    async def downgrade_causing_obs(self) -> int:
        """
        Downgrade all Causing OBs to regular OB status.

        Blueprint Section 8.5: Causing OBs from prior structural context are
        downgraded to regular OB when a new CHoCH flips the 15-min bias.
        Called by the state machine when a new CHoCH is confirmed.

        Returns count of zones downgraded.
        """
        zones = await self.get_active_zones()
        count = 0
        for z in zones:
            if z["type"] == "OB" and z["is_causing"]:
                await self._rc.client.hset(f"zone:{z['zone_id']}", "is_causing", "0")
                count += 1
        if count:
            self._log.info("causing_obs_downgraded", count=count)
        return count

    # ── Zone pruning (Section 8.5) ─────────────────────────────────────────────

    async def prune(
        self,
        current_price: float,
        daily_atr:     float,
        atr_distance_mult: float = 3.0,
        max_age_hours:     float = 48.0,
    ) -> dict:
        """
        Prune the zone library. Run on every 15-minute candle close.

        Blueprint Section 8.5 — four pruning rules:
          1. Distance: remove zones whose nearest boundary is > 3x daily ATR
             from current price.
          2. Age: remove zones in library > 48 hours without mitigation.
          3. Status: MITIGATED/INVALID zones already removed by update_zone_status().
          4. Causing OB downgrade: handled separately by downgrade_causing_obs().

        This method handles rules 1 and 2 only.

        Args:
            current_price     : current 5m close price
            daily_atr         : current daily ATR value
            atr_distance_mult : distance threshold multiplier (config: 3.0)
            max_age_hours     : maximum zone age in hours (config: 48)

        Returns:
            dict with keys: distance_pruned, age_pruned, total_pruned
        """
        zones = await self.get_active_zones()
        distance_pruned = age_pruned = 0
        now        = int(time.time())
        max_age_s  = int(max_age_hours * 3600)
        max_dist   = daily_atr * atr_distance_mult

        for z in zones:
            zid = z["zone_id"]

            # Rule 1: distance pruning
            dist_top = abs(current_price - z["top"])
            dist_bot = abs(current_price - z["bottom"])
            nearest  = min(dist_top, dist_bot)
            if nearest > max_dist:
                await self._rc.client.srem(self.ACTIVE_INDEX_KEY, zid)
                await self._rc.client.hset(f"zone:{zid}", "status", "INVALID")
                distance_pruned += 1
                self._log.info("zone_distance_pruned",
                               zone_id=zid, nearest=nearest, max_dist=max_dist)
                await self._emit_zone_archived(z, status="INVALID", reason="distance_prune")
                continue

            # Rule 2: age pruning
            age_s = now - z["created_ts"]
            if age_s > max_age_s:
                await self._rc.client.srem(self.ACTIVE_INDEX_KEY, zid)
                await self._rc.client.hset(f"zone:{zid}", "status", "INVALID")
                age_pruned += 1
                self._log.info("zone_age_pruned",
                               zone_id=zid, age_hours=age_s/3600)
                await self._emit_zone_archived(z, status="INVALID", reason="age_prune")

        total = distance_pruned + age_pruned
        if total:
            self._log.info("zone_pruning_complete",
                           distance_pruned=distance_pruned,
                           age_pruned=age_pruned,
                           total_pruned=total)
        return {
            "distance_pruned": distance_pruned,
            "age_pruned":      age_pruned,
            "total_pruned":    total,
        }

    async def mark_swept(self, zone_id: str, epoch: int) -> None:
        """
        Mark a liquidity pool zone as swept.
        Blueprint Section 8.5 Rule 4: set swept=TRUE when liquidity confirmed swept.
        The zone will be removed after triggering a CHoCH or after 20 subsequent
        candles without a CHoCH.

        Args:
            zone_id : zone to mark as swept
            epoch   : epoch when the sweep was confirmed
        """
        await self._rc.client.hset(f"zone:{zone_id}", mapping={
            "swept":    "1",
            "swept_ts": str(epoch),
            "candles_since_swept": "0",
        })
        self._log.info("zone_marked_swept", zone_id=zone_id, epoch=epoch)

    async def prune_swept_liquidity(
        self,
        choch_fired:    bool,
        stale_candles:  int = 20,
    ) -> int:
        """
        Blueprint Section 8.5 Rule 4 — Swept Liquidity Cleanup.
        Run on every 5m candle close.

        Remove liquidity pool zones marked swept=TRUE when:
          (a) A CHoCH has fired this candle (distribution leg confirmed), OR
          (b) 20 subsequent 5m candles have elapsed without a CHoCH.

        Args:
            choch_fired   : True if a CHoCH fired on this 5m candle close
            stale_candles : candles to wait before removing if no CHoCH (default 20)

        Returns:
            Count of zones removed.
        """
        zones   = await self.get_active_zones()
        removed = 0

        for z in zones:
            if not z.get("swept", False):
                continue

            zid = z["zone_id"]

            if choch_fired:
                # CHoCH fired — remove immediately
                await self._rc.client.srem(self.ACTIVE_INDEX_KEY, zid)
                await self._rc.client.hset(f"zone:{zid}", "status", "MITIGATED")
                removed += 1
                self._log.info("swept_zone_removed_choch", zone_id=zid)
                await self._emit_zone_archived(z, status="MITIGATED", reason="swept_choch")
            else:
                # Increment candles_since_swept counter
                current = int(z.get("candles_since_swept", 0))
                new_count_val = current + 1
                await self._rc.client.hset(
                    f"zone:{zid}", "candles_since_swept", str(new_count_val)
                )
                if new_count_val >= stale_candles:
                    # 20 candles elapsed without CHoCH — remove
                    await self._rc.client.srem(self.ACTIVE_INDEX_KEY, zid)
                    await self._rc.client.hset(f"zone:{zid}", "status", "INVALID")
                    removed += 1
                    self._log.info("swept_zone_removed_stale",
                                   zone_id=zid,
                                   candles_since_swept=new_count_val)
                    await self._emit_zone_archived(z, status="INVALID", reason="swept_stale")

        return removed

    async def count_active(self) -> int:
        """Return count of active zones in the library."""
        return await self._rc.client.scard(self.ACTIVE_INDEX_KEY)
