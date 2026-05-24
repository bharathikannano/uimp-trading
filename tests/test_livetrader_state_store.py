"""LiveTrader state-store injection tests."""

from __future__ import annotations

from uimp.engine import live_trader as live
from uimp_core.state.store import StateStore


class _FakeFyers:
    def quotes(self, data):
        return {"s": "ok", "d": []}


def test_livetrader_uses_injected_state_store(tmp_path, monkeypatch):
    monkeypatch.setattr(live, "LOG_DIR", str(tmp_path))
    monkeypatch.setattr(live, "LEARNING_ENGINE_AVAILABLE", False)

    store = StateStore(tmp_path / "live_state_test.json", auto_load=False)
    trader = live.LiveTrader(
        _FakeFyers(),
        instruments=["NIFTY"],
        params={"enable_market_ws": False, "enable_order_ws": False},
        paper=True,
        label="test",
        state_store=store,
    )

    assert trader.state_store is store
    assert trader.order_mgr.broker_adapter is not None

    trader.running = True
    trader.states["NIFTY"]["daily_pnl"] = 123.45
    trader._sync_state_store("NIFTY")

    snapshot = store.snapshot()
    assert snapshot["session"]["running"] is True
    assert snapshot["session"]["paper"] is True
    assert snapshot["session"]["label"] == "test"
    assert snapshot["instruments"]["NIFTY"]["daily_pnl"] == 123.45
