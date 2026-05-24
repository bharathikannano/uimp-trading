"""Strategy Evolution — runs multiple parameter variants in parallel and keeps the best."""

import random
from datetime import datetime
from typing import Optional, List


class StrategyEvolution:
    """Runs N parameter variants concurrently, tracks performance, evolves the population.

    Each variant is a tweaked copy of base params. After N trades each:
    - Keep top 50% by quality score (avg PnL × win rate)
    - Replace bottom 50% with mutations of top performers
    - Continue indefinitely
    """

    DEFAULT_VARIANTS = [
        ('current', {}),  # baseline
        ('tighter', {'min_score': 60, 'min_confluence': 4, 'sl_atr_mult': 1.5}),
        ('looser', {'min_score': 40, 'min_confluence': 2, 'sl_atr_mult': 2.5}),
        ('momentum', {'precision_entry_types': ['MOM ENTRY', 'TL BREAK']}),
        ('zone', {'precision_entry_types': ['ZONE PULL', 'EMA BOUNCE']}),
    ]

    def __init__(self, base_params: dict, n_variants: int = 5):
        self.base_params = dict(base_params)
        self.n_variants = n_variants
        self.variants = self._initialize_variants()
        self.trades_per_variant = {v['name']: [] for v in self.variants}
        self.last_evolution: Optional[str] = None

    def _initialize_variants(self) -> List[dict]:
        """Create initial variant population."""
        variants = []
        for name, overrides in self.DEFAULT_VARIANTS[:self.n_variants]:
            params = dict(self.base_params)
            params.update(overrides)
            variants.append({
                'name': name,
                'params': params,
                'trades_count': 0,
                'wins': 0,
                'losses': 0,
                'total_pnl': 0.0,
                'created_at': datetime.now().isoformat(),
            })
        return variants

    def record_trade(self, variant_name: str, outcome: str, pnl: float):
        """Record a trade outcome for a specific variant."""
        for v in self.variants:
            if v['name'] == variant_name:
                v['trades_count'] += 1
                v['total_pnl'] += pnl
                if outcome == 'WIN':
                    v['wins'] += 1
                elif outcome == 'LOSS':
                    v['losses'] += 1
                self.trades_per_variant.setdefault(variant_name, []).append({
                    'outcome': outcome,
                    'pnl': pnl,
                    'timestamp': datetime.now().isoformat(),
                })
                return True
        return False

    def get_variant_performance(self, variant_name: str) -> dict:
        """Get performance metrics for a variant."""
        for v in self.variants:
            if v['name'] == variant_name:
                total = v['trades_count']
                wr = v['wins'] / total * 100 if total > 0 else 0
                return {
                    'name': v['name'],
                    'trades': total,
                    'wins': v['wins'],
                    'losses': v['losses'],
                    'win_rate': wr,
                    'total_pnl': v['total_pnl'],
                    'avg_pnl': v['total_pnl'] / total if total > 0 else 0,
                }
        return {}

    def get_best_variant(self) -> Optional[dict]:
        """Return the variant with best performance (avg PnL × WR)."""
        best = None
        best_score = -float('inf')
        for v in self.variants:
            if v['trades_count'] < 5:
                continue
            wr = v['wins'] / v['trades_count'] if v['trades_count'] > 0 else 0
            avg_pnl = v['total_pnl'] / v['trades_count'] if v['trades_count'] > 0 else 0
            score = avg_pnl * wr  # composite quality score
            if score > best_score:
                best_score = score
                best = v
        return best

    def evolve(self, min_trades_per_variant: int = 10) -> dict:
        """Replace bottom 50% with mutations of top performers."""
        # Need enough data
        eligible = [v for v in self.variants if v['trades_count'] >= min_trades_per_variant]
        if len(eligible) < 2:
            return {
                'evolved': False,
                'reason': f'Need at least 2 variants with {min_trades_per_variant}+ trades',
            }

        # Sort by quality
        def quality(v):
            wr = v['wins'] / v['trades_count'] if v['trades_count'] > 0 else 0
            return (v['total_pnl'] / max(1, v['trades_count'])) * wr

        eligible.sort(key=quality, reverse=True)

        # Top half stays, bottom half gets replaced with mutations of top
        n_keep = max(1, len(eligible) // 2)
        survivors = eligible[:n_keep]
        eliminated = eligible[n_keep:]

        # Generate mutations
        new_variants = []
        for v in survivors:
            new_variants.append(v)

        for i, _eliminated_var in enumerate(eliminated):
            parent = survivors[i % len(survivors)]
            mutation = self._mutate(parent['params'], generation=len(self.variants))
            new_variants.append({
                'name': f"evolved_{datetime.now().strftime('%H%M%S')}_{i}",
                'params': mutation,
                'trades_count': 0,
                'wins': 0,
                'losses': 0,
                'total_pnl': 0.0,
                'created_at': datetime.now().isoformat(),
                'parent': parent['name'],
            })

        self.variants = new_variants
        self.last_evolution = datetime.now().isoformat()

        return {
            'evolved': True,
            'survivors': [v['name'] for v in survivors],
            'eliminated': [v['name'] for v in eliminated],
            'new_count': len(new_variants),
        }

    def _mutate(self, parent_params: dict, generation: int) -> dict:
        """Create a mutated copy of params."""
        mutated = dict(parent_params)
        # Mutate 1-3 numeric parameters by ±10-20%
        mutable_keys = [
            k for k, v in mutated.items()
            if isinstance(v, (int, float)) and not isinstance(v, bool)
            and k in ('min_score', 'min_confluence', 'sl_atr_mult',
                      'tp1_mult', 'tp2_mult', 'min_adx', 'stale_bars',
                      'trail_atr_mult')
        ]
        if mutable_keys:
            n_mutations = random.randint(1, min(3, len(mutable_keys)))
            for key in random.sample(mutable_keys, n_mutations):
                old_val = mutated[key]
                mutation_factor = random.uniform(0.85, 1.15)
                new_val = old_val * mutation_factor
                if isinstance(old_val, int):
                    new_val = max(1, int(round(new_val)))
                mutated[key] = new_val
        return mutated

    def get_summary(self) -> dict:
        return {
            'n_variants': len(self.variants),
            'variants': [self.get_variant_performance(v['name']) for v in self.variants],
            'best_variant': self.get_best_variant(),
            'last_evolution': self.last_evolution,
        }


__all__ = ['StrategyEvolution']
