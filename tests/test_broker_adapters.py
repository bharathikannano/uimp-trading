"""
tests/test_broker_adapters.py
==============================
Tests for the uimp_core BrokerAdapter implementations:
  - PaperBroker (full coverage — no real broker needed)
  - FyersBroker (stubbed client — validates adapter logic, not Fyers API)

Run with:  pytest tests/test_broker_adapters.py -v
"""

import sys
import threading
import types
import uuid
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# ─── Imports ──────────────────────────────────────────────────────────────────

try:
    from uimp_core.execution.broker.base import (
        BrokerAdapter, OrderResult, OrderStatus, Position, Quote, Side,
    )
    from uimp_core.execution.broker.paper import PaperBroker
    _CORE_OK = True
except ImportError:
    _CORE_OK = False

pytestmark = pytest.mark.skipif(
    not _CORE_OK, reason="uimp_core not importable — run from project root"
)


# ═══════════════════════════════════════════════════════════════════════════════
# PAPER BROKER — full test coverage
# ═══════════════════════════════════════════════════════════════════════════════

class TestPaperBroker:

    def setup_method(self):
        self.broker = PaperBroker(slippage_pct=0.0)

    # ─── 1. Market order ──────────────────────────────────────────────────────

    def test_market_order_returns_filled(self):
        self.broker.set_ltp("NSE:NIFTY25MAYCE", 23500.0)
        result = self.broker.place_market_order("NSE:NIFTY25MAYCE", 75, Side.BUY)
        assert result.status == OrderStatus.FILLED
        assert result.order_id.startswith("PAPER_")
        assert result.fill_price == pytest.approx(23500.0, rel=1e-6)

    def test_market_order_sell_fills_at_ltp(self):
        self.broker.set_ltp("NSE:NIFTY25MAYCE", 23500.0)
        result = self.broker.place_market_order("NSE:NIFTY25MAYCE", 75, Side.SELL)
        assert result.status == OrderStatus.FILLED
        assert result.fill_price == pytest.approx(23500.0, rel=1e-6)

    def test_market_order_fill_time_set(self):
        self.broker.set_ltp("NSE:NIFTY25MAYCE", 23500.0)
        result = self.broker.place_market_order("NSE:NIFTY25MAYCE", 75, Side.BUY)
        assert result.fill_time is not None
        assert isinstance(result.fill_time, datetime)

    # ─── 2. Slippage model ────────────────────────────────────────────────────

    def test_buy_slippage_increases_fill_price(self):
        broker = PaperBroker(slippage_pct=0.5)
        broker.set_ltp("SYM", 1000.0)
        r = broker.place_market_order("SYM", 1, Side.BUY)
        assert r.fill_price == pytest.approx(1005.0, rel=1e-6)

    def test_sell_slippage_decreases_fill_price(self):
        broker = PaperBroker(slippage_pct=0.5)
        broker.set_ltp("SYM", 1000.0)
        r = broker.place_market_order("SYM", 1, Side.SELL)
        assert r.fill_price == pytest.approx(995.0, rel=1e-6)

    def test_zero_slippage_exact_fill(self):
        broker = PaperBroker(slippage_pct=0.0)
        broker.set_ltp("SYM", 500.0)
        r = broker.place_market_order("SYM", 75, Side.BUY)
        assert r.fill_price == pytest.approx(500.0, rel=1e-9)

    # ─── 3. SL / Limit orders ────────────────────────────────────────────────

    def test_sl_order_returns_pending(self):
        r = self.broker.place_sl_order("SYM", 75, Side.SELL, trigger_price=23000.0)
        assert r.status == OrderStatus.PENDING
        assert r.expected_price == 23000.0
        assert r.order_id.startswith("PAPER_SL_")

    def test_limit_order_returns_pending(self):
        r = self.broker.place_limit_order("SYM", 75, Side.SELL, limit_price=24000.0)
        assert r.status == OrderStatus.PENDING
        assert r.expected_price == 24000.0
        assert r.order_id.startswith("PAPER_TP_")

    # ─── 4. Cancel / Modify ───────────────────────────────────────────────────

    def test_cancel_pending_order(self):
        sl = self.broker.place_sl_order("SYM", 75, Side.SELL, trigger_price=22000.0)
        assert self.broker.cancel_order(sl.order_id) is True
        status = self.broker.get_order_status(sl.order_id)
        assert status.status == OrderStatus.CANCELLED

    def test_cancel_unknown_order_returns_false(self):
        assert self.broker.cancel_order("DOES_NOT_EXIST") is False

    def test_modify_sl_order(self):
        sl = self.broker.place_sl_order("SYM", 75, Side.SELL, trigger_price=22000.0)
        assert self.broker.modify_sl_order(sl.order_id, new_trigger=21500.0) is True
        status = self.broker.get_order_status(sl.order_id)
        assert status.expected_price == 21500.0

    def test_modify_unknown_order_returns_false(self):
        assert self.broker.modify_sl_order("GHOST_ID", new_trigger=100.0) is False

    # ─── 5. Positions ─────────────────────────────────────────────────────────

    def test_buy_creates_position(self):
        self.broker.set_ltp("NSE:CE", 100.0)
        self.broker.place_market_order("NSE:CE", 75, Side.BUY)
        positions = self.broker.get_positions()
        assert any(p.symbol == "NSE:CE" for p in positions)

    def test_sell_removes_position(self):
        self.broker.set_ltp("NSE:CE", 100.0)
        self.broker.place_market_order("NSE:CE", 75, Side.BUY)
        self.broker.place_market_order("NSE:CE", 75, Side.SELL)
        positions = self.broker.get_positions()
        assert not any(p.symbol == "NSE:CE" for p in positions)

    def test_position_has_required_fields(self):
        self.broker.set_ltp("NSE:CE", 100.0)
        self.broker.place_market_order("NSE:CE", 75, Side.BUY)
        pos = next(p for p in self.broker.get_positions() if p.symbol == "NSE:CE")
        assert pos.qty == 75
        assert pos.side == Side.BUY
        assert pos.avg_price == pytest.approx(100.0, rel=1e-6)

    # ─── 6. Quotes ────────────────────────────────────────────────────────────

    def test_get_quotes_returns_ltp(self):
        self.broker.set_ltp("NSE:NIFTY", 23500.0)
        self.broker.set_ltp("NSE:BANKNIFTY", 53000.0)
        quotes = self.broker.get_quotes(["NSE:NIFTY", "NSE:BANKNIFTY"])
        assert quotes["NSE:NIFTY"].ltp == 23500.0
        assert quotes["NSE:BANKNIFTY"].ltp == 53000.0

    def test_get_quotes_unknown_symbol_returns_zero(self):
        quotes = self.broker.get_quotes(["NSE:UNKNOWN"])
        assert quotes["NSE:UNKNOWN"].ltp == 0.0

    # ─── 7. Thread safety ─────────────────────────────────────────────────────

    def test_concurrent_orders_no_data_race(self):
        """Multiple threads placing orders concurrently must not corrupt state."""
        broker = PaperBroker(slippage_pct=0.0)
        broker.set_ltp("SYM", 100.0)
        errors = []
        results = []

        def _place():
            try:
                r = broker.place_market_order("SYM", 1, Side.BUY)
                results.append(r.order_id)
            except Exception as exc:
                errors.append(str(exc))

        threads = [threading.Thread(target=_place) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)

        assert not errors, f"Thread errors: {errors}"
        # 20 unique order IDs (no ID collisions)
        assert len(set(results)) == 20

    # ─── 8. BrokerAdapter ABC compliance ─────────────────────────────────────

    def test_paper_broker_is_broker_adapter(self):
        assert isinstance(self.broker, BrokerAdapter)

    def test_all_abstract_methods_implemented(self):
        """Instantiation succeeds only if every @abstractmethod is implemented."""
        # If PaperBroker is missing any abstract method, __init__ would raise TypeError
        PaperBroker()  # no args needed

    def test_order_result_fields(self):
        self.broker.set_ltp("SYM", 200.0)
        r = self.broker.place_market_order("SYM", 10, Side.BUY, tag="test_tag")
        assert r.symbol == "SYM"
        assert r.qty == 10
        assert r.side == Side.BUY
        assert isinstance(r.order_id, str) and len(r.order_id) > 0


# ═══════════════════════════════════════════════════════════════════════════════
# FYERS BROKER — stub-client validates adapter logic (not the real API)
# ═══════════════════════════════════════════════════════════════════════════════

class _StubFyersOK:
    """Minimal Fyers client stub that returns 'ok' for all calls."""

    _ORDER_COUNTER = 0

    def place_order(self, data):
        _StubFyersOK._ORDER_COUNTER += 1
        return {"s": "ok", "id": f"FYERS_{_StubFyersOK._ORDER_COUNTER:05d}", "message": ""}

    def cancel_order(self, data):
        return {"s": "ok"}

    def modify_order(self, data):
        return {"s": "ok"}

    def orderbook(self):
        return {"s": "ok", "orderBook": [
            {
                "id": "FYERS_00001",
                "status": 2,  # FILLED
                "symbol": "NSE:NIFTY25MAY23500CE",
                "qty": 75,
                "side": 1,
                "limitPrice": 0,
                "stopPrice": 0,
                "tradedPrice": 100.5,
                "orderDateTime": int(datetime.now().timestamp()),
            }
        ]}

    def positions(self):
        return {"s": "ok", "netPositions": [
            {
                "symbol": "NSE:NIFTY25MAY23500CE",
                "netQty": 75,
                "netAvgPrice": 99.5,
                "ltp": 101.0,
                "pl": 112.5,
            }
        ]}

    def quotes(self, data):
        symbols = data.get("symbols", "").split(",")
        d_list = [{"n": s.strip(), "v": {"lp": 23500.0, "bid": 23499.0, "ask": 23501.0,
                                          "vol_traded_today": 1234567}}
                  for s in symbols if s.strip()]
        return {"s": "ok", "d": d_list}


class _StubFyersError:
    """Fyers client stub that returns error for all placement calls."""

    def place_order(self, data):
        return {"s": "error", "message": "Insufficient margin"}

    def cancel_order(self, data):
        return {"s": "error"}

    def modify_order(self, data):
        return {"s": "error"}

    def orderbook(self):
        return {"s": "error"}

    def positions(self):
        return {"s": "error"}

    def quotes(self, data):
        return {"s": "error"}


try:
    from uimp_core.execution.broker.fyers import FyersBroker
    _FYERS_BROKER_OK = True
except ImportError:
    _FYERS_BROKER_OK = False


@pytest.mark.skipif(not _FYERS_BROKER_OK, reason="FyersBroker not importable")
class TestFyersBrokerAdapter:

    def setup_method(self):
        # Ensure fyers_apiv3 is stubbed if not installed
        if "fyers_apiv3" not in sys.modules:
            fyers_stub = types.ModuleType("fyers_apiv3")
            sys.modules["fyers_apiv3"] = fyers_stub

    # ─── Place orders ─────────────────────────────────────────────────────────

    def test_market_order_ok_returns_pending(self):
        broker = FyersBroker(_StubFyersOK())
        r = broker.place_market_order("NSE:NIFTY25MAY23500CE", 75, Side.BUY)
        assert r.status == OrderStatus.PENDING
        assert r.order_id.startswith("FYERS_")

    def test_sl_order_ok_returns_pending(self):
        broker = FyersBroker(_StubFyersOK())
        r = broker.place_sl_order("NSE:NIFTY25MAY23500CE", 75, Side.SELL, 23000.0)
        assert r.status == OrderStatus.PENDING
        assert r.expected_price == 23000.0

    def test_limit_order_ok_returns_pending(self):
        broker = FyersBroker(_StubFyersOK())
        r = broker.place_limit_order("NSE:NIFTY25MAY23500CE", 75, Side.SELL, 24000.0)
        assert r.status == OrderStatus.PENDING
        assert r.expected_price == 24000.0

    # ─── Error handling ───────────────────────────────────────────────────────

    def test_market_order_error_returns_rejected(self):
        broker = FyersBroker(_StubFyersError())
        r = broker.place_market_order("NSE:NIFTY25MAY23500CE", 75, Side.BUY)
        assert r.status == OrderStatus.REJECTED
        assert "margin" in r.reject_reason.lower() or r.reject_reason != ""

    def test_cancel_ok(self):
        broker = FyersBroker(_StubFyersOK())
        assert broker.cancel_order("FYERS_00001") is True

    def test_cancel_error(self):
        broker = FyersBroker(_StubFyersError())
        assert broker.cancel_order("FYERS_00001") is False

    def test_modify_sl_ok(self):
        broker = FyersBroker(_StubFyersOK())
        assert broker.modify_sl_order("FYERS_00001", 22500.0) is True

    def test_modify_sl_error(self):
        broker = FyersBroker(_StubFyersError())
        assert broker.modify_sl_order("FYERS_00001", 22500.0) is False

    # ─── Queries ─────────────────────────────────────────────────────────────

    def test_get_order_status_filled(self):
        broker = FyersBroker(_StubFyersOK())
        r = broker.get_order_status("FYERS_00001")
        assert r.status == OrderStatus.FILLED
        assert r.fill_price == pytest.approx(100.5, rel=1e-6)

    def test_get_order_status_not_found(self):
        broker = FyersBroker(_StubFyersOK())
        r = broker.get_order_status("DOES_NOT_EXIST")
        assert r.status == OrderStatus.REJECTED

    def test_get_positions_returns_list(self):
        broker = FyersBroker(_StubFyersOK())
        positions = broker.get_positions()
        assert len(positions) == 1
        pos = positions[0]
        assert pos.qty == 75
        assert pos.side == Side.BUY
        assert pos.avg_price == pytest.approx(99.5, rel=1e-6)

    def test_get_positions_on_error_returns_empty(self):
        broker = FyersBroker(_StubFyersError())
        assert broker.get_positions() == []

    def test_get_quotes_returns_ltp(self):
        broker = FyersBroker(_StubFyersOK())
        quotes = broker.get_quotes(["NSE:NIFTY50-INDEX"])
        assert "NSE:NIFTY50-INDEX" in quotes
        assert quotes["NSE:NIFTY50-INDEX"].ltp == pytest.approx(23500.0, rel=1e-6)

    def test_get_quotes_on_error_returns_empty(self):
        broker = FyersBroker(_StubFyersError())
        assert broker.get_quotes(["NSE:NIFTY50-INDEX"]) == {}

    # ─── ABC compliance ───────────────────────────────────────────────────────

    def test_fyers_broker_is_broker_adapter(self):
        broker = FyersBroker(_StubFyersOK())
        assert isinstance(broker, BrokerAdapter)
