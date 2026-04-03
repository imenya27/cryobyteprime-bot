# Strategy Invariants (Model A / Model B)

This document summarizes decision invariants and confluence rules used by the
live/backtest pipeline. It is intended as the single reference for contributors.

## Shared Invariants
1. **HTF Bias Alignment**
   - H1 bias must be non-neutral and must align with M15 bias.
2. **Draw-on-Liquidity**
   - Targets are drawn to the next EQH/EQL; risk is evaluated against that target.
3. **Risk Floors**
   - Signals must meet minimum RR and risk-sizing constraints before activation.

## Model A (Pre-sweep Confluence)
1. **Pool Eligibility**
   - Only high-confluence pools are eligible (score >= `CONFLUENCE_MIN`).
2. **Direction**
   - SSL -> BUY, BSL -> SELL.
3. **Stop Loss**
   - Structural SL from pool sweep logic (see `risk/stop_loss.py`).
4. **TP Ladder**
   - TP1/TP2/TP3/TP4 derived from IRL/ERL with capped ladder to avoid runaway R.

## Model B (Sweep + CHoCH)
1. **Sweep Confirmation**
   - Sweep must be visible in LTF candles after the sweep timestamp.
2. **CHoCH Window**
   - `CHOCH_WINDOW_MIN <= bars_after_sweep <= CHOCH_WINDOW_MAX`.
3. **Entry Trigger**
   - Nearest FVG midpoint; fallback to most recent OB midpoint.
4. **TP Ladder**
   - Minimum 2R runner enforced with ladder caps applied.

## Optional Filters (If Enabled)
1. **VWAP Filter**
   - BUY requires entry >= VWAP, SELL requires entry <= VWAP.
2. **Volume Delta Filter**
   - BUY requires positive delta ratio above threshold,
     SELL requires negative delta ratio below threshold.

## Confluence Rules
Confluence scoring aggregates:
- Liquidity sweep strength
- FVG/OB alignment
- Structure bias alignment
- Draw-on-liquidity validity

See `analysis/confluence.py` for the weighted scoring breakdown.
