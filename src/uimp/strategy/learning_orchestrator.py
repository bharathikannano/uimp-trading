"""
Learning Orchestrator — unified trade ingestion and strategy auto-improvement.

Ingests trade data from:
  - Backtest CSVs in uimp_logs/backtest_*.csv and uimp_live_logs/backtest_*.csv
  - Paper trade status: uimp_live_logs/live_status_paper.json
  - Auto trade status: uimp_live_logs/live_status_algo.json
  - Trade database: uimp_live_logs/trades.db

Applies learned rules back to DEFAULT_PARAMS:
  - Blocked entry types        → params['blocked_entry_types']
  - Blocked time slots         → params['tod_block_lunch'] etc.
  - Preferred direction        → params['preferred_direction']
  - Per-regime score thresholds → params['regime_threshold_*']
  - Tightened daily loss caps  → params['max_daily_losses']

This module reads-only from log/status files; persistence of learned trades
goes through ``TradeMemory.save()`` which uses an atomic JSON write under the
hood.
"""

from __future__ import annotations

import csv
import glob
import json
import os
import sqlite3
from datetime import date, datetime
from typing import Optional

from uimp.paths import LIVE_LOG_DIR, LOG_DIR
from uimp.strategy.learning_engine import (
    LearningEngine,
    TradeMemory,
    build_trade_record,
)


__all__ = ['LearningOrchestrator']


def _safe_float(value, default: float = 0.0) -> float:
    """Coerce a value to float without crashing on garbage."""
    if value is None or value == '':
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _safe_int(value, default: int = 0) -> int:
    try:
        if value is None or value == '':
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _direction_to_str(value) -> str:
    """Normalize various direction representations to 'LONG' or 'SHORT'."""
    if value in (1, '1', 1.0):
        return 'LONG'
    if value in (-1, '-1', -1.0, 0, '0'):
        return 'SHORT'
    s = str(value or '').strip().upper()
    if s in ('LONG', 'BULL', 'BUY', 'L'):
        return 'LONG'
    if s in ('SHORT', 'BEAR', 'SELL', 'S'):
        return 'SHORT'
    return 'LONG'


def _outcome_from_row(row: dict, entry_price: float, exit_price: float,
                      direction: str) -> str:
    """Infer WIN/LOSS/BE from row hints or price math."""
    explicit = (row.get('result') or row.get('outcome') or '').upper()
    if explicit in ('WIN', 'LOSS', 'BE'):
        return explicit
    pnl = _safe_float(row.get('pnl', row.get('net_pnl')))
    if pnl > 0:
        return 'WIN'
    if pnl < 0:
        return 'LOSS'
    # Fall back to price comparison
    if direction == 'LONG':
        diff = exit_price - entry_price
    else:
        diff = entry_price - exit_price
    if diff > 0:
        return 'WIN'
    if diff < 0:
        return 'LOSS'
    return 'BE'


def _time_bucket_from(entry_time: str) -> str:
    """Extract HHMM bucket from an ISO-ish timestamp."""
    if not entry_time:
        return '0000'
    try:
        # Try ISO parse first
        s = str(entry_time).replace('Z', '')
        dt = datetime.fromisoformat(s)
        return dt.strftime('%H%M')
    except (ValueError, TypeError):
        pass
    # Fallback: scrape digits like 2025-05-21T09:50:00 → 0950
    s = str(entry_time)
    if 'T' in s and ':' in s:
        try:
            tpart = s.split('T', 1)[1]
            hh, mm = tpart.split(':')[0], tpart.split(':')[1]
            return f"{int(hh):02d}{int(mm):02d}"
        except (ValueError, IndexError):
            pass
    return '0000'


class LearningOrchestrator:
    """Cross-source trade ingestion and automated strategy improvement."""

    def __init__(self, memory: Optional[TradeMemory] = None):
        self.memory = memory or TradeMemory()
        self.engine = LearningEngine(self.memory)
        self.last_ingest_time: Optional[str] = None
        self.ingest_stats = {
            'backtest_trades': 0,
            'paper_trades': 0,
            'auto_trades': 0,
            'tradedb_trades': 0,
            'total_new': 0,
            'total_skipped': 0,
        }
        # Build a lookup of existing trade_ids so we don't O(N) every probe
        self._known_ids = {t.get('trade_id') for t in self.memory.trades
                           if t.get('trade_id') is not None}

    # ──────────────────────────────────────────────────────────────────
    # Public API
    # ──────────────────────────────────────────────────────────────────

    def ingest_all_sources(self) -> dict:
        """Ingest trades from all sources into TradeMemory.

        Returns a stats dict keyed by source. Missing files are tolerated.
        """
        stats = {
            'backtest_trades': 0,
            'paper_trades': 0,
            'auto_trades': 0,
            'tradedb_trades': 0,
            'total_new': 0,
            'total_skipped': 0,
        }

        # Refresh known-ids in case TradeMemory was updated externally
        self._known_ids = {t.get('trade_id') for t in self.memory.trades
                           if t.get('trade_id') is not None}

        # 1. Backtest CSVs (uimp_logs and uimp_live_logs)
        for log_dir in (LOG_DIR, LIVE_LOG_DIR):
            try:
                pattern = os.path.join(str(log_dir), 'backtest_*.csv')
            except Exception:
                continue
            for csv_path in glob.glob(pattern):
                try:
                    with open(csv_path, 'r', newline='') as f:
                        reader = csv.DictReader(f)
                        for row in reader:
                            if self._ingest_csv_row(row, source='backtest'):
                                stats['backtest_trades'] += 1
                                stats['total_new'] += 1
                            else:
                                stats['total_skipped'] += 1
                except Exception:
                    # Bad/locked CSV — skip whole file but keep going
                    continue

        # 2. Paper trade status JSON
        paper_file = os.path.join(str(LIVE_LOG_DIR), 'live_status_paper.json')
        if os.path.exists(paper_file):
            try:
                with open(paper_file, 'r') as f:
                    data = json.load(f)
                for trade in data.get('completed_trades', []) or []:
                    if self._ingest_status_trade(trade, source='paper'):
                        stats['paper_trades'] += 1
                        stats['total_new'] += 1
                    else:
                        stats['total_skipped'] += 1
            except Exception:
                pass

        # 3. Auto trade status JSON
        algo_file = os.path.join(str(LIVE_LOG_DIR), 'live_status_algo.json')
        if os.path.exists(algo_file):
            try:
                with open(algo_file, 'r') as f:
                    data = json.load(f)
                for trade in data.get('completed_trades', []) or []:
                    if self._ingest_status_trade(trade, source='auto'):
                        stats['auto_trades'] += 1
                        stats['total_new'] += 1
                    else:
                        stats['total_skipped'] += 1
            except Exception:
                pass

        # 4. SQLite trades.db (most reliable source)
        db_file = os.path.join(str(LIVE_LOG_DIR), 'trades.db')
        if os.path.exists(db_file):
            try:
                conn = sqlite3.connect(db_file)
                conn.row_factory = sqlite3.Row
                cur = conn.cursor()
                for table in ('trades', 'completed_trades'):
                    try:
                        cur.execute(f"SELECT * FROM {table}")
                        rows = cur.fetchall()
                    except sqlite3.OperationalError:
                        continue
                    for row in rows:
                        if self._ingest_db_row(dict(row), source='tradedb'):
                            stats['tradedb_trades'] += 1
                            stats['total_new'] += 1
                        else:
                            stats['total_skipped'] += 1
                    break  # First table that exists wins
                conn.close()
            except Exception:
                pass

        # Persist memory once at the end
        try:
            self.memory.save()
        except Exception:
            pass

        self.last_ingest_time = datetime.now().isoformat()
        self.ingest_stats = stats
        return stats

    def get_summary(self) -> dict:
        """Get a summary of learning state for dashboard display."""
        overall = self.memory.get_overall_stats()
        rules = self.engine.get_adapted_rules()

        sources = {'backtest': 0, 'paper': 0, 'auto': 0,
                   'tradedb': 0, 'unknown': 0}
        for t in self.memory.trades:
            src = t.get('source', 'unknown')
            sources[src] = sources.get(src, 0) + 1

        return {
            'overall': overall,
            'rules': rules,
            'sources': sources,
            'last_ingest': self.last_ingest_time,
            'ingest_stats': self.ingest_stats,
            'total_strategies': len(self.memory.strategy_stats),
            'total_conditions': len(self.memory.condition_stats),
            'adaptation_count': len(self.memory.adaptation_log),
        }

    def auto_apply_learned_rules(self, store_params: dict) -> dict:
        """Apply learned rules to strategy params.

        Returns ``{'params': updated, 'changes': [str, ...]}``.
        Caller is responsible for calling ``store.update_params(**updated)``.
        """
        rules = self.engine.get_adapted_rules()
        new_params = dict(store_params or {})
        changes: list[str] = []

        # 1. Blocked entry types
        existing_blocks = set(new_params.get('blocked_entry_types', []) or [])
        learned_blocks = set(rules.get('blocked_strategies', []) or [])
        added_blocks = learned_blocks - existing_blocks
        if added_blocks:
            new_params['blocked_entry_types'] = sorted(
                existing_blocks | learned_blocks
            )
            changes.append(
                f"Blocked entry types added: {', '.join(sorted(added_blocks))}"
            )

        # 2. Lunch-window block when learning shows midday losses
        blocked_times = rules.get('blocked_times', []) or []
        if blocked_times and not new_params.get('tod_block_lunch'):
            lunch_blocked = False
            for tb in blocked_times:
                try:
                    t_int = int(tb)
                except (TypeError, ValueError):
                    continue
                if 1130 <= t_int <= 1330:
                    lunch_blocked = True
                    break
            if lunch_blocked:
                new_params['tod_block_lunch'] = True
                changes.append(
                    "Enabled lunch block (11:30-13:30) — losses detected in this window"
                )

        # 3. Raise min_score if learning suggests higher quality bar
        min_wr = float(rules.get('min_win_rate', 45) or 45)
        current_min_score = _safe_int(new_params.get('min_score', 50), 50)
        if min_wr > current_min_score:
            suggested_score = max(int(min_wr * 1.2), current_min_score)
            if suggested_score > current_min_score:
                new_params['min_score'] = suggested_score
                changes.append(
                    f"Raised min_score: {current_min_score} → {suggested_score} "
                    "(learning suggests higher quality)"
                )

        # 4. Preferred direction (informational — does not block opposite side)
        pref = rules.get('preferred_direction')
        if pref and pref != new_params.get('preferred_direction'):
            new_params['preferred_direction'] = pref
            changes.append(
                f"Preferred direction set to {pref} (clear bias detected)"
            )

        # 5. Tighten daily loss cap if history shows lower tolerance
        learned_max_consec = _safe_int(
            rules.get('max_consecutive_losses', 3), 3)
        current_daily = _safe_int(new_params.get('max_daily_losses', 3), 3)
        if 0 < learned_max_consec < current_daily:
            new_params['max_daily_losses'] = learned_max_consec
            changes.append(
                f"Tightened max_daily_losses: {current_daily} → {learned_max_consec}"
            )

        # 6. Per-regime score thresholds — bump up regimes with WR < 45%
        regime_threshold_keys = {
            'TRENDING': 'regime_threshold_trending',
            'BREAKOUT': 'regime_threshold_breakout',
            'RANGING': 'regime_threshold_range_low_vol',
            'RANGE_LOW': 'regime_threshold_range_low_vol',
            'RANGE_HIGH': 'regime_threshold_range_high_vol',
            'EVENT': 'regime_threshold_event',
        }
        regime_perf: dict[str, dict] = {}
        for cond_key, stats in self.memory.condition_stats.items():
            if not isinstance(stats, dict):
                continue
            total = stats.get('total', 0)
            if total < 5:
                continue
            parts = cond_key.split('_')
            regime = parts[-1] if parts else 'UNKNOWN'
            agg = regime_perf.setdefault(regime, {'wins': 0, 'total': 0})
            agg['wins'] += stats.get('wins', 0)
            agg['total'] += total
        for regime, agg in regime_perf.items():
            if agg['total'] < 5:
                continue
            wr = agg['wins'] / agg['total'] * 100
            param_key = regime_threshold_keys.get(regime)
            if not param_key:
                continue
            current = _safe_int(new_params.get(param_key, 70), 70)
            if wr < 45 and current < 85:
                new_value = min(85, current + 5)
                if new_value > current:
                    new_params[param_key] = new_value
                    changes.append(
                        f"Tightened {param_key} for {regime}: "
                        f"{current} → {new_value} (WR={wr:.0f}% over {agg['total']} trades)"
                    )

        return {'params': new_params, 'changes': changes}

    # ──────────────────────────────────────────────────────────────────
    # Internal ingestion helpers
    # ──────────────────────────────────────────────────────────────────

    def _record(self, tr: dict, trade_id: str, source: str) -> bool:
        """Stamp source/trade_id and persist via TradeMemory."""
        if trade_id in self._known_ids:
            return False
        tr['trade_id'] = trade_id
        tr['source'] = source
        # TradeMemory.record_trade re-assigns trade_id, so set it back after
        try:
            self.memory.record_trade(tr)
        except Exception:
            return False
        # record_trade overwrites trade_id with len(trades); re-stamp ours so
        # dedup works across runs.
        if self.memory.trades:
            self.memory.trades[-1]['trade_id'] = trade_id
            self.memory.trades[-1]['source'] = source
        self._known_ids.add(trade_id)
        return True

    def _ingest_csv_row(self, row: dict, source: str) -> bool:
        """Convert a backtest CSV row to a trade record and store it."""
        try:
            entry_price = _safe_float(row.get('entry'))
            exit_price = _safe_float(row.get('exit'))
            if entry_price <= 0 or exit_price <= 0:
                return False

            direction = _direction_to_str(row.get('dir'))

            # SL not in backtest CSV — approximate from a 3% adverse move
            default_sl = (entry_price * 0.97 if direction == 'LONG'
                          else entry_price * 1.03)
            sl_price = _safe_float(row.get('sl_price'), default_sl)
            tp_price = exit_price  # use realized exit as a proxy

            entry_time = (row.get('entry_date') or row.get('entry_time')
                          or datetime.now().isoformat())
            exit_time = (row.get('exit_date') or row.get('exit_time')
                         or datetime.now().isoformat())

            inst = row.get('inst', 'NIFTY')
            strategy = row.get('et') or row.get('type') or 'UNKNOWN'
            trade_id = f"{source}_{inst}_{entry_time}_{strategy}"

            if trade_id in self._known_ids:
                return False

            outcome = _outcome_from_row(row, entry_price, exit_price, direction)
            pnl_pct = _safe_float(row.get('pnl_pct'))
            if pnl_pct == 0.0:
                # Compute from price diff if not present
                if direction == 'LONG':
                    pnl_pct = (exit_price - entry_price) / entry_price * 100
                else:
                    pnl_pct = (entry_price - exit_price) / entry_price * 100

            tr = build_trade_record(
                entry_price=entry_price,
                exit_price=exit_price,
                sl_price=sl_price,
                tp_price=tp_price,
                direction=direction,
                strategy=strategy,
                outcome=outcome,
                pnl_pct=pnl_pct,
                bars_held=_safe_int(row.get('bars')),
                score=_safe_float(row.get('score')),
                confluence=_safe_int(row.get('conf')),
                market_condition={
                    'regime': str(row.get('regime') or 'UNKNOWN').upper(),
                    'trend': 'UNKNOWN',
                    'vix_level': 'NORMAL',
                },
                time_bucket=_time_bucket_from(str(entry_time)),
                exit_reason=str(row.get('exit_reason') or ''),
            )
            tr['date'] = str(entry_time)[:10] or str(date.today())
            tr['entry_time'] = str(entry_time)
            tr['exit_time'] = str(exit_time)
            tr['instrument'] = inst
            return self._record(tr, trade_id, source)
        except Exception:
            return False

    def _ingest_status_trade(self, trade: dict, source: str) -> bool:
        """Convert a status JSON trade to a record."""
        try:
            entry_price = _safe_float(
                trade.get('entry_premium', trade.get('entry_price'))
            )
            exit_price = _safe_float(
                trade.get('exit_premium', trade.get('exit_price'))
            )
            if entry_price <= 0 or exit_price <= 0:
                return False

            direction = _direction_to_str(
                trade.get('dir', trade.get('direction'))
            )
            entry_time = trade.get('entry_time') or datetime.now().isoformat()
            exit_time = trade.get('exit_time') or datetime.now().isoformat()
            inst = trade.get('inst') or trade.get('instrument') or ''
            strategy = (trade.get('entry_type') or trade.get('type')
                        or 'UNKNOWN')

            trade_id = (trade.get('trade_id')
                        or f"{source}_{inst}_{entry_time}_{strategy}")
            trade_id = str(trade_id)
            if trade_id in self._known_ids:
                return False

            outcome = _outcome_from_row(trade, entry_price, exit_price, direction)
            pnl_pct = _safe_float(
                trade.get('pnl_pct', trade.get('pnl_percent'))
            )

            sl_price = _safe_float(
                trade.get('sl_price'),
                entry_price * 0.95 if direction == 'LONG' else entry_price * 1.05,
            )
            tp_price = _safe_float(trade.get('tp_price'), exit_price)

            tr = build_trade_record(
                entry_price=entry_price,
                exit_price=exit_price,
                sl_price=sl_price,
                tp_price=tp_price,
                direction=direction,
                strategy=str(strategy),
                outcome=outcome,
                pnl_pct=pnl_pct,
                bars_held=_safe_int(trade.get('bars_held', trade.get('bars'))),
                score=_safe_float(trade.get('score')),
                confluence=_safe_int(
                    trade.get('confluence', trade.get('conf'))
                ),
                market_condition={
                    'regime': str(trade.get('regime') or 'UNKNOWN').upper(),
                    'trend': 'UNKNOWN',
                    'vix_level': 'NORMAL',
                },
                time_bucket=_time_bucket_from(str(entry_time)),
                exit_reason=str(trade.get('exit_reason') or ''),
            )
            tr['date'] = str(entry_time)[:10] or str(date.today())
            tr['entry_time'] = str(entry_time)
            tr['exit_time'] = str(exit_time)
            tr['instrument'] = inst
            return self._record(tr, trade_id, source)
        except Exception:
            return False

    def _ingest_db_row(self, row: dict, source: str) -> bool:
        """Convert a SQLite trades.db row to a record. Schema may vary."""
        try:
            entry_price = _safe_float(
                row.get('entry_price', row.get('entry'))
            )
            exit_price = _safe_float(
                row.get('exit_price', row.get('exit'))
            )
            if entry_price <= 0 or exit_price <= 0:
                return False

            direction = _direction_to_str(
                row.get('direction', row.get('dir'))
            )
            row_id = row.get('id')
            instrument = row.get('instrument') or ''
            strategy = row.get('entry_type') or row.get('strategy') or 'UNKNOWN'

            trade_id = str(row.get('trade_id')
                           or (f"{source}_{instrument}_{row_id}"
                               if row_id is not None
                               else f"{source}_{instrument}_{row.get('entry_time', '')}"))
            if trade_id in self._known_ids:
                return False

            outcome = _outcome_from_row(row, entry_price, exit_price, direction)
            pnl_pct = _safe_float(row.get('pnl_pct'))

            sl_price = _safe_float(
                row.get('sl_final', row.get('sl_initial', row.get('sl_price'))),
                entry_price * 0.95 if direction == 'LONG' else entry_price * 1.05,
            )
            tp_price = _safe_float(
                row.get('tp1', row.get('tp_price', exit_price)),
                exit_price,
            )

            entry_time = str(row.get('entry_time') or '')
            exit_time = str(row.get('exit_time') or '')

            tr = build_trade_record(
                entry_price=entry_price,
                exit_price=exit_price,
                sl_price=sl_price,
                tp_price=tp_price,
                direction=direction,
                strategy=str(strategy),
                outcome=outcome,
                pnl_pct=pnl_pct,
                bars_held=_safe_int(row.get('bars_held')),
                score=_safe_float(row.get('score')),
                confluence=_safe_int(row.get('confluence')),
                market_condition={
                    'regime': str(row.get('regime') or 'UNKNOWN').upper(),
                    'trend': 'UNKNOWN',
                    'vix_level': 'NORMAL',
                },
                time_bucket=_time_bucket_from(entry_time),
                exit_reason=str(row.get('exit_reason') or ''),
            )
            tr['date'] = (str(row.get('trade_date') or entry_time)[:10]
                          or str(date.today()))
            tr['entry_time'] = entry_time
            tr['exit_time'] = exit_time
            tr['instrument'] = instrument
            return self._record(tr, trade_id, source)
        except Exception:
            return False
