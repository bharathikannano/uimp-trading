# Design Document: UIMP Strategy 95% Profitability

## Overview

This design covers targeted additions and modifications to `uimp_v7_fyers_backtest.py` to achieve ≥95% non-loss rate after costs. The approach is surgical: extract pure functions for testability, harden the cost model, add DTE/session/EV filters, and wire up walk-forward validation — without redesigning the signal engine.

The current engine returns `(trades, equity_curve, d, learning_info)`. After this work it returns `(trades, equity_curve, d, result_dict)` where `result_dict` is a rich metrics object satisfying all 10 requirements.

---

## Architecture

```
uimp_v7_fyers_backtest.py
├── MODULE LEVEL
│   ├── OPTION_COST_PER_LOT = 350          (moved from inside run_backtest)
│   ├── THETA_COST_PER_LOT_PER_BAR = 8     (moved from inside run_backtest)
│   ├── _BLOCKED_COMBOS                     (existing)
│   ├── _REGIME_SCORE_FLOORS                (existing)
│   └── _REGIME_TYPE_SCORE_FLOORS           (existing)
│
├── PURE FUNCTIONS (new / extracted)
│   ├── calculate_realism_cost(num_lots, bars_held, realistic_mode, stress_mult) → float
│   ├── score_signal_bt(row, params) → float [0,100]   (extracted from loop)
│   ├── compute_dte(bar_date, inst_name) → int
│   └── generate_blocked_combos(trades, min_trades, max_win_rate) → list[dict]
│
├── run_backtest(df, ..., cost_stress_multiplier=1.0, ev_gate_enabled=True,
│               baseline_metrics=None) → (trades, equity_curve, d, result_dict)
│   ├── Entry gate: DTE filter (new)
│   ├── Entry gate: Session prime-window filter (new)
│   ├── Entry gate: EV gate via bt_decision (wired to learning_enabled path)
│   ├── Exit: Staged trailing SL (verify/fix symmetry)
│   └── Post-loop: build result_dict with all required keys
│
└── run_walk_forward(df, train_months, test_months, params, ...) → wf_result_dict

tests/test_properties.py   (extend with new property tests)
tests/test_backtest_integrity.py  (extend with result_dict schema tests)
```


---

## Data Flow

```
DataFrame (5-min OHLCV)
        │
        ▼
compute_indicators(df)  →  d  (all indicator columns)
        │
        ▼
run_backtest(d, ..., cost_stress_multiplier, ev_gate_enabled, baseline_metrics)
        │
        ├─ per bar ──────────────────────────────────────────────────────────────
        │   ├── compute_dte(bar_date, inst_name)          → dte (int)
        │   ├── session prime-window check                → session_prime (bool)
        │   ├── score_signal_bt(row, params)              → score_bull, score_bear
        │   ├── conviction tier                           → EXTREME/HIGH/MEDIUM/LOW
        │   ├── _combo_allowed(etype, score)              → bool (existing)
        │   ├── DTE gate (new)                            → dte_block (bool)
        │   ├── EV gate via bt_decision.evaluate_signal() → ev_block (bool)
        │   ├── entry logic (existing 5 types)
        │   └── exit logic: staged trailing SL (verify/fix)
        │
        ├─ post-loop ────────────────────────────────────────────────────────────
        │   ├── calculate_realism_cost() applied to each trade
        │   ├── compute non_loss_rate, win_rate, expectancy_rs
        │   ├── compute monthly_non_loss_rates
        │   ├── compute profit_factor, avg/median win/loss
        │   ├── compute cost_as_pct_of_gross, trades_per_day
        │   ├── compute max_consecutive_losses/wins
        │   ├── compute combo_stats per (entry_type, regime, conviction_tier)
        │   ├── compare against baseline_metrics → regression_warnings
        │   ├── build metadata dict
        │   └── write result JSON to ~/uimp_live_logs/backtest_results/
        │
        └─ returns (trades, equity_curve, d, result_dict)

run_walk_forward(df, train_months, test_months, params, ...)
        │
        ├── split df into rolling (train, test) windows
        ├── for each window: run_backtest(test_window, **params)
        ├── aggregate OOS trades
        └── returns wf_result_dict
```


---

## Components and Interfaces

### 1. Module-Level Constants (Req 2.9)

Move these two constants from inside `run_backtest()` to module level, immediately after `_REGIME_TYPE_SCORE_FLOORS`:

```python
# V9.3 Cost Model — module-level so tests can import directly
OPTION_COST_PER_LOT: float = 350.0      # ₹350: brokerage+STT+exchange+GST+slippage+spread
THETA_COST_PER_LOT_PER_BAR: float = 8.0 # ₹8 per lot per 5-min bar (theta decay proxy)
```

**File location:** `uimp_v7_fyers_backtest.py`, after line ~155 (after `_REGIME_TYPE_SCORE_FLOORS`).

---

### 2. `calculate_realism_cost()` (Req 2, 8)

Extract the cost formula into a standalone pure function:

```python
def calculate_realism_cost(
    num_lots: int,
    bars_held: int,
    realistic_mode: bool = True,
    stress_mult: float = 1.0,
) -> float:
    """
    Compute total realism cost for a trade.

    Args:
        num_lots:      Number of lots traded. Must be >= 1.
        bars_held:     Number of 5-min bars the trade was held. Must be >= 0.
        realistic_mode: If False, returns 0.0 immediately.
        stress_mult:   Multiplier for cost-sensitivity testing (default 1.0).

    Returns:
        Total cost in ₹.

    Raises:
        ValueError: if num_lots <= 0 or bars_held < 0.
    """
    if num_lots <= 0:
        raise ValueError(f"num_lots must be >= 1, got {num_lots}")
    if bars_held < 0:
        raise ValueError(f"bars_held must be >= 0, got {bars_held}")
    if not realistic_mode:
        return 0.0
    fixed = OPTION_COST_PER_LOT * stress_mult * num_lots
    theta = THETA_COST_PER_LOT_PER_BAR * stress_mult * num_lots * bars_held
    return fixed + theta
```

**File location:** `uimp_v7_fyers_backtest.py`, after the constants block (~line 160).

Inside `run_backtest()`, replace the inline cost calculation in `record_trade()` with a call to `calculate_realism_cost(TRADE_LOT_SIZE, bars_held_now, realistic_mode, cost_stress_multiplier)`.


---

### 3. `score_signal_bt()` (Req 8.1)

The 17-component scoring logic currently lives inside the `run_backtest()` loop (approximately lines 1400–1500). Extract it into a standalone pure function so it can be property-tested independently.

```python
def score_signal_bt(row: dict, params: dict) -> tuple[float, float]:
    """
    Compute bull and bear signal scores from a single indicator row.

    Args:
        row:    Dict of indicator values for one bar (from _rows[i]).
                Required keys: conf_bull_pts, conf_bear_pts, htf_ema_bull,
                htf_ema_bear, htf_price_bull, htf_price_bear, mom_override_bull,
                mom_override_bear, trama_bull, trama_bear, vol_spike, is_bull,
                is_bear, close, vwap, candle_q_bull, candle_q_bear, di_plus,
                di_minus, in_discount, in_premium, macd_accel_bull,
                macd_accel_bear, htf_rsi_bull_ok, htf_rsi_bear_ok,
                strong_trend, st_bull, st_bear.
        params: Dict with optional overrides. Currently unused but required
                for forward-compatibility (e.g., future score weight tuning).

    Returns:
        (score_bull, score_bear): both clamped to [0, 100].
    """
```

The function body is a direct lift of the `cs_bull` / `cs_bear` computation block. The caller in `run_backtest()` replaces the inline block with:

```python
score_bull, score_bear = score_signal_bt(row, {})
```

**File location:** `uimp_v7_fyers_backtest.py`, after `calculate_realism_cost()`.

**Important:** The function must not reference any loop-local variables (e.g., `near_demand`, `near_supply`, `vwap_val`, `bull_tl_break`). These are passed in via `row` or computed before the call. The caller pre-populates `row` with these derived values before calling `score_signal_bt`. Specifically, add these keys to `row` before the call:
- `row['near_demand']`, `row['near_supply']`
- `row['vwap_val']` (the resolved VWAP float)
- `row['bull_tl_break']`, `row['bear_tl_break']`
- `row['idm_bullish']`, `row['idm_bearish']`
- `row['recent_bull_div']`, `row['recent_bear_div']`
- `row['session_allowed']`, `row['in_morning']`
- `row['conf_bull_pts']`, `row['conf_bear_pts']`


---

### 4. `compute_dte()` (Req 7.6)

```python
def compute_dte(bar_date, inst_name: str) -> int:
    """
    Compute days-to-expiry for the option contract being traded.

    Weekly expiry calendar:
        NIFTY    → Thursday  (weekday 3)
        BANKNIFTY → Wednesday (weekday 2)
        SENSEX   → Friday    (weekday 4)
        All others → Thursday (default)

    Args:
        bar_date: datetime-like (pd.Timestamp, datetime, or numpy datetime64).
        inst_name: Instrument name string.

    Returns:
        DTE as int >= 0. Same-day expiry = 0.
    """
    EXPIRY_WEEKDAY = {
        'NIFTY': 3,      # Thursday
        'BANKNIFTY': 2,  # Wednesday
        'SENSEX': 4,     # Friday
    }
    target_weekday = EXPIRY_WEEKDAY.get(inst_name.upper(), 3)
    ts = pd.Timestamp(bar_date)
    current_weekday = ts.weekday()  # 0=Mon, 6=Sun
    days_ahead = (target_weekday - current_weekday) % 7
    return int(days_ahead)
```

**File location:** `uimp_v7_fyers_backtest.py`, after `score_signal_bt()`.

**Integration point:** Called once per bar at the top of the entry logic block, before any entry signal evaluation:

```python
dte = compute_dte(date, inst_name)
```

The `dte` value is then used in the DTE gate (see Req 7) and stored in every trade record.


---

### 5. `generate_blocked_combos()` (Req 6.3)

```python
def generate_blocked_combos(
    trades: list[dict],
    min_trades: int = 20,
    max_win_rate: float = 0.40,
) -> list[dict]:
    """
    Analyze a completed trade list and return (regime, entry_type) pairs
    that should be blocked due to poor historical performance.

    Args:
        trades:        List of trade dicts from run_backtest().
        min_trades:    Minimum sample size to consider a combo (default 20).
        max_win_rate:  Win rate threshold below which a combo is blocked (default 0.40).

    Returns:
        List of dicts: [{'regime': str, 'entry_type': str, 'win_rate': float,
                         'trade_count': int, 'total_pnl_rs': float}, ...]
        Only includes combos with trade_count >= min_trades AND win_rate < max_win_rate.
    """
    from collections import defaultdict
    stats: dict = defaultdict(lambda: {'wins': 0, 'total': 0, 'pnl': 0.0})
    for t in trades:
        if t.get('still_open'):
            continue
        key = (t.get('regime', 'UNKNOWN'), t.get('type', 'UNKNOWN'))
        stats[key]['total'] += 1
        stats[key]['pnl'] += float(t.get('dollar_pnl', 0))
        if t.get('result') == 'WIN':
            stats[key]['wins'] += 1
    result = []
    for (regime, etype), s in stats.items():
        if s['total'] < min_trades:
            continue
        wr = s['wins'] / s['total']
        if wr < max_win_rate:
            result.append({
                'regime': regime,
                'entry_type': etype,
                'win_rate': round(wr, 4),
                'trade_count': s['total'],
                'total_pnl_rs': round(s['pnl'], 2),
            })
    return result
```

**File location:** `uimp_v7_fyers_backtest.py`, after `compute_dte()`.


---

### 6. `run_backtest()` — Modified Signature (Req 2.10, 4.5, 10.1)

Add three new parameters with backward-compatible defaults:

```python
def run_backtest(
    df,
    inst_name="NIFTY",
    capital=100000,
    # ... all existing params unchanged ...
    realistic_mode=False,
    learning_enabled=False,
    # NEW PARAMS:
    cost_stress_multiplier: float = 1.0,   # Req 2.10: scale costs for sensitivity testing
    ev_gate_enabled: bool = True,           # Req 4.5: toggle EV gate
    baseline_metrics: dict = None,          # Req 10.1: regression comparison
) -> tuple:
```

All existing callers with no new params continue to work unchanged.

---

### 7. `run_walk_forward()` (Req 3)

New top-level function, not a method:

```python
def run_walk_forward(
    df,
    train_months: int = 3,
    test_months: int = 1,
    params: dict = None,
    inst_name: str = "NIFTY",
    realistic_mode: bool = True,
    cost_stress_multiplier: float = 1.0,
) -> dict:
    """
    Rolling walk-forward validation.

    Splits df into (train, test) windows of configurable size.
    Runs run_backtest() on each test window using the provided params.
    Aggregates out-of-sample results.

    Returns:
        {
            'windows': [per-window result dicts],
            'out_of_sample_non_loss_rate': float,
            'out_of_sample_expectancy_rs': float,
            'curve_fit_risk': bool,
            'total_oos_trades': int,
            'insufficient_cycles_warning': bool,
        }
    """
```

**Window splitting logic:**
1. Convert `df['date']` to monthly periods.
2. For each start offset `s` in `range(0, total_months - train_months - test_months + 1)`:
   - Train window: months `[s, s + train_months)`
   - Test window: months `[s + train_months, s + train_months + test_months)`
3. Run `run_backtest(test_df, **params, realistic_mode=realistic_mode, cost_stress_multiplier=cost_stress_multiplier)` on each test window.
4. Collect all test-window trades into `oos_trades`.
5. Compute aggregate metrics from `oos_trades`.

**Flags:**
- `curve_fit_risk = True` when `out_of_sample_non_loss_rate < 0.90` OR when no cycles completed.
- `insufficient_cycles_warning = True` when fewer than 3 complete cycles.

**File location:** `uimp_v7_fyers_backtest.py`, after `generate_blocked_combos()`.


---

## Data Models

### Result Dict Schema (Req 1, 9, 10)

`run_backtest()` currently returns `(trades, equity_curve, d, learning_info)`. The fourth element becomes `result_dict`:

```python
result_dict = {
    # ── Primary metrics (Req 1) ──────────────────────────────────────────
    "non_loss_rate": float,           # count(dollar_pnl > 0) / total_trades
    "win_rate": float,                # count(result == "WIN") / total_trades
    "expectancy_rs": float,           # mean(dollar_pnl) across all trades
    "monthly_non_loss_rates": {       # {YYYY-MM: float} per calendar month
        "2024-05": 0.96,
        ...
    },
    "low_sample_warning": bool,       # True when total_trades < 100

    # ── Cost metrics (Req 9.5, 9.6) ─────────────────────────────────────
    "cost_as_pct_of_gross": float | None,  # None when gross_pnl == 0
    "high_cost_warning": bool,        # True when cost_as_pct_of_gross >= 30%

    # ── Trade statistics (Req 9) ─────────────────────────────────────────
    "profit_factor": float,           # sum(wins) / abs(sum(losses)); inf if no losses
    "avg_win_rs": float,
    "avg_loss_rs": float,
    "median_win_rs": float,
    "median_loss_rs": float,
    "trades_per_day": float,
    "max_consecutive_losses": int,
    "max_consecutive_wins": int,

    # ── Gate counters (Req 4.6) ──────────────────────────────────────────
    "ev_blocked_count": int,

    # ── Combo statistics (Req 9.1, 9.2) ─────────────────────────────────
    "combo_stats": {
        "(entry_type, regime, conviction_tier)": {
            "trade_count": int,
            "win_count": int,
            "non_loss_count": int,
            "total_pnl_rs": float,
            "avg_pnl_rs": float,
        },
        ...
    },
    "candidate_blocked_combos": [     # Req 9.2: combos with WR < 0.40 over >= 20 trades
        {"regime": str, "entry_type": str, "win_rate": float, "trade_count": int},
        ...
    ],

    # ── Regression safety (Req 10) ───────────────────────────────────────
    "regression_warnings": list[str], # e.g. ["NON_LOSS_RATE_REGRESSION"]

    # ── Metadata (Req 10.4) ──────────────────────────────────────────────
    "metadata": {
        "engine_version": str,        # e.g. "V9.3"
        "run_timestamp": str,         # ISO 8601
        "inst_name": str,
        "data_start": str,            # ISO date
        "data_end": str,
        "total_bars": int,
        "realistic_mode": bool,
        "cost_stress_multiplier": float,
    },

    # ── Learning info (existing, preserved) ─────────────────────────────
    "learning_blocks": int,
    "learning_approvals": int,
    "learning_stats": dict,
    "adapted_rules": dict,
    "open_at_eod": int,
    "backtest_log_path": str | None,
}
```


### Trade Record Schema (Req 8.10)

Every completed trade dict must contain these fields (additions to existing schema):

```python
{
    # Existing fields (preserved)
    'entry_date': datetime,
    'exit_date': datetime,
    'type': str,              # entry_type: "TL BREAK", "MOM ENTRY", etc.
    'dir': str,               # "LONG" or "SHORT"
    'entry': float,           # entry_price
    'exit': float,            # exit_price
    'pnl_pct': float,
    'result': str,            # "WIN", "LOSS", "BE"
    'score': float,
    'conf': int,
    'bars': int,              # bars_held
    'exit_reason': str,
    'dollar_pnl': float,      # gross P&L in ₹
    'regime': str,
    'conviction': str,        # "EXTREME", "HIGH", "MEDIUM"

    # NEW required fields (Req 8.10)
    'entry_time': str,        # IST time string, e.g. "09:35"
    'exit_time': str,         # IST time string
    'entry_price': float,     # alias for 'entry' (explicit name)
    'exit_price': float,      # alias for 'exit' (explicit name)
    'direction': str,         # alias for 'dir' (explicit name)
    'realism_cost': float,    # from calculate_realism_cost()
    'entry_type': str,        # alias for 'type' (explicit name)
    'dte': int,               # days-to-expiry at entry
    'bars_held': int,         # alias for 'bars' (explicit name)
    'peak_premium_pct': float, # Req 5.7: max favorable premium % during trade
}
```

Note: The aliases (`entry_price`, `exit_price`, `direction`, `entry_type`, `bars_held`) are added alongside the existing short-form keys to maintain backward compatibility with existing dashboard code that reads `t['entry']`, `t['dir']`, etc.


---

## Implementation Notes Per Requirement

### Req 1: Define and Measure the 95% Target

**Post-loop computation block** (add after the existing `learning_info` dict construction, before `return`):

```python
# Filter out open-at-EOD trades for stats
closed_trades = [t for t in trades if not t.get('still_open')]
total = len(closed_trades)

# non_loss_rate
profitable = sum(1 for t in closed_trades if t.get('dollar_pnl', 0) > 0)
non_loss_rate = profitable / total if total >= 100 else 0.0
low_sample_warning = total < 100

# win_rate (WIN result, not just positive PnL)
wins = sum(1 for t in closed_trades if t.get('result') == 'WIN')
win_rate = wins / total if total > 0 else 0.0

# expectancy_rs
expectancy_rs = sum(t.get('dollar_pnl', 0) for t in closed_trades) / total if total > 0 else 0.0

# monthly_non_loss_rates
from collections import defaultdict
monthly_buckets = defaultdict(list)
for t in closed_trades:
    month_key = str(pd.Timestamp(t['exit_date']).to_period('M'))
    monthly_buckets[month_key].append(t.get('dollar_pnl', 0))
monthly_non_loss_rates = {
    k: sum(1 for p in v if p > 0) / len(v) for k, v in monthly_buckets.items()
}
```

### Req 2: Cost Model

The `record_trade()` inner function currently computes `dollar_pnl` without costs. Modify it to:

```python
bars_held_now = i - trade_bar
realism_cost = calculate_realism_cost(
    TRADE_LOT_SIZE, bars_held_now, realistic_mode, cost_stress_multiplier
)
dollar_pnl_gross = pnl * TRADE_LOT_SIZE
dollar_pnl = dollar_pnl_gross - realism_cost
```

Then use `dollar_pnl` (after cost) for equity curve updates and trade records. Store both `dollar_pnl` (net) and `realism_cost` in the trade dict.

**Backward compatibility:** `cost_stress_multiplier` defaults to `1.0`, so existing callers are unaffected.

### Req 3: Walk-Forward Validation

`run_walk_forward()` is a standalone function that wraps `run_backtest()`. It does not modify `run_backtest()` internals. The `params` dict is passed as `**params` to `run_backtest()`, so any valid `run_backtest()` parameter can be tuned per window.

**Design decision:** The walk-forward does not re-optimize params per window (that would require a separate optimizer). It uses the same `params` for all test windows. This is intentional — the goal is out-of-sample validation of fixed params, not adaptive optimization.

### Req 4: Expectancy Gate

The EV gate is wired into the existing `bt_decision` path (already present when `learning_enabled=True`). The gate is extended to compute EV explicitly:

```python
# In the bt_decision evaluation block (existing, ~line 1870):
if bt_decision is not None and pos == 0 and ev_gate_enabled:
    _mc_lrn = classify_market_condition(row, regime=regime, vix=None)
    _tb_lrn = f"{ist_time:04d}"
    _key = (regime, entry_type_candidate, conviction_candidate)
    _stats = _get_condition_stats(bt_memory, _key)  # new helper
    if _stats['total'] >= 10:
        _ev = (_stats['win_prob'] * _stats['avg_win_rs']
               - _stats['loss_prob'] * _stats['avg_loss_rs']
               - calculate_realism_cost(TRADE_LOT_SIZE, 5, realistic_mode, cost_stress_multiplier))
        if _ev <= 0:
            conviction_block_bull = True  # or bear
            ev_blocked_count += 1
```

`_get_condition_stats()` is a small helper that queries `bt_memory.condition_stats` for the `(regime, entry_type, conviction_tier)` key and returns `{total, win_prob, avg_win_rs, avg_loss_rs, loss_prob}`. When `total < 10`, it returns the global fallback stats and sets `total = 0` to signal the fallback path.

**When `ev_gate_enabled=False`:** The entire block is skipped. `ev_blocked_count` stays 0.


### Req 5: Staged Trailing SL Correctness

**Current state (V10 TRAIL_LEVELS):** The existing code uses a simple ratchet:

```python
TRAIL_LEVELS = [(1, 0), (3, 1), (5, 3), (7, 5), (10, 8), (15, 12)]
for trigger, lock in TRAIL_LEVELS:
    if max_favorable >= trigger:
        new_sl = entry_price + lock
        stop_loss = max(stop_loss, new_sl)  # LONG: only move up
```

For SHORT:
```python
for trigger, lock in TRAIL_LEVELS:
    if max_favorable >= trigger:
        new_sl = entry_price - lock
        stop_loss = min(stop_loss, new_sl)  # SHORT: only move down
```

**Verification:** The `max(stop_loss, new_sl)` for LONG and `min(stop_loss, new_sl)` for SHORT already guarantee the SL never moves against the trade (Req 5.2). The symmetry (Req 5.5) is structurally correct.

**Bug to fix (Req 5.3):** The `result` classification in `record_trade()` uses `pnl > 0` for WIN, but the requirement says `dollar_pnl >= 0` at a trailing lock exit should be WIN (breakeven = WIN). Fix:

```python
# Current (incorrect for BE at trail lock):
result = "WIN" if pnl > 0 else ("BE" if abs(pnl) < 1 else "LOSS")

# Fixed:
if exit_reason in ("TRAIL_LOCK", "TRAIL_SL_LOCK", "EXHAUST_LOCK", "ST_FLIP_LOCK", "SESS_LOCK"):
    result = "WIN" if pnl >= 0 else "LOSS"
else:
    result = "WIN" if pnl > 0 else ("BE" if abs(pnl) < 1 else "LOSS")
```

**`peak_premium_pct` tracking (Req 5.7):** Add a per-trade variable `peak_favorable_pts` initialized to 0 at entry, updated each bar:

```python
peak_favorable_pts = max(peak_favorable_pts, max_favorable)
peak_premium_pct = peak_favorable_pts / entry_price * 100 if entry_price > 0 else 0.0
```

Store in trade record as `'peak_premium_pct': round(peak_premium_pct, 3)`.

### Req 6: Regime-Entry Combo Blocking

The `_combo_allowed()` helper already exists in the code. The additions are:

1. **`generate_blocked_combos()`** — new standalone function (see Components section).
2. **`combo_stats` in result dict** — aggregate per `(entry_type, regime, conviction_tier)` in the post-loop block.
3. **`candidate_blocked_combos`** — call `generate_blocked_combos(closed_trades)` in the post-loop block and include in result dict.

The `_REGIME_SCORE_FLOORS` and `_REGIME_TYPE_SCORE_FLOORS` dicts already exist and are already applied via `_combo_allowed()`. No changes needed there.

### Req 7: Session Edge and DTE Logic

**DTE gate** — add immediately after `dte = compute_dte(date, inst_name)` in the entry logic block:

```python
# DTE gate (Req 7.3, 7.4)
dte_block_reason = None
if dte == 0:
    # Only EXTREME conviction TL BREAK or MOM ENTRY allowed
    if bull_conviction != 'EXTREME' or entry_type_candidate not in ('TL BREAK', 'MOM ENTRY'):
        dte_block_reason = "DTE_BLOCK"
elif dte == 1:
    # Require EXTREME or HIGH; apply 0.5x position size
    if bull_conviction not in ('EXTREME', 'HIGH'):
        dte_block_reason = "DTE_BLOCK"
    else:
        dte_size_mult = 0.5  # halve position size
```

**Session prime-window gate** (Req 7.1, 7.2):

```python
# Prime windows: 09:20-10:30 and 13:30-15:15
in_prime_window = (920 <= ist_time <= 1030) or (1330 <= ist_time <= 1515)
# Final 15 min block: after 15:00
near_close_block = ist_time >= 1500

# Non-EXTREME entries outside prime window are blocked
session_prime_block = not in_prime_window and bull_conviction != 'EXTREME'
```

These flags are checked in the entry condition alongside existing `cooldown_active`, `daily_loss_paused`, etc.

**`dte` in trade record:** Add `'dte': dte` to the `trades.append({...})` call in `record_trade()`.


### Req 8: Property-Based Tests

See Testing Strategy section for full test design.

### Req 9: Signal Engine Improvements

All metrics are computed in the post-loop block from `closed_trades`:

```python
# profit_factor
win_pnls = [t['dollar_pnl'] for t in closed_trades if t['dollar_pnl'] > 0]
loss_pnls = [t['dollar_pnl'] for t in closed_trades if t['dollar_pnl'] < 0]
profit_factor = sum(win_pnls) / abs(sum(loss_pnls)) if loss_pnls else float('inf')

# avg/median win/loss
import statistics
avg_win_rs = statistics.mean(win_pnls) if win_pnls else 0.0
avg_loss_rs = statistics.mean(loss_pnls) if loss_pnls else 0.0
median_win_rs = statistics.median(win_pnls) if win_pnls else 0.0
median_loss_rs = statistics.median(loss_pnls) if loss_pnls else 0.0

# cost_as_pct_of_gross
total_cost = sum(t.get('realism_cost', 0) for t in closed_trades)
total_gross = sum(abs(t.get('dollar_pnl', 0) + t.get('realism_cost', 0)) for t in closed_trades)
cost_as_pct_of_gross = (total_cost / total_gross * 100) if total_gross > 0 else None
high_cost_warning = cost_as_pct_of_gross is not None and cost_as_pct_of_gross >= 30

# trades_per_day
trading_days = len(set(str(pd.Timestamp(t['exit_date']).date()) for t in closed_trades))
trades_per_day = total / trading_days if trading_days > 0 else 0.0

# max_consecutive_losses/wins
max_consec_losses, max_consec_wins = _compute_max_streaks(closed_trades)
```

`_compute_max_streaks()` is a small helper that iterates the result sequence and tracks runs.

### Req 10: Regression Safety

```python
regression_warnings = []
if baseline_metrics:
    if non_loss_rate < baseline_metrics.get('non_loss_rate', 0) - 0.05:
        regression_warnings.append("NON_LOSS_RATE_REGRESSION")
    baseline_exp = baseline_metrics.get('expectancy_rs', 0)
    if baseline_exp > 0 and expectancy_rs < baseline_exp * 0.80:
        regression_warnings.append("EXPECTANCY_REGRESSION")
    if regression_warnings:
        print(f"[REGRESSION WARNING] {', '.join(regression_warnings)}")

# Write result JSON
import json, os
_result_log_dir = os.path.expanduser("~/uimp_live_logs/backtest_results/")
os.makedirs(_result_log_dir, exist_ok=True)
_ts = datetime.now().strftime("%Y%m%d_%H%M%S")
_result_path = os.path.join(_result_log_dir, f"backtest_{inst_name}_{_ts}.json")
try:
    with open(_result_path, 'w') as _f:
        json.dump(result_dict, _f, indent=2, default=str)
except Exception:
    pass  # disk failure must never break a backtest
```


---

## Error Handling

| Scenario | Handling |
|---|---|
| `calculate_realism_cost(num_lots=0, ...)` | Raise `ValueError("num_lots must be >= 1, got 0")` |
| `calculate_realism_cost(bars_held=-1, ...)` | Raise `ValueError("bars_held must be >= 0, got -1")` |
| `compute_dte()` with unparseable date | Return `2` (safe default — normal rules apply) |
| `run_walk_forward()` with df too short for even one window | Return result with `insufficient_cycles_warning=True`, `curve_fit_risk=True`, empty `windows` list |
| `baseline_metrics` missing a key | Skip that comparison silently (use `.get()` with default) |
| JSON result write failure | Catch exception, log to stderr, continue — never raise |
| `generate_blocked_combos()` with empty trades list | Return `[]` |
| `score_signal_bt()` with NaN indicator values | The `_bt_float()` helper (already in scope) converts NaN to 0.0; score is clamped to [0, 100] |

---

## File Modification Map

| File | Change Type | Description |
|---|---|---|
| `uimp_v7_fyers_backtest.py` | Modify | Add module-level constants `OPTION_COST_PER_LOT`, `THETA_COST_PER_LOT_PER_BAR` |
| `uimp_v7_fyers_backtest.py` | Add | `calculate_realism_cost()` pure function |
| `uimp_v7_fyers_backtest.py` | Add | `score_signal_bt()` pure function (extracted from loop) |
| `uimp_v7_fyers_backtest.py` | Add | `compute_dte()` pure function |
| `uimp_v7_fyers_backtest.py` | Add | `generate_blocked_combos()` function |
| `uimp_v7_fyers_backtest.py` | Add | `run_walk_forward()` function |
| `uimp_v7_fyers_backtest.py` | Modify | `run_backtest()` signature: add `cost_stress_multiplier`, `ev_gate_enabled`, `baseline_metrics` |
| `uimp_v7_fyers_backtest.py` | Modify | `run_backtest()` body: wire `calculate_realism_cost()` into `record_trade()` |
| `uimp_v7_fyers_backtest.py` | Modify | `run_backtest()` body: add DTE gate and session prime-window gate in entry logic |
| `uimp_v7_fyers_backtest.py` | Modify | `run_backtest()` body: extend EV gate block to compute explicit EV |
| `uimp_v7_fyers_backtest.py` | Modify | `run_backtest()` body: fix `result` classification for trailing lock exits |
| `uimp_v7_fyers_backtest.py` | Modify | `run_backtest()` body: add `peak_premium_pct`, `dte`, `realism_cost`, alias fields to trade records |
| `uimp_v7_fyers_backtest.py` | Modify | `run_backtest()` post-loop: build full `result_dict` with all required keys |
| `uimp_v7_fyers_backtest.py` | Modify | `run_backtest()` return: change fourth element from `learning_info` to `result_dict` |
| `tests/test_properties.py` | Extend | Add property tests for `calculate_realism_cost`, `score_signal_bt`, equity curve, trade records |
| `tests/test_backtest_integrity.py` | Extend | Add result dict schema tests |

**No changes to:**
- `uimp_v9_learning_engine.py` — used as-is
- `uimp_v7_live_trader.py` — not modified
- `blocked_combos.json` — populated by `generate_blocked_combos()` output, not modified by engine
- `optimized_params.json` — not modified


---

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

After prework analysis of all 10 requirements, the following properties were identified. Several requirements (2.2, 2.3, 2.9, 3.2–3.8, 4.2, 4.5–4.6, 5.6, 6.2, 6.7, 7.2, 7.5, 7.7, 9.1, 10.4–10.6) are best covered by example-based unit tests rather than property tests, because they test specific constants, structural dict keys, or side effects that don't vary meaningfully with input.

**Property reflection:** After reviewing all candidate properties, the following consolidations were made:
- Req 2.5 (cost >= 0) and Req 8.3 (same) → merged into Property 2
- Req 2.6 (lot linearity) and Req 8.4 (same) → merged into Property 3
- Req 2.7 (bars monotone) and Req 8.5 (same) → merged into Property 4
- Req 8.1 and 8.2 (score bounds) → merged into Property 1
- Req 4.4 and 4.7 (EV gate blocks negative EV) → merged into Property 7
- Req 6.5 and 6.6 (regime score floors) → merged into Property 9
- Req 1.1 and 1.2 (non_loss_rate and win_rate formulas) → merged into Property 11 (result dict metrics)

---

### Property 1: Score bounds

*For any* valid indicator row (with finite numeric values for all required fields), `score_signal_bt(row, params)` SHALL return a tuple `(score_bull, score_bear)` where both values are in `[0, 100]` and neither is NaN or Infinity.

**Validates: Requirements 8.1, 8.2**

---

### Property 2: Cost model non-negativity

*For any* `num_lots >= 1` and `bars_held >= 0`, `calculate_realism_cost(num_lots, bars_held, realistic_mode=True, stress_mult)` SHALL return a value `>= 0`. When `realistic_mode=False`, the return value SHALL be exactly `0.0`.

**Validates: Requirements 2.4, 2.5, 8.3**

---

### Property 3: Cost model lot linearity

*For any* `num_lots >= 1` and `bars_held >= 0`, doubling `num_lots` SHALL exactly double `realism_cost`. That is: `calculate_realism_cost(2*n, b) == 2 * calculate_realism_cost(n, b)` for all valid `n, b`.

**Validates: Requirements 2.6, 8.4**

---

### Property 4: Cost model bars monotonicity

*For any* `num_lots >= 1` and `bars_held_1 <= bars_held_2`, `calculate_realism_cost(num_lots, bars_held_1) <= calculate_realism_cost(num_lots, bars_held_2)`. Cost is monotonically non-decreasing as hold time increases.

**Validates: Requirements 2.7, 8.5**

---

### Property 5: Cost stress multiplier linearity

*For any* valid `(num_lots, bars_held)` and `stress_mult > 0`, `calculate_realism_cost(n, b, stress_mult=m) == m * calculate_realism_cost(n, b, stress_mult=1.0)`. The multiplier scales costs uniformly.

**Validates: Requirement 2.10**

---

### Property 6: Equity curve validity

*For any* completed backtest run on a valid DataFrame, the equity curve SHALL satisfy all three conditions simultaneously: (a) `len(equity_curve) == len(df)`, (b) all values are finite (no NaN or Infinity), (c) all values are `> 0` (no account blow-up).

**Validates: Requirements 8.6, 8.7, 8.8**

---

### Property 7: EV gate blocks negative-EV trades

*For any* `(regime, entry_type, conviction_tier)` key with `>= 10` historical trades in `bt_memory` where `estimated_ev <= 0`, the Expectancy_Gate SHALL block the entry. No trade with a negative estimated EV and sufficient data SHALL appear in the completed trade list.

**Validates: Requirements 4.1, 4.4, 4.7**

---

### Property 8: Staged trailing SL monotonicity

*For any* LONG trade, the `stop_loss` value SHALL be monotonically non-decreasing across all bars of the trade (it can only move up or stay the same). *For any* SHORT trade, `stop_loss` SHALL be monotonically non-increasing. The SL SHALL never move in a direction that reduces locked profit.

**Validates: Requirements 5.1, 5.2, 5.5**

---

### Property 9: Regime and regime-type score floors

*For any* entry in `BREAKOUT` regime, the trade's `score` SHALL be `>= 65`. *For any* entry in `PRE_EXPIRY` regime, `score >= 60`. *For any* `(TRENDING, MOM ENTRY)` trade, `score >= 60`. *For any* `(TRENDING, EMA BOUNCE)` trade, `score >= 65`. No trade violating these floors SHALL appear in the completed trade list.

**Validates: Requirements 6.5, 6.6**

---

### Property 10: Blocked combo exclusion

*For any* `(regime, entry_type)` pair listed in `_BLOCKED_COMBOS`, no completed trade with that combination SHALL appear in the trade list when the engine runs with that combo blocked.

**Validates: Requirement 6.1**

---

### Property 11: Result dict metric correctness

*For any* completed backtest with `>= 100` trades, the result dict SHALL satisfy: `non_loss_rate == count(t for t in trades if t['dollar_pnl'] > 0) / len(trades)`, `win_rate == count(t for t in trades if t['result'] == 'WIN') / len(trades)`, and `abs(sum(t['dollar_pnl'] for t in trades) - (equity_curve[-1] - capital)) < 1.0` (PnL-equity round-trip within ₹1).

**Validates: Requirements 1.1, 1.2, 8.9**

---

### Property 12: Trade record completeness

*For any* completed (non-open) trade record, all of the following fields SHALL be present and non-None: `entry_time`, `exit_time`, `entry_price`, `exit_price`, `direction`, `result`, `dollar_pnl`, `realism_cost`, `regime`, `entry_type`, `score`, `confluence`, `dte`, `bars_held`.

**Validates: Requirement 8.10**

---

### Property 13: generate_blocked_combos correctness

*For any* trade list and parameters `(min_trades, max_win_rate)`, every combo returned by `generate_blocked_combos()` SHALL have `trade_count >= min_trades` AND `win_rate < max_win_rate`. No combo with `trade_count < min_trades` SHALL appear in the output.

**Validates: Requirements 6.3, 6.4**

---

### Property 14: compute_dte correctness

*For any* date that is a Thursday and `inst_name="NIFTY"`, `compute_dte(date, "NIFTY") == 0`. *For any* date that is a Wednesday and `inst_name="NIFTY"`, `compute_dte(date, "NIFTY") == 6`. The DTE SHALL always be in `[0, 6]` for weekly expiry instruments.

**Validates: Requirement 7.6**

---

### Property 15: Regression warning fires on degradation

*For any* `baseline_metrics` dict and result where `non_loss_rate < baseline_metrics['non_loss_rate'] - 0.05`, the `regression_warnings` list SHALL contain `"NON_LOSS_RATE_REGRESSION"`. *For any* result where `expectancy_rs < baseline_metrics['expectancy_rs'] * 0.80`, the list SHALL contain `"EXPECTANCY_REGRESSION"`.

**Validates: Requirements 10.1, 10.2, 10.3**


---

## Testing Strategy

### Dual Testing Approach

Unit tests cover specific examples, constants, and structural checks. Property tests cover universal correctness across generated inputs. Both are needed.

### Property-Based Testing Library

Use **Hypothesis** (already installed — `tests/test_properties.py` uses it). Minimum 200 iterations per property test (the pure functions are fast; 200 gives good coverage without being slow).

### Test File: `tests/test_properties.py` (extend)

Add a new section for backtest engine properties. Use the same AST-extraction pattern already in the file to avoid importing Streamlit:

```python
# ─── Backtest engine namespace (loaded once) ──────────────────────────────────
_BT_NS: dict = {}

def _get_bt_ns() -> dict:
    global _BT_NS
    if not _BT_NS:
        _BT_NS = _load_ns(
            ROOT / "uimp_v7_fyers_backtest.py",
            {"calculate_realism_cost", "score_signal_bt", "compute_dte",
             "generate_blocked_combos", "OPTION_COST_PER_LOT",
             "THETA_COST_PER_LOT_PER_BAR"},
            extra_exec=(
                "import numpy as np\nimport pandas as pd\n"
                "PROFILE_ATR_MULT = {'NIFTY': 1.0}\n"
                "TRADE_LOT_SIZE = 75\n"
                "_BLOCKED_COMBOS = set()\n"
                "_REGIME_SCORE_FLOORS = {}\n"
                "_REGIME_TYPE_SCORE_FLOORS = {}\n"
            ),
        )
    return _BT_NS
```

**Property test implementations:**

| Property | Test name | Strategy |
|---|---|---|
| P1: Score bounds | `test_score_signal_bt_bounded` | Generate random row dicts with `st.fixed_dictionaries(...)`, call `score_signal_bt`, assert both in [0,100] and finite |
| P2: Cost non-negativity | `test_realism_cost_non_negative` | `st.integers(1,100)` × `st.integers(0,50)` × `st.booleans()` |
| P3: Cost lot linearity | `test_realism_cost_lot_linearity` | Same generators; assert `cost(2n,b) == 2*cost(n,b)` |
| P4: Cost bars monotone | `test_realism_cost_bars_monotone` | `b1 <= b2`; assert `cost(n,b1) <= cost(n,b2)` |
| P5: Stress multiplier | `test_realism_cost_stress_multiplier` | `st.floats(0.1, 5.0)`; assert `cost(n,b,m) == m*cost(n,b,1.0)` |
| P13: generate_blocked_combos | `test_generate_blocked_combos_correctness` | Generate random trade lists with `st.lists(st.fixed_dictionaries(...))` |
| P14: compute_dte | `test_compute_dte_thursday_nifty` | Generate dates; assert Thursday NIFTY → 0, range [0,6] |
| P15: Regression warnings | `test_regression_warning_fires` | Generate (baseline, result) pairs where NLR drops > 0.05 |

### Test File: `tests/test_backtest_integrity.py` (extend)

Add result dict schema tests:

```python
def test_result_dict_has_required_keys():
    """run_backtest() must return a result dict with all required keys."""
    df = _make_df(300)
    _, _, _, result = _run(df)
    required = {
        'non_loss_rate', 'win_rate', 'expectancy_rs', 'profit_factor',
        'avg_win_rs', 'avg_loss_rs', 'median_win_rs', 'median_loss_rs',
        'cost_as_pct_of_gross', 'trades_per_day', 'max_consecutive_losses',
        'max_consecutive_wins', 'ev_blocked_count', 'monthly_non_loss_rates',
        'low_sample_warning', 'high_cost_warning', 'regression_warnings',
        'metadata', 'combo_stats',
    }
    assert required.issubset(result.keys()), f"Missing keys: {required - result.keys()}"

def test_trade_records_have_required_fields():
    """Every completed trade must have all required fields."""
    df = _make_df(300)
    trades, _, _, _ = _run(df)
    required_fields = {
        'entry_time', 'exit_time', 'entry_price', 'exit_price',
        'direction', 'result', 'dollar_pnl', 'realism_cost',
        'regime', 'entry_type', 'score', 'confluence', 'dte', 'bars_held',
    }
    for t in trades:
        if t.get('still_open'):
            continue
        missing = required_fields - set(t.keys())
        assert not missing, f"Trade missing fields: {missing}"
```

### Unit Tests (example-based)

Add to `tests/test_backtest_integrity.py`:

- `test_option_cost_per_lot_constant()` — assert `OPTION_COST_PER_LOT == 350`
- `test_theta_cost_per_lot_per_bar_constant()` — assert `THETA_COST_PER_LOT_PER_BAR == 8`
- `test_realism_cost_raises_on_zero_lots()` — assert `ValueError` for `num_lots=0`
- `test_realism_cost_raises_on_negative_bars()` — assert `ValueError` for `bars_held=-1`
- `test_low_sample_warning_fires_below_100_trades()` — run on tiny df, assert `low_sample_warning=True`
- `test_metadata_keys_present()` — assert all metadata keys present in result
- `test_walk_forward_insufficient_cycles_warning()` — run on 2-month df, assert warning


---

## Design Decisions and Rationale

**1. Extract pure functions rather than refactor the loop.** The main loop in `run_backtest()` is ~1500 lines and deeply stateful. Extracting `calculate_realism_cost()`, `score_signal_bt()`, `compute_dte()`, and `generate_blocked_combos()` as standalone pure functions gives us testability without touching the loop's control flow. The loop calls these functions; the functions don't know about the loop.

**2. Result dict as fourth return element.** The existing return is `(trades, equity_curve, d, learning_info)`. Replacing `learning_info` with `result_dict` (which includes all learning info as a sub-key) is backward-compatible for callers that unpack only the first three elements. Callers that used `learning_info` directly need a one-line update to `result_dict['learning_stats']` etc.

**3. EV gate wired to `learning_enabled` path.** The EV gate requires `bt_memory` to have historical stats. It only makes sense when `learning_enabled=True`. When `learning_enabled=False`, `bt_memory` is None and the EV gate is a no-op regardless of `ev_gate_enabled`. This is the correct behavior — without memory, there are no stats to gate on.

**4. Walk-forward uses fixed params, not re-optimization.** Re-optimizing per window would require a separate optimizer (grid search, Bayesian, etc.) which is out of scope. The walk-forward's purpose is to validate that the current `optimized_params.json` generalizes out-of-sample, not to find new params.

**5. DTE computed from bar date, not from a live options chain.** In backtest, we don't have actual option expiry data. `compute_dte()` uses the weekly expiry calendar (Thu/Wed/Fri) as a proxy. This is the same approach used in `detect_market_regime_bt()` for `is_pre_expiry` detection (already in the code at ~line 730).

**6. Session prime-window gate applies to non-EXTREME only.** EXTREME conviction trades (score ≥ 65, conf ≥ 7, strong confirms ≥ 2) are rare high-quality setups that should be allowed any time within the session. Blocking them outside prime windows would reduce the non-loss rate by eliminating the best trades.

**7. `peak_premium_pct` uses spot-price proxy.** We don't have actual option premium data in backtest. `peak_favorable_pts / entry_price * 100` is the spot-price P&L percentage, which approximates premium P&L via the existing `DELTA_MULT` convention. This is consistent with how the rest of the engine handles option P&L estimation.

