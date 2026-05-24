"""
UIMP V8.0 — Institutional Orchestration Engine
=================================================
Master Orchestrator, Portfolio Manager, Smart Execution Engine,
Compliance & Audit, Performance Analytics, and Fault Tolerance.

Designed for institutional-grade multi-strategy trading with full
audit trails, risk controls, and intelligent order execution.

USAGE:
  Imported by uimp.ui.unified and uimp.engine.live_trader
  Not run directly.
"""

import os
import json
import time
import math
import logging
import hashlib
import threading
from datetime import datetime, date, timedelta
from collections import defaultdict, deque
from copy import deepcopy

import numpy as np
import pandas as pd

from uimp.paths import LOG_DIR

logger = logging.getLogger("UIMP.Orchestrator")

# Paths — derived from centralized path resolution
ORCH_DIR = os.path.join(str(LOG_DIR), "orchestrator")
AUDIT_DIR = os.path.join(str(LOG_DIR), "audit")
COMPLIANCE_DIR = os.path.join(str(LOG_DIR), "compliance")
PERF_DIR = os.path.join(str(LOG_DIR), "performance")
SNAPSHOT_DIR = os.path.join(str(LOG_DIR), "snapshots")

for d in [ORCH_DIR, AUDIT_DIR, COMPLIANCE_DIR, PERF_DIR, SNAPSHOT_DIR]:
    os.makedirs(d, exist_ok=True)


__all__ = [
    "MasterOrchestrator",
    "PortfolioManager",
    "ComplianceEngine",
    "ExecutionEngine",
    "PerformanceAnalytics",
    "FaultTolerance",
    "EventBus",
    "AuditTrail",
    "StrategyProfile",
    "INSTITUTIONAL_STRATEGIES",
]


# ============================================================================
# EVENT BUS — Inter-agent communication
# ============================================================================

class EventBus:
    """
    Central event bus for inter-agent communication.
    Agents publish events, other agents subscribe to event types.
    Thread-safe with lock-protected operations.
    """

    def __init__(self, max_history=1000):
        self._subscribers = defaultdict(list)  # {event_type: [callback]}
        self._history = deque(maxlen=max_history)
        self._lock = threading.Lock()
        self._event_count = 0

    def subscribe(self, event_type, callback):
        """Subscribe a callback to an event type."""
        with self._lock:
            self._subscribers[event_type].append(callback)

    def publish(self, event_type, data=None, source="SYSTEM"):
        """Publish an event to all subscribers."""
        with self._lock:
            self._event_count += 1
            event = {
                'id': self._event_count,
                'type': event_type,
                'data': data or {},
                'source': source,
                'timestamp': datetime.now().isoformat(),
            }
            self._history.append(event)

            # Notify subscribers (outside lock to avoid deadlocks)
            callbacks = list(self._subscribers.get(event_type, []))

        for cb in callbacks:
            try:
                cb(event)
            except Exception as e:
                logger.error(f"EventBus callback error for {event_type}: {e}")

    def get_history(self, event_type=None, limit=50):
        """Get recent events, optionally filtered by type."""
        with self._lock:
            events = list(self._history)
        if event_type:
            events = [e for e in events if e['type'] == event_type]
        return events[-limit:]

    def get_stats(self):
        return {
            'total_events': self._event_count,
            'subscriber_count': sum(len(v) for v in self._subscribers.values()),
            'event_types': list(self._subscribers.keys()),
            'recent_count': len(self._history),
        }


# ============================================================================
# AUDIT TRAIL — Immutable trade justification records
# ============================================================================

class AuditTrail:
    """
    Immutable audit trail with trade justification records.
    Every trade decision is logged with full context for regulatory compliance.
    """

    def __init__(self):
        today = date.today().strftime("%Y-%m-%d")
        self.audit_file = os.path.join(AUDIT_DIR, f"audit_{today}.jsonl")
        self.records = []
        self._lock = threading.Lock()

    def record_decision(self, decision_type, instrument, details, justification,
                        agent_source="SYSTEM", risk_score=0):
        """
        Record a trading decision with full justification.
        Appended to immutable JSONL audit file.
        """
        record = {
            'timestamp': datetime.now().isoformat(),
            'decision_id': hashlib.sha256(
                f"{datetime.now().isoformat()}{instrument}{decision_type}".encode()
            ).hexdigest()[:16],
            'type': decision_type,  # ENTRY, EXIT, SKIP, REJECT, OVERRIDE, CIRCUIT_BREAK
            'instrument': instrument,
            'details': details,
            'justification': justification,
            'agent': agent_source,
            'risk_score': risk_score,
        }

        with self._lock:
            self.records.append(record)
            try:
                with open(self.audit_file, 'a') as f:
                    f.write(json.dumps(record, default=str) + '\n')
            except Exception as e:
                logger.error(f"Audit write error: {e}")

        return record['decision_id']

    def record_entry(self, instrument, direction, entry_type, price, score,
                     confluence, oi_data=None, regime=None):
        """Record a trade entry with full signal justification."""
        details = {
            'direction': direction,
            'entry_type': entry_type,
            'price': price,
            'score': score,
            'confluence': confluence,
        }
        justification = (
            f"{entry_type} {direction} at {price:.2f} | "
            f"Score={score}, Confluence={confluence}"
        )
        if oi_data:
            details['oi'] = {
                'pcr': oi_data.get('pcr', 0),
                'bias': oi_data.get('oi_bias', 'NEUTRAL'),
                'max_pain': oi_data.get('max_pain', 0),
            }
            justification += f" | OI: PCR={oi_data.get('pcr', 0):.2f} {oi_data.get('oi_bias', '')}"
        if regime:
            details['regime'] = regime
            justification += f" | Regime={regime}"

        return self.record_decision('ENTRY', instrument, details, justification,
                                     agent_source='SignalEngine')

    def record_exit(self, instrument, reason, pnl, pnl_pct, bars_held):
        """Record a trade exit."""
        details = {
            'exit_reason': reason,
            'pnl': pnl,
            'pnl_pct': pnl_pct,
            'bars_held': bars_held,
        }
        justification = f"Exit {reason}: PnL=₹{pnl:+,.0f} ({pnl_pct:+.2f}%) after {bars_held} bars"
        return self.record_decision('EXIT', instrument, details, justification,
                                     agent_source='ExitEngine')

    def record_rejection(self, instrument, reason, signal_data=None):
        """Record a trade rejection with reason."""
        details = {'reason': reason, 'signal': signal_data or {}}
        return self.record_decision('REJECT', instrument, details, reason,
                                     agent_source='ComplianceEngine')

    def record_circuit_break(self, reason, current_state):
        """Record a circuit breaker activation."""
        return self.record_decision('CIRCUIT_BREAK', 'ALL', current_state, reason,
                                     agent_source='RiskEngine', risk_score=100)

    def get_today_records(self, decision_type=None):
        """Get today's audit records."""
        with self._lock:
            records = list(self.records)
        if decision_type:
            records = [r for r in records if r['type'] == decision_type]
        return records

    def get_stats(self):
        with self._lock:
            total = len(self.records)
        types = defaultdict(int)
        for r in self.records:
            types[r['type']] += 1
        return {'total_records': total, 'by_type': dict(types)}


# ============================================================================
# COMPLIANCE ENGINE — Position limits, P&L limits, regulatory checks
# ============================================================================

class ComplianceEngine:
    """
    Institutional compliance checks.
    Enforces position limits, daily P&L limits, drawdown circuit breakers,
    exposure limits, and generates compliance reports.
    """

    def __init__(self, config=None):
        cfg = config or {}
        # Position limits
        self.max_positions = cfg.get('max_positions', 6)
        self.max_per_instrument = cfg.get('max_per_instrument', 1)
        self.max_notional_exposure = cfg.get('max_notional_exposure', 5000000)  # 50L

        # P&L limits
        self.daily_loss_limit_pct = cfg.get('daily_loss_limit_pct', 5.0)
        self.daily_profit_target_pct = cfg.get('daily_profit_target_pct', 10.0)
        self.drawdown_circuit_pct = cfg.get('drawdown_circuit_pct', 7.0)

        # Timing
        self.no_trade_before = cfg.get('no_trade_before', 915)   # 9:15 AM IST
        self.no_trade_after = cfg.get('no_trade_after', 1510)    # 3:10 PM IST

        # State
        self.violations = []
        self.warnings = []
        self.circuit_broken = False
        self.circuit_reason = ""
        self.daily_stats = {
            'trades_approved': 0,
            'trades_rejected': 0,
            'violations': 0,
        }

    def check_entry_allowed(self, instrument, direction, capital, daily_pnl,
                            active_positions, notional_value=0):
        """
        Pre-trade compliance check. Returns (allowed: bool, reason: str).
        """
        if self.circuit_broken:
            return False, f"CIRCUIT BROKEN: {self.circuit_reason}"

        # Daily loss limit
        loss_pct = (daily_pnl / capital * 100) if capital > 0 else 0
        if loss_pct < -self.daily_loss_limit_pct:
            self.circuit_broken = True
            self.circuit_reason = f"Daily loss limit hit: {loss_pct:.1f}%"
            self._add_violation('DAILY_LOSS_LIMIT', self.circuit_reason)
            return False, self.circuit_reason

        # Daily profit target (optional soft stop)
        if loss_pct > self.daily_profit_target_pct:
            self._add_warning('PROFIT_TARGET', f"Daily profit target reached: {loss_pct:.1f}%")

        # Position count
        if len(active_positions) >= self.max_positions:
            reason = f"Max positions reached: {len(active_positions)}/{self.max_positions}"
            self._add_violation('MAX_POSITIONS', reason)
            return False, reason

        # Per-instrument limit
        inst_positions = [p for p in active_positions if p.get('instrument') == instrument]
        if len(inst_positions) >= self.max_per_instrument:
            reason = f"Max positions for {instrument}: {len(inst_positions)}/{self.max_per_instrument}"
            return False, reason

        # Trading hours
        now = datetime.now()
        ist_time = now.hour * 100 + now.minute
        if ist_time < self.no_trade_before or ist_time > self.no_trade_after:
            return False, f"Outside trading hours: {ist_time} (allowed: {self.no_trade_before}-{self.no_trade_after})"

        self.daily_stats['trades_approved'] += 1
        return True, "APPROVED"

    def check_drawdown(self, capital, peak_equity, current_equity):
        """Check if drawdown circuit breaker should trigger."""
        if peak_equity <= 0:
            return False
        dd_pct = (peak_equity - current_equity) / peak_equity * 100
        if dd_pct >= self.drawdown_circuit_pct:
            self.circuit_broken = True
            self.circuit_reason = f"Drawdown circuit: {dd_pct:.1f}% >= {self.drawdown_circuit_pct}%"
            self._add_violation('DRAWDOWN_CIRCUIT', self.circuit_reason)
            return True
        return False

    def reset_daily(self):
        """Reset daily state (call at start of day)."""
        self.circuit_broken = False
        self.circuit_reason = ""
        self.violations = []
        self.warnings = []
        self.daily_stats = {'trades_approved': 0, 'trades_rejected': 0, 'violations': 0}

    def _add_violation(self, vtype, message):
        self.violations.append({
            'time': datetime.now().isoformat(),
            'type': vtype,
            'message': message,
        })
        self.daily_stats['violations'] += 1

    def _add_warning(self, wtype, message):
        self.warnings.append({
            'time': datetime.now().isoformat(),
            'type': wtype,
            'message': message,
        })

    def get_status(self):
        return {
            'circuit_broken': self.circuit_broken,
            'circuit_reason': self.circuit_reason,
            'violations': self.violations[-20:],
            'warnings': self.warnings[-20:],
            'daily_stats': self.daily_stats,
            'limits': {
                'max_positions': self.max_positions,
                'daily_loss_limit': f"{self.daily_loss_limit_pct}%",
                'drawdown_circuit': f"{self.drawdown_circuit_pct}%",
                'trading_hours': f"{self.no_trade_before}-{self.no_trade_after}",
            }
        }

    def generate_compliance_report(self):
        """Generate end-of-day compliance report."""
        report = {
            'date': date.today().isoformat(),
            'generated_at': datetime.now().isoformat(),
            'status': 'CIRCUIT_BROKEN' if self.circuit_broken else 'NORMAL',
            'daily_stats': self.daily_stats,
            'violations': self.violations,
            'warnings': self.warnings,
        }
        report_file = os.path.join(COMPLIANCE_DIR,
                                    f"compliance_{date.today().strftime('%Y-%m-%d')}.json")
        try:
            with open(report_file, 'w') as f:
                json.dump(report, f, indent=2, default=str)
        except Exception as e:
            logger.error(f"Compliance report error: {e}")
        return report


# ============================================================================
# PORTFOLIO MANAGER — Multi-strategy, correlation, Kelly sizing
# ============================================================================

class StrategyProfile:
    """A single strategy configuration with its own performance tracking."""

    def __init__(self, name, params, entry_types=None, instruments=None):
        self.name = name
        self.params = params
        self.entry_types = entry_types or ['TL BREAK', 'ZONE PULL', 'RETEST', 'EMA BOUNCE', 'MOM ENTRY']
        self.instruments = instruments or ['NIFTY', 'BANKNIFTY']
        self.active = True
        self.created_at = datetime.now().isoformat()

        # Performance tracking
        self.trades = []
        self.equity_curve = []
        self.daily_pnl = 0
        self.total_pnl = 0
        self.wins = 0
        self.losses = 0
        self.peak_equity = params.get('capital', 100000)
        self.current_equity = params.get('capital', 100000)
        self.capital_allocated = params.get('capital', 100000)

    def record_trade(self, pnl, result):
        """Record a trade result."""
        self.trades.append({
            'pnl': pnl,
            'result': result,
            'time': datetime.now().isoformat(),
        })
        self.total_pnl += pnl
        self.daily_pnl += pnl
        self.current_equity += pnl
        self.peak_equity = max(self.peak_equity, self.current_equity)
        if result == 'WIN':
            self.wins += 1
        elif result == 'LOSS':
            self.losses += 1

    @property
    def win_rate(self):
        total = self.wins + self.losses
        return (self.wins / total * 100) if total > 0 else 0

    @property
    def sharpe_ratio(self):
        """Rolling Sharpe ratio from recent trades."""
        if len(self.trades) < 5:
            return 0
        pnls = [t['pnl'] for t in self.trades[-30:]]
        if len(pnls) < 2:
            return 0
        mean_pnl = np.mean(pnls)
        std_pnl = np.std(pnls)
        if std_pnl == 0:
            return 0
        # Annualize assuming ~6 trades/day, 252 days
        return float(mean_pnl / std_pnl * np.sqrt(252 * 6))

    @property
    def sortino_ratio(self):
        """Sortino ratio (downside deviation only)."""
        if len(self.trades) < 5:
            return 0
        pnls = [t['pnl'] for t in self.trades[-30:]]
        mean_pnl = np.mean(pnls)
        downside = [p for p in pnls if p < 0]
        if not downside:
            return float('inf') if mean_pnl > 0 else 0
        downside_std = np.std(downside)
        if downside_std == 0:
            return 0
        return float(mean_pnl / downside_std * np.sqrt(252 * 6))

    @property
    def max_drawdown(self):
        """Max drawdown percentage."""
        if self.peak_equity <= 0:
            return 0
        return float((self.peak_equity - self.current_equity) / self.peak_equity * 100)

    @property
    def calmar_ratio(self):
        """Calmar ratio = annualized return / max drawdown."""
        dd = self.max_drawdown
        if dd == 0:
            return 0
        cap = self.capital_allocated
        if cap <= 0:
            return 0
        annual_return = (self.total_pnl / cap * 100) * (252 / max(len(self.trades), 1))
        return float(annual_return / dd) if dd > 0 else 0

    def to_dict(self):
        return {
            'name': self.name,
            'active': self.active,
            'params': self.params,
            'entry_types': self.entry_types,
            'instruments': self.instruments,
            'total_trades': self.wins + self.losses,
            'wins': self.wins,
            'losses': self.losses,
            'win_rate': round(self.win_rate, 1),
            'total_pnl': round(self.total_pnl, 2),
            'daily_pnl': round(self.daily_pnl, 2),
            'sharpe': round(self.sharpe_ratio, 2),
            'sortino': round(self.sortino_ratio, 2),
            'calmar': round(self.calmar_ratio, 2),
            'max_drawdown': round(self.max_drawdown, 2),
            'capital_allocated': self.capital_allocated,
            'current_equity': round(self.current_equity, 2),
        }


class PortfolioManager:
    """
    Multi-strategy portfolio management with dynamic capital allocation.
    Tracks correlation, manages exposure, and uses Kelly criterion for sizing.
    """

    PORTFOLIO_FILE = os.path.join(ORCH_DIR, "portfolio_state.json")

    def __init__(self, total_capital=500000):
        self.total_capital = total_capital
        self.strategies = {}  # {name: StrategyProfile}
        self.allocation_mode = 'sharpe_weighted'  # sharpe_weighted, equal, kelly
        self.rebalance_interval = 20  # rebalance every N trades
        self._trade_count = 0

        # Portfolio-level tracking
        self.portfolio_pnl = 0
        self.portfolio_peak = total_capital
        self.portfolio_equity = total_capital
        self.correlation_matrix = {}
        self.exposure = defaultdict(float)  # {instrument: notional}

        # Limits
        self.max_correlation = 0.7
        self.max_instrument_pct = 40  # max 40% in one instrument
        self.max_strategy_pct = 50   # max 50% in one strategy

        self._load_state()

    def add_strategy(self, name, params, entry_types=None, instruments=None):
        """Add a new strategy to the portfolio."""
        profile = StrategyProfile(name, params, entry_types, instruments)
        self.strategies[name] = profile
        self._allocate_capital()
        self._save_state()
        return profile

    def remove_strategy(self, name):
        """Remove a strategy from the portfolio."""
        if name in self.strategies:
            del self.strategies[name]
            self._allocate_capital()
            self._save_state()

    def get_strategy(self, name):
        return self.strategies.get(name)

    def record_trade(self, strategy_name, instrument, pnl, result):
        """Record a trade for a specific strategy."""
        strat = self.strategies.get(strategy_name)
        if strat:
            strat.record_trade(pnl, result)
            self.portfolio_pnl += pnl
            self.portfolio_equity += pnl
            self.portfolio_peak = max(self.portfolio_peak, self.portfolio_equity)
            self._trade_count += 1

            # Rebalance periodically
            if self._trade_count % self.rebalance_interval == 0:
                self._allocate_capital()

            self._save_state()

    def check_entry_allowed(self, strategy_name, instrument, notional_value):
        """Portfolio-level entry check (on top of compliance checks)."""
        # Instrument concentration check
        current_exposure = self.exposure.get(instrument, 0)
        total_exposure = sum(self.exposure.values())
        if total_exposure > 0:
            inst_pct = (current_exposure + notional_value) / max(total_exposure + notional_value, 1) * 100
            if inst_pct > self.max_instrument_pct:
                return False, f"Instrument concentration: {instrument} would be {inst_pct:.0f}% > {self.max_instrument_pct}%"

        # Strategy allocation check
        strat = self.strategies.get(strategy_name)
        if strat and strat.current_equity + notional_value > self.total_capital * self.max_strategy_pct / 100:
            return False, f"Strategy allocation limit: {strategy_name} at max"

        return True, "APPROVED"

    def kelly_fraction(self, strategy_name):
        """
        Calculate optimal Kelly fraction for a strategy.
        Kelly% = W - (1-W)/R where W=win rate, R=avg win/avg loss ratio
        """
        strat = self.strategies.get(strategy_name)
        if not strat or len(strat.trades) < 10:
            return 0.01  # default 1% for new strategies

        wins = [t['pnl'] for t in strat.trades if t['pnl'] > 0]
        losses = [abs(t['pnl']) for t in strat.trades if t['pnl'] < 0]

        if not wins or not losses:
            return 0.01

        w = len(wins) / (len(wins) + len(losses))
        r = np.mean(wins) / np.mean(losses)

        kelly = w - (1 - w) / r
        # Half-Kelly for safety (standard institutional practice)
        kelly = max(0.005, min(kelly * 0.5, 0.25))  # 0.5% to 25%
        return round(float(kelly), 4)

    def _allocate_capital(self):
        """Dynamically allocate capital across strategies."""
        active = {k: v for k, v in self.strategies.items() if v.active}
        if not active:
            return

        if self.allocation_mode == 'equal':
            per_strat = self.total_capital / len(active)
            for strat in active.values():
                strat.capital_allocated = per_strat

        elif self.allocation_mode == 'sharpe_weighted':
            sharpes = {}
            for name, strat in active.items():
                # Use max(sharpe, 0.1) to give new strategies some allocation
                sharpes[name] = max(strat.sharpe_ratio, 0.1)
            total_sharpe = sum(sharpes.values())
            for name, strat in active.items():
                weight = sharpes[name] / total_sharpe if total_sharpe > 0 else 1 / len(active)
                strat.capital_allocated = self.total_capital * weight

        elif self.allocation_mode == 'kelly':
            for name, strat in active.items():
                kelly = self.kelly_fraction(name)
                strat.capital_allocated = self.total_capital * kelly

    def update_correlation(self, returns_by_strategy):
        """
        Update correlation matrix between strategies.
        returns_by_strategy: {name: [pnl1, pnl2, ...]}
        """
        names = list(returns_by_strategy.keys())
        if len(names) < 2:
            return

        # Build correlation matrix
        max_len = min(len(v) for v in returns_by_strategy.values())
        if max_len < 5:
            return

        matrix = {}
        for i, n1 in enumerate(names):
            for n2 in names[i+1:]:
                r1 = returns_by_strategy[n1][-max_len:]
                r2 = returns_by_strategy[n2][-max_len:]
                if len(r1) == len(r2) and len(r1) > 1:
                    corr = float(np.corrcoef(r1, r2)[0, 1])
                    matrix[f"{n1}|{n2}"] = round(corr, 3)

        self.correlation_matrix = matrix

    def get_portfolio_var(self, confidence=0.95):
        """
        Value at Risk calculation using historical simulation.
        Returns VaR as a percentage of portfolio.
        """
        all_pnls = []
        for strat in self.strategies.values():
            pnls = [t['pnl'] for t in strat.trades[-50:]]
            all_pnls.extend(pnls)

        if len(all_pnls) < 10:
            return 0

        sorted_pnls = sorted(all_pnls)
        idx = int(len(sorted_pnls) * (1 - confidence))
        var = abs(sorted_pnls[max(idx, 0)])
        var_pct = (var / self.total_capital * 100) if self.total_capital > 0 else 0
        return round(float(var_pct), 2)

    def _save_state(self):
        """Persist portfolio state to disk."""
        try:
            data = {
                'total_capital': self.total_capital,
                'portfolio_pnl': self.portfolio_pnl,
                'portfolio_equity': self.portfolio_equity,
                'portfolio_peak': self.portfolio_peak,
                'allocation_mode': self.allocation_mode,
                'strategies': {n: s.to_dict() for n, s in self.strategies.items()},
                'correlation_matrix': self.correlation_matrix,
                'timestamp': datetime.now().isoformat(),
            }
            with open(self.PORTFOLIO_FILE, 'w') as f:
                json.dump(data, f, indent=2, default=str)
        except Exception as e:
            logger.error(f"Portfolio save error: {e}")

    def _load_state(self):
        """Load portfolio state from disk."""
        try:
            if os.path.exists(self.PORTFOLIO_FILE):
                with open(self.PORTFOLIO_FILE, 'r') as f:
                    data = json.load(f)
                self.portfolio_pnl = data.get('portfolio_pnl', 0)
                self.portfolio_equity = data.get('portfolio_equity', self.total_capital)
                self.portfolio_peak = data.get('portfolio_peak', self.total_capital)
                self.allocation_mode = data.get('allocation_mode', 'sharpe_weighted')
                self.correlation_matrix = data.get('correlation_matrix', {})
        except Exception as e:
            logger.warning(f"Portfolio load error: {e}")

    def get_status(self):
        return {
            'total_capital': self.total_capital,
            'portfolio_pnl': round(self.portfolio_pnl, 2),
            'portfolio_equity': round(self.portfolio_equity, 2),
            'portfolio_peak': round(self.portfolio_peak, 2),
            'portfolio_dd': round(
                (self.portfolio_peak - self.portfolio_equity) / max(self.portfolio_peak, 1) * 100, 2
            ),
            'allocation_mode': self.allocation_mode,
            'var_95': self.get_portfolio_var(0.95),
            'strategy_count': len(self.strategies),
            'active_strategies': sum(1 for s in self.strategies.values() if s.active),
            'strategies': {n: s.to_dict() for n, s in self.strategies.items()},
            'correlation_matrix': self.correlation_matrix,
        }


# ============================================================================
# SMART EXECUTION ENGINE — TWAP, VWAP, slippage tracking
# ============================================================================

class ExecutionEngine:
    """
    Smart order execution with TWAP/VWAP algorithms, slippage tracking,
    order splitting, and execution quality analytics.
    """

    def __init__(self):
        self.execution_log = []
        self.slippage_history = []
        self.pending_orders = {}
        self._lock = threading.Lock()

        # Execution quality metrics
        self.total_orders = 0
        self.total_slippage = 0
        self.best_execution_count = 0
        self.adverse_slippage_count = 0

    def plan_execution(self, instrument, direction, quantity, urgency='normal',
                       algo='market', target_price=None):
        """
        Plan order execution strategy.
        algo: 'market', 'twap', 'vwap', 'iceberg', 'limit'
        urgency: 'low', 'normal', 'high', 'immediate'
        Returns execution plan dict.
        """
        plan = {
            'instrument': instrument,
            'direction': direction,
            'total_quantity': quantity,
            'algo': algo,
            'urgency': urgency,
            'target_price': target_price,
            'created_at': datetime.now().isoformat(),
            'status': 'PLANNED',
            'child_orders': [],
        }

        if algo == 'twap' and quantity > 1:
            # Split into equal parts over time
            num_slices = min(quantity, 5)
            slice_qty = quantity // num_slices
            remainder = quantity % num_slices
            for i in range(num_slices):
                child = {
                    'slice': i + 1,
                    'quantity': slice_qty + (1 if i < remainder else 0),
                    'delay_seconds': i * 30,  # 30 second intervals
                    'status': 'PENDING',
                }
                plan['child_orders'].append(child)

        elif algo == 'iceberg' and quantity > 2:
            # Show only partial quantity
            visible = max(1, quantity // 3)
            plan['visible_quantity'] = visible
            plan['hidden_quantity'] = quantity - visible

        elif algo == 'limit' and target_price:
            plan['limit_price'] = target_price
            plan['time_limit_seconds'] = 120  # 2 min validity

        return plan

    def record_execution(self, instrument, direction, planned_price, executed_price,
                         quantity, order_type='MARKET'):
        """Record an execution and track slippage."""
        slippage = 0
        if planned_price > 0 and executed_price > 0:
            if direction == 'BUY':
                slippage = (executed_price - planned_price) / planned_price * 100
            else:
                slippage = (planned_price - executed_price) / planned_price * 100

        execution = {
            'timestamp': datetime.now().isoformat(),
            'instrument': instrument,
            'direction': direction,
            'planned_price': planned_price,
            'executed_price': executed_price,
            'quantity': quantity,
            'order_type': order_type,
            'slippage_pct': round(slippage, 4),
            'slippage_bps': round(slippage * 100, 2),  # basis points
        }

        with self._lock:
            self.execution_log.append(execution)
            self.slippage_history.append(slippage)
            self.total_orders += 1
            self.total_slippage += abs(slippage)

            if slippage <= 0:
                self.best_execution_count += 1
            else:
                self.adverse_slippage_count += 1

        return execution

    def get_execution_quality(self):
        """Get execution quality analytics."""
        if not self.slippage_history:
            return {
                'total_orders': 0,
                'avg_slippage_bps': 0,
                'median_slippage_bps': 0,
                'best_execution_pct': 0,
                'adverse_pct': 0,
            }

        slips = self.slippage_history
        return {
            'total_orders': self.total_orders,
            'avg_slippage_bps': round(np.mean(slips) * 100, 2),
            'median_slippage_bps': round(float(np.median(slips)) * 100, 2),
            'max_slippage_bps': round(max(slips) * 100, 2) if slips else 0,
            'best_execution_pct': round(self.best_execution_count / max(self.total_orders, 1) * 100, 1),
            'adverse_pct': round(self.adverse_slippage_count / max(self.total_orders, 1) * 100, 1),
            'total_slippage_cost_bps': round(self.total_slippage * 100, 2),
        }

    def get_status(self):
        return {
            'execution_quality': self.get_execution_quality(),
            'recent_executions': self.execution_log[-20:],
            'pending_orders': len(self.pending_orders),
        }


# ============================================================================
# PERFORMANCE ANALYTICS — Sharpe, Sortino, Calmar, VaR, Monte Carlo
# ============================================================================

class PerformanceAnalytics:
    """
    Institutional-grade performance analytics.
    Calculates risk-adjusted returns, runs Monte Carlo simulations,
    and generates performance attribution reports.
    """

    def __init__(self, risk_free_rate=0.065):
        self.risk_free_rate = risk_free_rate  # 6.5% annual (Indian T-bill rate)
        self.daily_returns = []
        self.trade_returns = []
        self.benchmark_returns = []  # NIFTY50 as benchmark

    def record_daily_return(self, pnl, capital):
        """Record end-of-day return."""
        if capital > 0:
            self.daily_returns.append(pnl / capital)

    def record_trade_return(self, pnl_pct):
        """Record individual trade return."""
        self.trade_returns.append(pnl_pct / 100)

    def sharpe_ratio(self, window=None):
        """Annualized Sharpe ratio."""
        returns = self.daily_returns[-window:] if window else self.daily_returns
        if len(returns) < 5:
            return 0
        mean_r = np.mean(returns)
        std_r = np.std(returns)
        if std_r == 0:
            return 0
        daily_rf = self.risk_free_rate / 252
        return float((mean_r - daily_rf) / std_r * np.sqrt(252))

    def sortino_ratio(self, window=None):
        """Annualized Sortino ratio."""
        returns = self.daily_returns[-window:] if window else self.daily_returns
        if len(returns) < 5:
            return 0
        mean_r = np.mean(returns)
        downside = [r for r in returns if r < 0]
        if not downside:
            return float('inf') if mean_r > 0 else 0
        downside_std = np.std(downside)
        if downside_std == 0:
            return 0
        daily_rf = self.risk_free_rate / 252
        return float((mean_r - daily_rf) / downside_std * np.sqrt(252))

    def calmar_ratio(self, capital=100000):
        """Calmar ratio = annualized return / max drawdown."""
        if not self.daily_returns:
            return 0
        cumulative = np.cumsum(self.daily_returns)
        peak = np.maximum.accumulate(cumulative)
        drawdowns = peak - cumulative
        max_dd = np.max(drawdowns) if len(drawdowns) > 0 else 0
        if max_dd == 0:
            return 0
        annual_return = np.mean(self.daily_returns) * 252
        return float(annual_return / max_dd)

    def value_at_risk(self, confidence=0.95, method='historical'):
        """
        Value at Risk calculation.
        Returns VaR as a positive percentage (potential loss).
        """
        if len(self.daily_returns) < 10:
            return 0

        if method == 'historical':
            sorted_returns = sorted(self.daily_returns)
            idx = int(len(sorted_returns) * (1 - confidence))
            return round(abs(sorted_returns[max(idx, 0)]) * 100, 2)

        elif method == 'parametric':
            mean_r = np.mean(self.daily_returns)
            std_r = np.std(self.daily_returns)
            # z-score for confidence level
            z = 1.645 if confidence == 0.95 else 2.326  # 95% or 99%
            return round(abs(mean_r - z * std_r) * 100, 2)

        return 0

    def monte_carlo_simulation(self, capital=100000, days=252, simulations=1000):
        """
        Monte Carlo simulation of future equity paths.
        Returns distribution of final equity values.
        """
        if len(self.daily_returns) < 10:
            return None

        mean_r = np.mean(self.daily_returns)
        std_r = np.std(self.daily_returns)

        final_equities = []
        for _ in range(simulations):
            equity = capital
            for _ in range(days):
                daily_return = np.random.normal(mean_r, std_r)
                equity *= (1 + daily_return)
            final_equities.append(equity)

        final_equities.sort()
        return {
            'simulations': simulations,
            'days': days,
            'initial_capital': capital,
            'median_equity': round(float(np.median(final_equities)), 0),
            'mean_equity': round(float(np.mean(final_equities)), 0),
            'p5_equity': round(float(np.percentile(final_equities, 5)), 0),   # worst 5%
            'p25_equity': round(float(np.percentile(final_equities, 25)), 0),
            'p75_equity': round(float(np.percentile(final_equities, 75)), 0),
            'p95_equity': round(float(np.percentile(final_equities, 95)), 0),  # best 5%
            'prob_profit': round(sum(1 for e in final_equities if e > capital) / simulations * 100, 1),
            'prob_20pct_loss': round(sum(1 for e in final_equities if e < capital * 0.8) / simulations * 100, 1),
        }

    def win_streak_analysis(self):
        """Analyze win/loss streaks."""
        if not self.trade_returns:
            return {}

        max_win_streak = 0
        max_loss_streak = 0
        current_streak = 0
        current_type = None

        for r in self.trade_returns:
            t = 'WIN' if r > 0 else 'LOSS'
            if t == current_type:
                current_streak += 1
            else:
                current_type = t
                current_streak = 1

            if t == 'WIN':
                max_win_streak = max(max_win_streak, current_streak)
            else:
                max_loss_streak = max(max_loss_streak, current_streak)

        return {
            'max_win_streak': max_win_streak,
            'max_loss_streak': max_loss_streak,
            'current_streak': current_streak,
            'current_streak_type': current_type,
        }

    def get_full_report(self, capital=100000):
        """Generate comprehensive performance report."""
        total_trades = len(self.trade_returns)
        wins = sum(1 for r in self.trade_returns if r > 0)
        losses = sum(1 for r in self.trade_returns if r < 0)

        report = {
            'total_trades': total_trades,
            'wins': wins,
            'losses': losses,
            'win_rate': round(wins / max(total_trades, 1) * 100, 1),
            'sharpe_ratio': round(self.sharpe_ratio(), 2),
            'sortino_ratio': round(self.sortino_ratio(), 2),
            'calmar_ratio': round(self.calmar_ratio(capital), 2),
            'var_95': self.value_at_risk(0.95),
            'var_99': self.value_at_risk(0.99),
            'streaks': self.win_streak_analysis(),
        }

        # Add profit factor
        gross_profit = sum(r for r in self.trade_returns if r > 0)
        gross_loss = abs(sum(r for r in self.trade_returns if r < 0))
        report['profit_factor'] = round(gross_profit / max(gross_loss, 0.001), 2)

        # Average win/loss
        win_returns = [r for r in self.trade_returns if r > 0]
        loss_returns = [r for r in self.trade_returns if r < 0]
        report['avg_win'] = round(float(np.mean(win_returns) * 100), 2) if win_returns else 0
        report['avg_loss'] = round(float(np.mean(loss_returns) * 100), 2) if loss_returns else 0
        report['expectancy'] = round(float(np.mean(self.trade_returns) * 100), 3) if self.trade_returns else 0

        return report


# ============================================================================
# FAULT TOLERANCE — Heartbeat, failover, reconciliation
# ============================================================================

class FaultTolerance:
    """
    System health monitoring, automatic failover, position reconciliation,
    orphan order detection, and graceful degradation.
    """

    HEALTH_FILE = os.path.join(ORCH_DIR, "system_health.json")

    def __init__(self):
        self.heartbeats = {}  # {component: last_heartbeat_time}
        self.health_status = {}  # {component: 'healthy'|'degraded'|'down'}
        self.api_health = {
            'fyers_quotes': {'status': 'unknown', 'latency_ms': 0, 'last_check': None},
            'fyers_orders': {'status': 'unknown', 'latency_ms': 0, 'last_check': None},
            'fyers_history': {'status': 'unknown', 'latency_ms': 0, 'last_check': None},
        }
        self.snapshots = []
        self.orphan_orders = []
        self.recovery_log = []
        self._lock = threading.Lock()

        # Timeouts
        self.heartbeat_timeout = 60  # seconds before component is "degraded"
        self.dead_timeout = 180      # seconds before component is "down"

    def heartbeat(self, component):
        """Record a heartbeat from a component."""
        with self._lock:
            self.heartbeats[component] = time.time()
            self.health_status[component] = 'healthy'

    def check_health(self):
        """Check all component health based on heartbeats."""
        now = time.time()
        status_changed = []
        with self._lock:
            for component, last_beat in self.heartbeats.items():
                elapsed = now - last_beat
                old_status = self.health_status.get(component, 'unknown')

                if elapsed > self.dead_timeout:
                    new_status = 'down'
                elif elapsed > self.heartbeat_timeout:
                    new_status = 'degraded'
                else:
                    new_status = 'healthy'

                if new_status != old_status:
                    self.health_status[component] = new_status
                    status_changed.append({
                        'component': component,
                        'old': old_status,
                        'new': new_status,
                        'elapsed': round(elapsed, 1),
                    })

        return status_changed

    def check_api_health(self, fyers):
        """Test Fyers API endpoints and record latency."""
        # Test quotes endpoint
        try:
            start = time.time()
            resp = fyers.quotes(data={"symbols": "NSE:NIFTY50-INDEX"})
            latency = (time.time() - start) * 1000
            status = 'healthy' if resp.get('s') == 'ok' else 'degraded'
            self.api_health['fyers_quotes'] = {
                'status': status, 'latency_ms': round(latency, 1),
                'last_check': datetime.now().isoformat()
            }
        except Exception as e:
            self.api_health['fyers_quotes'] = {
                'status': 'down', 'latency_ms': 0,
                'last_check': datetime.now().isoformat(), 'error': str(e)
            }

    def take_snapshot(self, trader_state):
        """Take a state snapshot for recovery."""
        snapshot = {
            'timestamp': datetime.now().isoformat(),
            'state': trader_state,
        }
        snapshot_file = os.path.join(SNAPSHOT_DIR,
                                      f"snapshot_{datetime.now().strftime('%H%M%S')}.json")
        try:
            with open(snapshot_file, 'w') as f:
                json.dump(snapshot, f, indent=2, default=str)
            self.snapshots.append(snapshot_file)
            # Keep last 10 snapshots
            while len(self.snapshots) > 10:
                old = self.snapshots.pop(0)
                if os.path.exists(old):
                    os.remove(old)
        except Exception as e:
            logger.error(f"Snapshot error: {e}")

    def reconcile_positions(self, fyers, expected_positions):
        """
        Reconcile expected positions with broker positions.
        Returns list of discrepancies.
        """
        discrepancies = []
        try:
            resp = fyers.positions()
            if resp.get('s') != 'ok':
                discrepancies.append({
                    'type': 'API_ERROR',
                    'message': f"Cannot fetch positions: {resp.get('message', 'unknown')}"
                })
                return discrepancies

            broker_positions = resp.get('netPositions', [])
            broker_symbols = {p.get('symbol', ''): p for p in broker_positions
                              if p.get('netQty', 0) != 0}

            # Check for positions we expect but broker doesn't have
            for pos in expected_positions:
                sym = pos.get('symbol', '')
                if sym and sym not in broker_symbols:
                    discrepancies.append({
                        'type': 'MISSING_AT_BROKER',
                        'symbol': sym,
                        'expected': pos,
                    })

            # Check for broker positions we don't expect
            expected_symbols = {p.get('symbol', '') for p in expected_positions}
            for sym, bpos in broker_symbols.items():
                if sym not in expected_symbols:
                    discrepancies.append({
                        'type': 'ORPHAN_AT_BROKER',
                        'symbol': sym,
                        'broker_position': bpos,
                    })

        except Exception as e:
            discrepancies.append({
                'type': 'RECONCILIATION_ERROR',
                'message': str(e),
            })

        if discrepancies:
            self.recovery_log.append({
                'time': datetime.now().isoformat(),
                'action': 'RECONCILIATION',
                'discrepancies': len(discrepancies),
            })

        return discrepancies

    def detect_orphan_orders(self, fyers, known_order_ids):
        """Find orders at broker that we don't track."""
        orphans = []
        try:
            resp = fyers.orderbook()
            if resp.get('s') == 'ok':
                for order in resp.get('orderBook', []):
                    oid = order.get('id', '')
                    status = order.get('status', 0)
                    # Active orders (status 6=pending) that we don't know about
                    if status == 6 and oid not in known_order_ids:
                        orphans.append({
                            'order_id': oid,
                            'symbol': order.get('symbol', ''),
                            'side': order.get('side', 0),
                            'qty': order.get('qty', 0),
                        })
        except Exception as e:
            logger.error(f"Orphan detection error: {e}")

        self.orphan_orders = orphans
        return orphans

    def get_system_health(self):
        """Get comprehensive system health report."""
        self.check_health()
        overall = 'healthy'
        for status in self.health_status.values():
            if status == 'down':
                overall = 'down'
                break
            elif status == 'degraded':
                overall = 'degraded'

        for api_status in self.api_health.values():
            if api_status['status'] == 'down':
                overall = 'degraded'
                break

        return {
            'overall': overall,
            'components': dict(self.health_status),
            'api_health': self.api_health,
            'orphan_orders': len(self.orphan_orders),
            'snapshots': len(self.snapshots),
            'last_snapshot': self.snapshots[-1] if self.snapshots else None,
            'recovery_log': self.recovery_log[-10:],
        }


# ============================================================================
# MASTER ORCHESTRATOR — Central brain
# ============================================================================

class MasterOrchestrator:
    """
    Central orchestration engine that coordinates all sub-agents.
    Manages the complete trading lifecycle from signal to execution to audit.
    """

    STATE_FILE = os.path.join(ORCH_DIR, "orchestrator_state.json")

    def __init__(self, total_capital=500000, compliance_config=None):
        # Core systems
        self.event_bus = EventBus()
        self.audit_trail = AuditTrail()
        self.compliance = ComplianceEngine(compliance_config)
        self.portfolio = PortfolioManager(total_capital)
        self.execution = ExecutionEngine()
        self.analytics = PerformanceAnalytics()
        self.fault_tolerance = FaultTolerance()

        # State
        self.active = False
        self.mode = 'PAPER'  # PAPER or LIVE
        self.started_at = None
        self.cycle_count = 0
        self._lock = threading.Lock()

        # Wire up event subscriptions
        self._setup_event_handlers()

        logger.info("MasterOrchestrator initialized")

    def _setup_event_handlers(self):
        """Set up inter-agent event subscriptions."""
        # Compliance listens to trade events
        self.event_bus.subscribe('TRADE_ENTRY', self._on_trade_entry)
        self.event_bus.subscribe('TRADE_EXIT', self._on_trade_exit)
        self.event_bus.subscribe('SIGNAL_GENERATED', self._on_signal)
        self.event_bus.subscribe('CIRCUIT_BREAK', self._on_circuit_break)
        self.event_bus.subscribe('HEALTH_CHECK', self._on_health_check)

    def start(self, mode='PAPER'):
        """Start the orchestrator."""
        self.active = True
        self.mode = mode
        self.started_at = datetime.now().isoformat()
        self.compliance.reset_daily()
        self.event_bus.publish('ORCHESTRATOR_START', {
            'mode': mode, 'capital': self.portfolio.total_capital
        }, source='Orchestrator')
        logger.info(f"Orchestrator started in {mode} mode")

    def stop(self):
        """Stop the orchestrator and generate reports."""
        self.active = False
        # Generate end-of-day reports
        compliance_report = self.compliance.generate_compliance_report()
        perf_report = self.analytics.get_full_report(self.portfolio.total_capital)

        self.event_bus.publish('ORCHESTRATOR_STOP', {
            'compliance': compliance_report,
            'performance': perf_report,
        }, source='Orchestrator')

        self._save_state()
        logger.info("Orchestrator stopped")

    def pre_trade_check(self, strategy_name, instrument, direction,
                        signal_data=None, oi_data=None):
        """
        Full pre-trade compliance and portfolio check.
        Returns (approved: bool, reason: str, execution_plan: dict|None)
        """
        if not self.active:
            return False, "Orchestrator not active", None

        capital = self.portfolio.total_capital

        # Get current positions
        active_positions = []
        for strat in self.portfolio.strategies.values():
            # Simplified — in real use, get from trader states
            pass

        # 1. Compliance check
        daily_pnl = self.portfolio.portfolio_pnl
        approved, reason = self.compliance.check_entry_allowed(
            instrument, direction, capital, daily_pnl, active_positions
        )
        if not approved:
            self.audit_trail.record_rejection(instrument, reason, signal_data)
            self.event_bus.publish('TRADE_REJECTED', {
                'instrument': instrument, 'reason': reason
            }, source='ComplianceEngine')
            return False, reason, None

        # 2. Portfolio check
        notional = capital * self.portfolio.kelly_fraction(strategy_name)
        approved, reason = self.portfolio.check_entry_allowed(
            strategy_name, instrument, notional
        )
        if not approved:
            self.audit_trail.record_rejection(instrument, reason, signal_data)
            return False, reason, None

        # 3. Build execution plan
        plan = self.execution.plan_execution(
            instrument, direction, quantity=1,
            urgency='normal', algo='market'
        )

        # 4. Record audit entry
        score = signal_data.get('score', 0) if signal_data else 0
        conf = signal_data.get('confluence', 0) if signal_data else 0
        entry_type = signal_data.get('entry_type', 'UNKNOWN') if signal_data else 'UNKNOWN'
        regime = signal_data.get('regime', None) if signal_data else None

        self.audit_trail.record_entry(
            instrument, direction, entry_type,
            signal_data.get('price', 0) if signal_data else 0,
            score, conf, oi_data, regime
        )

        return True, "APPROVED", plan

    def post_trade_record(self, strategy_name, instrument, direction,
                          entry_price, exit_price, pnl, pnl_pct, result,
                          exit_reason, bars_held):
        """Record completed trade across all systems."""
        # Portfolio
        self.portfolio.record_trade(strategy_name, instrument, pnl, result)

        # Execution quality
        self.execution.record_execution(
            instrument, direction, entry_price, entry_price, 1
        )

        # Performance analytics
        self.analytics.record_trade_return(pnl_pct)

        # Audit
        self.audit_trail.record_exit(instrument, exit_reason, pnl, pnl_pct, bars_held)

        # Event bus
        self.event_bus.publish('TRADE_EXIT', {
            'strategy': strategy_name,
            'instrument': instrument,
            'pnl': pnl,
            'result': result,
        }, source='Orchestrator')

    def run_health_check(self, fyers=None):
        """Periodic health check across all systems."""
        self.cycle_count += 1

        # Heartbeat
        self.fault_tolerance.heartbeat('orchestrator')

        # API health (every 10 cycles)
        if fyers and self.cycle_count % 10 == 0:
            self.fault_tolerance.check_api_health(fyers)

        # Drawdown check
        self.compliance.check_drawdown(
            self.portfolio.total_capital,
            self.portfolio.portfolio_peak,
            self.portfolio.portfolio_equity
        )

        # Component health
        changes = self.fault_tolerance.check_health()
        if changes:
            for c in changes:
                self.event_bus.publish('HEALTH_CHANGE', c, source='FaultTolerance')

        # Save state periodically (every 5 cycles)
        if self.cycle_count % 5 == 0:
            self._save_state()

    def _on_trade_entry(self, event):
        """Handle trade entry event."""
        pass  # Compliance already checked in pre_trade_check

    def _on_trade_exit(self, event):
        """Handle trade exit event."""
        data = event.get('data', {})
        result = data.get('result', '')
        if result == 'LOSS':
            # Check if we should trigger circuit breaker
            pass

    def _on_signal(self, event):
        """Handle signal generation event."""
        pass

    def _on_circuit_break(self, event):
        """Handle circuit breaker event."""
        data = event.get('data', {})
        self.audit_trail.record_circuit_break(
            data.get('reason', 'Unknown'),
            data.get('state', {})
        )
        logger.critical(f"CIRCUIT BREAK: {data.get('reason', '')}")

    def _on_health_check(self, event):
        """Handle health check event."""
        pass

    def _save_state(self):
        """Save orchestrator state to disk."""
        try:
            state = {
                'active': self.active,
                'mode': self.mode,
                'started_at': self.started_at,
                'cycle_count': self.cycle_count,
                'timestamp': datetime.now().isoformat(),
            }
            with open(self.STATE_FILE, 'w') as f:
                json.dump(state, f, indent=2, default=str)
        except Exception as e:
            logger.error(f"Orchestrator state save error: {e}")

    def get_full_status(self):
        """Get comprehensive orchestrator status for dashboard."""
        return {
            'active': self.active,
            'mode': self.mode,
            'started_at': self.started_at,
            'cycle_count': self.cycle_count,
            'portfolio': self.portfolio.get_status(),
            'compliance': self.compliance.get_status(),
            'execution': self.execution.get_status(),
            'analytics': self.analytics.get_full_report(self.portfolio.total_capital),
            'health': self.fault_tolerance.get_system_health(),
            'event_bus': self.event_bus.get_stats(),
            'audit': self.audit_trail.get_stats(),
        }


# ============================================================================
# STRATEGY PRESETS FOR INSTITUTIONAL USE
# ============================================================================

INSTITUTIONAL_STRATEGIES = {
    "Momentum Alpha": {
        'params': {
            'sl_atr_mult': 1.2, 'tp1_mult': 1.5, 'tp2_mult': 3.0, 'max_mult': 5.0,
            'min_confluence': 4, 'min_score': 30, 'min_adx': 22,
            'max_daily_losses': 4, 'stale_bars': 35, 'trail_atr_mult': 1.8,
            'risk_pct': 1.5,
        },
        'entry_types': ['TL BREAK', 'MOM ENTRY'],
        'instruments': ['NIFTY', 'BANKNIFTY'],
        'description': 'High-conviction momentum trades with wider targets',
    },
    "Mean Reversion": {
        'params': {
            'sl_atr_mult': 1.8, 'tp1_mult': 0.8, 'tp2_mult': 1.5, 'max_mult': 2.0,
            'min_confluence': 5, 'min_score': 35, 'min_adx': 15,
            'max_daily_losses': 3, 'stale_bars': 25, 'trail_atr_mult': 2.5,
            'risk_pct': 0.75,
        },
        'entry_types': ['ZONE PULL', 'EMA BOUNCE', 'RETEST'],
        'instruments': ['NIFTY', 'BANKNIFTY', 'SENSEX'],
        'description': 'Zone-based pullback entries with tight targets',
    },
    "Breakout Hunter": {
        'params': {
            'sl_atr_mult': 1.5, 'tp1_mult': 1.0, 'tp2_mult': 2.5, 'max_mult': 4.0,
            'min_confluence': 5, 'min_score': 40, 'min_adx': 25,
            'max_daily_losses': 3, 'stale_bars': 50, 'trail_atr_mult': 1.5,
            'risk_pct': 1.0,
        },
        'entry_types': ['TL BREAK', 'RETEST'],
        'instruments': ['NIFTY', 'BANKNIFTY'],
        'description': 'Trendline breakouts in strong ADX environments',
    },
    "Conservative Shield": {
        'params': {
            'sl_atr_mult': 2.0, 'tp1_mult': 1.0, 'tp2_mult': 1.5, 'max_mult': 2.0,
            'min_confluence': 6, 'min_score': 40, 'min_adx': 20,
            'max_daily_losses': 2, 'stale_bars': 30, 'trail_atr_mult': 2.5,
            'trama_filter': True, 'rsi_guard': True, 'risk_pct': 0.5,
        },
        'entry_types': ['ZONE PULL', 'RETEST', 'EMA BOUNCE'],
        'instruments': ['NIFTY'],
        'description': 'Ultra-conservative with all guards enabled',
    },
}
