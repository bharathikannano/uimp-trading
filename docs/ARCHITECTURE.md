# UIMP Architecture

## Overview

UIMP (Unified Indian Markets Platform) is organized as a Python package using the **src-layout** convention. All source code lives under `src/uimp/` with logical sub-packages for each domain. Root-level shim modules provide backward compatibility for legacy imports.

The src-layout prevents accidental imports from the working directory and follows modern Python packaging best practices. All internal imports use absolute `uimp.*` paths, and a centralized `uimp.paths` module handles runtime artifact resolution.

---

## Directory Structure

```
src/uimp/
├── __init__.py                  # Package root — exposes __version__
├── paths.py                     # Centralized path resolution (project root, log dirs, config files)
├── common/
│   ├── __init__.py              # Shared constants: INSTRUMENTS, SESSION_TIMES, DEFAULT_PARAMS
│   └── config.py               # Config helpers: load_config, save_config, load_token, save_token
├── engine/
│   ├── __init__.py              # Sub-package init
│   ├── backtest.py              # Backtesting engine (run_backtest, compute_indicators, fetch_historical_data)
│   └── live_trader.py           # Live trading engine (LiveTrader, OrderManager, FyersMarketDataBridge)
├── strategy/
│   ├── __init__.py              # Sub-package init
│   ├── strategy_filters.py     # Entry filters (evaluate_entry_filters, cooldown, sizing multipliers)
│   └── learning_engine.py      # Adaptive learning (TradeMemory, LearningEngine, AdaptiveDecisionEngine)
├── orchestrator/
│   ├── __init__.py              # Sub-package init
│   └── orchestrator.py         # Portfolio orchestration (MasterOrchestrator, ComplianceEngine, EventBus)
├── ui/
│   ├── __init__.py              # Sub-package init
│   └── unified.py              # Streamlit dashboard (imports from all other sub-packages)
└── scripts/
    ├── __init__.py              # Sub-package init
    ├── optimize.py             # Auto-optimization loop (console entry: uimp-optimize)
    └── sweep.py                # Strategy quality sweep
```

---

## Sub-Package Descriptions

| Sub-Package | Purpose |
|-------------|---------|
| `uimp.paths` | Centralized path resolution for logs, configs, and data directories. Supports environment variable overrides and auto-creates directories on first access. |
| `uimp.common` | Shared constants (`INSTRUMENTS`, `SESSION_TIMES`, `DEFAULT_PARAMS`) and config I/O helpers extracted to break circular dependencies. |
| `uimp.engine` | Core trading engines — backtesting (`backtest.py`) and live trading (`live_trader.py`). These are the computational heart of the platform. |
| `uimp.strategy` | Entry signal filtering (`strategy_filters.py`) and adaptive learning from trade outcomes (`learning_engine.py`). |
| `uimp.orchestrator` | Institutional-grade portfolio management, compliance checks, execution quality tracking, and fault tolerance. |
| `uimp.ui` | Streamlit-based dashboard for monitoring, strategy building, and deployment. Sits at the top of the dependency tree. |
| `uimp.scripts` | Standalone CLI scripts for optimization and parameter sweeps. |

---

## Dependency Ordering

Modules follow a strict dependency ordering to prevent circular imports. Lower-level modules never import from higher-level ones.

```
Level 0: uimp.paths, uimp.common
         (no internal dependencies)

Level 1: uimp.strategy.strategy_filters
         (depends on: paths)

Level 2: uimp.engine.backtest
         (depends on: paths, strategy_filters)

Level 3: uimp.engine.live_trader
         (depends on: paths, strategy_filters, backtest[shared constants])

Level 4: uimp.strategy.learning_engine
         (depends on: paths)

Level 5: uimp.orchestrator.orchestrator
         (depends on: paths)

Level 6: uimp.ui.unified
         (depends on: engine, strategy, orchestrator)

Level 7: uimp.scripts.optimize, uimp.scripts.sweep
         (depends on: engine)
```

### Key Rules

- **No upward imports:** A module at Level N never imports from Level N+1 or higher.
- **Shared constants live in `common`:** Any symbol needed by multiple sub-packages at the same level is extracted into `uimp.common` (Level 0).
- **UI is a leaf:** `uimp.ui.unified` imports from everything else but nothing imports from it.
- **Scripts are leaves:** `uimp.scripts.*` modules import from `engine` but nothing imports from them.

---

## Backward Compatibility

Root-level shim modules re-export all public symbols from their new locations with a `DeprecationWarning`:

| Legacy Module | Target |
|---------------|--------|
| `uimp_v7_fyers_backtest.py` | `uimp.engine.backtest` |
| `uimp_v7_live_trader.py` | `uimp.engine.live_trader` |
| `uimp_v7_orchestrator.py` | `uimp.orchestrator.orchestrator` |
| `uimp_v7_strategy_filters.py` | `uimp.strategy.strategy_filters` |
| `uimp_v9_learning_engine.py` | `uimp.strategy.learning_engine` |
| `uimp_v7_unified.py` | `uimp.ui.unified` |
| `run_optimize_85.py` | `uimp.scripts.optimize` |
| `strategy_quality_sweep.py` | `uimp.scripts.sweep` |

---

## Console Entry Points

Defined in `pyproject.toml`:

| Command | Target |
|---------|--------|
| `uimp-backtest` | `uimp.engine.backtest:main` |
| `uimp-live` | `uimp.engine.live_trader:main` |
| `uimp-optimize` | `uimp.scripts.optimize:main` |
