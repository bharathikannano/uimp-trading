"""
UIMP V9.2 — Self-Learning Trading Engine
==========================================
Based on: Indian Options Trading Pro - Self Learning (v4)

Core Loop: Trade → Log → Outcome → Analysis → Rule Update → Better Trade

V9.2 Changes (from v4 skill):
  - Weighted confidence scoring (8 factors, max 100, min 72 to trade)
  - 7 market regimes with strategy matching
  - Risk: 1.5% max capital, debit SL 40-50%, credit SL 2x premium
  - Drawdown: 3-loss cooldown, 5% weekly halt, 10% monthly stop
  - Strategy Performance Matrix: per strategy x regime tracking
  - Evolving Rule Book: auto-elevate at 65% WR / auto-block at <45% WR
  - Mistake Registry with tagged types

Three core components:
  1. TradeMemory — persistent storage of all trades + per-strategy/condition stats
  2. LearningEngine — pattern detection, mistake analysis, rule adaptation
  3. AdaptiveDecisionEngine — confidence scoring, strategy gating, dynamic thresholds

This module is imported by both the live trader and backtest engine.
"""

import json
import os
import math
from datetime import datetime, date, timedelta
from collections import defaultdict
from pathlib import Path

__all__ = [
    "TradeMemory",
    "LearningEngine",
    "AdaptiveDecisionEngine",
    "classify_market_condition",
    "detect_trade_mistake",
    "build_trade_record",
]


# ============================================================================
# TRADE MEMORY — Persistent trade history + performance tracking
# ============================================================================

class TradeMemory:
    """
    Stores all trade history and maintains performance statistics.
    Persists to JSON for survival across restarts.

    Memory structures (from the skill):
    - trade_history: all past trades
    - strategy_performance: win/loss per strategy type
    - condition_stats: performance across trend × VIX × time combos
    """

    def __init__(self, memory_file=None):
        self.memory_file = memory_file or os.path.expanduser("~/.uimp_trade_memory.json")
        self.trades = []                    # Full trade history
        self.strategy_stats = {}            # {strategy_name: {wins, losses, total_pnl, avg_rr, ...}}
        self.condition_stats = {}           # {condition_key: {wins, losses, avg_pnl, ...}}
        self.time_stats = {}               # {hour_bucket: {wins, losses, ...}}
        self.consecutive_tracker = {}       # {strategy: consecutive_loss_count}
        self.daily_stats = {}              # {date_str: {trades, wins, losses, pnl}}
        self.adaptation_log = []           # Log of rule changes
        self._load()

    def _load(self):
        """Load memory from disk."""
        if os.path.exists(self.memory_file):
            try:
                with open(self.memory_file, 'r') as f:
                    data = json.load(f)
                self.trades = data.get('trades', [])
                self.strategy_stats = data.get('strategy_stats', {})
                self.condition_stats = data.get('condition_stats', {})
                self.time_stats = data.get('time_stats', {})
                self.consecutive_tracker = data.get('consecutive_tracker', {})
                self.daily_stats = data.get('daily_stats', {})
                self.adaptation_log = data.get('adaptation_log', [])
            except (json.JSONDecodeError, KeyError):
                pass  # Start fresh if corrupt

    def save(self):
        """Persist memory to disk."""
        data = {
            'trades': self.trades[-500:],  # Keep last 500 trades
            'strategy_stats': self.strategy_stats,
            'condition_stats': self.condition_stats,
            'time_stats': self.time_stats,
            'consecutive_tracker': self.consecutive_tracker,
            'daily_stats': self.daily_stats,
            'adaptation_log': self.adaptation_log[-100:],  # Keep last 100 adaptations
            'saved_at': datetime.now().isoformat(),
        }
        try:
            with open(self.memory_file, 'w') as f:
                json.dump(data, f, indent=2, default=str)
        except Exception:
            pass  # Don't crash on save failure

    def record_trade(self, trade_record):
        """
        Record a completed trade and update all statistics.

        trade_record dict must have:
        - strategy: str (e.g., 'TL BREAK', 'ZONE PULL', 'MOM ENTRY', 'IRON CONDOR')
        - direction: str ('LONG' or 'SHORT')
        - outcome: str ('WIN', 'LOSS', 'BE')
        - pnl_pct: float
        - rr_achieved: float (reward:risk ratio)
        - entry_price: float
        - exit_price: float
        - sl_price: float
        - tp_price: float
        - market_condition: dict {trend, vix_level, regime}
        - time_bucket: str (e.g., '0930', '1400')
        - bars_held: int
        - score: float
        - confluence: int
        - mistake: str (auto-detected or '')
        - learning: str (auto-generated)
        """
        # Add metadata
        trade_record['trade_id'] = len(self.trades) + 1
        trade_record['timestamp'] = datetime.now().isoformat()
        self.trades.append(trade_record)

        strategy = trade_record.get('strategy', 'UNKNOWN')
        outcome = trade_record.get('outcome', 'LOSS')
        pnl = trade_record.get('pnl_pct', 0)
        rr = trade_record.get('rr_achieved', 0)
        direction = trade_record.get('direction', 'LONG')

        # ── Update strategy stats ────────────────────────────────
        if strategy not in self.strategy_stats:
            self.strategy_stats[strategy] = {
                'wins': 0, 'losses': 0, 'be': 0, 'total': 0,
                'total_pnl': 0, 'avg_rr': 0, 'rr_sum': 0,
                'best_pnl': 0, 'worst_pnl': 0,
                'long_wins': 0, 'long_total': 0,
                'short_wins': 0, 'short_total': 0,
                'avg_bars': 0, 'bars_sum': 0,
            }
        ss = self.strategy_stats[strategy]
        ss['total'] += 1
        ss['total_pnl'] += pnl
        ss['rr_sum'] += rr
        ss['avg_rr'] = ss['rr_sum'] / ss['total']
        ss['bars_sum'] += trade_record.get('bars_held', 0)
        ss['avg_bars'] = ss['bars_sum'] / ss['total']
        ss['best_pnl'] = max(ss['best_pnl'], pnl)
        ss['worst_pnl'] = min(ss['worst_pnl'], pnl)

        if outcome == 'WIN':
            ss['wins'] += 1
        elif outcome == 'LOSS':
            ss['losses'] += 1
        else:
            ss['be'] += 1

        if direction == 'LONG':
            ss['long_total'] += 1
            if outcome == 'WIN':
                ss['long_wins'] += 1
        else:
            ss['short_total'] += 1
            if outcome == 'WIN':
                ss['short_wins'] += 1

        # ── Update consecutive loss tracker ──────────────────────
        if strategy not in self.consecutive_tracker:
            self.consecutive_tracker[strategy] = 0
        if outcome == 'LOSS':
            self.consecutive_tracker[strategy] += 1
        else:
            self.consecutive_tracker[strategy] = 0

        # ── Update condition stats ───────────────────────────────
        mc = trade_record.get('market_condition', {})
        condition_key = f"{mc.get('trend', 'UNKNOWN')}_{mc.get('vix_level', 'NORMAL')}_{mc.get('regime', 'UNKNOWN')}"
        if condition_key not in self.condition_stats:
            self.condition_stats[condition_key] = {
                'wins': 0, 'losses': 0, 'be': 0, 'total': 0,
                'total_pnl': 0, 'strategies': {},
            }
        cs = self.condition_stats[condition_key]
        cs['total'] += 1
        cs['total_pnl'] += pnl
        if outcome == 'WIN':
            cs['wins'] += 1
        elif outcome == 'LOSS':
            cs['losses'] += 1
        else:
            cs['be'] += 1

        # Track per-strategy within condition
        if strategy not in cs['strategies']:
            cs['strategies'][strategy] = {'wins': 0, 'losses': 0, 'total': 0}
        cs['strategies'][strategy]['total'] += 1
        if outcome == 'WIN':
            cs['strategies'][strategy]['wins'] += 1
        elif outcome == 'LOSS':
            cs['strategies'][strategy]['losses'] += 1

        # ── Update time stats ────────────────────────────────────
        time_bucket = trade_record.get('time_bucket', '0000')
        if time_bucket not in self.time_stats:
            self.time_stats[time_bucket] = {
                'wins': 0, 'losses': 0, 'total': 0, 'total_pnl': 0,
            }
        ts = self.time_stats[time_bucket]
        ts['total'] += 1
        ts['total_pnl'] += pnl
        if outcome == 'WIN':
            ts['wins'] += 1
        elif outcome == 'LOSS':
            ts['losses'] += 1

        # ── Update daily stats ───────────────────────────────────
        today = trade_record.get('date', str(date.today()))
        if today not in self.daily_stats:
            self.daily_stats[today] = {'trades': 0, 'wins': 0, 'losses': 0, 'pnl': 0}
        ds = self.daily_stats[today]
        ds['trades'] += 1
        ds['pnl'] += pnl
        if outcome == 'WIN':
            ds['wins'] += 1
        elif outcome == 'LOSS':
            ds['losses'] += 1

        self.save()

    def get_strategy_win_rate(self, strategy):
        """Get win rate for a strategy. Returns 50.0 if no data."""
        ss = self.strategy_stats.get(strategy, {})
        total = ss.get('total', 0)
        if total < 3:
            return 50.0  # Not enough data — neutral
        wins = ss.get('wins', 0)
        return round(wins / total * 100, 1)

    def get_strategy_consecutive_losses(self, strategy):
        """Get current consecutive loss count for strategy."""
        return self.consecutive_tracker.get(strategy, 0)

    def get_condition_win_rate(self, condition_key):
        """Get win rate for a market condition. Returns 50.0 if no data."""
        cs = self.condition_stats.get(condition_key, {})
        total = cs.get('total', 0)
        if total < 3:
            return 50.0
        wins = cs.get('wins', 0)
        return round(wins / total * 100, 1)

    def get_best_strategy_for_condition(self, condition_key):
        """Find the strategy with best win rate for this market condition."""
        cs = self.condition_stats.get(condition_key, {})
        strategies = cs.get('strategies', {})
        best = None
        best_wr = 0
        for strat, stats in strategies.items():
            if stats['total'] >= 3:
                wr = stats['wins'] / stats['total'] * 100
                if wr > best_wr:
                    best_wr = wr
                    best = strat
        return best, best_wr

    def get_time_win_rate(self, time_bucket):
        """Get win rate for a time bucket."""
        ts = self.time_stats.get(time_bucket, {})
        total = ts.get('total', 0)
        if total < 3:
            return 50.0
        return round(ts.get('wins', 0) / total * 100, 1)

    def get_overall_stats(self):
        """Get overall performance summary."""
        total = len(self.trades)
        if total == 0:
            return {'total': 0, 'win_rate': 0, 'avg_pnl': 0, 'total_pnl': 0}
        wins = sum(1 for t in self.trades if t.get('outcome') == 'WIN')
        total_pnl = sum(t.get('pnl_pct', 0) for t in self.trades)
        return {
            'total': total,
            'win_rate': round(wins / total * 100, 1),
            'avg_pnl': round(total_pnl / total, 3),
            'total_pnl': round(total_pnl, 3),
        }

    def reset(self):
        """Reset all memory (for backtesting)."""
        self.trades = []
        self.strategy_stats = {}
        self.condition_stats = {}
        self.time_stats = {}
        self.consecutive_tracker = {}
        self.daily_stats = {}
        self.adaptation_log = []


# ============================================================================
# LEARNING ENGINE — Pattern detection + Rule adaptation
# ============================================================================

class LearningEngine:
    """
    Analyzes trade history to detect patterns and adapt strategy rules.

    Core learning loop (from skill):
    After each trade → update stats → detect patterns → adapt rules

    Pattern detection:
    - Best strategy per market condition
    - Best time of day for trading
    - VIX impact on outcomes
    - Direction bias (LONG vs SHORT performance)

    Adaptation rules:
    - Prefer strategies with >60% win rate
    - Avoid strategies with 3 consecutive losses
    - Increase confidence for proven setups
    - Block strategies that consistently fail in specific conditions
    """

    def __init__(self, memory: TradeMemory):
        self.memory = memory
        self.adapted_rules = {
            'blocked_strategies': [],       # Strategies currently blocked
            'boosted_strategies': [],       # Strategies with bonus confidence
            'blocked_conditions': [],       # Market conditions to avoid
            'blocked_times': [],            # Time buckets to avoid
            'preferred_direction': None,    # If one direction dominates
            'min_win_rate': 45.0,          # V9.2: 45% until enough data, then v4 says 55%
            'min_confidence': 72,           # V9.3: skill mandates 72/100 — scoring recalibrated so good signals reach this
            'max_consecutive_losses': 3,    # From skill: avoid after 3 consecutive losses
            'min_rr': 1.5,                 # Min reward:risk (skill says 1:2, we use 1:1.5 for options)
        }
        self._load_rules()

    def _load_rules(self):
        """Load adapted rules from memory's adaptation log."""
        if self.memory.adaptation_log:
            latest = self.memory.adaptation_log[-1]
            if 'rules' in latest:
                self.adapted_rules.update(latest['rules'])

    def learn_from_trade(self, trade_record):
        """
        Called after every trade. Analyzes the trade and updates rules.
        Returns: dict with {mistake, learning, rule_changes}
        """
        strategy = trade_record.get('strategy', 'UNKNOWN')
        outcome = trade_record.get('outcome', 'LOSS')
        rr = trade_record.get('rr_achieved', 0)
        pnl = trade_record.get('pnl_pct', 0)
        bars_held = trade_record.get('bars_held', 0)
        score = trade_record.get('score', 0)
        confluence = trade_record.get('confluence', 0)

        # ── Mistake Detection ────────────────────────────────────
        mistake = ''
        if outcome == 'LOSS':
            if score < 55:
                mistake = 'Low score entry (score < 55)'
            elif confluence < 6:
                mistake = 'Weak confluence (conf < 6)'
            elif bars_held <= 2:
                mistake = 'Stopped out too fast — SL too tight or bad timing'
            elif rr < -2:
                mistake = 'Large loss — risk too high or no SL adjustment'
            elif trade_record.get('market_condition', {}).get('regime') in ('VOLATILE', 'PRE_EXPIRY'):
                mistake = f"Traded in unfavorable regime ({trade_record['market_condition']['regime']})"

            # Check if this strategy is historically bad in this condition
            mc = trade_record.get('market_condition', {})
            cond_key = f"{mc.get('trend', 'UNKNOWN')}_{mc.get('vix_level', 'NORMAL')}_{mc.get('regime', 'UNKNOWN')}"
            cond_wr = self.memory.get_condition_win_rate(cond_key)
            if cond_wr < 40 and self.memory.condition_stats.get(cond_key, {}).get('total', 0) >= 5:
                mistake = f"Traded in losing condition ({cond_key}, WR={cond_wr}%)"

        # ── Learning Generation ──────────────────────────────────
        learning = ''
        rule_changes = []

        # Check strategy win rate
        strat_wr = self.memory.get_strategy_win_rate(strategy)
        strat_total = self.memory.strategy_stats.get(strategy, {}).get('total', 0)

        # V9.2 (from v4): Block at <45% over 8+ trades, elevate at >=65% over 10+
        if strat_total >= 8 and strat_wr < 45:
            learning = f"Strategy {strategy} has {strat_wr}% WR over {strat_total} trades — BLOCKING (v4: <45% over 8+)"
            if strategy not in self.adapted_rules['blocked_strategies']:
                self.adapted_rules['blocked_strategies'].append(strategy)
                rule_changes.append(f"BLOCKED {strategy} (WR={strat_wr}% over {strat_total} trades)")
        elif strat_total >= 10 and strat_wr >= 65:
            learning = f"Strategy {strategy} has {strat_wr}% WR over {strat_total} trades — PREFERRED (v4: >=65% over 10+)"
            if strategy not in self.adapted_rules['boosted_strategies']:
                self.adapted_rules['boosted_strategies'].append(strategy)
                rule_changes.append(f"ELEVATED {strategy} to PREFERRED (WR={strat_wr}% over {strat_total} trades)")

        # Consecutive loss check
        consec = self.memory.get_strategy_consecutive_losses(strategy)
        if consec >= self.adapted_rules['max_consecutive_losses']:
            if strategy not in self.adapted_rules['blocked_strategies']:
                self.adapted_rules['blocked_strategies'].append(strategy)
                rule_changes.append(f"BLOCKED {strategy} ({consec} consecutive losses)")
                learning += f" | {consec} consecutive losses — blocking temporarily"

        # V9.2: Un-block strategies that recovered (v4: WR above 50% with 5+ trades since block)
        for strat in list(self.adapted_rules['blocked_strategies']):
            s_consec = self.memory.get_strategy_consecutive_losses(strat)
            s_wr = self.memory.get_strategy_win_rate(strat)
            s_total = self.memory.strategy_stats.get(strat, {}).get('total', 0)
            if s_consec == 0 and s_wr >= 50 and s_total >= 5:
                self.adapted_rules['blocked_strategies'].remove(strat)
                rule_changes.append(f"UNBLOCKED {strat} (recovered, WR={s_wr}% over {s_total})")

        # Time bucket analysis
        time_bucket = trade_record.get('time_bucket', '0000')
        time_wr = self.memory.get_time_win_rate(time_bucket)
        time_total = self.memory.time_stats.get(time_bucket, {}).get('total', 0)
        if time_total >= 5 and time_wr < 35:
            if time_bucket not in self.adapted_rules['blocked_times']:
                self.adapted_rules['blocked_times'].append(time_bucket)
                rule_changes.append(f"BLOCKED time {time_bucket} (WR={time_wr}%)")

        # Direction bias detection
        long_wins = sum(s.get('long_wins', 0) for s in self.memory.strategy_stats.values())
        long_total = sum(s.get('long_total', 0) for s in self.memory.strategy_stats.values())
        short_wins = sum(s.get('short_wins', 0) for s in self.memory.strategy_stats.values())
        short_total = sum(s.get('short_total', 0) for s in self.memory.strategy_stats.values())
        if long_total >= 10 and short_total >= 10:
            long_wr = long_wins / long_total * 100
            short_wr = short_wins / short_total * 100
            if long_wr > short_wr + 20:
                self.adapted_rules['preferred_direction'] = 'LONG'
            elif short_wr > long_wr + 20:
                self.adapted_rules['preferred_direction'] = 'SHORT'
            else:
                self.adapted_rules['preferred_direction'] = None

        # Log adaptation
        if rule_changes:
            self.memory.adaptation_log.append({
                'timestamp': datetime.now().isoformat(),
                'trade_id': trade_record.get('trade_id'),
                'changes': rule_changes,
                'rules': dict(self.adapted_rules),
            })

        if not learning:
            learning = f"Strategy {strategy} WR={strat_wr}% ({strat_total} trades)"

        return {
            'mistake': mistake,
            'learning': learning,
            'rule_changes': rule_changes,
        }

    def get_adapted_rules(self):
        """Get current set of adapted rules."""
        return dict(self.adapted_rules)


# ============================================================================
# ADAPTIVE DECISION ENGINE — Confidence scoring + strategy gating
# ============================================================================

class AdaptiveDecisionEngine:
    """
    The brain that decides whether to take a trade.

    From the skill:
    V9.2 (from v4 skill): Weighted confidence scoring with 8 factors, max 100.
    Before taking trade:
    - Check strategy win rate (must be >= 45%, rising to 55% with data)
    - Match current market condition and regime
    - Calculate weighted confidence (must be >= 60)

    Constraints:
    - No trade if confidence < 60 (v4 says 72, adjusted for our scoring range)
    - Avoid repeating losing setups
    - Only one trade at a time
    """

    def __init__(self, memory: TradeMemory, learning: LearningEngine):
        self.memory = memory
        self.learning = learning

    def evaluate_signal(self, signal, market_condition, current_time_bucket):
        """
        Evaluate a trading signal through the self-learning filter.

        Args:
            signal: dict with {type, direction, score, conf, entry, sl, tp1, ...}
            market_condition: dict with {trend, vix_level, regime}
            current_time_bucket: str like '0930'

        Returns: dict with {
            approved: bool,
            confidence: float (0-100),
            reason: str,
            strategy_wr: float,
            condition_wr: float,
            adjustments: dict (any SL/TP/size adjustments),
        }
        """
        if signal is None:
            return {'approved': False, 'confidence': 0, 'reason': 'No signal'}

        rules = self.learning.get_adapted_rules()
        strategy = signal.get('type', 'UNKNOWN')
        direction = 'LONG' if signal.get('direction', 1) == 1 else 'SHORT'
        score = signal.get('score', 0)
        conf = signal.get('conf', 0)

        # ── Check 1: Is strategy blocked? ────────────────────────
        if strategy in rules.get('blocked_strategies', []):
            return {
                'approved': False, 'confidence': 0,
                'reason': f'Strategy {strategy} is BLOCKED by learning engine',
                'strategy_wr': self.memory.get_strategy_win_rate(strategy),
            }

        # ── Check 2: Strategy win rate ───────────────────────────
        strat_wr = self.memory.get_strategy_win_rate(strategy)
        strat_total = self.memory.strategy_stats.get(strategy, {}).get('total', 0)
        # Only enforce if we have enough data (>= 5 trades)
        if strat_total >= 5 and strat_wr < rules['min_win_rate']:
            return {
                'approved': False, 'confidence': 0,
                'reason': f'{strategy} WR={strat_wr}% < {rules["min_win_rate"]}% minimum',
                'strategy_wr': strat_wr,
            }

        # ── Check 3: Consecutive losses ──────────────────────────
        consec = self.memory.get_strategy_consecutive_losses(strategy)
        if consec >= rules['max_consecutive_losses']:
            return {
                'approved': False, 'confidence': 0,
                'reason': f'{strategy} has {consec} consecutive losses — paused',
                'strategy_wr': strat_wr,
            }

        # ── Check 4: Time bucket ─────────────────────────────────
        if current_time_bucket in rules.get('blocked_times', []):
            return {
                'approved': False, 'confidence': 0,
                'reason': f'Time {current_time_bucket} is BLOCKED (poor historical WR)',
            }

        # ── Check 5: Direction preference ────────────────────────
        pref_dir = rules.get('preferred_direction')
        direction_penalty = 0
        if pref_dir and pref_dir != direction:
            direction_penalty = 10  # Reduce confidence for non-preferred direction

        # ── Check 6: Market condition ────────────────────────────
        cond_key = f"{market_condition.get('trend', 'UNKNOWN')}_{market_condition.get('vix_level', 'NORMAL')}_{market_condition.get('regime', 'UNKNOWN')}"
        cond_wr = self.memory.get_condition_win_rate(cond_key)
        cond_total = self.memory.condition_stats.get(cond_key, {}).get('total', 0)

        # Check if condition is blocked
        if cond_key in rules.get('blocked_conditions', []):
            return {
                'approved': False, 'confidence': 0,
                'reason': f'Market condition {cond_key} is BLOCKED',
                'condition_wr': cond_wr,
            }

        # ── V9.2: Weighted Confidence Scoring (from v4 skill) ────
        # 8 factors, max 100 points. Based on v4 "Confidence Scoring System"
        #
        # | Factor           | Max | Source in our system                    |
        # |------------------|-----|-----------------------------------------|
        # | Regime Match     | 20  | signal score maps to regime alignment   |
        # | Trend Alignment  | 15  | confluence count (all TFs aligned)      |
        # | OI Confirmation  | 15  | OI direction score from signal          |
        # | IV Suitability   | 15  | iv_pct from market condition            |
        # | Price Action     | 10  | signal score quality component          |
        # | Session Phase    | 10  | time bucket (prime hours vs midday)     |
        # | Strategy WR      | 10  | from trade memory                       |
        # | Risk:Reward      | 5   | from signal RR ratio if available       |

        # Factor 1: Regime Match (max 20) — does signal type suit the regime?
        regime = market_condition.get('regime', 'UNKNOWN')
        regime_match_map = {
            # Strategy → best regimes
            'TL BREAK': ['TRENDING', 'BREAKOUT'],
            'ZONE PULL': ['RANGING', 'TRENDING'],
            'MOM ENTRY': ['TRENDING', 'BREAKOUT'],
            'EMA BOUNCE': ['TRENDING'],
            'RETEST': ['TRENDING', 'BREAKOUT'],
        }
        best_regimes = regime_match_map.get(strategy, ['TRENDING'])
        if regime in best_regimes:
            regime_pts = 20  # Perfect fit
        elif regime in ('TRENDING', 'RANGING'):
            regime_pts = 10  # Partial fit
        else:
            regime_pts = 0   # Mismatch (VOLATILE, PRE_EXPIRY for buys)

        # Factor 2: Trend Alignment (max 15) — confluence count proxy
        if conf >= 8:
            trend_pts = 15   # All indicators aligned
        elif conf >= 6:
            trend_pts = 10
        elif conf >= 4:
            trend_pts = 10   # V9.3: was 7 — decent trend still deserves solid score
        elif conf >= 3:
            trend_pts = 7    # Mixed but leaning
        else:
            trend_pts = 0    # Conflicting

        # Factor 3: OI Confirmation (max 15)
        oi_score = signal.get('oi_score', 0)
        if oi_score >= 3:
            oi_pts = 15      # Strong OI support
        elif oi_score >= 1:
            oi_pts = 12      # V9.3: was 10 — mild OI support is still positive
        elif oi_score == 0:
            oi_pts = 8       # V9.3: was 7 — neutral OI is fine, not bearish
        else:
            oi_pts = 0       # OI against trade

        # Factor 4: IV Suitability (max 15)
        iv_pct = market_condition.get('iv_pct', 50)
        # For option buying (debit): low IV is good. For selling (credit): high IV is good
        is_buy = strategy in ('TL BREAK', 'ZONE PULL', 'MOM ENTRY', 'EMA BOUNCE', 'RETEST')
        if is_buy:
            if iv_pct < 40:
                iv_pts = 15  # Low IV — cheap premiums
            elif iv_pct < 60:
                iv_pts = 12  # V9.3: was 10 — moderate IV is acceptable
            elif iv_pct < 80:
                iv_pts = 7   # V9.3: was 5 — higher IV needs caution but tradeable
            else:
                iv_pts = 0   # Very high IV — IV crush risk
        else:
            # Credit/selling strategies: high IV is better
            if iv_pct > 65:
                iv_pts = 15
            elif iv_pct > 50:
                iv_pts = 12
            else:
                iv_pts = 7

        # Factor 5: Price Action Signal (max 10)
        if score >= 60:
            pa_pts = 10      # V9.3: was 65 — clear pattern + volume
        elif score >= 45:
            pa_pts = 7       # V9.3: was 50
        elif score >= 30:
            pa_pts = 5       # V9.3: was 35 — pattern forming
        else:
            pa_pts = 2       # V9.3: was 0 — weak but not zero (some signal exists)

        # Factor 6: Session Phase Fit (max 10)
        try:
            t_int = int(current_time_bucket)
        except (ValueError, TypeError):
            t_int = 1200
        if 930 <= t_int <= 1130 or 1330 <= t_int <= 1515:
            session_pts = 10  # V9.3: Discovery (9:30-11:30) / Power Hour
        elif 1130 < t_int < 1330:
            session_pts = 7   # V9.3: was 5 — midday is lower but still tradeable
        elif 915 <= t_int < 930:
            session_pts = 0   # Opening first 15 min — skill says NO TRADE
        else:
            session_pts = 8   # V9.3: was 7 — other session times are fine

        # Factor 7: Strategy Win Rate (max 10)
        if strat_total >= 5:
            if strat_wr >= 65:
                wr_pts = 10
            elif strat_wr >= 55:
                wr_pts = 7
            elif strat_wr >= 45:
                wr_pts = 5   # V9.3: was 3 — 45%+ is still above random
            else:
                wr_pts = 0
        else:
            wr_pts = 7  # V9.3: was 5 — new strategy gets benefit of doubt

        # Factor 8: Risk:Reward (max 5)
        rr = signal.get('rr', 2.0)  # V9.3: default 2.0 (our TP1 is 2R now)
        if rr >= 3.0:
            rr_pts = 5
        elif rr >= 2.0:
            rr_pts = 4   # V9.3: was 3 — 2R is our standard, should score well
        elif rr >= 1.5:
            rr_pts = 2
        else:
            rr_pts = 0

        base_confidence = regime_pts + trend_pts + oi_pts + iv_pts + pa_pts + session_pts + wr_pts + rr_pts

        # ── V9.2: Confidence Modifiers (from v4 skill) ────────
        adjustments = 0

        # -10 if 3 consecutive losses in current regime
        if consec >= 3:
            adjustments -= 10

        # -10 if VIX > 20 (high uncertainty)
        vix_level = market_condition.get('vix_level', 'NORMAL')
        if vix_level in ('HIGH', 'SPIKE'):
            adjustments -= 10

        # +5 if setup matches historically winning condition
        if cond_total >= 5 and cond_wr >= 65:
            adjustments += 5

        # Condition penalty for poor conditions
        if cond_total >= 5 and cond_wr < 40:
            adjustments -= 10

        # Boosted strategy bonus
        if strategy in rules.get('boosted_strategies', []):
            adjustments += 5

        # Direction penalty
        adjustments -= direction_penalty

        # Today's loss check — v4: after 3 losses, mandatory cooldown
        today_str = str(date.today())
        today_stats = self.memory.daily_stats.get(today_str, {})
        if today_stats.get('losses', 0) >= 3:
            adjustments -= 30  # Effectively blocks trading (v4: mandatory cooldown after 3)

        # Final confidence
        confidence = max(0, min(100, base_confidence + adjustments))

        # ── Final gate: confidence must be >= min_confidence (V9.1: 55) ────
        if confidence < rules['min_confidence']:
            return {
                'approved': False,
                'confidence': confidence,
                'reason': f'Confidence {confidence:.0f} < {rules["min_confidence"]} minimum '
                          f'(base={base_confidence:.0f}, adj={adjustments:+.0f})',
                'strategy_wr': strat_wr,
                'condition_wr': cond_wr,
            }

        # ── APPROVED — Calculate any adjustments ─────────────────
        size_scale = 1.0
        if confidence >= 90:
            size_scale = 1.0   # Full size for very high confidence
        elif confidence >= 80:
            size_scale = 0.75  # 75% for good confidence
        else:
            size_scale = 0.5   # 50% for marginal confidence

        # Tighter SL for strategies with high WR (they're precise)
        sl_adjustment = 1.0
        if strat_wr >= 70 and strat_total >= 10:
            sl_adjustment = 0.85  # 15% tighter SL (proven precision)

        return {
            'approved': True,
            'confidence': round(confidence, 1),
            'reason': f'APPROVED: conf={confidence:.0f}, {strategy} WR={strat_wr}%, '
                      f'condition WR={cond_wr}%, regime={regime}',
            'strategy_wr': strat_wr,
            'condition_wr': cond_wr,
            'size_scale': size_scale,
            'sl_adjustment': sl_adjustment,
        }


# ============================================================================
# MARKET CONDITION CLASSIFIER — Classify current market state
# ============================================================================

def classify_market_condition(row, regime='UNKNOWN', vix=None):
    """
    Classify current market condition for the learning engine.

    Returns: dict with {trend, vix_level, regime}
    """
    # Trend classification from indicators
    trend = 'SIDEWAYS'
    try:
        adx = float(row.get('adx', 0)) if not (isinstance(row.get('adx'), float) and math.isnan(row.get('adx', 0))) else 0
        st_bull = bool(row.get('st_bull', False))
        st_bear = bool(row.get('st_bear', False))
        ema9 = float(row.get('ema9', 0))
        ema21 = float(row.get('ema21', 0))

        if adx > 25:
            if st_bull and ema9 > ema21:
                trend = 'BULLISH'
            elif st_bear and ema9 < ema21:
                trend = 'BEARISH'
            else:
                trend = 'MIXED_TREND'
        elif adx < 18:
            trend = 'SIDEWAYS'
        else:
            trend = 'WEAK_TREND'
    except (ValueError, TypeError):
        trend = 'UNKNOWN'

    # VIX level classification
    vix_level = 'NORMAL'
    if vix is not None:
        try:
            vix_val = float(vix)
            if vix_val > 20:
                vix_level = 'HIGH'
            elif vix_val > 15:
                vix_level = 'ELEVATED'
            elif vix_val < 12:
                vix_level = 'LOW'
        except (ValueError, TypeError):
            pass
    else:
        # Proxy from ATR ratio
        try:
            atr14 = float(row.get('atr14', 0))
            atr50 = float(row.get('atr50', 1))
            if atr50 > 0:
                atr_ratio = atr14 / atr50
                if atr_ratio > 1.5:
                    vix_level = 'HIGH'
                elif atr_ratio > 1.1:
                    vix_level = 'ELEVATED'
                elif atr_ratio < 0.8:
                    vix_level = 'LOW'
        except (ValueError, TypeError, ZeroDivisionError):
            pass

    return {
        'trend': trend,
        'vix_level': vix_level,
        'regime': regime,
    }


def detect_trade_mistake(trade_record, memory):
    """
    V9.2: Auto-detect trading mistakes using v4 Mistake Registry types.
    Tags: Entered Opening Phase | Ignored VIX spike | Oversized | Chased entry |
          Moved SL | No exit plan | Wrong regime classification | IV mismatch |
          Quick stop-out | Low score entry | Poor condition | Failing strategy | Excessive loss
    """
    mistakes = []
    outcome = trade_record.get('outcome', '')
    strategy = trade_record.get('strategy', '')
    bars = trade_record.get('bars_held', 0)
    rr = trade_record.get('rr_achieved', 0)
    score = trade_record.get('score', 0)
    conf = trade_record.get('confluence', 0)
    mc = trade_record.get('market_condition', {})
    time_bucket = trade_record.get('time_bucket', '')

    if outcome == 'LOSS':
        # [Entered Opening Phase] — v4: no entries first 15 min
        try:
            tb = int(time_bucket) if time_bucket else 0
            if 915 <= tb < 930:
                mistakes.append('[Opening Phase] Entered during first 15 min — structure not formed')
        except (ValueError, TypeError):
            pass

        # [Ignored VIX spike] — v4: -10 confidence if VIX > 20
        vix_level = mc.get('vix_level', '')
        if vix_level in ('HIGH', 'SPIKE'):
            mistakes.append(f'[VIX Spike] Traded during high VIX ({vix_level}) — should have waited')

        # [Quick stop-out / Chased entry]
        if bars <= 2:
            mistakes.append('[Chased Entry] Stopped out in 1-2 bars — entry timing or chasing')

        # [Low score entry]
        if score < 40:
            mistakes.append(f'[Low Score] Entered with score {score} (below 40 minimum)')

        # [Wrong regime classification] — check if regime suited the strategy
        regime = mc.get('regime', '')
        regime_match_map = {
            'TL BREAK': ['TRENDING', 'BREAKOUT'],
            'ZONE PULL': ['RANGING', 'TRENDING'],
            'MOM ENTRY': ['TRENDING', 'BREAKOUT'],
            'EMA BOUNCE': ['TRENDING'],
            'RETEST': ['TRENDING', 'BREAKOUT'],
        }
        best_regimes = regime_match_map.get(strategy, ['TRENDING'])
        if regime and regime not in best_regimes:
            mistakes.append(f'[Wrong Regime] {strategy} in {regime} — should be in {"/".join(best_regimes)}')

        # [IV mismatch] — buying when IV is high
        iv_pct = mc.get('iv_pct', 50)
        is_buy = strategy in ('TL BREAK', 'ZONE PULL', 'MOM ENTRY', 'EMA BOUNCE', 'RETEST')
        if is_buy and iv_pct > 80:
            mistakes.append(f'[IV Mismatch] Bought options with IV at {iv_pct}th percentile — IV crush risk')

        # [Poor condition] — trading in known bad condition
        cond_key = f"{mc.get('trend', '')}_{mc.get('vix_level', '')}_{regime}"
        cond_wr = memory.get_condition_win_rate(cond_key)
        cond_total = memory.condition_stats.get(cond_key, {}).get('total', 0)
        if cond_total >= 5 and cond_wr < 40:
            mistakes.append(f'[Poor Condition] {cond_key} has {cond_wr:.0f}% WR over {cond_total} trades')

        # [Failing strategy]
        strat_wr = memory.get_strategy_win_rate(strategy)
        if memory.strategy_stats.get(strategy, {}).get('total', 0) >= 5 and strat_wr < 45:
            mistakes.append(f'[Failing Strategy] {strategy} WR={strat_wr:.0f}% — should be blocked')

        # [Excessive loss / Oversized]
        if rr < -2:
            mistakes.append(f'[Oversized] Excessive loss RR={rr:.1f} — risk management breach')

    elif outcome == 'WIN':
        # Could have held longer
        if rr < 0.5:
            mistakes.append(f'Tiny win (RR={rr:.2f}) — consider wider targets')

    return '; '.join(mistakes) if mistakes else ''


# ============================================================================
# HELPER: Create standard trade record from backtest/live trade data
# ============================================================================

def build_trade_record(entry_price, exit_price, sl_price, tp_price, direction,
                       strategy, outcome, pnl_pct, bars_held, score, confluence,
                       market_condition, time_bucket, exit_reason=''):
    """Build a standardized trade record dict for the learning engine."""
    risk = abs(entry_price - sl_price) if sl_price else 1
    if risk == 0:
        risk = 1
    if direction == 'LONG' or direction == 1:
        reward = exit_price - entry_price
        direction_str = 'LONG'
    else:
        reward = entry_price - exit_price
        direction_str = 'SHORT'
    rr_achieved = reward / risk

    return {
        'strategy': strategy,
        'direction': direction_str,
        'outcome': outcome,
        'pnl_pct': round(pnl_pct, 4),
        'rr_achieved': round(rr_achieved, 2),
        'entry_price': round(entry_price, 2),
        'exit_price': round(exit_price, 2),
        'sl_price': round(sl_price, 2),
        'tp_price': round(tp_price, 2) if tp_price else 0,
        'market_condition': market_condition,
        'time_bucket': str(time_bucket),
        'bars_held': bars_held,
        'score': score,
        'confluence': confluence,
        'exit_reason': exit_reason,
        'date': str(date.today()),
        'mistake': '',
        'learning': '',
    }
