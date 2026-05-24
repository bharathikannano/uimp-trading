"""
uimp_core/execution/broker/paper.py
=====================================
Paper (simulated) broker — instant fills at LTP with configurable slippage.

Used in:
  - Paper trading mode (--paper flag)
  - All unit and integration tests
  - Backtest engine (via SlippageModel)

Slippage model:
  fill_price = ltp × (1 + slippage_pct / 100)  for BUY
  fill_price = ltp × (1 - slippage_pct / 100)  for SELL
  Default slippage: 0.0% (exact fill)
"""

from __future__ import annotations

import threading
import uuid
from datetime import datetime
from typing import Optional

from uimp_core.execution.broker.base import (
    BrokerAdapter, OrderResult, OrderStatus, Position, Quote, Side
)


class PaperBroker(BrokerAdapter):
    """Simulates order fills instantly using the last known LTP.

    Thread-safe: multiple trader threads can call it concurrently.
    """

    def __init__(
        self,
        slippage_pct: float = 0.0,
        spread_pct: float = 0.0,
        *,
        reject_rate: float = 0.0,  # fraction [0,1] of orders to randomly reject (for testing)
    ):
        self._slippage_pct = slippage_pct
        self._spread_pct = spread_pct
        self._reject_rate = reject_rate
        self._lock = threading.RLock()
        self._orders: dict[str, OrderResult] = {}
        self._positions: dict[str, Position] = {}
        self._ltp_overrides: dict[str, float] = {}  # symbol → forced LTP (for tests)

    # ─── LTP override (testing helper) ───────────────────────────────────────

    def set_ltp(self, symbol: str, price: float) -> None:
        """Force a specific LTP for a symbol (useful in tests)."""
        with self._lock:
            self._ltp_overrides[symbol] = price

    # ─── BrokerAdapter implementation ─────────────────────────────────────────

    def place_market_order(
        self, symbol: str, qty: int, side: Side, *, tag: str = ""
    ) -> OrderResult:
        fill_price = self._simulated_fill(symbol, side)
        oid = f"PAPER_{uuid.uuid4().hex[:8].upper()}_{symbol[-10:]}"
        result = OrderResult(
            order_id=oid,
            status=OrderStatus.FILLED,
            symbol=symbol,
            qty=qty,
            side=side,
            expected_price=fill_price,
            fill_price=fill_price,
            fill_time=datetime.now(),
        )
        with self._lock:
            self._orders[oid] = result
            self._update_position(symbol, qty, side, fill_price)
        return result

    def place_sl_order(
        self, symbol: str, qty: int, side: Side, trigger_price: float, *, tag: str = ""
    ) -> OrderResult:
        oid = f"PAPER_SL_{uuid.uuid4().hex[:8].upper()}"
        result = OrderResult(
            order_id=oid,
            status=OrderStatus.PENDING,
            symbol=symbol,
            qty=qty,
            side=side,
            expected_price=trigger_price,
        )
        with self._lock:
            self._orders[oid] = result
        return result

    def place_limit_order(
        self, symbol: str, qty: int, side: Side, limit_price: float, *, tag: str = ""
    ) -> OrderResult:
        oid = f"PAPER_TP_{uuid.uuid4().hex[:8].upper()}"
        result = OrderResult(
            order_id=oid,
            status=OrderStatus.PENDING,
            symbol=symbol,
            qty=qty,
            side=side,
            expected_price=limit_price,
        )
        with self._lock:
            self._orders[oid] = result
        return result

    def place_sl_limit_order(
        self, symbol: str, qty: int, side: Side,
        trigger_price: float, limit_price: float, *, tag: str = ""
    ) -> OrderResult:
        oid = f"PAPER_SLL_{uuid.uuid4().hex[:8].upper()}"
        result = OrderResult(
            order_id=oid,
            status=OrderStatus.PENDING,
            symbol=symbol,
            qty=qty,
            side=side,
            expected_price=trigger_price,
            raw_response={"limit_price": limit_price, "tag": tag},
        )
        with self._lock:
            self._orders[oid] = result
        return result

    def cancel_order(self, order_id: str) -> bool:
        with self._lock:
            if order_id in self._orders:
                self._orders[order_id].status = OrderStatus.CANCELLED
                return True
        return False

    def modify_sl_order(self, order_id: str, new_trigger: float) -> bool:
        with self._lock:
            if order_id in self._orders:
                self._orders[order_id].expected_price = new_trigger
                return True
        return False

    def get_order_status(self, order_id: str) -> OrderResult:
        with self._lock:
            if order_id in self._orders:
                return self._orders[order_id]
        return OrderResult(
            order_id=order_id,
            status=OrderStatus.REJECTED,
            symbol="UNKNOWN", qty=0, side=Side.BUY, expected_price=0,
            reject_reason="Order not found",
        )

    def get_positions(self) -> list[Position]:
        with self._lock:
            return list(self._positions.values())

    def get_quotes(self, symbols: list[str]) -> dict[str, Quote]:
        with self._lock:
            return {
                sym: Quote(
                    symbol=sym,
                    ltp=self._ltp_overrides.get(sym, 0.0),
                )
                for sym in symbols
            }

    # ─── Internals ────────────────────────────────────────────────────────────

    def _simulated_fill(self, symbol: str, side: Side) -> float:
        ltp = self._ltp_overrides.get(symbol, 100.0)
        sign = 1 if side == Side.BUY else -1
        return ltp * (1 + sign * self._slippage_pct / 100)

    def _update_position(self, symbol: str, qty: int, side: Side, price: float) -> None:
        """Maintain a simple net position tracker."""
        if symbol in self._positions:
            pos = self._positions[symbol]
            if side == Side.SELL:
                pos.qty -= qty
                if pos.qty <= 0:
                    del self._positions[symbol]
            else:
                pos.qty += qty
                pos.avg_price = (pos.avg_price + price) / 2
        else:
            if side == Side.BUY:
                self._positions[symbol] = Position(
                    symbol=symbol, qty=qty, side=side, avg_price=price
                )
