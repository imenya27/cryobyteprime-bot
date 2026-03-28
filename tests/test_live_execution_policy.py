"""Execution policy resolution tests for the live strategy runner."""

from __future__ import annotations

from main_strategy_live import resolve_execution_policy


def test_policy_defaults_to_detect_only() -> None:
    mode, enabled, reason = resolve_execution_policy(
        account_type="demo",
        requested_mode=None,
        auto_execute_on_demo=False,
    )
    assert mode == "detect_only"
    assert enabled is False
    assert reason == "detect_only_default"


def test_policy_auto_executes_on_demo_when_flag_enabled() -> None:
    mode, enabled, reason = resolve_execution_policy(
        account_type="demo",
        requested_mode="detect_only",
        auto_execute_on_demo=True,
    )
    assert mode == "execute_live"
    assert enabled is True
    assert reason == "auto_execute_on_demo"


def test_policy_blocks_execute_live_for_real_account() -> None:
    mode, enabled, reason = resolve_execution_policy(
        account_type="real",
        requested_mode="execute_live",
        auto_execute_on_demo=True,
    )
    assert mode == "detect_only"
    assert enabled is False
    assert reason == "blocked_non_demo_account"


def test_policy_allows_explicit_execute_live_for_demo() -> None:
    mode, enabled, reason = resolve_execution_policy(
        account_type="demo",
        requested_mode="execute_live",
        auto_execute_on_demo=False,
    )
    assert mode == "execute_live"
    assert enabled is True
    assert reason == "explicit_execute_live_demo"
