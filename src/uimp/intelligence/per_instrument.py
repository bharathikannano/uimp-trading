"""Per-Instrument Tuner — maintains adaptive params per instrument based on history."""

from typing import Dict
from collections import defaultdict


class PerInstrumentTuner:
    """Tracks and tunes parameters per instrument based on trade history."""

    # Per-instrument starting overrides (from APEX v5.0)
    INSTRUMENT_DEFAULTS = {
        'NIFTY': {
            'sl_atr_mult': 2.0,
            'min_score': 50,
            'precision_min_score': 50,
        },
        'BANKNIFTY': {
            'sl_atr_mult': 2.2,
            'min_score': 55,
            'precision_min_score': 55,
        },
        'FINNIFTY': {
            'sl_atr_mult': 1.8,
            'min_score': 50,
            'precision_min_score': 50,
        },
        'MIDCPNIFTY': {
            'sl_atr_mult': 1.5,
            'min_score': 55,
            'precision_min_score': 55,
        },
        'SENSEX': {
            'sl_atr_mult': 2.0,
            'min_score': 50,
            'precision_min_score': 50,
        },
        'CRUDEOIL': {
            'sl_atr_mult': 2.5,
            'min_score': 55,
            'precision_min_score': 55,
        },
    }

    def __init__(self):
        self.instrument_stats: Dict[str, dict] = defaultdict(
            lambda: {'trades': 0, 'wins': 0, 'losses': 0, 'total_pnl': 0.0}
        )
        self.instrument_params: Dict[str, dict] = {}
        # Initialize with defaults
        for inst, defaults in self.INSTRUMENT_DEFAULTS.items():
            self.instrument_params[inst] = dict(defaults)

    def record_trade(self, instrument: str, outcome: str, pnl: float):
        """Record a trade for an instrument."""
        stats = self.instrument_stats[instrument]
        stats['trades'] += 1
        stats['total_pnl'] += pnl
        if outcome == 'WIN':
            stats['wins'] += 1
        elif outcome == 'LOSS':
            stats['losses'] += 1

    def get_params_for(self, instrument: str, base_params: dict) -> dict:
        """Get tuned params for an instrument, fallback to base."""
        merged = dict(base_params)
        if instrument in self.instrument_params:
            merged.update(self.instrument_params[instrument])
        return merged

    def auto_tune(self, instrument: str, min_trades: int = 20) -> dict:
        """Auto-tune params for an instrument based on its history."""
        stats = self.instrument_stats.get(instrument, {})
        if stats.get('trades', 0) < min_trades:
            return {
                'tuned': False,
                'reason': f'Need {min_trades}+ trades, have {stats.get("trades", 0)}',
            }

        wr = stats['wins'] / stats['trades'] * 100
        avg_pnl = stats['total_pnl'] / stats['trades']

        params = self.instrument_params.setdefault(instrument, {})
        changes = []

        # If WR < 50%, raise score thresholds
        if wr < 50:
            old = params.get('min_score', 50)
            params['min_score'] = min(80, old + 5)
            params['precision_min_score'] = min(80, old + 5)
            changes.append(f"Raised min_score: {old} → {params['min_score']} (WR={wr:.0f}%)")

        # If avg_pnl negative, widen SL
        if avg_pnl < 0:
            old = params.get('sl_atr_mult', 2.0)
            params['sl_atr_mult'] = min(3.0, old + 0.2)
            changes.append(f"Widened sl_atr_mult: {old:.1f} → {params['sl_atr_mult']:.1f}")

        # If WR > 70% and avg_pnl > 0, can be slightly looser
        if wr > 70 and avg_pnl > 0:
            old = params.get('min_score', 50)
            if old > 40:
                params['min_score'] = max(40, old - 2)
                changes.append(
                    f"Lowered min_score: {old} → {params['min_score']} (high WR allows more setups)"
                )

        return {
            'tuned': len(changes) > 0,
            'changes': changes,
            'wr': wr,
            'avg_pnl': avg_pnl,
            'params': dict(params),
        }

    def get_summary(self) -> dict:
        result = {}
        for inst, stats in self.instrument_stats.items():
            total = stats['trades']
            wr = stats['wins'] / total * 100 if total > 0 else 0
            result[inst] = {
                'trades': total,
                'win_rate': wr,
                'avg_pnl': stats['total_pnl'] / total if total > 0 else 0,
                'params': self.instrument_params.get(inst, {}),
            }
        return result


__all__ = ['PerInstrumentTuner']
