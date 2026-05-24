"""
uimp_core/execution/broker/base.py
===================================
Abstract BrokerAdapter — the contract every broker implementation must satisfy.

From ARCHITECTURE_REFACTOR_PLAN §4.2:
  "Fyers is one broker. This lets you test with Zerodha/Angel without
   touching strategy code."

Usage
-----
  # Production
  from uimp_core.execution.broker.fyers import FyersBroker
  broker = FyersBroker(fyers_client)

  # Paper / testing
  from uimp_core.execution.broker.paper import PaperBroker
  broker = PaperBroker(slippage_pct=0.0)

  # Both implement the same interface
  result = broker.place_market_order("NSE:NIFTY26MAY23500CE", qty=75, side=Side.BUY)
"""

from __future__ import annotations

import enum
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional


class Side(enum.Enum):
    BUY = "BUY"
    SELL = "SELL"


class OrderStatus(enum.Enum):
    PENDING = "PENDING"
    FILLED = "FILLED"
    PARTIALLY_FILLED = "PARTIAL"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


@dataclass
class OrderResult:
    """Return value from every order placement call."""
    order_id: str
    status: OrderStatus
    symbol: str
    qty: int
    side: Side
    expected_price: float
    fill_price: float = 0.0
    fill_time: Optional[datetime] = None
    placed_at: Optional[datetime] = field(default_factory=datetime.now)  # FIX 22.2: record placement time
    reject_reason: str = ""
    raw_response: dict = field(default_factory=dict)

    @property
    def is_filled(self) -> bool:
        return self.status == OrderStatus.FILLED

    @property
    def slippage_pts(self) -> float:
        if self.expected_price and self.fill_price:
            return self.fill_price - self.expected_price
        return 0.0

    @property
    def time_to_fill_ms(self) -> float:
        """True fill latency: time from placement to fill.
        FIX 22.2: Previously used (fill_time - now()) which drifted with query time.
        Now uses (fill_time - placed_at) for an accurate, stable fill latency measurement.
        """
        if self.fill_time and self.placed_at:
            return max(0.0, (self.fill_time - self.placed_at).total_seconds() * 1000)
        return 0.0


@dataclass
class Position:
    """Live broker position."""
    symbol: str
    qty: int
    side: Side
    avg_price: float
    ltp: float = 0.0
    pnl: float = 0.0


@dataclass
class Quote:
    """Real-time best bid/ask + last traded price."""
    symbol: str
    ltp: float
    bid: float = 0.0
    ask: float = 0.0
    volume: float = 0.0


class BrokerAdapter(ABC):
    """Abstract base class every broker implementation must satisfy.

    Implementations:
      - FyersBroker  (uimp_core/execution/broker/fyers.py)
      - PaperBroker  (uimp_core/execution/broker/paper.py)
    """

    # ─── Order placement ──────────────────────────────────────────────────────

    @abstractmethod
    def place_market_order(
        self, symbol: str, qty: int, side: Side, *, tag: str = ""
    ) -> OrderResult:
        """Place a market order. Returns immediately; fill may be async."""
        ...

    @abstractmethod
    def place_sl_order(
        self, symbol: str, qty: int, side: Side, trigger_price: float, *, tag: str = ""
    ) -> OrderResult:
        """Place a stop-loss market order (SL-M)."""
        ...

    @abstractmethod
    def place_limit_order(
        self, symbol: str, qty: int, side: Side, limit_price: float, *, tag: str = ""
    ) -> OrderResult:
        """Place a limit order (TP)."""
        ...

    @abstractmethod
    def place_sl_limit_order(
        self, symbol: str, qty: int, side: Side,
        trigger_price: float, limit_price: float, *, tag: str = ""
    ) -> OrderResult:
        """Place a stop-loss LIMIT order (SL-L).
        FIX 22.4 / 5.3: SL-L provides price protection in fast markets.
        trigger_price: activates the order when hit.
        limit_price: worst acceptable fill price (e.g. trigger * 0.98 for longs).
        For paper mode implementations, behaves identically to place_sl_order().
        """
        ...

    @abstractmethod
    def cancel_order(self, order_id: str) -> bool:
        """Cancel a pending order. Returns True if successfully cancelled."""
        ...

    @abstractmethod
    def modify_sl_order(self, order_id: str, new_trigger: float) -> bool:
        """Update the trigger price on an existing SL-M order."""
        ...

    # ─── State queries ────────────────────────────────────────────────────────

    @abstractmethod
    def get_order_status(self, order_id: str) -> OrderResult:
        """Poll the broker for the current state of a specific order."""
        ...

    @abstractmethod
    def get_positions(self) -> list[Position]:
        """Return all open positions at the broker."""
        ...

    @abstractmethod
    def get_quotes(self, symbols: list[str]) -> dict[str, Quote]:
        """Return real-time bid/ask/ltp for a list of symbols."""
        ...

    # ─── Convenience helpers (implemented in terms of abstract methods) ────────

    def get_ltp(self, symbol: str) -> float:
        """Get the last traded price for a single symbol."""
        try:
            quotes = self.get_quotes([symbol])
            q = quotes.get(symbol)
            return q.ltp if q else 0.0
        except Exception:
            return 0.0

    def is_market_open(self) -> bool:
        """Override in broker to check actual exchange status. Default True."""
        return True
