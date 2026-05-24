"""
Property-based tests using hypothesis.
Fuzz-tests critical financial functions with edge-case inputs:
  - calculate_charges() — must never return negative or NaN
  - mark_filled() — slippage must be exactly fill - expected
  - score_size_multiplier() — must always be in [floor, 1.0]
  - loss_cooldown_bars() — must be non-negative and <= cap

FIX 23.2: Module-scoped fixtures so ast.parse(257KB) runs ONCE per session,
not 500+ times inside Hypothesis examples.

Run with:  pytest tests/test_properties.py -v
"""

import ast
import logging
import math
import os
import sys
from pathlib import Path

import pytest

try:
    from hypothesis import given, assume, settings, HealthCheck
    from hypothesis import strategies as st
    HYPOTHESIS_OK = True
except ImportError:
    HYPOTHESIS_OK = False
    pytestmark = pytest.mark.skip(reason="hypothesis not installed")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


# ─── Module-level parsed namespaces (FIX 23.2) ───────────────────────────────

def _load_ns(module_path: Path, names: set, extra_exec: str = "") -> dict:
    """Extract named functions/classes from a source file via AST.
    Called ONCE at module scope — not inside Hypothesis examples.
    """
    tree = ast.parse(module_path.read_text())
    ns: dict = {}
    exec(
        "import json, os, hashlib, tempfile, time, math\n"
        "from datetime import datetime, date, timedelta\n"
        + extra_exec,
        ns,
    )
    _log = logging.getLogger("test_props")
    _log.addHandler(logging.NullHandler())
    ns["logger"] = _log
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in names:
            exec(ast.unparse(node), ns)
    return ns


# Parse once at module import — shared across all test examples
_TRADER_NS: dict = {}
_ORDER_MANAGER_NS: dict = {}

def _get_trader_ns() -> dict:
    global _TRADER_NS
    if not _TRADER_NS:
        _TRADER_NS = _load_ns(ROOT / "src/uimp/engine/live_trader.py", {"calculate_charges"})
    return _TRADER_NS

def _get_om_ns() -> dict:
    global _ORDER_MANAGER_NS
    if not _ORDER_MANAGER_NS:
        from datetime import datetime
        _ORDER_MANAGER_NS = _load_ns(
            ROOT / "src/uimp/engine/live_trader.py",
            {"OrderManager"},
            extra_exec="from datetime import datetime\n",
        )
        _ORDER_MANAGER_NS["datetime"] = datetime
    return _ORDER_MANAGER_NS


# ─── 1. calculate_charges — must never go negative or NaN ────────────────────

if HYPOTHESIS_OK:
    @given(
        premium=st.floats(min_value=0.01, max_value=50000, allow_nan=False, allow_infinity=False),
        qty=st.integers(min_value=1, max_value=100000),
        lots=st.integers(min_value=1, max_value=200),
    )
    @settings(max_examples=500, deadline=None, suppress_health_check=[HealthCheck.too_slow])
    def test_calculate_charges_always_non_negative(premium, qty, lots):
        """Charges must always be >= 0. Brokerage can't be negative."""
        ns = _get_trader_ns()
        if "calculate_charges" not in ns:
            pytest.skip("calculate_charges not extractable")
        buy_val = premium * qty
        sell_val = premium * qty
        result = ns["calculate_charges"](buy_val, sell_val, qty)
        charges = result["total_charges"] if isinstance(result, dict) else result
        assert charges >= 0, f"Negative charges: {charges} for premium={premium} qty={qty}"
        assert math.isfinite(charges), f"Non-finite charges: {charges}"


    @given(
        premium=st.floats(min_value=1.0, max_value=5000.0, allow_nan=False),
        qty=st.integers(min_value=1, max_value=1000),
        lots=st.integers(min_value=1, max_value=50),
    )
    @settings(max_examples=300)
    def test_calculate_charges_scales_with_qty(premium, qty, lots):
        """Higher qty should lead to higher or equal charges (monotone)."""
        ns = _get_trader_ns()
        if "calculate_charges" not in ns:
            pytest.skip()
        r1 = ns["calculate_charges"](premium * qty, premium * qty, qty)
        r2 = ns["calculate_charges"](premium * qty * 2, premium * qty * 2, qty * 2)
        c1 = r1["total_charges"] if isinstance(r1, dict) else r1
        c2 = r2["total_charges"] if isinstance(r2, dict) else r2
        assert c2 >= c1 - 0.01, f"Charges decreased: {c1} → {c2}"


# ─── 2. score_size_multiplier — always in [floor, 1.0] ───────────────────────

if HYPOTHESIS_OK:
    @given(
        score=st.floats(min_value=0, max_value=100),
        min_score=st.floats(min_value=1, max_value=50),
        floor=st.floats(min_value=0.1, max_value=0.99),
        full_at=st.floats(min_value=51, max_value=100),
    )
    @settings(max_examples=500)
    def test_score_size_multiplier_bounded(score, min_score, floor, full_at):
        assume(full_at > min_score)
        from uimp_v7_strategy_filters import score_size_multiplier
        params = {
            "score_weighted_sizing": True,
            "score_full_size_at": full_at,
            "score_min_size_pct": floor,
        }
        result = score_size_multiplier(score, min_score, params)
        assert floor - 1e-9 <= result <= 1.0 + 1e-9, (
            f"score_size_multiplier={result} outside [{floor}, 1.0] "
            f"for score={score} min_score={min_score}"
        )


    @given(
        score=st.floats(min_value=0, max_value=100),
        min_score=st.floats(min_value=1, max_value=50),
    )
    @settings(max_examples=200)
    def test_score_size_multiplier_without_flag_returns_1(score, min_score):
        """Off flag → always 1.0."""
        from uimp_v7_strategy_filters import score_size_multiplier
        assert score_size_multiplier(score, min_score, {}) == 1.0


# ─── 3. loss_cooldown_bars — non-negative, bounded by cap ────────────────────

if HYPOTHESIS_OK:
    @given(
        losses=st.integers(min_value=0, max_value=50),
        base=st.integers(min_value=1, max_value=20),
        step=st.integers(min_value=0, max_value=10),
        cap=st.integers(min_value=3, max_value=48),
    )
    @settings(max_examples=500)
    def test_loss_cooldown_bars_bounded_by_cap(losses, base, step, cap):
        from uimp_v7_strategy_filters import loss_cooldown_bars
        params = {
            "loss_cooldown_escalation": True,
            "loss_cooldown_base_bars": base,
            "loss_cooldown_step_bars": step,
            "loss_cooldown_cap_bars": cap,
        }
        result = loss_cooldown_bars(losses, params)
        assert result >= 0, f"Negative cooldown: {result}"
        if losses > 0:
            assert result <= cap, f"Cooldown {result} exceeds cap {cap}"


    @given(losses=st.integers(min_value=0, max_value=50))
    @settings(max_examples=100)
    def test_loss_cooldown_off_always_zero(losses):
        from uimp_v7_strategy_filters import loss_cooldown_bars
        assert loss_cooldown_bars(losses, {}) == 0
        assert loss_cooldown_bars(losses, {"loss_cooldown_escalation": False}) == 0


# ─── 4. mark_filled slippage identity ────────────────────────────────────────

if HYPOTHESIS_OK:
    @given(
        expected=st.floats(min_value=0.01, max_value=50000.0, allow_nan=False),
        fill=st.floats(min_value=0.01, max_value=50000.0, allow_nan=False),
    )
    @settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
    def test_mark_filled_slippage_is_abs_fill_minus_expected(expected, fill):
        """slippage_pts = abs(fill_price - expected_price) — matches production convention.
        The live code uses abs() so slippage is always a positive distance.

        FIX 23.2: OrderManager class is parsed once at module level via _get_om_ns()
        instead of re-parsing 257KB source for every Hypothesis example.
        """
        assume(math.isfinite(expected) and math.isfinite(fill))
        assume(expected > 0.01 and fill > 0.01)

        ns = _get_om_ns()
        if "OrderManager" not in ns:
            pytest.skip("OrderManager not extractable")

        om = ns["OrderManager"](fyers=None, paper_mode=True)
        oid = om.place_entry_order("NSE:TEST25MAYCE", 75, 1, price=expected)
        meta = om.mark_filled(oid, fill_price=fill)
        if meta is None:
            return
        expected_slip = abs(fill - expected)
        assert abs(meta["slippage_pts"] - expected_slip) < 1e-6, (
            f"slippage={meta['slippage_pts']} != abs(fill-expected)={expected_slip}"
        )


# ─── 5. get_preset_params — presets must be valid dicts (FIX 16.1) ────────────

if HYPOTHESIS_OK:
    @given(name=st.sampled_from(['conservative', 'aggressive', 'unknown']))
    @settings(max_examples=20)
    def test_get_preset_params_returns_dict(name):
        """get_preset_params must always return a dict, never raise."""
        from uimp_v7_strategy_filters import get_preset_params
        result = get_preset_params(name)
        assert isinstance(result, dict)
        if name in ('conservative', 'aggressive'):
            assert len(result) > 0, f"Preset '{name}' returned empty dict"
