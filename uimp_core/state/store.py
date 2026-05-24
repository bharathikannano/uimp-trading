"""
uimp_core/state/store.py
========================
Thread-safe, atomic, observable state store.

Single source of truth for live trading state.  Replaces the current
3-way split between:
  1. st.session_state  — UI ephemeral state
  2. live_status.json  — dashboard read-only feed
  3. live_session_state.json — refresh recovery

Design principles (from ARCHITECTURE_REFACTOR_PLAN §4.3):
  - Single-writer (RLock) with immutable snapshots for readers
  - Atomic file persist (tmp → fsync → rename)
  - Observable via subscriber callbacks (pub/sub, optional)
  - Zero Streamlit dependency — works from CLI, API, or tests

Usage
-----
  # Writer (trader thread)
  store = StateStore(Path("~/uimp_live_logs/live_state.json").expanduser())
  store.update("risk", {"daily_pnl": -1200, "circuit_breaker": False})
  store.update_instrument("NIFTY", {"position": {...}, "daily_pnl": 850})

  # Reader (dashboard, runs in its own Streamlit process)
  snap = store.snapshot()
  nifty = snap["instruments"]["NIFTY"]

  # Or load directly from the JSON file (separate process)
  snap = StateStore.load_snapshot(path)
"""

from __future__ import annotations

import copy
import json
import logging
import os
import tempfile
import threading
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

# ─── Schema version — bump when the JSON structure changes ───────────────────
_SCHEMA_VERSION = "2.0"


class StateStore:
    """Thread-safe, atomic, observable state store.

    Implements the Single-Writer / Multi-Reader pattern:
    - One `StateStore` instance per process (passed to all trader threads).
    - Writers call `.update()` or `.update_instrument()` — acquire RLock.
    - Readers call `.snapshot()` — deepcopy under RLock, then release.
    - Dashboard can `StateStore.load_snapshot(path)` from disk in its own process.

    The store also works as an **incremental secondary sync** alongside the
    existing `self.states[inst]` dict in LiveTrader — callers don't need to
    migrate all at once (see wiring in uimp_v7_live_trader).
    """

    def __init__(self, path: Path, *, auto_load: bool = True):
        self._path = path
        self._lock = threading.RLock()
        self._subscribers: list[Callable[[str, Any], None]] = []

        # Core state
        self._state: dict = {
            "version": _SCHEMA_VERSION,
            "session": {},
            "instruments": {},
            "risk": {},
            "agents": {},
            "execution_quality": {"orders": [], "avg_slippage_pts": 0, "avg_ttf_ms": 0},
            "feed_buffer": [],
        }
        # Fast-path structures (also reflected in _state for serialization)
        self._instrument_states: dict[str, dict] = {}
        self._active_positions: set[str] = set()
        self._feed_buffer: deque = deque(maxlen=500)
        self._order_map: dict[str, dict] = {}

        if auto_load and path.exists():
            self._try_load()

    # ─── Public write API ─────────────────────────────────────────────────────

    def update(self, key: str, value: Any) -> None:
        """Set a top-level key in the state dict."""
        with self._lock:
            self._state[key] = value
            self._state["last_updated"] = datetime.now().isoformat()
        self._notify(key, value)

    def update_instrument(self, instrument: str, data: dict) -> None:
        """Merge `data` into the per-instrument sub-dict."""
        with self._lock:
            current = self._instrument_states.get(instrument, {})
            current.update(data)
            self._instrument_states[instrument] = current
            self._state["instruments"][instrument] = current
            self._state["last_updated"] = datetime.now().isoformat()
            # Track active positions
            if current.get("position"):
                self._active_positions.add(instrument)
            else:
                self._active_positions.discard(instrument)
        self._notify(f"instruments.{instrument}", data)

    def update_risk(self, data: dict) -> None:
        with self._lock:
            self._state["risk"].update(data)
            self._state["last_updated"] = datetime.now().isoformat()
        self._notify("risk", data)

    def update_session(self, data: dict) -> None:
        with self._lock:
            self._state["session"].update(data)
            self._state["last_updated"] = datetime.now().isoformat()
        self._notify("session", data)

    def push_feed_event(self, event: dict) -> None:
        """Append to the feed buffer (bounded ring)."""
        with self._lock:
            self._feed_buffer.append(event)
            self._state["feed_buffer"] = list(self._feed_buffer)

    def register_order(self, order_id: str, meta: dict) -> None:
        """Track an order in the order map."""
        with self._lock:
            self._order_map[order_id] = meta
            self._state["execution_quality"]["orders"] = list(self._order_map.values())

    def update_order(self, order_id: str, update: dict) -> None:
        """Merge updates into an existing order's meta."""
        with self._lock:
            if order_id in self._order_map:
                self._order_map[order_id].update(update)
                self._state["execution_quality"]["orders"] = list(self._order_map.values())

    # ─── Public read API ──────────────────────────────────────────────────────

    def snapshot(self) -> dict:
        """Return a deepcopy of the full state — safe to read without lock."""
        with self._lock:
            return copy.deepcopy(self._state)

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return copy.deepcopy(self._state.get(key, default))

    def get_instrument(self, instrument: str) -> dict:
        with self._lock:
            return copy.deepcopy(self._instrument_states.get(instrument, {}))

    def has_position(self, instrument: str) -> bool:
        with self._lock:
            return instrument in self._active_positions

    def active_instruments(self) -> list[str]:
        with self._lock:
            return list(self._active_positions)

    # ─── Persistence ──────────────────────────────────────────────────────────

    def persist(self) -> bool:
        """Atomically write the current state to disk. Returns True on success."""
        with self._lock:
            data = copy.deepcopy(self._state)
        return self._atomic_write(self._path, data)

    @staticmethod
    def load_snapshot(path: Path) -> dict:
        """Load state from a JSON file — usable from a separate process."""
        try:
            with open(path) as f:
                return json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def reset_for_new_session(self, session_meta: dict) -> None:
        """Clear per-session data (daily PnL, positions, feed) for a new trading day."""
        with self._lock:
            self._instrument_states.clear()
            self._active_positions.clear()
            self._feed_buffer.clear()
            self._order_map.clear()
            self._state.update({
                "version": _SCHEMA_VERSION,
                "session": session_meta,
                "instruments": {},
                "risk": {},
                "agents": {},
                "execution_quality": {"orders": [], "avg_slippage_pts": 0, "avg_ttf_ms": 0},
                "feed_buffer": [],
                "last_updated": datetime.now().isoformat(),
            })

    # ─── Observers / pub-sub ─────────────────────────────────────────────────

    def subscribe(self, callback: Callable[[str, Any], None]) -> None:
        """Register a callback(key, value) fired after every write."""
        self._subscribers.append(callback)

    def unsubscribe(self, callback: Callable[[str, Any], None]) -> None:
        try:
            self._subscribers.remove(callback)
        except ValueError:
            pass

    # ─── Internals ────────────────────────────────────────────────────────────

    def _notify(self, key: str, value: Any) -> None:
        for cb in self._subscribers:
            try:
                cb(key, value)
            except Exception:
                pass  # never let a subscriber crash the writer

    def _try_load(self) -> None:
        try:
            with open(self._path) as f:
                loaded = json.load(f)
            # Validate schema version
            if loaded.get("version") != _SCHEMA_VERSION:
                logger.warning(
                    "StateStore schema mismatch: file=%s expected=%s — starting fresh",
                    loaded.get("version"), _SCHEMA_VERSION,
                )
                return
            with self._lock:
                self._state.update(loaded)
                # Rebuild fast-path indices
                self._instrument_states = dict(loaded.get("instruments", {}))
                self._active_positions = {
                    inst for inst, d in self._instrument_states.items()
                    if d.get("position")
                }
                self._feed_buffer = deque(loaded.get("feed_buffer", []), maxlen=500)
                orders = loaded.get("execution_quality", {}).get("orders", [])
                self._order_map = {o["order_id"]: o for o in orders if "order_id" in o}
            logger.info("StateStore loaded from %s", self._path)
        except Exception as exc:
            logger.warning("StateStore could not load %s: %s — starting fresh", self._path, exc)

    @staticmethod
    def _atomic_write(path: Path, data: dict) -> bool:
        """Write atomically via tmp → fsync → rename.  Never corrupts on kill."""
        try:
            d = str(path.parent)
            fd, tmp = tempfile.mkstemp(prefix=".tmp_state_", suffix=".json", dir=d)
            try:
                with os.fdopen(fd, "w") as f:
                    json.dump(data, f, indent=2, default=str)
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except OSError:
                        pass
                os.replace(tmp, path)
                return True
            except Exception:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                raise
        except Exception as exc:
            logger.error("StateStore persist failed: %s", exc)
            return False
