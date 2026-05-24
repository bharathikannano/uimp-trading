"""Regression tests for shared Indian F&O charge calculations."""

from __future__ import annotations

from uimp.core.charges import calculate_charges as core_calculate_charges
from uimp.engine.live_trader import calculate_charges as live_calculate_charges


def test_zero_turnover_has_zero_charges():
    charges = core_calculate_charges(0, 0, 0)
    assert charges == {
        "brokerage": 0.0,
        "stt": 0.0,
        "exchange_txn": 0.0,
        "gst": 0.0,
        "sebi": 0.0,
        "stamp_duty": 0.0,
        "total_charges": 0.0,
    }


def test_core_and_live_wrapper_match():
    scenarios = [
        (18_750.0, 19_500.0, 75, "NSE", False),
        (1_000_000.0, 1_010_000.0, 100, "NSE", True),
        (50_000.0, 55_000.0, 10, "BSE", False),
        (500_000.0, 510_000.0, 100, "MCX", True),
        (20_000.0, 18_000.0, 25, "MCX", False),
    ]

    for args in scenarios:
        assert live_calculate_charges(*args) == core_calculate_charges(*args)


def test_expected_nse_option_charge_breakdown():
    charges = core_calculate_charges(18_750.0, 19_500.0, 75, exchange="NSE", is_futures=False)
    assert charges["brokerage"] == 40.0
    assert charges["stt"] == 12.19
    assert charges["exchange_txn"] == 18.93
    assert charges["gst"] == 10.61
    assert charges["sebi"] == 0.04
    assert charges["stamp_duty"] == 0.56
    assert charges["total_charges"] == 82.33
