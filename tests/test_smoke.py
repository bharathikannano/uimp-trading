"""
Smoke tests — these are the bare-minimum guarantees the app must keep.
Run with:  pytest tests/

They deliberately don't touch Streamlit / Fyers — we stub them out so the
test suite runs in any clean Python env. Integration tests that hit the broker
should be marked @pytest.mark.integration and gated behind credentials.
"""

import ast
import importlib.util
import json
import os
import sys
import tempfile
from datetime import datetime, date, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load_helpers_from(module_path: Path, names):
    """Extract specific top-level functions from a source file without importing it.
    This dodges the Streamlit / Fyers import-time side effects.
    """
    tree = ast.parse(module_path.read_text())
    ns = {}
    # Minimal stdlib imports the extracted helpers might need
    exec(
        "import json, os, hashlib, tempfile\n"
        "from datetime import datetime, date, timedelta\n",
        ns,
    )
    # No-op `njit` so functions decorated with @njit run unmodified when
    # numba isn't available in the test env. This mirrors the production
    # fallback in uimp_v7_live_trader.py.
    def _njit_noop(*a, **kw):
        if len(a) == 1 and callable(a[0]):
            return a[0]
        return lambda fn: fn
    ns["njit"] = _njit_noop
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in names:
            exec(ast.unparse(node), ns)
    return ns


# ─── 1. atomic_write_json — corruption-proof state writes ────────────────────

def test_atomic_write_json_roundtrips():
    ns = _load_helpers_from(ROOT / "src/uimp/common/config.py", {"atomic_write_json"})
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "state.json")
        ok = ns["atomic_write_json"](path, {"a": 1, "b": [2, 3], "c": "x"})
        assert ok is True
        # File exists and round-trips
        with open(path) as f:
            data = json.load(f)
        assert data == {"a": 1, "b": [2, 3], "c": "x"}
        # No leftover tmp files in the dir
        assert all(not f.startswith(".tmp_") for f in os.listdir(td))


def test_atomic_write_json_replaces_existing():
    ns = _load_helpers_from(ROOT / "src/uimp/common/config.py", {"atomic_write_json"})
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "state.json")
        ns["atomic_write_json"](path, {"v": 1})
        ns["atomic_write_json"](path, {"v": 2})
        with open(path) as f:
            assert json.load(f) == {"v": 2}


# ─── 2. Strategy id deterministic & order-invariant ──────────────────────────

def test_strategy_id_deterministic_and_lot_invariant():
    ns = _load_helpers_from(ROOT / "src/uimp/ui/unified.py", {"_algo_compute_strategy_id"})
    sid1 = ns["_algo_compute_strategy_id"](
        {"risk_pct": 1.0, "inst_lots": {"NIFTY": 2}}, ["NIFTY", "BANKNIFTY"], "S"
    )
    # Lot count and instrument order shouldn't affect the strategy id
    sid2 = ns["_algo_compute_strategy_id"](
        {"risk_pct": 1.0, "inst_lots": {"NIFTY": 5}}, ["BANKNIFTY", "NIFTY"], "S"
    )
    # Changing risk_pct must change the id
    sid3 = ns["_algo_compute_strategy_id"](
        {"risk_pct": 2.0}, ["NIFTY", "BANKNIFTY"], "S"
    )
    assert sid1 == sid2
    assert sid1 != sid3


# ─── 3. Deployment gate evaluation ───────────────────────────────────────────

def test_deployment_gate_blocks_unprofitable_backtest():
    ns = _load_helpers_from(
        ROOT / "src/uimp/ui/unified.py",
        {"_algo_evaluate_deployment_gate"},
    )
    # Inject pandas+numpy after extracting the helper
    import pandas as pd
    import numpy as np
    ns["pd"] = pd
    ns["np"] = np

    qbt = {
        "NIFTY": {
            "trades": [{"pnl": -10}] * 12,
            "equity": [100000] * 13,
            "capital": 100000,
        }
    }
    params = {"gate_min_trades": 10, "gate_min_wr": 45.0,
              "gate_min_pf": 1.3, "gate_max_dd_pct": 5.0}
    passed, reasons, stats = ns["_algo_evaluate_deployment_gate"](qbt, params)
    assert passed is False
    assert any("WR" in r or "PF" in r or "P&L" in r for r in reasons)
    assert stats["trades"] == 12


def test_deployment_gate_blocks_when_no_backtest():
    ns = _load_helpers_from(
        ROOT / "src/uimp/ui/unified.py",
        {"_algo_evaluate_deployment_gate"},
    )
    import pandas as pd
    import numpy as np
    ns["pd"] = pd
    ns["np"] = np
    passed, reasons, _ = ns["_algo_evaluate_deployment_gate"]({}, {})
    assert passed is False
    assert any("backtest" in r.lower() for r in reasons)


# ─── 3b. Loss-side reversal guard ────────────────────────────────────────────

def test_reversal_guard_exits_short_when_bullish_confirmed():
    ns = _load_helpers_from(
        ROOT / "src/uimp/engine/live_trader.py",
        {"_evaluate_reversal_guard"},
    )
    import math
    import pandas as pd
    ns["math"] = math
    ns["pd"] = pd

    row = pd.Series({
        "close": 100.0,
        "vwap": 99.0,
        "ema21": 98.0,
        "di_plus": 30.0,
        "di_minus": 15.0,
        "st_bull": True,
        "st_bear": False,
        "htf_gate_bull": True,
        "htf_gate_bear": False,
    })
    pos = {"direction": -1, "bars_held": 1}
    oi = {"directional_oi_score": 2.0, "oi_bias": "BULLISH", "pcr": 1.35}
    params = {
        "reversal_guard_enabled": True,
        "reversal_guard_min_bars": 1,
        "reversal_guard_min_confirmations": 3,
        "reversal_guard_oi_score": 1.5,
    }

    decision = ns["_evaluate_reversal_guard"](pos, row, oi, params, spot_now=100.5)
    assert decision is not None
    assert decision["exit_reason"] == "REVERSAL_EXIT"
    assert decision["opposite_bias"] == "bullish"
    assert decision["confirmation_count"] >= 3


def test_reversal_guard_waits_without_price_confirmation():
    ns = _load_helpers_from(
        ROOT / "src/uimp/engine/live_trader.py",
        {"_evaluate_reversal_guard"},
    )
    import math
    import pandas as pd
    ns["math"] = math
    ns["pd"] = pd

    row = pd.Series({
        "close": 100.0,
        "vwap": 101.0,
        "ema21": 102.0,
        "di_plus": 20.0,
        "di_minus": 18.0,
        "st_bull": False,
        "st_bear": True,
        "htf_gate_bull": False,
        "htf_gate_bear": True,
    })
    pos = {"direction": -1, "bars_held": 1}
    oi = {"directional_oi_score": 2.5, "oi_bias": "BULLISH", "pcr": 1.4}
    params = {
        "reversal_guard_enabled": True,
        "reversal_guard_min_bars": 1,
        "reversal_guard_min_confirmations": 3,
        "reversal_guard_oi_score": 1.5,
    }

    decision = ns["_evaluate_reversal_guard"](pos, row, oi, params, spot_now=100.0)
    assert decision is None


def test_reversal_guard_ignores_invalid_oi_without_price_confirmation():
    ns = _load_helpers_from(
        ROOT / "src/uimp/engine/live_trader.py",
        {"_evaluate_reversal_guard"},
    )
    import math
    import pandas as pd
    ns["math"] = math
    ns["pd"] = pd

    row = pd.Series({
        "close": 100.0,
        "vwap": 101.0,
        "ema21": 102.0,
        "di_plus": 20.0,
        "di_minus": 18.0,
        "st_bull": False,
        "st_bear": True,
        "htf_gate_bull": False,
        "htf_gate_bear": True,
    })
    pos = {"direction": -1, "bars_held": 1}
    invalid_oi = {
        "oi_valid": False,
        "directional_oi_score": 5.0,
        "oi_bias": "BULLISH",
        "pcr_signal": "BULLISH",
        "pcr": 2.0,
    }
    params = {
        "reversal_guard_enabled": True,
        "reversal_guard_min_bars": 1,
        "reversal_guard_min_confirmations": 3,
        "reversal_guard_oi_score": 1.5,
    }

    assert ns["_evaluate_reversal_guard"](pos, row, invalid_oi, params, spot_now=100.0) is None


def test_quote_age_prefers_exchange_timestamp_over_receive_time():
    ns = _load_helpers_from(
        ROOT / "src/uimp/engine/live_trader.py",
        {"_quote_age_seconds"},
    )
    import time
    ns["time"] = time

    now = time.time()
    quote = {"last_traded_time": now - 120, "_received_ts": now}
    age = ns["_quote_age_seconds"](quote)
    assert 115 <= age <= 125


def test_analyze_oi_marks_zero_pcr_as_invalid():
    ns = _load_helpers_from(
        ROOT / "src/uimp/engine/live_trader.py",
        {"analyze_oi"},
    )
    chain = {
        "calls": [{"strike_price": 100, "open_interest": 1000, "change_in_oi": 0}],
        "puts": [{"strike_price": 100, "open_interest": 0, "change_in_oi": 0}],
        "raw": [
            {"strike_price": 100, "option_type": "CE", "open_interest": 1000, "change_in_oi": 0},
            {"strike_price": 100, "option_type": "PE", "open_interest": 0, "change_in_oi": 0},
        ],
    }

    result = ns["analyze_oi"](chain, 100)
    assert result["oi_valid"] is False
    assert result["pcr_signal"] == "INVALID"
    assert result["directional_oi_score"] == 0.0


def test_paper_position_rows_reflect_open_engine_positions():
    ns = _load_helpers_from(
        ROOT / "src/uimp/engine/live_trader.py",
        {"_safe_float", "_safe_int", "_paper_position_rows_from_states", "_paper_protective_order_rows_from_states"},
    )
    import numpy as np
    import pandas as pd
    ns["np"] = np
    ns["pd"] = pd
    states = {
        "NIFTY": {
            "position": {
                "option_symbol": "NSE:NIFTY26MAY25000CE",
                "dir_str": "LONG",
                "entry_type": "TL BREAK",
                "entry_premium": 100.0,
                "current_premium": 112.0,
                "qty": 75,
                "lots": 1,
                "lot_size": 75,
                "capital_deployed": 7500.0,
                "capital_pct": 7.5,
                "entry_order_id": "PAPER_ENTRY",
                "sl_order_id": "PAPER_SL",
                "tp1_order_id": "PAPER_TP1",
                "current_sl": 80.0,
                "option_tp1": 130.0,
                "tp1_qty": 75,
                "tp1_hit": False,
            }
        }
    }

    positions = ns["_paper_position_rows_from_states"](states)
    orders = ns["_paper_protective_order_rows_from_states"](states)

    assert positions[0]["mode"] == "PAPER"
    assert positions[0]["symbol"] == "NSE:NIFTY26MAY25000CE"
    assert positions[0]["netQty"] == 75
    assert positions[0]["unrealized_pnl"] == 900.0
    assert {o["type"] for o in orders} == {"SL", "TP1"}


# ─── 4. Lot sizes reflect current SEBI/NSE/BSE specs ─────────────────────────

@pytest.mark.parametrize(
    "instrument,expected_lot",
    [
        ("NIFTY", 75),       # post-Nov 2024 SEBI revision
        ("BANKNIFTY", 35),   # post-Apr 2025 SEBI revision
        ("SENSEX", 20),      # post-Nov 2024 BSE revision
        ("FINNIFTY", 65),
        ("MIDCPNIFTY", 140),
        ("CRUDEOIL", 100),
        ("NATURALGAS", 1250),
        ("CRUDEOILM", 10),
        ("NATGASM", 250),
    ],
)
def test_lot_sizes_current(instrument, expected_lot):
    """Critical guardrail — lot sizes drive every margin and risk calc."""
    import re

    src = (ROOT / "src/uimp/common/__init__.py").read_text()
    m = re.search(
        rf'"{instrument}":\s*\{{[^}}]*"lot_size":\s*(\d+)', src, re.DOTALL
    )
    assert m is not None, f"{instrument} entry missing from INSTRUMENTS"
    assert int(m.group(1)) == expected_lot, (
        f"{instrument} lot size out of date — got {m.group(1)}, expected {expected_lot}"
    )


# ─── 5. Strategy filter module — pure-function guardrails ───────────────────

def test_time_of_day_filter_blocks_opening():
    import sys
    sys.path.insert(0, str(ROOT))
    from uimp_v7_strategy_filters import is_entry_time_allowed
    # 9:20, session opens 9:15, block first 15 min → not allowed
    ok, reason = is_entry_time_allowed(920, 915, 1510, {"tod_block_opening_min": 15})
    assert ok is False and "first 15 min" in reason
    # 9:35 → allowed
    ok, _ = is_entry_time_allowed(935, 915, 1510, {"tod_block_opening_min": 15})
    assert ok is True


def test_time_of_day_filter_blocks_last_minutes():
    from uimp_v7_strategy_filters import is_entry_time_allowed
    ok, reason = is_entry_time_allowed(1505, 915, 1510, {"tod_block_last_min": 10})
    assert ok is False and "last 10 min" in reason
    ok, _ = is_entry_time_allowed(1450, 915, 1510, {"tod_block_last_min": 10})
    assert ok is True


def test_time_of_day_filter_blocks_lunch():
    from uimp_v7_strategy_filters import is_entry_time_allowed
    ok, reason = is_entry_time_allowed(1200, 915, 1510, {"tod_block_lunch": True})
    assert ok is False and "lunch" in reason
    ok, _ = is_entry_time_allowed(1430, 915, 1510, {"tod_block_lunch": True})
    assert ok is True


def test_time_of_day_filter_defaults_allow():
    """With no flags set, every reasonable time during the session is allowed."""
    from uimp_v7_strategy_filters import is_entry_time_allowed
    for t in (920, 1000, 1200, 1400, 1500):
        ok, _ = is_entry_time_allowed(t, 915, 1510, {})
        assert ok is True, f"plain config rejected {t}"


def test_loss_cooldown_escalates():
    from uimp_v7_strategy_filters import loss_cooldown_bars
    p = {"loss_cooldown_escalation": True, "loss_cooldown_base_bars": 3,
         "loss_cooldown_step_bars": 3, "loss_cooldown_cap_bars": 24}
    assert loss_cooldown_bars(0, p) == 0      # no loss
    assert loss_cooldown_bars(1, p) == 3      # first loss → base
    assert loss_cooldown_bars(2, p) == 6      # second → base + 1*step
    assert loss_cooldown_bars(3, p) == 9      # third → base + 2*step
    # Caps at configured limit
    assert loss_cooldown_bars(20, p) == 24
    # Off → always 0
    assert loss_cooldown_bars(5, {}) == 0


def test_winstreak_shrinks_size():
    from uimp_v7_strategy_filters import winstreak_size_multiplier
    p = {"winstreak_size_reduction": True, "winstreak_trigger": 4, "winstreak_size_pct": 0.5}
    assert winstreak_size_multiplier(3, p) == 1.0
    assert winstreak_size_multiplier(4, p) == 0.5    # trigger hit
    assert winstreak_size_multiplier(10, p) == 0.5   # stays at the shrunk multiplier
    # Off → always 1.0
    assert winstreak_size_multiplier(10, {}) == 1.0


def test_score_weighted_sizing_ramp():
    from uimp_v7_strategy_filters import score_size_multiplier
    p = {"score_weighted_sizing": True, "score_full_size_at": 70, "score_min_size_pct": 0.6}
    # At min_score → floor
    assert abs(score_size_multiplier(25, 25, p) - 0.6) < 1e-6
    # At full-size threshold → 1.0
    assert score_size_multiplier(70, 25, p) == 1.0
    # Halfway → halfway up from floor to 1.0
    halfway_score = 25 + (70 - 25) / 2
    expected = 0.6 + 0.4 * 0.5
    assert abs(score_size_multiplier(halfway_score, 25, p) - expected) < 1e-6
    # Off → always 1.0
    assert score_size_multiplier(30, 25, {}) == 1.0


def test_multibar_confirmation():
    from uimp_v7_strategy_filters import multibar_confirmed
    p_on = {"multibar_confirm": True, "multibar_confirm_n": 2}
    # Three entries: [prev_2, prev_1, current_bar] — current bar is excluded from check
    # Two preceding bullish bars → LONG confirmed
    assert multibar_confirmed([1, 1, 1], +1, p_on) is True
    # Mixed preceding bars (current is bull, but preceding mixed) → not confirmed
    assert multibar_confirmed([-1, 1, 1], +1, p_on) is False
    # Only n items (not enough to exclude current bar) → False
    assert multibar_confirmed([1, 1], +1, p_on) is False
    # Off → always True regardless of history
    assert multibar_confirmed([-1, 1], +1, {}) is True
    # Not enough history → False (refuse to confirm)
    assert multibar_confirmed([1], +1, p_on) is False


def test_aggregate_evaluate_entry_filters():
    from uimp_v7_strategy_filters import evaluate_entry_filters
    # All filters on, conditions ideal → allowed, size multiplier near 1
    p = {
        "tod_block_opening_min": 15, "tod_block_last_min": 10,
        "loss_cooldown_escalation": True, "loss_cooldown_base_bars": 3,
        "winstreak_size_reduction": True, "winstreak_trigger": 4,
        "score_weighted_sizing": True, "score_full_size_at": 70,
        "multibar_confirm": True, "multibar_confirm_n": 2,
    }
    # direction_history needs n+1=3 items; last entry is current bar (excluded from check)
    res = evaluate_entry_filters(
        now_hhmm=1100, session_start_hhmm=915, force_close_hhmm=1510,
        consec_losses=0, consec_wins=1, score=75, min_score=25,
        direction=+1, direction_history=[1, 1, 1], bars_since_last_exit=20, params=p,
    )
    assert res["allowed"] is True
    assert res["size_multiplier"] == 1.0

    # Stack of failures
    res = evaluate_entry_filters(
        now_hhmm=920, session_start_hhmm=915, force_close_hhmm=1510,
        consec_losses=2, consec_wins=0, score=30, min_score=25,
        direction=+1, direction_history=[-1, 1, 1],
        bars_since_last_exit=2, params=p,
    )
    assert res["allowed"] is False
    assert any("time-of-day" in b for b in res["blocks"])
    assert any("cooldown" in b for b in res["blocks"])
    assert any("confirmation" in b for b in res["blocks"])
    # Size multiplier still computed even if blocked (combines winstreak × score)
    assert 0.5 < res["size_multiplier"] < 0.7



# ─── 6. Capital fields + dynamic lot resolution ──────────────────────────────

def test_csv_header_has_capital_and_lot_fields():
    """The trade-log CSV must expose cap_pct + cap_total + mode + slip + ttf so
    historical analysis can reconcile capital and execution quality.
    """
    src = (ROOT / "src/uimp/engine/live_trader.py").read_text()
    # Header line written when the CSV is first created
    assert "capital,cap_pct,cap_total" in src, "capital_pct columns missing from CSV header"
    assert "mode,slip,ttf" in src, "mode/slip/ttf columns missing from CSV header"


def test_dynamic_lot_size_falls_back_to_hardcoded():
    """When fyers is None or returns nothing, the resolver must return the table value."""
    src = ROOT / "src/uimp/engine/live_trader.py"
    # Use the same AST extraction pattern as the other tests, but we also need
    # the INSTRUMENTS dict and a logger stub.
    import logging
    tree = ast.parse(src.read_text())
    ns = {}
    exec("import json, os, hashlib, tempfile, time\n"
         "from datetime import datetime, date, timedelta\n", ns)
    ns["logger"] = logging.getLogger("t")
    ns["logger"].addHandler(logging.NullHandler())
    ns["_LOT_SIZE_CACHE"] = {}
    ns["_LOT_SIZE_CACHE_TS"] = {}
    ns["INSTRUMENTS"] = {
        "NIFTY": {"is_mcx": False, "spot_symbol": "NSE:NIFTY50-INDEX", "lot_size": 75},
        "CRUDEOILM": {"is_mcx": True, "mcx_base": "CRUDEOILM", "lot_size": 10},
    }
    # Stubs the helper depends on
    ns["fetch_live_quote"] = lambda f, s: None
    ns["_mcx_near_month_symbol"] = lambda b: f"MCX:{b}25MAYFUT"
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "fetch_dynamic_lot_size":
            exec(ast.unparse(node), ns)

    # No fyers → fallback
    assert ns["fetch_dynamic_lot_size"](None, "NIFTY") == 75
    assert ns["fetch_dynamic_lot_size"](None, "CRUDEOILM") == 10
    # Cache is populated
    assert ns["_LOT_SIZE_CACHE"].get("NIFTY") == 75


def test_dynamic_lot_size_uses_broker_value_when_available():
    """If Fyers option chain returns lot_size, the resolver honors it (and logs the swap)."""
    import logging
    src = ROOT / "src/uimp/engine/live_trader.py"
    tree = ast.parse(src.read_text())
    ns = {}
    exec("import json, os, hashlib, tempfile, time\n"
         "from datetime import datetime, date, timedelta\n", ns)
    ns["logger"] = logging.getLogger("t2")
    ns["logger"].addHandler(logging.NullHandler())
    ns["_LOT_SIZE_CACHE"] = {}
    ns["_LOT_SIZE_CACHE_TS"] = {}
    ns["INSTRUMENTS"] = {
        "NIFTY": {"is_mcx": False, "spot_symbol": "NSE:NIFTY50-INDEX", "lot_size": 50},
    }
    ns["fetch_live_quote"] = lambda f, s: None
    ns["_mcx_near_month_symbol"] = lambda b: ""

    class FakeFyers:
        def optionchain(self, data):
            # Simulate Fyers response with lot_size = 75 on each row
            return {"s": "ok", "data": [
                {"strike_price": 23500, "option_type": "CE", "lot_size": 75, "ltp": 120},
                {"strike_price": 23500, "option_type": "PE", "lot_size": 75, "ltp": 80},
            ]}

    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "fetch_dynamic_lot_size":
            exec(ast.unparse(node), ns)

    # Hardcoded table has 50 but broker returns 75 — resolver picks 75
    assert ns["fetch_dynamic_lot_size"](FakeFyers(), "NIFTY") == 75


def test_dynamic_lot_size_cache_ttl():
    """A second call within TTL must use the cached value, not re-hit the broker."""
    import logging
    src = ROOT / "src/uimp/engine/live_trader.py"
    tree = ast.parse(src.read_text())
    ns = {}
    exec("import json, os, hashlib, tempfile, time\n"
         "from datetime import datetime, date, timedelta\n", ns)
    ns["logger"] = logging.getLogger("t3")
    ns["logger"].addHandler(logging.NullHandler())
    ns["_LOT_SIZE_CACHE"] = {}
    ns["_LOT_SIZE_CACHE_TS"] = {}
    ns["INSTRUMENTS"] = {"NIFTY": {"is_mcx": False, "spot_symbol": "x", "lot_size": 50}}
    ns["fetch_live_quote"] = lambda f, s: None
    ns["_mcx_near_month_symbol"] = lambda b: ""

    calls = {"n": 0}

    class FakeFyers:
        def optionchain(self, data):
            calls["n"] += 1
            return {"s": "ok", "data": [{"strike_price": 1, "lot_size": 90, "ltp": 10}]}

    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "fetch_dynamic_lot_size":
            exec(ast.unparse(node), ns)

    fy = FakeFyers()
    ns["fetch_dynamic_lot_size"](fy, "NIFTY")
    ns["fetch_dynamic_lot_size"](fy, "NIFTY")  # cached
    ns["fetch_dynamic_lot_size"](fy, "NIFTY")  # cached
    assert calls["n"] == 1, f"Expected 1 broker call (cached), got {calls['n']}"


# ─── 7. SuperTrend hot loop produces sane output ─────────────────────────────

def test_supertrend_loop_outputs_finite_values():
    """The JIT-compiled inner loop must produce finite numbers for normal candles."""
    ns = _load_helpers_from(
        ROOT / "src/uimp/engine/live_trader.py", {"_calc_supertrend_loop"}
    )
    import numpy as np
    ns["np"] = np
    # 60 candles drifting upward
    n = 60
    rng = np.random.default_rng(42)
    close = np.cumsum(rng.normal(0.1, 1.0, n)) + 100
    high = close + 0.3
    low = close - 0.3
    # ATR proxy & bands
    hl2 = (high + low) / 2
    atr = np.full(n, 0.5)
    ub = hl2 + 3 * atr
    lb = hl2 - 3 * atr
    st, d_arr = ns["_calc_supertrend_loop"](ub.copy(), lb.copy(), close, n)
    # First few may be NaN until ATR warms up; after that all finite
    assert np.isfinite(st[5:]).all(), "SuperTrend produced NaN past warm-up"
    # Direction array is exactly +1 or -1
    assert set(np.unique(d_arr)).issubset({-1, 1})
