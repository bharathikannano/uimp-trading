"""Engine sub-package.

Keep this package initializer intentionally light. Streamlit reruns can import
``uimp.engine.backtest`` and ``uimp.engine.live_trader`` in quick succession; an
eager import of the live trader from here can leave importlib looking for a
half-loaded module. Public names remain available through lazy attributes.
"""

_LIVE_TRADER_EXPORTS = {
    "LiveTrader",
    "OrderManager",
    "FyersMarketDataBridge",
    "GreeksEngine",
    "generate_signal",
    "compute_indicators",
    "detect_market_regime",
    "calculate_charges",
    "fetch_live_quote",
    "fetch_option_chain",
}

__all__ = sorted(_LIVE_TRADER_EXPORTS)


def __getattr__(name):
    if name in _LIVE_TRADER_EXPORTS:
        from uimp.engine import live_trader

        return getattr(live_trader, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
