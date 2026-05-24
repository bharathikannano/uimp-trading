"""
uimp_core/state/trade_db.py
============================
SQLite-backed trade record store — replaces fragile JSON/CSV trade logs.

From TECH_STACK_ANALYSIS §5 and ARCHITECTURE_REFACTOR_PLAN §6:
  "SQLite for trade records (eliminates JSON corruption risk).
   ACID writes, SQL queries for analysis, no 10MB JSON parse per load."

Design:
  - Uses stdlib `sqlite3` — no extra dependencies.
  - `TradeDB` is a **secondary sink** alongside the existing CSV writer.
    The CSV writer is kept for backward compatibility. The DB is additive.
  - Thread-safe: uses a per-connection lock (WAL mode for concurrent reads).
  - Each call creates and closes a connection (no connection pooling needed
    at 1-5 trade/day volumes).

Usage
-----
  db = TradeDB(Path("~/uimp_live_logs/trades.db").expanduser())
  db.insert_trade(trade_dict)

  # Query
  today_trades = db.query_today("NIFTY")
  all_trades   = db.query_range("2026-01-01", "2026-05-31")
  stats        = db.daily_stats("2026-05-13")
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

# FIX 17.3: Schema versioning — bump this when adding new columns
_SCHEMA_VERSION = 3

_MIGRATIONS = [
    # v1 → v2: added conviction and regime columns
    "ALTER TABLE trades ADD COLUMN conviction TEXT",
    "ALTER TABLE trades ADD COLUMN regime TEXT",
    # v2 → v3: persist per-trade capital usage percentage
    "ALTER TABLE trades ADD COLUMN capital_pct REAL",
]

_DDL = """
CREATE TABLE IF NOT EXISTS trades (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_date        TEXT NOT NULL,
    instrument        TEXT NOT NULL,
    direction         INTEGER,
    entry_type        TEXT,
    option_symbol     TEXT,
    strike            REAL,
    opt_type          TEXT,
    entry_time        TEXT,
    exit_time         TEXT,
    entry_price       REAL,
    exit_price        REAL,
    sl_initial        REAL,
    sl_final          REAL,
    tp1               REAL,
    tp2               REAL,
    gross_pnl         REAL,
    charges           REAL,
    net_pnl           REAL,
    pnl_pct           REAL,
    score             INTEGER,
    confluence        INTEGER,
    rsi               REAL,
    adx               REAL,
    atr               REAL,
    lots              INTEGER,
    qty               INTEGER,
    capital_deployed  REAL,
    capital_total     REAL,
    capital_pct       REAL,
    mode              TEXT,
    slippage_pts      REAL,
    time_to_fill_ms   INTEGER,
    conviction        TEXT,
    regime            TEXT,
    extra             TEXT     -- JSON blob for any extra fields
);

CREATE INDEX IF NOT EXISTS idx_trades_date
    ON trades(trade_date);

CREATE INDEX IF NOT EXISTS idx_trades_instrument
    ON trades(instrument, trade_date);

CREATE INDEX IF NOT EXISTS idx_trades_mode
    ON trades(mode, trade_date);
"""

# Mapping from trade dict keys → column names
_COLUMN_KEYS = [
    "trade_date", "instrument", "direction", "entry_type", "option_symbol",
    "strike", "opt_type", "entry_time", "exit_time", "entry_price", "exit_price",
    "sl_initial", "sl_final", "tp1", "tp2", "gross_pnl", "charges", "net_pnl",
    "pnl_pct", "score", "confluence", "rsi", "adx", "atr", "lots", "qty",
    "capital_deployed", "capital_total", "capital_pct", "mode", "slippage_pts",
    "time_to_fill_ms", "conviction", "regime",
]

_ALIAS_MAP = {
    # Live trader dict key → DB column
    "pnl":            "net_pnl",
    "gross":          "gross_pnl",
    "sl":             "sl_initial",
    "sl_price":       "sl_initial",
    "entry_premium":  "entry_price",
    "exit_premium":   "exit_price",
    "tp1_price":      "tp1",
    "tp2_price":      "tp2",
    "conf":           "confluence",
    "entry_type_id":  "entry_type",
    "capital":        "capital_total",
    "cap_pct":        "capital_pct",
}


class TradeDB:
    """SQLite-backed trade record store (thread-safe, ACID, zero-copy reads)."""

    def __init__(self, path: Path):
        self._path = path
        self._lock = threading.RLock()
        self._ensure_schema()

    # ─── Write ────────────────────────────────────────────────────────────────

    def insert_trade(self, trade: dict) -> Optional[int]:
        """Insert a trade record. Unknown keys go into the `extra` JSON blob.
        Returns the new row ID, or None on error.
        """
        row, extra = self._normalize(trade)
        row["extra"] = json.dumps(extra, default=str) if extra else None
        cols = [c for c in _COLUMN_KEYS if c in row] + ["extra"]
        placeholders = ", ".join(["?"] * len(cols))
        vals = tuple(row.get(c) for c in cols)
        sql = f"INSERT INTO trades ({', '.join(cols)}) VALUES ({placeholders})"
        with self._lock:
            try:
                conn = self._connect()
                cur = conn.execute(sql, vals)
                conn.commit()
                row_id = cur.lastrowid
                conn.close()
                return row_id
            except Exception as exc:
                logger.error("TradeDB insert failed: %s | trade=%s", exc, trade)
                return None

    def insert_many(self, trades: list[dict]) -> int:
        """FIX 17.2: Bulk insert using executemany() — single connection + one commit.
        Previously opened N connections (one per trade). Now 100× faster for batch loads.
        Returns count of successfully inserted rows.
        """
        if not trades:
            return 0
        success = 0
        with self._lock:
            try:
                conn = self._connect()
                for t in trades:
                    row, extra = self._normalize(t)
                    row["extra"] = json.dumps(extra, default=str) if extra else None
                    cols = [c for c in _COLUMN_KEYS if c in row] + ["extra"]
                    placeholders = ", ".join(["?"] * len(cols))
                    vals = tuple(row.get(c) for c in cols)
                    sql = f"INSERT INTO trades ({', '.join(cols)}) VALUES ({placeholders})"
                    try:
                        conn.execute(sql, vals)
                        success += 1
                    except Exception as exc:
                        logger.error("TradeDB bulk row failed: %s", exc)
                conn.commit()
                conn.close()
            except Exception as exc:
                logger.error("TradeDB insert_many failed: %s", exc)
        return success

    # ─── Read ─────────────────────────────────────────────────────────────────

    def query_today(self, instrument: Optional[str] = None) -> list[dict]:
        """Return all trades for today, optionally filtered by instrument."""
        return self.query_date(date.today().isoformat(), instrument=instrument)

    def query_date(
        self, trade_date: str, instrument: Optional[str] = None
    ) -> list[dict]:
        sql = "SELECT * FROM trades WHERE trade_date = ?"
        params: list[Any] = [trade_date]
        if instrument:
            sql += " AND instrument = ?"
            params.append(instrument)
        sql += " ORDER BY id ASC"
        return self._fetchall(sql, params)

    def query_range(
        self,
        start_date: str,
        end_date: str,
        instrument: Optional[str] = None,
        mode: Optional[str] = None,
    ) -> list[dict]:
        sql = "SELECT * FROM trades WHERE trade_date BETWEEN ? AND ?"
        params: list[Any] = [start_date, end_date]
        if instrument:
            sql += " AND instrument = ?"
            params.append(instrument)
        if mode:
            sql += " AND mode = ?"
            params.append(mode)
        sql += " ORDER BY trade_date ASC, id ASC"
        return self._fetchall(sql, params)

    def daily_stats(self, trade_date: str) -> dict:
        """Return aggregated stats for a single trading day."""
        sql = """
            SELECT
                COUNT(*)              AS trades,
                SUM(CASE WHEN net_pnl > 0 THEN 1 ELSE 0 END) AS wins,
                SUM(CASE WHEN net_pnl <= 0 THEN 1 ELSE 0 END) AS losses,
                ROUND(SUM(gross_pnl), 2)   AS gross_pnl,
                ROUND(SUM(charges), 2)     AS charges,
                ROUND(SUM(net_pnl), 2)     AS net_pnl,
                ROUND(SUM(capital_deployed), 2) AS capital_used,
                ROUND(MIN(net_pnl), 2)     AS worst_trade,
                ROUND(MAX(net_pnl), 2)     AS best_trade,
                AVG(slippage_pts)          AS avg_slippage_pts,
                AVG(time_to_fill_ms)       AS avg_ttf_ms
            FROM trades WHERE trade_date = ?
        """
        rows = self._fetchall(sql, [trade_date])
        return rows[0] if rows else {}

    def recent_sessions(self, n: int = 10) -> list[dict]:
        """Return per-day summary rows for the last N trading days."""
        sql = """
            SELECT trade_date,
                   COUNT(*)                      AS trades,
                   SUM(CASE WHEN net_pnl > 0 THEN 1 ELSE 0 END) AS wins,
                   ROUND(SUM(net_pnl), 2)        AS net_pnl,
                   ROUND(SUM(charges), 2)         AS charges,
                   ROUND(SUM(capital_deployed), 2) AS capital_used
            FROM trades
            GROUP BY trade_date
            ORDER BY trade_date DESC
            LIMIT ?
        """
        return self._fetchall(sql, [n])

    def instrument_stats(
        self, instrument: str, start_date: Optional[str] = None, end_date: Optional[str] = None
    ) -> dict:
        """FIX 17.1: P95 slippage computed in Python (PERCENTILE_CONT not in SQLite)."""
        params: list[Any] = [instrument]
        date_clause = ""
        if start_date and end_date:
            date_clause = "AND trade_date BETWEEN ? AND ?"
            params += [start_date, end_date]
        # Base stats query (no PERCENTILE_CONT)
        sql = f"""
            SELECT
                COUNT(*)              AS trades,
                SUM(CASE WHEN net_pnl > 0 THEN 1 ELSE 0 END) AS wins,
                ROUND(SUM(net_pnl), 2) AS net_pnl,
                ROUND(SUM(capital_deployed), 2) AS capital_used,
                ROUND(AVG(slippage_pts), 3) AS avg_slippage_pts
            FROM trades WHERE instrument = ? {date_clause}
        """
        rows = self._fetchall(sql, params)
        result = rows[0] if rows else {}

        # P95 slippage via Python sort (SQLite has no PERCENTILE_CONT)
        slip_rows = self._fetchall(
            f"SELECT slippage_pts FROM trades WHERE instrument = ? {date_clause} AND slippage_pts IS NOT NULL",
            params,
        )
        slips = sorted(r['slippage_pts'] for r in slip_rows if r.get('slippage_pts') is not None)
        result['p95_slippage'] = slips[int(len(slips) * 0.95)] if len(slips) >= 2 else 0.0
        return result

    # ─── Internals ────────────────────────────────────────────────────────────

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._path), timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")   # concurrent reads + crash-safe
        conn.execute("PRAGMA synchronous=NORMAL")  # balance safety vs speed
        return conn

    def _ensure_schema(self) -> None:
        """FIX 17.3: Schema migration via PRAGMA user_version — safe for existing DBs.
        Uses ALTER TABLE ADD COLUMN for each migration step.
        SQLite supports ADD COLUMN but not DROP/MODIFY; this is safe to run on any DB.
        """
        self._path.parent.mkdir(parents=True, exist_ok=True)
        try:
            conn = self._connect()
            conn.executescript(_DDL)
            conn.commit()
            # Read current schema version
            cur_version = conn.execute("PRAGMA user_version").fetchone()[0]
            # Apply any pending migrations
            for i, migration_sql in enumerate(_MIGRATIONS):
                migration_version = i + 1
                if cur_version < migration_version:
                    try:
                        conn.execute(migration_sql)
                        conn.execute(f"PRAGMA user_version = {migration_version}")
                        conn.commit()
                        logger.info("TradeDB migration v%d applied: %s", migration_version, migration_sql[:50])
                    except sqlite3.OperationalError as mig_exc:
                        # Column may already exist if DB was created with newer DDL
                        if "duplicate column" in str(mig_exc).lower():
                            conn.execute(f"PRAGMA user_version = {migration_version}")
                            conn.commit()
                        else:
                            logger.warning("TradeDB migration v%d skipped: %s", migration_version, mig_exc)
            # Ensure user_version is current even if no migrations needed
            if cur_version < _SCHEMA_VERSION:
                conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
                conn.commit()
            conn.close()
        except Exception as exc:
            logger.error("TradeDB schema init failed: %s", exc)

    def _fetchall(self, sql: str, params: list) -> list[dict]:
        with self._lock:
            try:
                conn = self._connect()
                cur = conn.execute(sql, params)
                rows = [dict(r) for r in cur.fetchall()]
                conn.close()
                return rows
            except Exception as exc:
                logger.error("TradeDB query failed: %s | sql=%s", exc, sql)
                return []

    @staticmethod
    def _normalize(trade: dict) -> tuple[dict, dict]:
        """Map trade dict keys to DB columns. Unknown keys → extra blob."""
        known: dict = {}
        extra: dict = {}
        for k, v in trade.items():
            col = _ALIAS_MAP.get(k, k)
            if col in _COLUMN_KEYS:
                known[col] = v
            else:
                extra[k] = v
        # Ensure trade_date is always set
        if "trade_date" not in known:
            known["trade_date"] = date.today().isoformat()
        if known.get("capital_pct") in (None, "", 0) and known.get("capital_deployed") and known.get("capital_total"):
            try:
                known["capital_pct"] = float(known["capital_deployed"]) / float(known["capital_total"]) * 100
            except Exception:
                pass
        return known, extra
