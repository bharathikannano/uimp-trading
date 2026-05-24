"""
uimp_core/execution/broker/fyers.py
=====================================
Fyers API implementation of BrokerAdapter.

Thin wrapper around the existing OrderManager patterns — doesn't duplicate
the complex poll_fill logic, just adapts the Fyers responses to the
standardized OrderResult / Quote / Position dataclasses.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Optional

try:
    from fyers_apiv3 import fyersModel as _fyersModel
    FYERS_AVAILABLE = True
except ImportError:
    FYERS_AVAILABLE = False

from uimp_core.execution.broker.base import (
    BrokerAdapter, OrderResult, OrderStatus, Position, Quote, Side
)

logger = logging.getLogger(__name__)

# Fyers order status codes
_FYERS_STATUS_FILLED = 2
_FYERS_STATUS_REJECTED = 5
_FYERS_STATUS_CANCELLED = 6
_FYERS_PENDING = {1, 3, 4}  # Transit states

# FIX 22.3: Module-level orderbook cache to avoid 1 API call per poll cycle
_OB_CACHE: dict = {'ts': 0.0, 'data': [], 'ttl': 2.0}  # 2-second TTL


def _fyers_status_to_enum(code: int) -> OrderStatus:
    if code == _FYERS_STATUS_FILLED:
        return OrderStatus.FILLED
    if code == _FYERS_STATUS_REJECTED:
        return OrderStatus.REJECTED
    if code == _FYERS_STATUS_CANCELLED:
        return OrderStatus.CANCELLED
    if code in _FYERS_PENDING:
        return OrderStatus.PENDING
    return OrderStatus.PENDING


class FyersBroker(BrokerAdapter):
    """Wraps the Fyers API v3 client as a BrokerAdapter.

    Accepts the existing `fyersModel.FyersModel` instance — no re-auth needed.
    """

    def __init__(self, fyers_client, *, app_id: str = ""):
        if fyers_client is None:
            raise ValueError("fyers_client is required")
        self._fyers = fyers_client
        self._app_id = app_id

    def place_market_order(
        self, symbol: str, qty: int, side: Side, *, tag: str = ""
    ) -> OrderResult:
        order_data = {
            "symbol": symbol,
            "qty": qty,
            "type": 2,   # Market
            "side": 1 if side == Side.BUY else -1,
            "productType": "INTRADAY",
            "limitPrice": 0,
            "stopPrice": 0,
            "validity": "DAY",
            "disclosedQty": 0,
            "offlineOrder": False,
            "orderTag": tag or "UIMP",
        }
        return self._place(order_data, side)

    def place_sl_order(
        self, symbol: str, qty: int, side: Side, trigger_price: float, *, tag: str = ""
    ) -> OrderResult:
        """Place a stop-loss MARKET order (SL-M). Use place_sl_limit_order for price protection."""
        order_data = {
            "symbol": symbol,
            "qty": qty,
            "type": 4,   # SL-Market
            "side": 1 if side == Side.BUY else -1,
            "productType": "INTRADAY",
            "limitPrice": 0,
            "stopPrice": round(trigger_price, 2),
            "validity": "DAY",
            "disclosedQty": 0,
            "offlineOrder": False,
            "orderTag": tag or "UIMP_SL",
        }
        return self._place(order_data, side, expected_price=trigger_price)

    def place_sl_limit_order(
        self, symbol: str, qty: int, side: Side,
        trigger_price: float, limit_price: float, *, tag: str = ""
    ) -> OrderResult:
        """FIX 5.3 / 22.4: Place a stop-loss LIMIT order (SL-L) with price protection.
        trigger_price: activates the order when hit.
        limit_price: worst acceptable fill (e.g. trigger * 0.98 for longs, trigger * 1.02 for shorts).
        For options near zero value (<5 premium), use place_sl_order() instead.
        """
        order_data = {
            "symbol": symbol,
            "qty": qty,
            "type": 3,   # SL-Limit (Fyers type=3)
            "side": 1 if side == Side.BUY else -1,
            "productType": "INTRADAY",
            "limitPrice": round(limit_price, 2),
            "stopPrice": round(trigger_price, 2),
            "validity": "DAY",
            "disclosedQty": 0,
            "offlineOrder": False,
            "orderTag": tag or "UIMP_SLL",
        }
        return self._place(order_data, side, expected_price=trigger_price)

    def place_limit_order(
        self, symbol: str, qty: int, side: Side, limit_price: float, *, tag: str = ""
    ) -> OrderResult:
        order_data = {
            "symbol": symbol,
            "qty": qty,
            "type": 1,   # Limit
            "side": 1 if side == Side.BUY else -1,
            "productType": "INTRADAY",
            "limitPrice": round(limit_price, 2),
            "stopPrice": 0,
            "validity": "DAY",
            "disclosedQty": 0,
            "offlineOrder": False,
            "orderTag": tag or "UIMP_TP",
        }
        return self._place(order_data, side, expected_price=limit_price)

    def cancel_order(self, order_id: str) -> bool:
        try:
            resp = self._fyers.cancel_order(data={"id": order_id})
            return resp.get("s") == "ok"
        except Exception as exc:
            logger.error("cancel_order %s failed: %s", order_id, exc)
            return False

    def modify_sl_order(self, order_id: str, new_trigger: float) -> bool:
        try:
            resp = self._fyers.modify_order(data={
                "id": order_id,
                "type": 4,
                "limitPrice": 0,
                "stopPrice": round(new_trigger, 2),
                "qty": 0,
            })
            return resp.get("s") == "ok"
        except Exception as exc:
            logger.error("modify_sl_order %s failed: %s", order_id, exc)
            return False

    def get_order_status(self, order_id: str) -> OrderResult:
        """FIX 22.3: Use a 2-second cached orderbook to avoid N API calls per fill poll."""
        import time
        try:
            now_ts = time.time()
            if now_ts - _OB_CACHE['ts'] >= _OB_CACHE['ttl']:
                resp = self._fyers.orderbook()
                if resp.get("s") != "ok":
                    raise RuntimeError(f"orderbook API error: {resp}")
                _OB_CACHE['data'] = resp.get("orderBook", [])
                _OB_CACHE['ts'] = now_ts
            for order in _OB_CACHE['data']:
                if str(order.get("id")) == str(order_id):
                    status_code = order.get("status", 0)
                    return OrderResult(
                        order_id=order_id,
                        status=_fyers_status_to_enum(status_code),
                        symbol=order.get("symbol", ""),
                        qty=order.get("qty", 0),
                        side=Side.BUY if order.get("side", 1) == 1 else Side.SELL,
                        expected_price=order.get("limitPrice", 0) or order.get("stopPrice", 0),
                        fill_price=order.get("tradedPrice", 0),
                        fill_time=(
                            datetime.fromtimestamp(order["orderDateTime"])
                            if order.get("orderDateTime") else None
                        ),
                        raw_response=order,
                    )
            return OrderResult(
                order_id=order_id,
                status=OrderStatus.REJECTED,
                symbol="", qty=0, side=Side.BUY, expected_price=0,
                reject_reason="Not found in orderbook",
            )
        except Exception as exc:
            logger.error("get_order_status %s: %s", order_id, exc)
            return OrderResult(
                order_id=order_id,
                status=OrderStatus.PENDING,
                symbol="", qty=0, side=Side.BUY, expected_price=0,
            )

    def get_positions(self) -> list[Position]:
        try:
            resp = self._fyers.positions()
            if resp.get("s") != "ok":
                return []
            positions = []
            for p in resp.get("netPositions", []):
                qty = abs(p.get("netQty", 0))
                if qty == 0:
                    continue
                positions.append(Position(
                    symbol=p.get("symbol", ""),
                    qty=qty,
                    side=Side.BUY if p.get("netQty", 0) > 0 else Side.SELL,
                    avg_price=p.get("netAvgPrice", 0),
                    ltp=p.get("ltp", 0),
                    pnl=p.get("pl", 0),
                ))
            return positions
        except Exception as exc:
            logger.error("get_positions: %s", exc)
            return []

    def get_quotes(self, symbols: list[str]) -> dict[str, Quote]:
        try:
            resp = self._fyers.quotes(data={"symbols": ",".join(symbols)})
            if resp.get("s") != "ok":
                return {}
            result = {}
            for item in resp.get("d", []):
                v = item.get("v", {})
                sym = item.get("n", "")
                result[sym] = Quote(
                    symbol=sym,
                    ltp=v.get("lp", 0),
                    bid=v.get("bid", 0),
                    ask=v.get("ask", 0),
                    volume=v.get("vol_traded_today", 0),
                )
            return result
        except Exception as exc:
            logger.error("get_quotes %s: %s", symbols, exc)
            return {}

    # ─── Internals ────────────────────────────────────────────────────────────

    def _place(self, order_data: dict, side: Side,
               expected_price: float = 0.0) -> OrderResult:
        from datetime import datetime as _dt
        placed_at = _dt.now()  # FIX 22.2: capture placement time for TTF tracking
        try:
            resp = self._fyers.place_order(data=order_data)
            if resp.get("s") != "ok":
                return OrderResult(
                    order_id=f"REJECTED_{uuid.uuid4().hex[:8]}",
                    status=OrderStatus.REJECTED,
                    symbol=order_data["symbol"],
                    qty=order_data["qty"],
                    side=side,
                    expected_price=expected_price,
                    placed_at=placed_at,
                    reject_reason=str(resp.get("message", resp)),
                    raw_response=resp,
                )
            oid = str(resp.get("id", ""))
            return OrderResult(
                order_id=oid,
                status=OrderStatus.PENDING,
                symbol=order_data["symbol"],
                qty=order_data["qty"],
                side=side,
                expected_price=expected_price or order_data.get("limitPrice", 0),
                placed_at=placed_at,
                raw_response=resp,
            )
        except Exception as exc:
            logger.error("place_order %s: %s", order_data.get("symbol"), exc)
            return OrderResult(
                order_id=f"ERROR_{uuid.uuid4().hex[:8]}",
                status=OrderStatus.REJECTED,
                symbol=order_data.get("symbol", ""),
                qty=order_data.get("qty", 0),
                side=side,
                expected_price=expected_price,
                placed_at=placed_at,
                reject_reason=str(exc),
            )
