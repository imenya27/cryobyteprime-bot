# Mode C & D Implementation Prompt

## 🎯 Goal
Implement Modes C and D for the r75_automation_trading project. Mode C replicates Mode A's pre-sweep confluence strategy on 4H/1H/15M timeframes. Mode D replicates Mode B's sweep + CHoCH strategy on 4H/1H/15M timeframes. Ensure full integration with the existing pipeline, including bias alignment, entry logic, and testing.

## 📝 Context
- **Existing Modes**: A (H1/M15/M1, pre-sweep), B (H1/M15/M1, sweep+CHoCH).
- **New Modes**: C (4H/1H/15M, Mode A logic), D (4H/1H/15M, Mode B logic).
- **Architecture**: Modular entry classes in `entry/`, config in `config.py`, runner in `main_strategy_live.py`.
- **Data**: 4H, 1H, 15M candles available in `data/` (confirmed via backtest run).

## 🛠️ Task Breakdown

### 1. Update Configuration
- Add timeframe constants to `config.py`:
  ```python
  # Mode C/D: 4H HTF, 1H MTF, 15M LTF
  MODE_C_HTF, MODE_C_MTF, MODE_C_LTF = "H4", "H1", "M15"
  MODE_D_HTF, MODE_D_MTF, MODE_D_LTF = "H4", "H1", "M15"
  ```
- Ensure `CANDLE_STORAGE_TIMEFRAMES` in `.env` includes H4, H1, M15 (already present).

### 2. Create Entry Models
- **Mode C (`entry/model_c.py`)**:
  - Copy `entry/model_a.py` as base.
  - Update all TF references: Use `MODE_C_HTF`, `MODE_C_MTF`, `MODE_C_LTF`.
  - Adjust bias checks: HTF (4H) must align with MTF (1H).
  - Entry on LTF (15M).
- **Mode D (`entry/model_d.py`)**:
  - Copy `entry/model_b.py` as base.
  - Update TF references to `MODE_D_HTF`, `MODE_D_MTF`, `MODE_D_LTF`.
  - Ensure sweep detection and CHoCH on 1H/15M.
- Update `entry/__init__.py` to export `ModelC` and `ModelD`.

### 3. Update Main Runner
- In `main_strategy_live.py`:
  - Add mode selection in the strategy instantiation block:
    ```python
    elif MODE == "model_c":
        from entry.model_c import ModelC
        strategy = ModelC()
        htf_tf, mtf_tf, ltf_tf = MODE_C_HTF, MODE_C_MTF, MODE_C_LTF
    elif MODE == "model_d":
        from entry.model_d import ModelD
        strategy = ModelD()
        htf_tf, mtf_tf, ltf_tf = MODE_D_HTF, MODE_D_MTF, MODE_D_LTF
    ```
  - Update `on_tf_close` (rename from `on_m15_close`) to use `htf_tf` and `mtf_tf` for bias computation.
  - Ensure entry calls use `ltf_tf`.

### 4. Bias & Confluence Adjustments
- Update `docs/strategy_invariants.md`: Add Mode C/D rules — HTF (4H) bias must align with MTF (1H).
- Verify `analysis/structure.py` and `analysis/confluence.py` work with 4H/1H (they should, as TF-agnostic).

### 5. Testing & Validation
- Add `tests/test_model_c.py`: Copy from `tests/test_model_a.py`, adjust TF and assertions.
- Add `tests/test_model_d.py`: Copy from `tests/test_model_b.py`, adjust TF.
- Update `tests/test_main_strategy_live.py` to include Mode C/D paths.
- Run `py -3 -m pytest tests/ -v` to ensure all pass.
- Backtest: `py -3 run_backtest.py` with MODE=model_c and MODE=model_d.
- Check for gaps: Ensure 4H data loads without issues (from prior run, OK).

### 6. Documentation
- Update `AGENT.md` and `prompt.md` with Mode C/D details.
- Add notes on TF differences vs. A/B.

## ✅ Deliverables
- Code changes committed to repo.
- All tests pass.
- Backtest reports for C/D.
- Summary: Modes C/D implemented, integrated, and validated.

## 🧪 Validation Checklist
- [ ] `check_env.py` all green.
- [ ] Pytest suite passes.
- [ ] Backtest runs without errors for C/D.
- [ ] Bias alignment logs correctly.
- [ ] Entry signals generated on 15M.

## 💡 Notes
- Start with detect-only mode for safety.
- If TF-specific bugs arise, debug with `core/data_loader.py`.
- Estimated time: 4-6 hours.