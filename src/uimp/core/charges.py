"""Brokerage and tax calculations for Indian F&O trades."""

from __future__ import annotations


def calculate_charges(
    buy_value: float,
    sell_value: float,
    qty: int,
    exchange: str = "NSE",
    is_futures: bool = False,
) -> dict[str, float]:
    """Calculate Indian F&O trading charges.

    Args:
        buy_value: Total buy turnover, price * quantity.
        sell_value: Total sell turnover, price * quantity.
        qty: Number of units traded. Kept for API compatibility.
        exchange: NSE, BSE, or MCX.
        is_futures: True for futures, False for options.

    Returns:
        Dict with each charge component plus ``total_charges``.
    """
    del qty  # Charges are turnover based; retained for stable public API.

    buy_value = float(buy_value or 0.0)
    sell_value = float(sell_value or 0.0)
    exchange = str(exchange or "NSE").upper()

    if buy_value <= 0 and sell_value <= 0:
        return {
            "brokerage": 0.0,
            "stt": 0.0,
            "exchange_txn": 0.0,
            "gst": 0.0,
            "sebi": 0.0,
            "stamp_duty": 0.0,
            "total_charges": 0.0,
        }

    turnover = buy_value + sell_value

    brokerage = 40.0

    if exchange == "MCX":
        stt = sell_value * (0.0001 if is_futures else 0.0005)
    elif is_futures:
        stt = sell_value * 0.0001
    else:
        stt = sell_value * 0.000625

    if exchange == "MCX":
        exchange_txn = turnover * 0.0026 / 100
    elif exchange == "BSE":
        exchange_txn = turnover * 0.0005 / 100
    elif is_futures:
        exchange_txn = turnover * 0.002 / 100
    else:
        exchange_txn = turnover * 0.0495 / 100

    gst = (brokerage + exchange_txn) * 0.18
    sebi = turnover * 10 / 10_000_000
    stamp = buy_value * (0.002 / 100 if is_futures else 0.003 / 100)
    total = brokerage + stt + exchange_txn + gst + sebi + stamp

    return {
        "brokerage": round(brokerage, 2),
        "stt": round(stt, 2),
        "exchange_txn": round(exchange_txn, 2),
        "gst": round(gst, 2),
        "sebi": round(sebi, 2),
        "stamp_duty": round(stamp, 2),
        "total_charges": round(total, 2),
    }
