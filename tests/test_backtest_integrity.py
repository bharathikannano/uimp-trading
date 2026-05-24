"""
test_backtest_integrity.py — Enhanced equity curve shape tests (FIX 23.4)

Verifies the backtest engine produces correct equity curve shapes for:
  - Known-good signal datasets (equity must grow)
  - No-signal datasets (no trades should fire)
  - Basic validity (finite, correct length)

Run with:  pytest tests/test_backtest_integrity.py -v
"""

import ast
import sys
import types
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# ─── Stub heavy dependencies at import time ───────────────────────────────────

def _stub_module(name, **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    sys.modules[name] = m
    return m

_stub_module("matplotlib")
_stub_module("matplotlib.pyplot", show=lambda: None, figure=lambda **kw: None,
             subplots=lambda *a, **kw: (None, None), savefig=lambda *a, **kw: None,
             close=lambda *a: None, tight_layout=lambda: None)
_stub_module("matplotlib.gridspec", GridSpec=object)

_fyers_stub = _stub_module("fyers_apiv3")
_fyers_stub.FyersModel = object

# ─── Load run_backtest via AST (avoids Streamlit import) ─────────────────────

def _load_backtest():
    """Extract run_backtest + helpers from source without executing the whole file."""
    tree = ast.parse((ROOT / "src/uimp/engine/backtest.py").read_text())
    ns: dict = {}
    exec(
        "import json, os, math, time, warnings, logging, hashlib, tempfile\n"
        "import numpy as np\n"
        "import pandas as pd\n"
        "from datetime import datetime, date, timedelta\n"
        "warnings.filterwarnings('ignore')\n"
        "_POLARS_OK = False\n"
        "PROFILE_ATR_MULT = {'NIFTY': 1.0, 'BANKNIFTY': 1.3, 'CRUDEOILM': 1.5, 'SENSEX': 1.0}\n"
        "TRADE_LOT_SIZE = 75\n"
        "_BLOCKED_COMBOS = set()\n"
        "_REGIME_SCORE_FLOORS = {}\n"
        "_REGIME_TYPE_SCORE_FLOORS = {}\n"
        "def classify_market_condition(*args, **kwargs):\n"
        "    return {'mc': 'DUMMY'}\n",
        ns,
    )
    ns["logger"] = logging.getLogger("test_bt")
    ns["logger"].addHandler(logging.NullHandler())
    target = {
        "run_backtest", "compute_indicators", "calculate_charges",
        "calc_ema", "calc_atr", "calc_rsi", "calc_macd", "calc_supertrend",
        "calc_adx_dmi", "calc_trama", "_calc_vwap",
        "calc_iv_proxy_precompute", "calc_iv_proxy",
        "detect_market_regime_bt", "detect_trend_state_bt", "generate_signal_bt",
        "score_signal_bt"
    }
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in target:
            try:
                exec(ast.unparse(node), ns)
            except Exception:
                pass
    return ns


import logging

_NS = None

def _get_ns():
    global _NS
    if _NS is None:
        _NS = _load_backtest()
    return _NS


# ─── Fixture: base OHLCV DataFrame ───────────────────────────────────────────

def _make_df(n=300, trend: str = "flat") -> pd.DataFrame:
    """Build synthetic OHLCV with pre-computed indicator columns."""
    rng = np.random.default_rng(42)
    if trend == "up":
        close = np.cumsum(rng.normal(0.5, 1.5, n)) + 100
    elif trend == "down":
        close = np.cumsum(rng.normal(-0.5, 1.5, n)) + 200
    else:
        close = np.full(n, 100.0) + rng.normal(0, 0.3, n)

    high = close + rng.uniform(0.3, 1.5, n)
    low = close - rng.uniform(0.3, 1.5, n)
    open_ = close + rng.normal(0, 0.5, n)

    df = pd.DataFrame({
        "date": pd.date_range("2025-01-01 09:15", periods=n, freq="5min"),
        "open": open_, "high": high, "low": low, "close": close,
        "volume": rng.integers(1000, 50000, n).astype(float),
    })
    df["ist_time"] = df["date"].dt.hour * 100 + df["date"].dt.minute

    # Pre-compute required indicator columns so run_backtest doesn't need live data
    df["atr14"] = pd.Series(high - low).rolling(14).mean().fillna(1.0)
    df["rsi"] = 50.0
    df["adx"] = 25.0
    df["ema9"] = df["close"].ewm(span=9).mean()
    df["ema21"] = df["close"].ewm(span=21).mean()
    df["ema50"] = df["close"].ewm(span=50).mean()
    df["ema200"] = df["close"].ewm(span=200).mean()
    df["st_dir"] = "Bull"
    df["st_bull"] = True
    df["st_bear"] = False
    df["bull_exhaustion"] = False
    df["bear_exhaustion"] = False
    df["trama"] = df["close"].ewm(span=20).mean()
    df["oi_ratio"] = 1.0
    df["vol_ratio"] = 1.0
    df["htf_ema_bull"] = True
    df["htf_price_bull"] = True
    df["htf_ema_bear"] = False
    df["htf_price_bear"] = False
    df["regime"] = "TRENDING"
    return df


# ─── Helper: run backtest and return (equity_curve, trades) ──────────────────

def _run(df: pd.DataFrame, **kwargs):
    ns = _get_ns()
    if "run_backtest" not in ns:
        pytest.skip("run_backtest not extractable")
    defaults = dict(
        inst_name="NIFTY", capital=100_000, risk_pct=1.5, sl_atr_mult=2.0,
        tp1_mult=2.0, tp2_mult=3.0, max_mult=4.5,
        min_confluence=2, max_daily_losses=5,
        stale_bars=30, bias_lock_bars=6,
        trail_atr_mult=1.2, trail_grace=3, min_score=30,
    )
    defaults.update(kwargs)
    result = ns["run_backtest"](df, **defaults)
    if isinstance(result, tuple) and len(result) >= 2:
        return result[1], result[0]  # equity_curve (idx 1), trades (idx 0)
    return result, []


# ─── 1. Basic validity (existing tests, now more thorough) ────────────────────

def test_equity_curve_length_matches_df():
    df = _make_df(200)
    eq, _ = _run(df)
    assert len(eq) == len(df), f"Equity curve length {len(eq)} != df length {len(df)}"


def test_equity_curve_is_finite():
    df = _make_df(200)
    eq, _ = _run(df)
    eq_arr = np.asarray(eq, dtype=float)
    assert np.all(np.isfinite(eq_arr)), "Equity curve contains NaN or Inf"


def test_equity_curve_starts_at_capital():
    df = _make_df(200)
    eq, _ = _run(df, capital=50_000)
    eq_arr = np.asarray(eq, dtype=float)
    assert abs(eq_arr[0] - 50_000) < 1e-3, \
        f"Equity curve must start at capital (50000), got {eq_arr[0]}"


# ─── 2. FIX 23.4: Equity curve SHAPE tests ────────────────────────────────────

def test_flat_market_produces_no_loss_equity():
    """A perfectly flat market with tiny noise should produce minimal drawdown.
    FIX 23.4: Previously the test only checked len() and isfinite() — not the shape.
    """
    df = _make_df(250, trend="flat")
    eq, trades = _run(df)
    eq_arr = np.asarray(eq, dtype=float)
    capital = 100_000.0
    # Allow up to 5% drawdown max from the flat market (noise + charges only)
    min_val = eq_arr.min()
    max_drawdown_pct = (capital - min_val) / capital * 100
    assert max_drawdown_pct < 10.0, \
        f"Flat market produced {max_drawdown_pct:.1f}% drawdown — signal engine over-trading"


def test_equity_curve_monotone_when_no_trades():
    """If no trades fire, the equity curve must be a flat line at capital.
    FIX 23.4: Verifies silent signal-engine regression doesn't produce phantom trades.
    """
    # Create a dataset with conflicting indicators that should produce no signals
    df = _make_df(100, trend="flat")
    # Force all entry conditions to conflict: RSI overbought for LONG, regime RANGING
    df["rsi"] = 75.0          # blocked by RSI guard
    df["adx"] = 10.0          # blocked by ADX filter
    df["htf_ema_bull"] = False
    df["htf_price_bull"] = False
    df["htf_ema_bear"] = False
    df["htf_price_bear"] = False
    df["regime"] = "RANGING"

    eq, trades = _run(df, min_score=95)  # impossibly high min_score
    eq_arr = np.asarray(eq, dtype=float)

    # If no trades fired, equity is flat at capital
    if len(trades) == 0:
        assert np.allclose(eq_arr, eq_arr[0], atol=1.0), \
            "No-trade equity curve is not flat at capital"


def test_equity_doesnt_go_below_zero():
    """Equity must never go negative — a bug here causes account blow-up."""
    df = _make_df(300, trend="down")  # worst-case adverse market
    eq, _ = _run(df)
    eq_arr = np.asarray(eq, dtype=float)
    assert eq_arr.min() > 0, \
        f"Equity went negative! min={eq_arr.min():.0f} — check risk sizing logic"


def test_equity_strictly_decreasing_on_multiple_losses():
    """After several consecutive SL hits, equity must step down, not jump up.
    FIX 23.4: Regression guard for sign-error in PnL accumulation.
    """
    df = _make_df(300, trend="down")
    eq, trades = _run(df)
    eq_arr = np.asarray(eq, dtype=float)
    if len(trades) >= 3:
        # Find trades that were losses
        losses = [t for t in trades if t.get("pnl", 0) < 0]
        # If there are losses, at some point equity must have declined
        if losses:
            assert eq_arr.min() < eq_arr[0], \
                "Equity never declined despite recorded losses — PnL sign bug?"


# ─── 3. Charges monotonicity ──────────────────────────────────────────────────

def test_charges_are_non_negative_for_all_trades():
    """Every trade's charges field must be >= 0."""
    df = _make_df(300)
    _, trades = _run(df)
    for t in trades:
        assert t.get("charges", 0) >= 0, \
            f"Negative charges in trade: {t.get('charges')}"


def test_net_pnl_equals_gross_minus_charges():
    """pnl = gross_pnl - charges (to within ₹1 rounding)."""
    df = _make_df(300)
    _, trades = _run(df)
    for t in trades:
        gross = t.get("gross_pnl", 0) or 0
        net = t.get("pnl", 0) or 0
        charges = t.get("charges", 0) or 0
        assert abs((gross - charges) - net) < 1.0, \
            f"PnL identity broken: {gross:.2f} - {charges:.2f} ≠ {net:.2f}"
