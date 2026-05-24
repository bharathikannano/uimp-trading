"""
Broker / Paper trading tests.
Tests OrderManager in isolation — no Fyers connection needed.
Run with:  pytest tests/test_broker_paper.py -v
"""

import ast
import sys
import logging
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


# ─── Helpers ─────────────────────────────────────────────────────────────────

def _build_order_manager(paper=True, broker_adapter=None):
    """Instantiate a real OrderManager from the source file without importing Fyers."""
    src = ROOT / "src/uimp/engine/live_trader.py"
    tree = ast.parse(src.read_text())
    ns = {}

    exec(
        "import json, os, hashlib, tempfile, time, threading\n"
        "from datetime import datetime, date, timedelta\n",
        ns,
    )
    _log = logging.getLogger("test_broker")
    _log.addHandler(logging.NullHandler())
    ns["logger"] = _log
    ns["datetime"] = datetime

    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "OrderManager":
            exec(ast.unparse(node), ns)
            break

    return ns["OrderManager"](fyers=None, paper_mode=paper, broker_adapter=broker_adapter)


# ─── 1. Paper order placement ─────────────────────────────────────────────────

def test_paper_order_meta_populated_on_placement():
    om = _build_order_manager(paper=True)
    oid = om.place_entry_order("NSE:NIFTY26MAY23500CE", 75, 1, price=150.0)
    assert oid is not None
    assert oid.startswith("PAPER_")
    meta = om.order_meta[oid]
    assert meta["expected_price"] == 150.0
    assert meta["mode"] == "PAPER"


def test_paper_fill_price_equals_expected():
    om = _build_order_manager(paper=True)
    oid = om.place_entry_order("NSE:NIFTY26MAY23500CE", 75, 1, price=120.0)
    meta = om.order_meta[oid]
    # Paper fills at the same price — zero slippage, field must be present
    assert "slippage_pts" in meta, "slippage_pts missing from paper order meta"
    assert meta["fill_price"] == meta["expected_price"]
    assert meta["slippage_pts"] == 0.0


# ─── 2. mark_filled ───────────────────────────────────────────────────────────

def test_mark_filled_computes_slippage():
    om = _build_order_manager(paper=True)
    oid = om.place_entry_order("NSE:NIFTY26MAY23500CE", 75, 1, price=100.0)
    # Manually call mark_filled with a different fill price
    meta = om.mark_filled(oid, fill_price=102.5)
    assert meta is not None
    assert meta["fill_price"] == 102.5
    assert abs(meta["slippage_pts"] - 2.5) < 1e-6


def test_mark_filled_computes_time_to_fill():
    om = _build_order_manager(paper=True)
    oid = om.place_entry_order("NSE:NIFTY26MAY23500CE", 75, 1, price=100.0)
    # Inject a fixed fill_at 3 seconds after placed_at
    meta_before = om.order_meta[oid]
    placed = datetime.fromisoformat(meta_before["placed_at"])
    fill_at = placed + timedelta(seconds=3)
    meta = om.mark_filled(oid, fill_price=100.0, fill_at=fill_at)
    assert meta["time_to_fill_ms"] == pytest.approx(3000, abs=5)


def test_mark_filled_unknown_order_returns_none():
    om = _build_order_manager(paper=True)
    result = om.mark_filled("NONEXISTENT_ORDER_ID", fill_price=100.0)
    assert result is None


def test_mark_filled_zero_price_skips_slippage():
    om = _build_order_manager(paper=True)
    oid = om.place_entry_order("NSE:NIFTY26MAY23500CE", 75, 1, price=0.0)
    meta = om.mark_filled(oid, fill_price=0.0)
    # When expected=0, slippage should be 0 (no expected reference)
    assert meta["slippage_pts"] == 0.0


# ─── 3. poll_fill (paper mode — should be no-op) ─────────────────────────────

def test_poll_fill_noop_in_paper_mode():
    """poll_fill() must return immediately in paper mode without blocking."""
    om = _build_order_manager(paper=True)
    # Should complete immediately (no orderbook poll)
    om.poll_fill("PAPER_123456_23500CE", max_wait_s=0)
    # No assertion needed — just verify it doesn't block / raise


# ─── 4. Order meta structure ─────────────────────────────────────────────────

def test_order_meta_has_required_fields():
    om = _build_order_manager(paper=True)
    oid = om.place_entry_order("NSE:NIFTY26MAY23500CE", 75, 1, price=88.5)
    meta = om.order_meta[oid]
    required = {"symbol", "qty", "side", "expected_price", "placed_at",
                "filled_at", "fill_price", "time_to_fill_ms", "mode"}
    missing = required - set(meta.keys())
    assert not missing, f"order_meta missing fields: {missing}"


def test_sl_order_paper_returns_id():
    om = _build_order_manager(paper=True)
    oid = om.place_sl_order("NSE:NIFTY26MAY23500CE", 75, trigger_price=80.0)
    assert oid is not None
    assert "PAPER_SL" in oid


def test_tp_order_paper_returns_id():
    om = _build_order_manager(paper=True)
    oid = om.place_tp_order("NSE:NIFTY26MAY23500CE", 75, limit_price=130.0)
    assert oid is not None
    assert "PAPER_TP" in oid


def test_paper_entry_uses_broker_adapter_position():
    om = _build_order_manager(paper=True)
    oid = om.place_entry_order("NSE:NIFTY26MAY23500CE", 75, 1, price=150.0)
    assert oid is not None

    positions = om.get_positions()
    assert any(getattr(p, "symbol", "") == "NSE:NIFTY26MAY23500CE" for p in positions)
    assert any(getattr(p, "qty", 0) == 75 for p in positions)


def test_paper_protective_orders_use_broker_adapter_lifecycle():
    om = _build_order_manager(paper=True)
    sl_id = om.place_sl_order("NSE:NIFTY26MAY23500CE", 75, trigger_price=80.0)
    tp_id = om.place_tp_order("NSE:NIFTY26MAY23500CE", 75, limit_price=130.0)

    assert sl_id in om.active_orders
    assert tp_id in om.active_orders
    assert om.modify_sl(sl_id, 85.0) is True
    assert om.cancel_order(tp_id) is True
    assert tp_id not in om.active_orders


def test_paper_exit_all_uses_broker_adapter_to_flatten_position():
    om = _build_order_manager(paper=True)
    om.place_entry_order("NSE:NIFTY26MAY23500CE", 75, 1, price=150.0)
    assert om.get_positions()

    ok = om.exit_all("NSE:NIFTY26MAY23500CE", 75)

    assert ok is True
    assert om.get_positions() == []


def test_paper_adapter_rejection_blocks_entry():
    from uimp_core.execution.broker.base import OrderResult, OrderStatus, Side

    class RejectingAdapter:
        def place_market_order(self, symbol, qty, side, *, tag=""):
            return OrderResult(
                order_id="REJECTED_1",
                status=OrderStatus.REJECTED,
                symbol=symbol,
                qty=qty,
                side=side,
                expected_price=0,
                reject_reason="simulated reject",
            )

    om = _build_order_manager(paper=True, broker_adapter=RejectingAdapter())
    oid = om.place_entry_order("NSE:NIFTY26MAY23500CE", 75, 1, price=150.0)

    assert oid is None
    assert "simulated reject" in om.last_error


def test_real_mode_does_not_auto_create_paper_adapter():
    om = _build_order_manager(paper=False)
    assert om.broker_adapter is None
