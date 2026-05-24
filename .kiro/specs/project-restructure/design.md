# Design Document: Project Restructure

## Overview

This design describes the restructuring of the UIMP (Unified Indian Markets Platform) from a flat collection of root-level Python modules into a proper `src/uimp/` package hierarchy. The current codebase has 6 large modules (9,000+ lines in `uimp_v7_live_trader.py` alone) sitting at the project root with `uimp_v7_` prefixes and heavy cross-imports via `sys.path` manipulation.

The restructure introduces:
- A `src/uimp/` package with sub-packages: `engine`, `strategy`, `orchestrator`, `ui`, `scripts`, `common`, and `paths`
- Backward-compatible shim modules at the project root that re-export symbols with deprecation warnings
- A centralized `uimp.paths` module for runtime artifact resolution
- Updated `pyproject.toml` for src-layout discovery and console script entry points
- Documentation of the new layout and migration guide

**Key Design Decisions:**
1. **src-layout** over flat layout — prevents accidental imports from the working directory and follows modern Python packaging best practices
2. **Shim modules with deprecation warnings** — allows gradual migration without breaking existing scripts or tests
3. **Centralized path resolution** — eliminates scattered `__file__`-relative and `sys.path` manipulation patterns
4. **Absolute imports within the package** — ensures portability and eliminates circular import risks through explicit dependency ordering

## Architecture

```mermaid
graph TD
    subgraph "Project Root"
        SHIMS["Shim Modules<br/>(uimp_v7_*.py)"]
        PYPROJECT["pyproject.toml"]
        UIMP_CORE["uimp_core/"]
        TESTS["tests/"]
    end

    subgraph "src/uimp/"
        INIT["__init__.py<br/>(__version__)"]
        PATHS["paths.py"]
        COMMON["common/"]

        subgraph "engine/"
            BACKTEST["backtest.py"]
            LIVE["live_trader.py"]
        end

        subgraph "strategy/"
            FILTERS["strategy_filters.py"]
            LEARNING["learning_engine.py"]
        end

        subgraph "orchestrator/"
            ORCH["orchestrator.py"]
        end

        subgraph "ui/"
            UNIFIED["unified.py"]
        end

        subgraph "scripts/"
            OPTIMIZE["optimize.py"]
            SWEEP["sweep.py"]
        end
    end

    SHIMS -->|"re-export + DeprecationWarning"| INIT
    UNIFIED -->|"from uimp.engine"| BACKTEST
    UNIFIED -->|"from uimp.engine"| LIVE
    UNIFIED -->|"from uimp.orchestrator"| ORCH
    UNIFIED -->|"from uimp.strategy"| LEARNING
    LIVE -->|"from uimp.strategy"| FILTERS
    OPTIMIZE -->|"from uimp.engine"| BACKTEST
    BACKTEST --> PATHS
    LIVE --> PATHS
    ORCH --> PATHS
    TESTS -->|"both paths work"| SHIMS
    TESTS -->|"both paths work"| INIT
```

### Import Dependency Order

The modules have a strict dependency ordering to prevent circular imports:

```
Level 0: uimp.paths, uimp.common (no internal deps)
Level 1: uimp.strategy.strategy_filters (depends on: paths)
Level 2: uimp.engine.backtest (depends on: paths, strategy_filters)
Level 3: uimp.engine.live_trader (depends on: paths, strategy_filters, backtest[shared constants])
Level 4: uimp.strategy.learning_engine (depends on: paths)
Level 5: uimp.orchestrator.orchestrator (depends on: paths)
Level 6: uimp.ui.unified (depends on: engine, strategy, orchestrator)
Level 7: uimp.scripts.optimize, uimp.scripts.sweep (depends on: engine)
```

### Circular Import Resolution

The current codebase has cross-imports between `live_trader` ↔ `unified` ↔ `backtest`. Analysis shows:
- `unified.py` imports from `backtest` and `live_trader` (heavy — ~20 symbols each)
- `backtest` and `live_trader` share constants (`INSTRUMENTS`, config helpers) but don't import each other directly
- `orchestrator` is imported optionally by `unified`

**Strategy:** Extract shared constants and config helpers (`INSTRUMENTS`, `SESSION_TIMES`, `DEFAULT_PARAMS`, config load/save, path resolution) into `uimp.common` to break any potential cycles. The UI module (`unified.py`) sits at the top of the dependency tree and imports everything else — no module imports from `ui`.

## Components and Interfaces

### 1. `uimp/__init__.py` — Package Root

```python
"""UIMP — Unified Indian Markets Platform."""
from importlib.metadata import version, PackageNotFoundError

try:
    __version__ = version("uimp")
except PackageNotFoundError:
    __version__ = "0.0.0-dev"
```

### 2. `uimp/paths.py` — Centralized Path Resolution

```python
"""Centralized path resolution for runtime artifacts."""
import os
import warnings
from pathlib import Path
from functools import lru_cache

_ENV_OVERRIDES = {
    "log_dir": "UIMP_LOG_DIR",
    "config_file": "UIMP_CONFIG_FILE",
    "token_file": "UIMP_TOKEN_FILE",
}

@lru_cache(maxsize=1)
def project_root() -> Path:
    """Traverse up from package location to find pyproject.toml (max 10 levels)."""
    current = Path(__file__).resolve().parent
    for _ in range(10):
        if (current / "pyproject.toml").exists():
            return current
        current = current.parent
    warnings.warn(
        "Could not find pyproject.toml within 10 levels; "
        "falling back to current working directory as project root.",
        stacklevel=2,
    )
    return Path.cwd()

def _ensure_dir(path: Path) -> Path:
    """Create directory (and parents) if it doesn't exist."""
    path.mkdir(parents=True, exist_ok=True)
    return path

# Named path constants
@property  # accessed as module-level via __getattr__
def LOG_DIR() -> Path: ...
def LIVE_LOG_DIR() -> Path: ...
def REPORTS_DIR() -> Path: ...
def BACKTEST_RESULTS_DIR() -> Path: ...
def CONFIG_FILE() -> Path: ...
def TOKEN_FILE() -> Path: ...
```

**Interface:** All path constants are accessed via `from uimp.paths import LOG_DIR, CONFIG_FILE` etc. Environment variable overrides take precedence. Directories are auto-created on first access.

### 3. `uimp/common/__init__.py` — Shared Constants & Utilities

Extracts from `live_trader.py` and `backtest.py`:
- `INSTRUMENTS` dict (instrument metadata, lot sizes)
- `SESSION_TIMES` dict
- `DEFAULT_PARAMS` dict
- `PROFILE_ATR_MULT` dict
- Config helpers: `load_config()`, `save_config()`, `load_token()`, `save_token()`
- Utility: `atomic_write_json()`

### 4. `uimp/engine/backtest.py` — Backtesting Engine

Relocated from `uimp_v7_fyers_backtest.py`. Public API:
- `run_backtest(df, inst_name, capital, risk_pct, ...)` — core backtest loop
- `compute_indicators(df)` — technical indicator computation
- `fetch_historical_data(fyers, symbol, days_back, interval)` — data fetching
- `generate_combined_report(all_results, capital, output_path)` — report generation
- `main()` — CLI entry point for `uimp-backtest` console script

### 5. `uimp/engine/live_trader.py` — Live Trading Engine

Relocated from `uimp_v7_live_trader.py`. Public API:
- `LiveTrader` class — main trading orchestrator
- `OrderManager` class — order lifecycle management
- `FyersMarketDataBridge` class — WebSocket market data
- `GreeksEngine` class — options Greeks calculation
- Signal generation: `generate_signal()`, `compute_indicators()`, `detect_market_regime()`
- Utilities: `calculate_charges()`, `fetch_live_quote()`, `fetch_option_chain()`
- `main()` — CLI entry point for `uimp-live` console script

### 6. `uimp/strategy/strategy_filters.py` — Entry Filters

Relocated from `uimp_v7_strategy_filters.py`. Public API:
- `is_entry_time_allowed(now_hhmm, session_start, force_close, params)`
- `loss_cooldown_bars(consec_losses, params)`
- `winstreak_size_multiplier(consec_wins, params)`
- `score_size_multiplier(score, min_score, params)`
- `multibar_confirmed(direction_history, direction, params)`
- `evaluate_entry_filters(...)` — aggregate filter evaluation
- `get_preset_params(name)` — preset parameter sets

### 7. `uimp/strategy/learning_engine.py` — Adaptive Learning

Relocated from `uimp_v9_learning_engine.py`. Public API:
- `TradeMemory` class — trade history storage and retrieval
- `LearningEngine` class — rule adaptation from trade outcomes
- `AdaptiveDecisionEngine` class — signal evaluation with learned rules
- `classify_market_condition()`, `detect_trade_mistake()`, `build_trade_record()`

### 8. `uimp/orchestrator/orchestrator.py` — Portfolio Orchestration

Relocated from `uimp_v7_orchestrator.py`. Public API:
- `MasterOrchestrator` class — top-level coordination
- `PortfolioManager` class — capital allocation and risk
- `ComplianceEngine` class — trading rule enforcement
- `ExecutionEngine` class — order execution quality tracking
- `PerformanceAnalytics` class — portfolio analytics
- `FaultTolerance` class — health monitoring and recovery
- `EventBus` class — internal event pub/sub
- `AuditTrail` class — decision logging

### 9. `uimp/ui/unified.py` — Streamlit Dashboard

Relocated from `uimp_v7_unified.py`. Entry point for `streamlit run`. Imports from all other sub-packages.

### 10. `uimp/scripts/optimize.py` and `uimp/scripts/sweep.py`

Relocated from `run_optimize_85.py` and `strategy_quality_sweep.py`. Each exposes a `main()` function for console script entry points.

### 11. Shim Modules (Backward Compatibility Layer)

Each root-level shim follows this pattern:

```python
"""Backward-compatibility shim — use 'from uimp.engine import backtest' instead."""
import warnings
warnings.warn(
    "Importing from 'uimp_v7_fyers_backtest' is deprecated. "
    "Use 'from uimp.engine.backtest import <symbol>' instead.",
    DeprecationWarning,
    stacklevel=2,
)
from uimp.engine.backtest import *  # noqa: F401,F403
# Re-export __all__ if defined in target, otherwise all public names
```

Shim modules:
| Legacy Module | Target Package |
|---|---|
| `uimp_v7_fyers_backtest.py` | `uimp.engine.backtest` |
| `uimp_v7_live_trader.py` | `uimp.engine.live_trader` |
| `uimp_v7_orchestrator.py` | `uimp.orchestrator.orchestrator` |
| `uimp_v7_strategy_filters.py` | `uimp.strategy.strategy_filters` |
| `uimp_v9_learning_engine.py` | `uimp.strategy.learning_engine` |
| `uimp_v7_unified.py` | `uimp.ui.unified` (delegates to Streamlit entry) |
| `run_optimize_85.py` | `uimp.scripts.optimize` |
| `strategy_quality_sweep.py` | `uimp.scripts.sweep` |

### 12. Console Script Entry Points

Defined in `pyproject.toml`:
```toml
[project.scripts]
uimp-backtest = "uimp.engine.backtest:main"
uimp-live = "uimp.engine.live_trader:main"
uimp-optimize = "uimp.scripts.optimize:main"
```

## Data Models

### Directory Structure

```
project-root/
├── src/
│   └── uimp/
│       ├── __init__.py          # __version__ from metadata
│       ├── paths.py             # Centralized path resolution
│       ├── common/
│       │   ├── __init__.py      # INSTRUMENTS, SESSION_TIMES, DEFAULT_PARAMS, etc.
│       │   └── config.py        # load_config, save_config, load_token, save_token
│       ├── engine/
│       │   ├── __init__.py      # from .backtest import ...; from .live_trader import ...
│       │   ├── backtest.py      # Backtesting engine
│       │   └── live_trader.py   # Live trading engine
│       ├── strategy/
│       │   ├── __init__.py
│       │   ├── strategy_filters.py
│       │   └── learning_engine.py
│       ├── orchestrator/
│       │   ├── __init__.py
│       │   └── orchestrator.py
│       ├── ui/
│       │   ├── __init__.py
│       │   └── unified.py       # Streamlit dashboard
│       └── scripts/
│           ├── __init__.py
│           ├── optimize.py      # Auto-optimization loop
│           └── sweep.py         # Strategy quality sweep
├── uimp_core/                   # Stays at root (unchanged)
├── tests/                       # Unchanged test directory
├── uimp_v7_fyers_backtest.py    # Shim → uimp.engine.backtest
├── uimp_v7_live_trader.py       # Shim → uimp.engine.live_trader
├── uimp_v7_orchestrator.py      # Shim → uimp.orchestrator.orchestrator
├── uimp_v7_strategy_filters.py  # Shim → uimp.strategy.strategy_filters
├── uimp_v9_learning_engine.py   # Shim → uimp.strategy.learning_engine
├── uimp_v7_unified.py           # Shim → uimp.ui.unified (Streamlit entry)
├── run_optimize_85.py           # Shim → uimp.scripts.optimize
├── strategy_quality_sweep.py    # Shim → uimp.scripts.sweep
├── pyproject.toml               # Updated for src-layout
└── docs/
    ├── ARCHITECTURE.md
    └── MIGRATION.md
```

### `pyproject.toml` Changes

```toml
[project.scripts]
uimp-backtest = "uimp.engine.backtest:main"
uimp-live = "uimp.engine.live_trader:main"
uimp-optimize = "uimp.scripts.optimize:main"

[tool.setuptools]
include-package-data = true
# Remove py-modules list entirely

[tool.setuptools.packages.find]
where = ["src"]
include = ["uimp*"]
exclude = ["tests*"]

[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["src"]

[tool.coverage.run]
branch = true
source = ["uimp"]
```

### Shim Module Data Flow

```mermaid
sequenceDiagram
    participant Script as External Script
    participant Shim as uimp_v7_live_trader.py (shim)
    participant Pkg as uimp.engine.live_trader

    Script->>Shim: from uimp_v7_live_trader import LiveTrader
    Shim->>Shim: warnings.warn(DeprecationWarning)
    Shim->>Pkg: from uimp.engine.live_trader import *
    Pkg-->>Shim: LiveTrader (same object reference)
    Shim-->>Script: LiveTrader
```

### Path Resolution Data Flow

```mermaid
flowchart TD
    A[Module needs LOG_DIR] --> B{ENV var UIMP_LOG_DIR set?}
    B -->|Yes| C[Use env var value]
    B -->|No| D[Traverse up from package to find pyproject.toml]
    D --> E{Found within 10 levels?}
    E -->|Yes| F[project_root / 'uimp_logs']
    E -->|No| G[warnings.warn + use cwd / 'uimp_logs']
    F --> H{Directory exists?}
    G --> H
    H -->|No| I[mkdir -p]
    H -->|Yes| J[Return Path]
    I --> J
```

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: Shim symbol identity

*For any* public symbol name exposed by a target module under `src/uimp/`, importing that symbol from the corresponding root-level shim module SHALL return the identical Python object (verified via `is` identity) as importing it directly from the target module.

**Validates: Requirements 2.1, 2.2, 6.2**

### Property 2: Shim deprecation warning

*For any* shim module in the backward compatibility layer, importing it SHALL emit exactly one `DeprecationWarning` whose message text contains the fully-qualified `uimp.*` replacement import path for that module.

**Validates: Requirements 2.3**

### Property 3: Clean imports — no sys.path manipulation

*For any* `.py` file under `src/uimp/`, parsing its AST SHALL reveal zero occurrences of `sys.path.insert`, `sys.path.append`, `SCRIPT_DIR` variable assignments used for path manipulation, or `Path(__file__)`-based artifact resolution (excluding `uimp/paths.py` itself). All import statements SHALL use either absolute `uimp.*` paths or relative imports.

**Validates: Requirements 4.1, 4.2, 7.2**

### Property 4: Project root traversal

*For any* directory depth N where 1 ≤ N ≤ 10, if `pyproject.toml` exists at the Nth ancestor of the `uimp/paths.py` file location, then `project_root()` SHALL return that ancestor's path. *For any* depth N > 10, `project_root()` SHALL fall back to the current working directory and emit a warning.

**Validates: Requirements 7.3, 7.4**

### Property 5: Environment variable override for paths

*For any* path constant in `uimp.paths` that has a corresponding environment variable override (`UIMP_LOG_DIR`, `UIMP_CONFIG_FILE`, `UIMP_TOKEN_FILE`), setting that environment variable to a valid path string SHALL cause the path constant to return the environment variable's value instead of the computed default.

**Validates: Requirements 7.5**

### Property 6: Directory auto-creation on access

*For any* directory-type path constant in `uimp.paths` (LOG_DIR, LIVE_LOG_DIR, REPORTS_DIR, BACKTEST_RESULTS_DIR), accessing the path when the target directory does not exist SHALL create the directory (including all parent directories), and the returned path SHALL point to an existing, writable directory.

**Validates: Requirements 7.6**

### Property 7: Documentation-filesystem consistency

*For any* module path listed in the directory tree of `docs/ARCHITECTURE.md`, the corresponding file SHALL exist on disk under `src/uimp/`. *For any* import mapping row in `docs/MIGRATION.md`, both the legacy shim import and the new `uimp.*` import SHALL resolve without ImportError.

**Validates: Requirements 8.4**

## Error Handling

### Shim Import Failures

When a shim module cannot import its target (e.g., package not installed, missing dependency):

```python
# uimp_v7_fyers_backtest.py (shim)
import sys
import warnings

try:
    warnings.warn(
        "Importing from 'uimp_v7_fyers_backtest' is deprecated. "
        "Use 'from uimp.engine.backtest import <symbol>' instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    from uimp.engine.backtest import *  # noqa: F401,F403
except ImportError as e:
    raise ImportError(
        f"Shim module 'uimp_v7_fyers_backtest' failed to import target "
        f"'uimp.engine.backtest': {e}. "
        f"Ensure the package is installed: pip install -e ."
    ) from e
```

### Path Resolution Failures

- **pyproject.toml not found:** Emit `UserWarning` and fall back to `cwd()`. The application continues to function but paths may resolve incorrectly if run from an unexpected directory.
- **Directory creation failure:** Raise `OSError` with context about which path failed and why (permissions, disk full, etc.).
- **Environment variable points to invalid path:** Use the value as-is (the caller will get an appropriate OS error when attempting I/O). Do not silently fall back to defaults.

### Entry Point Failures

Root-level shim scripts that serve as entry points (`uimp_v7_unified.py`, `run_optimize_85.py`) wrap their delegation in try/except:

```python
try:
    from uimp.scripts.optimize import main
except ImportError:
    print(
        "ERROR: Cannot import uimp package. "
        "Install with: pip install -e .",
        file=sys.stderr,
    )
    sys.exit(1)

if __name__ == "__main__":
    main()
```

### Circular Import Detection

If `import uimp` raises an `ImportError` with "circular import" in the message during development, the `uimp.common` sub-package should be extended to extract the shared symbols causing the cycle. The dependency order (Level 0–7 in Architecture) must be maintained.

## Testing Strategy

### Dual Testing Approach

**Unit Tests (example-based):**
- Smoke tests for all sub-package imports (Requirements 1.2–1.8)
- Shim error handling when target is missing (Requirement 2.4)
- Entry point delegation (Requirements 3.1–3.5)
- Build configuration validation (Requirements 5.1–5.4)
- Full test suite regression (Requirement 6.1)

**Property Tests (hypothesis-based):**
- Property 1: Shim symbol identity — parameterized over all (shim, target) module pairs and all public symbols
- Property 2: Shim deprecation warning — parameterized over all shim modules
- Property 3: Clean imports — scan all .py files under src/uimp/
- Property 4: Project root traversal — generate directory structures at varying depths
- Property 5: Environment variable override — parameterized over all overridable path constants
- Property 6: Directory auto-creation — test in isolated temp directories
- Property 7: Documentation-filesystem consistency — parse docs and verify against filesystem

### Property-Based Testing Configuration

- **Library:** `hypothesis` (already in dev dependencies)
- **Minimum iterations:** 100 per property test
- **Tag format:** `Feature: project-restructure, Property {N}: {title}`

### Test File Organization

```
tests/
├── test_restructure_smoke.py       # Smoke tests for imports, config
├── test_restructure_properties.py  # Property-based tests (Properties 1-7)
├── test_paths.py                   # Unit + property tests for uimp.paths
└── (existing test files unchanged)
```

### Critical Test Scenarios

1. **AST-based test compatibility:** The existing `test_smoke.py` uses `ROOT / "uimp_v7_live_trader.py"` to extract functions via AST. The shim files must either:
   - Contain the full source code (making them the canonical source, defeating the purpose), OR
   - The tests must be updated to point to `ROOT / "src/uimp/engine/live_trader.py"`

   **Decision:** Update the AST path references in tests to point to the new locations. This is the only test modification needed — all other tests use `from uimp_v7_* import ...` which works via shims.

2. **sys.path in tests:** Tests like `test_smoke.py` use `sys.path.insert(0, str(ROOT))` before importing from shim modules. This continues to work because shim files remain at ROOT.

3. **Hypothesis tests:** `test_properties.py` imports `from uimp_v7_strategy_filters import ...` — works via shim with deprecation warning. The warning is acceptable in tests (can be suppressed via pytest filterwarnings config).

