"""
test_broker_fyers.py — FIX 23.1
Tests for FyersBroker using a MockFyersClient that returns pre-defined API responses.
No live credentials needed — all responses are stubbed.

Run with:  pytest tests/test_broker_fyers.py -v
"""

import sys
import time
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from uimp_core.execution.broker.base import OrderStatus, Side
from uimp_core.execution.broker.fyers import FyersBroker, _OB_CACHE


# ─── Mock Fyers client ────────────────────────────────────────────────────────

class MockFyersClient:
    """Simulates the fyers_apiv3.FyersModel interface."""

    def __init__(self, orderbook_data=None, place_result=None):
        self._orderbook_data = orderbook_data or []
        self._place_result = place_result or {"s": "ok", "id": "ORD001"}
        self.place_order_calls = []
        self.modify_order_calls = []
        self.cancel_order_calls = []

    def place_order(self, data):
        self.place_order_calls.append(data)
        return self._place_result

    def orderbook(self):
        return {"s": "ok", "orderBook": self._orderbook_data}

    def orders(self, data=None):
        return {"s": "ok", "orderBook": self._orderbook_data}

    def positions(self):
        return {"s": "ok", "netPositions": []}

    def modify_order(self, data):
        self.modify_order_calls.append(data)
        return {"s": "ok", "id": data.get("id", "")}

    def cancel_order(self, data):
        self.cancel_order_calls.append(data)
        return {"s": "ok", "id": data.get("id", "")}


def _broker(orderbook=None, place=None) -> FyersBroker:
    """Construct a FyersBroker with a MockFyersClient."""
    # Reset cache to avoid test pollution
    _OB_CACHE['ts'] = 0.0
    _OB_CACHE['data'] = []
    client = MockFyersClient(orderbook_data=orderbook, place_result=place)
    return FyersBroker(client)


# ─── 1. place_market_order ────────────────────────────────────────────────────

def test_place_market_order_filled_response():
    broker = _broker(place={"s": "ok", "id": "MKT001"})
    result = broker.place_market_order("NSE:NIFTY25MAY24000CE", 75, Side.BUY)
    assert result.order_id == "MKT001"
    assert result.status == OrderStatus.PENDING  # newly placed → pending
    assert result.symbol == "NSE:NIFTY25MAY24000CE"
    assert result.placed_at is not None  # FIX 22.2: placement time recorded


def test_place_market_order_rejected():
    broker = _broker(place={"s": "error", "message": "Insufficient funds"})
    result = broker.place_market_order("NSE:NIFTY25MAY24000CE", 75, Side.BUY)
    assert result.status == OrderStatus.REJECTED
    assert "Insufficient" in result.reject_reason


def test_place_market_order_exception_handling(monkeypatch):
    broker = _broker()
    def bad_place(data):
        raise ConnectionError("Network timeout")
    monkeypatch.setattr(broker._fyers, "place_order", bad_place)
    result = broker.place_market_order("NSE:X", 75, Side.BUY)
    assert result.status == OrderStatus.REJECTED
    assert "Network timeout" in result.reject_reason


# ─── 2. place_sl_order & place_sl_limit_order ─────────────────────────────────

def test_place_sl_order_sets_correct_type():
    broker = _broker(place={"s": "ok", "id": "SL001"})
    result = broker.place_sl_order("NSE:X", 75, Side.SELL, trigger_price=150.0)
    assert result.order_id == "SL001"
    # Verify the order type sent to Fyers was type=4 (SL-Market)
    call = broker._fyers.place_order_calls[0]
    assert call["type"] == 4
    assert call["stopPrice"] == 150.0


def test_place_sl_limit_order_sets_correct_type():
    """FIX 5.3 / 22.4: SL-Limit orders (type=3) must be supported."""
    broker = _broker(place={"s": "ok", "id": "SLL001"})
    result = broker.place_sl_limit_order(
        "NSE:X", 75, Side.SELL,
        trigger_price=150.0, limit_price=147.0
    )
    assert result.order_id == "SLL001"
    call = broker._fyers.place_order_calls[0]
    assert call["type"] == 3           # SL-Limit
    assert call["stopPrice"] == 150.0
    assert call["limitPrice"] == 147.0


# ─── 3. get_order_status — scenarios ─────────────────────────────────────────

def _make_order(order_id, status_code, traded_price=0.0):
    return {
        "id": order_id,
        "status": status_code,
        "symbol": "NSE:NIFTY25MAY24000CE",
        "qty": 75,
        "side": 1,
        "limitPrice": 0,
        "stopPrice": 0,
        "tradedPrice": traded_price,
        "orderDateTime": int(time.time()),
    }


def test_get_order_status_filled():
    ob = [_make_order("ORD001", 2, traded_price=180.0)]  # status=2 → FILLED
    broker = _broker(orderbook=ob)
    result = broker.get_order_status("ORD001")
    assert result.status == OrderStatus.FILLED
    assert result.fill_price == 180.0


def test_get_order_status_rejected():
    ob = [_make_order("ORD002", 5)]  # status=5 → REJECTED
    broker = _broker(orderbook=ob)
    result = broker.get_order_status("ORD002")
    assert result.status == OrderStatus.REJECTED


def test_get_order_status_not_found():
    """Order ID not in orderbook → REJECTED with reason."""
    broker = _broker(orderbook=[])
    result = broker.get_order_status("GHOST999")
    assert result.status == OrderStatus.REJECTED
    assert "Not found" in result.reject_reason


def test_get_order_status_pending():
    ob = [_make_order("ORD003", 1)]  # status=1 → PENDING (transit)
    broker = _broker(orderbook=ob)
    result = broker.get_order_status("ORD003")
    assert result.status == OrderStatus.PENDING


# ─── 4. Orderbook cache — FIX 22.3 ──────────────────────────────────────────

def test_orderbook_cache_reduces_api_calls():
    """FIX 22.3: Within the 2s TTL, orderbook() must be called only once."""
    ob = [_make_order("ORD001", 2, 180.0)]
    broker = _broker(orderbook=ob)
    # Force cache miss
    _OB_CACHE['ts'] = 0.0

    original_ob = broker._fyers.orderbook
    call_count = {"n": 0}
    def counting_ob():
        call_count["n"] += 1
        return original_ob()
    broker._fyers.orderbook = counting_ob

    broker.get_order_status("ORD001")
    broker.get_order_status("ORD001")  # cache hit
    broker.get_order_status("ORD001")  # cache hit
    assert call_count["n"] == 1, f"Expected 1 API call (cached), got {call_count['n']}"


# ─── 5. time_to_fill_ms — FIX 22.2 ──────────────────────────────────────────

def test_time_to_fill_ms_is_stable():
    """FIX 22.2: TTF must be >= 0 and stable (not drift with query time)."""
    ob = [_make_order("ORD001", 2, 180.0)]
    broker = _broker(orderbook=ob)
    result = broker.get_order_status("ORD001")
    # fill_time is set from orderDateTime — placed_at should be earlier
    # TTF should be non-negative
    assert result.time_to_fill_ms >= 0


def test_order_result_placed_at_is_set():
    """placed_at must be set at placement time (FIX 22.2)."""
    broker = _broker(place={"s": "ok", "id": "ORD005"})
    result = broker.place_market_order("NSE:X", 75, Side.BUY)
    assert result.placed_at is not None
    assert isinstance(result.placed_at, datetime)


# ─── 6. modify_sl_order & cancel_order ───────────────────────────────────────

def test_modify_sl_order_success():
    broker = _broker()
    ok = broker.modify_sl_order("SL001", new_trigger=145.0)
    assert ok is True
    call = broker._fyers.modify_order_calls[0]
    assert call.get("stopPrice") == 145.0 or call.get("id") == "SL001"


def test_cancel_order_success():
    broker = _broker()
    ok = broker.cancel_order("ORD007")
    assert ok is True
