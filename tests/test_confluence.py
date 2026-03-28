"""Confluence scorer tests."""

from __future__ import annotations

from analysis.confluence import ConfluenceScorer
from analysis.imbalance import FVG
from analysis.liquidity import LiquidityPool
from analysis.order_blocks import OrderBlock
from analysis.structure import TrendBias
from tests.fixtures.sample_candles import make_bullish_sequence


def _sample_pool():
    return LiquidityPool(level=105.0, type="SSL", strength=2, formed_index=0, is_swept=False, sweep_index=None, timeframe="M15")


def test_each_detector_returns_bool():
    pool = _sample_pool()
    erl = LiquidityPool(level=120.0, type="BSL", strength=3, formed_index=0, is_swept=False, sweep_index=None, timeframe="H1")
    fvg = FVG(104.0, 100.0, 102.0, "BULLISH", 1, False, 400.0, "M15")
    ob = OrderBlock(106.0, 103.0, 104.5, "BULLISH", 1, False, 0.8, "M15")
    candles = make_bullish_sequence(20, 100, 0.2)
    irl = [pool]
    assert isinstance(ConfluenceScorer.htf_draw_confirmed(pool, erl, TrendBias.BULLISH, current_price=100.0), bool)
    assert isinstance(ConfluenceScorer.imbalance_on_other_side(pool, [fvg]), bool)
    assert isinstance(ConfluenceScorer.is_inducement(pool, irl), bool)
    assert isinstance(ConfluenceScorer.mss_with_unmitigated_ob(pool, [ob], candles), bool)
    assert isinstance(ConfluenceScorer.power_of_three_context(candles), bool)
    assert isinstance(ConfluenceScorer.ote_zone_alignment(pool, 95.0, 120.0), bool)


def test_score_counts_true_detectors():
    pool = _sample_pool()
    htf = make_bullish_sequence(30, 100, 0.2)
    mtf = make_bullish_sequence(30, 100, 0.2)
    ltf = make_bullish_sequence(30, 100, 0.2)
    erl = LiquidityPool(level=130.0, type="BSL", strength=3, formed_index=0, is_swept=False, sweep_index=None, timeframe="H1")
    fvg = FVG(104.0, 100.0, 102.0, "BULLISH", 1, False, 400.0, "M15")
    ob = OrderBlock(106.0, 103.0, 104.5, "BULLISH", 1, False, 0.8, "M15")
    result = ConfluenceScorer.score_pool(pool, htf, mtf, ltf, [fvg], [ob], [pool], erl)
    assert result.score == sum(1 for v in result.breakdown.values() if v)


def test_recommendation_matches_thresholds():
    assert ConfluenceScorer._recommendation(5).startswith("STRONG")
    assert ConfluenceScorer._recommendation(4).startswith("GOOD")
    assert ConfluenceScorer._recommendation(3).startswith("MINIMUM")
    assert ConfluenceScorer._recommendation(2).startswith("SKIP")

