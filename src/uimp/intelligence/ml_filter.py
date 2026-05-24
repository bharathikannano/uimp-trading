"""ML Trade Filter — predicts win probability using a simple logistic regression model."""

import json
import math
import os
from typing import Optional, List, Dict
from datetime import datetime

from uimp.paths import LIVE_LOG_DIR
from uimp.common import atomic_write_json


class MLTradeFilter:
    """Logistic regression model that predicts win probability for a signal.

    Features used:
      - score (0-100)
      - confluence (0-10)
      - regime (one-hot)
      - time_bucket (one-hot of session phase)
      - vix
      - direction (LONG=1, SHORT=0)

    Trained from accumulated trade history. No external ML libraries required.
    """

    def __init__(self):
        self.weights: Dict[str, float] = {
            'score': 0.05,
            'confluence': 0.2,
            'regime_TRENDING': 0.5,
            'regime_BREAKOUT': 0.3,
            'regime_RANGING': -0.2,
            'regime_VOLATILE': -0.5,
            'phase_DISCOVERY': 0.3,
            'phase_POWER_HOUR': 0.4,
            'phase_CAUTION': -0.5,
            'vix': -0.05,
            'direction_long': 0.1,
        }
        self.bias = -1.5  # Negative bias — start conservative
        self.training_count = 0
        self.last_trained: Optional[str] = None
        self.model_file = os.path.join(str(LIVE_LOG_DIR), 'ml_model.json')
        self._load()

    def _load(self):
        """Load model from disk if available."""
        if os.path.exists(self.model_file):
            try:
                with open(self.model_file) as f:
                    data = json.load(f)
                self.weights = data.get('weights', self.weights)
                self.bias = data.get('bias', self.bias)
                self.training_count = data.get('training_count', 0)
                self.last_trained = data.get('last_trained')
            except Exception:
                pass

    def _save(self):
        atomic_write_json(self.model_file, {
            'weights': self.weights,
            'bias': self.bias,
            'training_count': self.training_count,
            'last_trained': self.last_trained,
        })

    @staticmethod
    def _sigmoid(x: float) -> float:
        if x > 100:
            return 1.0
        if x < -100:
            return 0.0
        return 1.0 / (1.0 + math.exp(-x))

    def features_from_signal(self, signal: dict, context: dict) -> Dict[str, float]:
        """Extract feature dict from signal + context."""
        regime = (context.get('regime') or '').upper()
        time_hhmm = int(context.get('time_hhmm', 1000) or 1000)

        if 930 <= time_hhmm < 1130:
            phase = 'DISCOVERY'
        elif 1330 <= time_hhmm < 1520:
            phase = 'POWER_HOUR'
        elif 1130 <= time_hhmm < 1330:
            phase = 'CAUTION'
        else:
            phase = 'OTHER'

        return {
            'score': float(signal.get('score', 0) or 0),
            'confluence': float(signal.get('conf', signal.get('confluence', 0)) or 0),
            f'regime_{regime}': 1.0,
            f'phase_{phase}': 1.0,
            'vix': float(context.get('vix', 14) or 14),
            'direction_long': 1.0 if (signal.get('direction', signal.get('dir')) in (1, 'LONG', 'BULL')) else 0.0,
        }

    def predict(self, signal: dict, context: dict) -> float:
        """Return predicted win probability (0-1) for a signal."""
        features = self.features_from_signal(signal, context)
        z = self.bias
        for key, val in features.items():
            z += self.weights.get(key, 0.0) * val
        return self._sigmoid(z)

    def should_take(self, signal: dict, context: dict, threshold: float = 0.55) -> bool:
        """Decide whether to take a trade based on predicted probability."""
        return self.predict(signal, context) >= threshold

    def train(self, trades: List[dict], lr: float = 0.01, epochs: int = 50):
        """Train weights from trade history using gradient descent.

        trades: list of dicts with keys 'features' and 'outcome' (1=win, 0=loss/be)
        """
        if not trades:
            return {'trained': False, 'reason': 'No training data'}

        for _ in range(epochs):
            for trade in trades:
                features = trade.get('features', {})
                y = float(trade.get('outcome', 0))  # 1 if WIN else 0

                # Forward pass
                z = self.bias
                for key, val in features.items():
                    z += self.weights.get(key, 0.0) * val
                p = self._sigmoid(z)

                # Gradient
                error = p - y
                self.bias -= lr * error
                for key, val in features.items():
                    if key not in self.weights:
                        self.weights[key] = 0.0
                    self.weights[key] -= lr * error * val

        self.training_count = len(trades)
        self.last_trained = datetime.now().isoformat()
        self._save()

        return {
            'trained': True,
            'trades_used': len(trades),
            'epochs': epochs,
            'final_bias': self.bias,
        }

    def train_from_memory(self, memory) -> dict:
        """Train from TradeMemory instance."""
        training_data = []
        for trade in memory.trades:
            outcome = trade.get('outcome', 'LOSS')
            if outcome not in ('WIN', 'LOSS'):
                continue

            mc = trade.get('market_condition', {})
            time_bucket = trade.get('time_bucket', '0000')
            try:
                tb_int = int(time_bucket)
            except (TypeError, ValueError):
                tb_int = 1000

            features = self.features_from_signal(
                {
                    'score': trade.get('score', 0),
                    'confluence': trade.get('confluence', 0),
                    'direction': trade.get('direction', 'LONG'),
                },
                {
                    'regime': mc.get('regime', 'UNKNOWN'),
                    'time_hhmm': tb_int,
                    'vix': 14,
                }
            )
            training_data.append({
                'features': features,
                'outcome': 1 if outcome == 'WIN' else 0,
            })

        return self.train(training_data)

    def get_summary(self) -> dict:
        return {
            'training_count': self.training_count,
            'last_trained': self.last_trained,
            'top_weights': sorted(self.weights.items(), key=lambda x: abs(x[1]), reverse=True)[:8],
            'bias': self.bias,
        }


__all__ = ['MLTradeFilter']
