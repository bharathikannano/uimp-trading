"""
State persistence / recovery tests.
Verifies that atomic_write_json survives crash-like scenarios and
that state round-trips correctly.
Run with:  pytest tests/test_state_recovery.py -v
"""

import ast
import json
import os
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _get_atomic_write(ns=None):
    if ns is None:
        ns = {}
    exec("import json, os, tempfile\nfrom datetime import datetime, date\n", ns)
    tree = ast.parse((ROOT / "src/uimp/common/config.py").read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "atomic_write_json":
            exec(ast.unparse(node), ns)
    return ns["atomic_write_json"]


# ─── 1. Crash-safe write ─────────────────────────────────────────────────────

def test_no_tmp_files_left_after_success():
    aw = _get_atomic_write()
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "state.json")
        aw(path, {"position": None, "daily_pnl": 0})
        leftovers = [f for f in os.listdir(td) if f.startswith(".tmp_")]
        assert leftovers == [], f"Leftover tmp files: {leftovers}"


def test_second_write_replaces_first():
    aw = _get_atomic_write()
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "state.json")
        aw(path, {"version": 1})
        aw(path, {"version": 2, "extra": "field"})
        with open(path) as f:
            data = json.load(f)
        assert data["version"] == 2
        assert data["extra"] == "field"


def test_nested_structures_roundtrip():
    aw = _get_atomic_write()
    payload = {
        "instruments": {
            "NIFTY": {"position": {"entry_price": 23500.0, "qty": 75}, "daily_pnl": 850.0},
            "BANKNIFTY": {"position": None, "daily_pnl": -200.0},
        },
        "risk": {"circuit_breaker_active": False, "consecutive_losses": 1},
        "order_events": [{"type": "PLACED", "ts": "10:05:00", "detail": "BUY 75"}],
    }
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "state.json")
        aw(path, payload)
        with open(path) as f:
            loaded = json.load(f)
    assert loaded == payload


def test_non_serializable_falls_back_via_default_str():
    """atomic_write_json uses default=str so datetime objects don't explode."""
    from datetime import datetime
    aw = _get_atomic_write()
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "state.json")
        ok = aw(path, {"ts": datetime(2026, 5, 13, 9, 30, 0)})
        assert ok is True
        with open(path) as f:
            data = json.load(f)
        assert "2026" in data["ts"]


def test_writes_to_non_existent_parent_fails_gracefully():
    """Writing to a deeply nested non-existent dir should return False, not crash."""
    aw = _get_atomic_write()
    result = aw("/nonexistent/deep/path/state.json", {"v": 1})
    assert result is False  # graceful failure


# ─── 2. Idempotent multi-write ───────────────────────────────────────────────

def test_100_rapid_writes_all_consistent():
    """Rapid sequential writes must leave the file consistent (not garbled)."""
    aw = _get_atomic_write()
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "state.json")
        for i in range(100):
            aw(path, {"counter": i, "data": list(range(10))})
        with open(path) as f:
            final = json.load(f)
        assert final["counter"] == 99
        assert final["data"] == list(range(10))


# ─── 3. Large payload ────────────────────────────────────────────────────────

def test_large_state_roundtrips():
    """50 instruments × 20 completed trades each — ~1,000 trade records."""
    aw = _get_atomic_write()
    payload = {
        f"INST_{i}": {
            "daily_pnl": float(i * 100 - 500),
            "completed_trades": [
                {"trade_id": j, "pnl": float(j * 50), "exit_time": f"14:{j:02d}:00"}
                for j in range(20)
            ],
        }
        for i in range(50)
    }
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "big_state.json")
        ok = aw(path, payload)
        assert ok is True
        size = os.path.getsize(path)
        assert size > 10_000  # must have written substantial data
        with open(path) as f:
            loaded = json.load(f)
        assert len(loaded) == 50
