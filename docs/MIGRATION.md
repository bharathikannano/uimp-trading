# Migration Guide

## Overview

The UIMP (Unified Indian Markets Platform) codebase has been restructured from flat root-level modules with `uimp_v7_` prefixes into a proper `src/uimp/` package hierarchy. This guide explains how to update your import statements and workflows.

The restructure provides:
- Logical sub-packages (`engine`, `strategy`, `orchestrator`, `ui`, `scripts`, `common`, `paths`)
- Proper Python packaging with `pip install -e .` support
- Console script entry points for common commands
- Centralized path resolution via `uimp.paths`

All existing imports continue to work via backward-compatible shim modules, but they emit deprecation warnings and should be updated.

## Import Mapping Table

| Old Import | New Import |
|---|---|
| `from uimp_v7_fyers_backtest import run_backtest` | `from uimp.engine.backtest import run_backtest` |
| `from uimp_v7_live_trader import LiveTrader` | `from uimp.engine.live_trader import LiveTrader` |
| `from uimp_v7_orchestrator import MasterOrchestrator` | `from uimp.orchestrator.orchestrator import MasterOrchestrator` |
| `from uimp_v7_strategy_filters import evaluate_entry_filters` | `from uimp.strategy.strategy_filters import evaluate_entry_filters` |
| `from uimp_v9_learning_engine import LearningEngine` | `from uimp.strategy.learning_engine import LearningEngine` |
| `import uimp_v7_unified` | `import uimp.ui.unified` |
| `from run_optimize_85 import main` | `from uimp.scripts.optimize import main` |
| `from strategy_quality_sweep import main` | `from uimp.scripts.sweep import main` |

### Full Module Mapping

| Legacy Shim Module | New Package Module |
|---|---|
| `uimp_v7_fyers_backtest` | `uimp.engine.backtest` |
| `uimp_v7_live_trader` | `uimp.engine.live_trader` |
| `uimp_v7_orchestrator` | `uimp.orchestrator.orchestrator` |
| `uimp_v7_strategy_filters` | `uimp.strategy.strategy_filters` |
| `uimp_v9_learning_engine` | `uimp.strategy.learning_engine` |
| `uimp_v7_unified` | `uimp.ui.unified` |
| `run_optimize_85` | `uimp.scripts.optimize` |
| `strategy_quality_sweep` | `uimp.scripts.sweep` |

## Deprecation Warnings

The old root-level shim modules still work but emit a `DeprecationWarning` on import. For example:

```
DeprecationWarning: Importing from 'uimp_v7_fyers_backtest' is deprecated.
Use 'from uimp.engine.backtest import <symbol>' instead.
```

These warnings appear once per shim module import. They are informational and do not affect functionality — your code will continue to work. However, you should update your imports to the new paths to avoid issues when the shims are eventually removed.

To suppress these warnings temporarily (e.g., in tests), add to your `pyproject.toml`:

```toml
[tool.pytest.ini_options]
filterwarnings = [
    "ignore::DeprecationWarning:uimp_v7_*",
]
```

Or in code:

```python
import warnings
warnings.filterwarnings("ignore", category=DeprecationWarning, module=r"uimp_v7_.*")
```

## Updating Import Statements

### Before (old style)

```python
import sys
from pathlib import Path

# Manual path manipulation
SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from uimp_v7_fyers_backtest import run_backtest, compute_indicators
from uimp_v7_live_trader import LiveTrader, OrderManager
from uimp_v7_strategy_filters import evaluate_entry_filters, get_preset_params
from uimp_v9_learning_engine import LearningEngine, TradeMemory
from uimp_v7_orchestrator import MasterOrchestrator
```

### After (new style)

```python
from uimp.engine.backtest import run_backtest, compute_indicators
from uimp.engine.live_trader import LiveTrader, OrderManager
from uimp.strategy.strategy_filters import evaluate_entry_filters, get_preset_params
from uimp.strategy.learning_engine import LearningEngine, TradeMemory
from uimp.orchestrator.orchestrator import MasterOrchestrator
```

No `sys.path` manipulation is needed. The package is installed via `pip install -e .` and all imports resolve through standard Python package discovery.

### Path Resolution — Before and After

```python
# Before: scattered __file__-relative paths
SCRIPT_DIR = Path(__file__).resolve().parent
LOG_DIR = SCRIPT_DIR / "uimp_logs"
CONFIG_FILE = SCRIPT_DIR / ".uimp_fyers_config.json"

# After: centralized path resolution
from uimp.paths import LOG_DIR, CONFIG_FILE
```

## Console Script Entry Points

After installing with `pip install -e .`, the following console commands are available:

| Command | Description | Equivalent to |
|---|---|---|
| `uimp-backtest` | Run backtesting engine | `python uimp_v7_fyers_backtest.py` |
| `uimp-live` | Start live trading | `python uimp_v7_live_trader.py` |
| `uimp-optimize` | Run parameter optimization | `python run_optimize_85.py` |

These entry points invoke the `main()` function in their respective modules and accept the same command-line arguments as the original scripts.

The Streamlit dashboard is still launched via:

```bash
streamlit run uimp_v7_unified.py
```

Or directly from the package:

```bash
streamlit run src/uimp/ui/unified.py
```

## Installation

```bash
# Install in development mode (editable)
pip install -e .

# Verify installation
python -c "import uimp; print(uimp.__version__)"
```

## FAQ

**Q: Do I need to update all my imports immediately?**
A: No. The shim modules provide full backward compatibility. Update at your own pace — the deprecation warnings serve as reminders.

**Q: Will the old scripts still work?**
A: Yes. Running `python uimp_v7_fyers_backtest.py` or `python run_optimize_85.py` from the project root works exactly as before, just with a deprecation warning.

**Q: What about `uimp_core/`?**
A: The `uimp_core/` package remains at the project root and is unchanged. It is not part of this restructure.
