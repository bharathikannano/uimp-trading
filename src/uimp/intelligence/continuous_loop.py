"""Continuous learning loop — auto-syncs and applies improvements every N minutes."""

import time
import threading
from datetime import datetime, time as dtime
from typing import Optional

from uimp.strategy.learning_orchestrator import LearningOrchestrator


class ContinuousLearningLoop:
    """Runs learning cycle automatically during market hours.

    Every interval_minutes:
      1. Sync all trade sources
      2. If new trades exist, apply learned rules to strategy
      3. Log changes
    """

    def __init__(self, store, interval_minutes: int = 30,
                 market_open: str = "09:15", market_close: str = "15:30"):
        self.store = store
        self.interval_minutes = interval_minutes
        self.market_open = self._parse_time(market_open)
        self.market_close = self._parse_time(market_close)
        self.orchestrator = LearningOrchestrator()
        self.running = False
        self.thread: Optional[threading.Thread] = None
        self.last_run: Optional[str] = None
        self.cycle_log = []  # List of {ts, stats, changes, error}
        self._stop_event = threading.Event()

    @staticmethod
    def _parse_time(s: str) -> dtime:
        h, m = map(int, s.split(':'))
        return dtime(h, m)

    def is_market_open(self) -> bool:
        now = datetime.now().time()
        # Skip weekends
        if datetime.now().weekday() >= 5:
            return False
        return self.market_open <= now <= self.market_close

    def run_cycle(self) -> dict:
        """Run one learning cycle. Returns stats."""
        cycle_result = {
            'timestamp': datetime.now().isoformat(),
            'market_open': self.is_market_open(),
            'ingest_stats': {},
            'changes': [],
            'error': None,
        }
        try:
            # 1. Sync all sources
            stats = self.orchestrator.ingest_all_sources()
            cycle_result['ingest_stats'] = stats

            # 2. If we have enough data, apply rules
            summary = self.orchestrator.get_summary()
            if summary['overall']['total'] >= 10 and stats['total_new'] > 0:
                result = self.orchestrator.auto_apply_learned_rules(self.store.params)
                if result['changes']:
                    self.store.update_params(**result['params'])
                    cycle_result['changes'] = result['changes']
        except Exception as e:
            cycle_result['error'] = str(e)

        self.last_run = cycle_result['timestamp']
        self.cycle_log.append(cycle_result)
        # Keep only last 100 cycles
        self.cycle_log = self.cycle_log[-100:]
        return cycle_result

    def _loop_body(self):
        """Internal thread loop."""
        while not self._stop_event.is_set():
            if self.is_market_open():
                self.run_cycle()
            # Sleep in 30-second chunks so stop is responsive
            for _ in range(self.interval_minutes * 2):
                if self._stop_event.is_set():
                    return
                time.sleep(30)

    def start(self):
        """Start the background loop."""
        if self.running:
            return False
        self.running = True
        self._stop_event.clear()
        self.thread = threading.Thread(target=self._loop_body, daemon=True)
        self.thread.start()
        return True

    def stop(self):
        """Stop the background loop."""
        self.running = False
        self._stop_event.set()
        if self.thread:
            self.thread.join(timeout=5)
            self.thread = None
        return True

    def get_status(self) -> dict:
        return {
            'running': self.running,
            'last_run': self.last_run,
            'next_run_in_seconds': self.interval_minutes * 60,
            'is_market_open': self.is_market_open(),
            'cycle_count': len(self.cycle_log),
            'recent_cycles': self.cycle_log[-10:],
        }


__all__ = ['ContinuousLearningLoop']
