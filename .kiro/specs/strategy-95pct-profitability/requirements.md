# Requirements Document

## Introduction

This spec targets a single, measurable goal: **≥95% of completed trades are net-profitable after all costs** when the UIMP backtest engine is run in realistic mode on at least 12 months of NIFTY 5-minute data.

The current baseline (V9.3, `optimized_params.json`) shows 96.5% non-loss rate and 73.7% win rate with costs excluded. With the corrected V9.3 cost model (₹350/lot fixed + ₹8/lot/bar theta), the real after-cost profitability is unknown and must be measured. The improvements below are targeted, data-driven changes to the backtest engine, cost model, entry/exit logic, and test suite — not a full rewrite.

**Profitability definition used throughout this document:**

> A trade is "profitable" if its `dollar_pnl` (after deducting `realism_cost`) is strictly greater than zero. The 95% target means: `profitable_trades / total_trades >= 0.95` in a realistic-mode backtest over ≥12 months of data.

This is the **non-loss rate** metric already tracked in `optimized_params.json`, measured after costs. It is distinct from win rate (which counts breakeven as a loss) and from daily profitability (which aggregates across trades per day).

---

## Glossary

- **Backtest_Engine**: The `run_backtest()` function in `uimp_v7_fyers_backtest.py`.
- **Cost_Model**: The fixed-cost-per-lot model introduced in V9.3: `OPTION_COST_PER_LOT = ₹350`, `THETA_COST_PER_LOT_PER_BAR = ₹8`.
- **Realistic_Mode**: The `realistic_mode=True` flag in `run_backtest()` that activates the Cost_Model.
- **Non_Loss_Rate**: `count(trades where dollar_pnl > 0) / total_trades`. The primary profitability metric.
- **Win_Rate**: `count(trades where result == "WIN") / total_trades`. Secondary metric.
- **Expectancy**: `mean(dollar_pnl)` across all trades. Must be positive for the strategy to be viable.
- **Expectancy_Gate**: A pre-trade filter that blocks entries when the estimated expected value of the trade is negative, based on historical stats for the current regime, entry type, and session.
- **Regime**: One of `TRENDING`, `RANGING`, `VOLATILE`, `PRE_EXPIRY`, `BREAKOUT` — detected by `detect_market_regime_bt()`.
- **Conviction_Tier**: One of `EXTREME`, `HIGH`, `MEDIUM` — determined by score, confluence, and confirmation pairs.
- **Staged_Trailing_SL**: The 4-stage stop-loss ratchet introduced in V9.3 that locks progressively larger profit floors.
- **Walk_Forward_Validator**: A module that splits historical data into rolling train/test windows and measures out-of-sample performance.
- **Blocked_Combo**: A `(regime, entry_type)` pair stored in `blocked_combos.json` that the engine refuses to trade.
- **DTE**: Days-to-expiry of the option contract being traded.
- **DELTA_MULT**: The multiplier (currently 2.5) that converts spot-price P&L percentage to estimated option-premium P&L percentage.
- **Lot_Size**: Number of units per lot. NIFTY = 75, BANKNIFTY = 30, FINNIFTY = 65.
- **Signal_Engine**: The scoring and entry-type logic in `run_backtest()` and `uimp_v7_live_trader.py` that produces trade signals.
- **Learning_Engine**: `uimp_v9_learning_engine.py` — the walk-forward adaptive module.

---

## Requirements

### Requirement 1: Define and Measure the 95% Profitability Target

**User Story:** As a strategy developer, I want a single, unambiguous definition of "95% profitable" so that I can measure progress and know when the target is met.

#### Acceptance Criteria

1. THE Backtest_Engine SHALL report `non_loss_rate` as `count(trades where dollar_pnl > 0) / total_trades` in every backtest result dict.
2. THE Backtest_Engine SHALL report `win_rate` as `count(trades where result == "WIN") / total_trades` separately from `non_loss_rate`.
3. THE Backtest_Engine SHALL report `expectancy_rs` as `mean(dollar_pnl)` across all trades in every backtest result dict.
4. WHEN `realistic_mode=True`, THE Backtest_Engine SHALL include `realism_cost` in every trade record and deduct it from `dollar_pnl` before computing `non_loss_rate`.
5. THE Backtest_Engine SHALL require a minimum of 100 completed trades before reporting `non_loss_rate` as statistically meaningful; IF fewer than 100 trades complete (including zero trades), THEN THE Backtest_Engine SHALL report `non_loss_rate = 0.0` and annotate the result with `"low_sample_warning": true`.
6. THE Backtest_Engine SHALL compute `non_loss_rate` over the full backtest period AND separately per calendar month, storing both in the result dict.

---

### Requirement 2: Validate and Harden the V9.3 Cost Model

**User Story:** As a strategy developer, I want the cost model to be correct and tested so that backtest results reflect real trading costs and I can trust the profitability numbers.

#### Acceptance Criteria

1. THE Cost_Model SHALL compute `realism_cost = OPTION_COST_PER_LOT * num_lots + THETA_COST_PER_LOT_PER_BAR * num_lots * bars_held` for every trade when `realistic_mode=True`.
2. THE Cost_Model SHALL use `OPTION_COST_PER_LOT = 350` (₹350 per lot, covering brokerage ₹40 + STT ₹14 + exchange ₹12 + GST ₹7 + slippage ₹150 + spread ₹127).
3. THE Cost_Model SHALL use `THETA_COST_PER_LOT_PER_BAR = 8` (₹8 per lot per 5-minute bar).
4. WHEN `realistic_mode=False`, THE Cost_Model SHALL set `realism_cost = 0` for every trade.
5. THE Cost_Model SHALL never produce a negative `realism_cost` for any valid input.
6. THE Cost_Model SHALL scale linearly with `num_lots`: doubling `num_lots` SHALL double `realism_cost` for the same `bars_held`.
7. THE Cost_Model SHALL scale linearly with `bars_held`: doubling `bars_held` SHALL increase `realism_cost` by exactly `THETA_COST_PER_LOT_PER_BAR * num_lots * bars_held_delta`.
8. IF `num_lots <= 0` or `bars_held < 0`, THEN THE Cost_Model SHALL raise a `ValueError` with a descriptive message; `num_lots = 0` is treated as an invalid state (no position) and SHALL raise `ValueError`.
9. THE Backtest_Engine SHALL expose `OPTION_COST_PER_LOT` and `THETA_COST_PER_LOT_PER_BAR` as module-level constants (not buried inside `run_backtest()`), so tests can import and verify them directly.
10. THE Backtest_Engine SHALL include a `cost_stress_multiplier` parameter (default `1.0`) that scales `OPTION_COST_PER_LOT` and `THETA_COST_PER_LOT_PER_BAR` uniformly, enabling cost-sensitivity testing at 1.5x and 2x without code changes.

---

### Requirement 3: Walk-Forward Validation to Prevent Curve-Fitting

**User Story:** As a strategy developer, I want walk-forward validation so that I can distinguish genuine edge from parameters that only work on historical data.

#### Acceptance Criteria

1. THE Walk_Forward_Validator SHALL split the input DataFrame into rolling windows of configurable `train_months` (default 3) and `test_months` (default 1).
2. THE Walk_Forward_Validator SHALL run `run_backtest()` on each test window using parameters optimized on the preceding train window.
3. THE Walk_Forward_Validator SHALL report `out_of_sample_non_loss_rate` as the aggregate `non_loss_rate` across all test windows.
4. THE Walk_Forward_Validator SHALL report `out_of_sample_expectancy_rs` as the mean `dollar_pnl` across all test-window trades.
5. WHEN `out_of_sample_non_loss_rate < 0.90`, THE Walk_Forward_Validator SHALL flag the result as `"curve_fit_risk": true`; WHEN no validation cycles have completed, THE Walk_Forward_Validator SHALL also flag `"curve_fit_risk": true`.
6. THE Walk_Forward_Validator SHALL require at least 3 complete train/test cycles before reporting a final verdict; IF fewer than 3 cycles complete, THEN THE Walk_Forward_Validator SHALL annotate the result with `"insufficient_cycles_warning": true`.
7. THE Walk_Forward_Validator SHALL accept the same `realistic_mode` and `cost_stress_multiplier` parameters as `run_backtest()` and pass them through to each window run.
8. THE Walk_Forward_Validator SHALL return a result dict containing: `windows` (list of per-window results), `out_of_sample_non_loss_rate`, `out_of_sample_expectancy_rs`, `curve_fit_risk`, and `total_oos_trades`.

---

### Requirement 4: Expectancy Gate — Block Negative-EV Trades

**User Story:** As a strategy developer, I want a pre-trade filter that blocks entries with negative expected value so that the strategy only takes trades where the math is in its favor.

#### Acceptance Criteria

1. THE Expectancy_Gate SHALL compute `estimated_ev = win_probability * avg_win_rs - loss_probability * avg_loss_rs - expected_cost_rs` before each entry.
2. THE Expectancy_Gate SHALL derive `win_probability`, `avg_win_rs`, and `avg_loss_rs` from the Learning_Engine's per-condition statistics, keyed by `(regime, entry_type, conviction_tier)`.
3. WHEN the Learning_Engine has fewer than 10 historical trades for a given `(regime, entry_type, conviction_tier)` key, THE Expectancy_Gate SHALL use global fallback statistics and SHALL NOT block the trade specifically due to EV reasons (other block conditions may still apply).
4. WHEN `estimated_ev <= 0` AND the Learning_Engine has ≥10 trades for the key, THE Expectancy_Gate SHALL block the entry and record the block reason as `"EV_NEGATIVE"` in the trade log.
5. THE Expectancy_Gate SHALL be togglable via a `ev_gate_enabled` parameter (default `True`) so it can be disabled for baseline comparison runs.
6. THE Backtest_Engine SHALL count and report `ev_blocked_count` in the backtest result dict.
7. WHEN `ev_gate_enabled=True`, THE Backtest_Engine SHALL only enter trades where `estimated_ev > 0` (or the fallback condition in criterion 3 applies).

---

### Requirement 5: Improved Exit Logic — Staged Trailing SL Correctness

**User Story:** As a strategy developer, I want the staged trailing SL to correctly lock profits at each stage so that winning trades are not given back to the market.

#### Acceptance Criteria

1. THE Staged_Trailing_SL SHALL advance through stages in order: Stage 0 (initial SL) → Stage 1 (breakeven at +3% premium) → Stage 2 (lock 5% at +8% premium) → Stage 3 (lock 8% at +12% premium) → Stage 4 (trail at 70% of peak at +15% premium).
2. THE Staged_Trailing_SL SHALL never move the stop-loss in the direction that reduces locked profit: once a stage is reached, the SL SHALL only move in the profit-locking direction.
3. WHEN a trade exits via `TRAIL_SL_LOCK`, `EXHAUST_LOCK`, `ST_FLIP_LOCK`, or `SESS_LOCK`, THE Backtest_Engine SHALL record `result = "WIN"` and `dollar_pnl >= 0` (before cost deduction); a `dollar_pnl` of exactly `0.0` at a trailing SL exit SHALL be recorded as `"WIN"` (breakeven treated as winning).
4. WHEN a voluntary exit fires (PROFIT_FADE, OI_WALL, EXHAUST, ST_FLIP), THE Backtest_Engine SHALL only trigger it when `est_premium_pct >= MIN_PROFIT_TARGET (5.0%)`.
5. THE Staged_Trailing_SL SHALL be symmetric for LONG and SHORT trades: LONG locks profits above entry, SHORT locks profits below entry.
6. WHEN `profit_stage` advances from Stage N to Stage N+1, THE Backtest_Engine SHALL log the stage transition with the bar index and estimated premium P&L.
7. THE Backtest_Engine SHALL track `peak_premium_pct` per trade and include it in the trade record.

---

### Requirement 6: Entry Quality — Regime-Entry Combo Blocking

**User Story:** As a strategy developer, I want data-driven blocking of regime-entry combinations that historically lose money so that the strategy avoids known bad setups.

#### Acceptance Criteria

1. THE Backtest_Engine SHALL load `blocked_combos.json` at startup and refuse to enter any `(regime, entry_type)` pair listed in it.
2. THE Backtest_Engine SHALL record `"BLOCKED_COMBO"` in the trade log when an entry is refused due to a blocked combo.
3. THE Backtest_Engine SHALL expose a `generate_blocked_combos(trades, min_trades=20, max_win_rate=0.40)` function that analyzes a completed trade list and returns `(regime, entry_type)` pairs where `win_rate < max_win_rate` over at least `min_trades` samples.
4. WHEN `generate_blocked_combos()` is called, THE Backtest_Engine SHALL only include combos with at least `min_trades` samples to avoid blocking on insufficient data.
5. THE Backtest_Engine SHALL apply regime-specific score floors from `_REGIME_SCORE_FLOORS` before entry: BREAKOUT requires score ≥ 65, PRE_EXPIRY requires score ≥ 60.
6. THE Backtest_Engine SHALL apply regime-type-specific score floors from `_REGIME_TYPE_SCORE_FLOORS` before entry: `(TRENDING, MOM ENTRY)` requires score ≥ 60, `(TRENDING, EMA BOUNCE)` requires score ≥ 65.
7. WHEN a trade is blocked by a regime score floor, THE Backtest_Engine SHALL set and log `"REGIME_SCORE_FLOOR"` as the block reason at the time of blocking.

---

### Requirement 7: Entry Quality — Session Edge and DTE Logic

**User Story:** As a strategy developer, I want session-aware and DTE-aware entry filtering so that the strategy avoids time slots and expiry conditions where options lose money structurally.

#### Acceptance Criteria

1. THE Backtest_Engine SHALL block non-EXTREME entries outside the prime windows: 09:20–10:30 IST and 13:30–15:15 IST.
2. THE Backtest_Engine SHALL block all entries (including EXTREME) in the final 15 minutes before session close (after 15:00 IST); entries blocked during this window may be blocked for any reason and SHALL preserve the original block reason in the trade log.
3. WHEN DTE = 0 (same-day expiry), THE Backtest_Engine SHALL block all entries except EXTREME conviction with `entry_type IN ("TL BREAK", "MOM ENTRY")`.
4. WHEN DTE = 1, THE Backtest_Engine SHALL require EXTREME or HIGH conviction and SHALL apply a 0.5× position size multiplier.
5. WHEN DTE >= 2, THE Backtest_Engine SHALL apply normal conviction and position size rules.
6. THE Backtest_Engine SHALL compute DTE from the `date` column using the instrument's weekly expiry day (Thursday for NIFTY, Wednesday for BANKNIFTY, Friday for SENSEX).
7. WHEN a trade is blocked by DTE logic (DTE=0 or DTE=1 conviction rules), THE Backtest_Engine SHALL record `"DTE_BLOCK"` as the block reason; WHEN a trade is blocked for multiple reasons, THE Backtest_Engine SHALL preserve the first block reason encountered.
8. THE Backtest_Engine SHALL include `dte` in every trade record.

---

### Requirement 8: Backtest Integrity — Property-Based Tests for Core Functions

**User Story:** As a strategy developer, I want property-based tests for the scoring, cost model, and equity curve so that regressions are caught automatically before they corrupt backtest results.

#### Acceptance Criteria

1. THE Backtest_Engine SHALL expose `score_signal_bt(row, params)` as a pure function that takes a single indicator row and returns a numeric score in `[0, 100]`.
2. FOR ALL valid indicator rows, `score_signal_bt(row, params)` SHALL return a value in `[0, 100]` with no NaN or Infinity.
3. FOR ALL valid `(num_lots, bars_held)` pairs where `num_lots >= 1` and `bars_held >= 0`, the Cost_Model SHALL return `realism_cost >= 0`.
4. FOR ALL valid `(num_lots, bars_held)` pairs, doubling `num_lots` SHALL exactly double `realism_cost`.
5. FOR ALL valid `(num_lots, bars_held)` pairs, `realism_cost` SHALL be monotonically non-decreasing as `bars_held` increases.
6. FOR ALL completed backtests, the equity curve SHALL be a list of length equal to the input DataFrame length.
7. FOR ALL completed backtests, every value in the equity curve SHALL be finite (no NaN or Infinity).
8. FOR ALL completed backtests, the equity curve SHALL never go below zero (no account blow-up).
9. FOR ALL completed backtests, `sum(dollar_pnl for all trades) ≈ equity_curve[-1] - capital` (within ₹1 rounding tolerance).
10. FOR ALL completed backtests, every trade record SHALL contain the fields: `entry_time`, `exit_time`, `entry_price`, `exit_price`, `direction`, `result`, `dollar_pnl`, `realism_cost`, `regime`, `entry_type`, `score`, `confluence`, `dte`, `bars_held`.

---

### Requirement 9: Signal Engine Improvements — Data-Proven Only

**User Story:** As a strategy developer, I want signal engine improvements that are validated by backtest data so that changes improve real profitability rather than just adding complexity.

#### Acceptance Criteria

1. THE Backtest_Engine SHALL track per-`(entry_type, regime, conviction_tier)` statistics: `trade_count`, `win_count`, `non_loss_count`, `total_pnl_rs`, `avg_pnl_rs` in the result dict.
2. WHEN a `(entry_type, regime, conviction_tier)` combination has `win_rate < 0.40` over ≥20 trades, THE Backtest_Engine SHALL add it to the candidate blocked-combo list in the result dict.
3. THE Backtest_Engine SHALL compute and report `profit_factor = sum(winning dollar_pnl) / abs(sum(losing dollar_pnl))` in the result dict; IF no losing trades exist, profit_factor SHALL be reported as `float('inf')`.
4. THE Backtest_Engine SHALL compute and report `avg_win_rs`, `avg_loss_rs`, `median_win_rs`, `median_loss_rs` in the result dict.
5. THE Backtest_Engine SHALL compute and report `cost_as_pct_of_gross = total_realism_cost / abs(total_gross_pnl) * 100` in the result dict; IF `total_gross_pnl == 0`, THE Backtest_Engine SHALL report `cost_as_pct_of_gross = None`; otherwise this metric SHALL be < 30% for the strategy to be considered cost-efficient.
6. WHEN `cost_as_pct_of_gross >= 30%`, THE Backtest_Engine SHALL annotate the result with `"high_cost_warning": true`.
7. THE Backtest_Engine SHALL report `trades_per_day = total_trades / trading_days` in the result dict.
8. THE Backtest_Engine SHALL report `max_consecutive_losses` and `max_consecutive_wins` in the result dict.

---

### Requirement 10: Regression Safety — Backtest Results Must Not Silently Degrade

**User Story:** As a strategy developer, I want automated checks that catch silent regressions in backtest results so that code changes don't accidentally reduce profitability without warning.

#### Acceptance Criteria

1. THE Backtest_Engine SHALL accept a `baseline_metrics` dict parameter; WHEN provided, THE Backtest_Engine SHALL compare `non_loss_rate`, `expectancy_rs`, and `profit_factor` against baseline values and include a `regression_warnings` list in the result.
2. WHEN `non_loss_rate < baseline_metrics["non_loss_rate"] - 0.05`, THE Backtest_Engine SHALL add `"NON_LOSS_RATE_REGRESSION"` to `regression_warnings`.
3. WHEN `expectancy_rs < baseline_metrics["expectancy_rs"] * 0.80`, THE Backtest_Engine SHALL add `"EXPECTANCY_REGRESSION"` to `regression_warnings`.
4. THE Backtest_Engine SHALL include a `metadata` dict in every result containing: `engine_version`, `run_timestamp`, `inst_name`, `data_start`, `data_end`, `total_bars`, `realistic_mode`, `cost_stress_multiplier`.
5. THE Backtest_Engine SHALL write the result dict to a JSON file in `~/uimp_live_logs/backtest_results/` with a timestamped filename, enabling historical comparison.
6. WHEN `regression_warnings` is non-empty, THE Backtest_Engine SHALL print a warning summary to stdout listing each regression.
