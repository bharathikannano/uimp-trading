# Implementation Plan: Project Restructure

## Overview

Restructure the UIMP trading platform from flat root-level modules into a `src/uimp/` package hierarchy with sub-packages (engine, strategy, orchestrator, ui, scripts, common, paths), backward-compatible shim modules, and updated build configuration. Implementation proceeds bottom-up: foundational modules first (paths, common), then domain modules, then shims and wiring, then documentation.

## Tasks

- [x] 1. Create package skeleton and foundational modules
  - [x] 1.1 Create `src/uimp/` directory structure with all `__init__.py` files
    - Create directories: `src/uimp/`, `src/uimp/engine/`, `src/uimp/strategy/`, `src/uimp/orchestrator/`, `src/uimp/ui/`, `src/uimp/scripts/`, `src/uimp/common/`
    - Create `src/uimp/__init__.py` with `__version__` from `importlib.metadata`
    - Create empty `__init__.py` in each sub-package
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.8_

  - [x] 1.2 Implement `src/uimp/paths.py` — centralized path resolution
    - Implement `project_root()` with upward traversal (max 10 levels) to find `pyproject.toml`
    - Implement fallback to `cwd()` with `warnings.warn` if not found
    - Define path constants: `LOG_DIR`, `LIVE_LOG_DIR`, `REPORTS_DIR`, `BACKTEST_RESULTS_DIR`, `CONFIG_FILE`, `TOKEN_FILE`
    - Implement environment variable overrides (`UIMP_LOG_DIR`, `UIMP_CONFIG_FILE`, `UIMP_TOKEN_FILE`)
    - Implement auto-creation of directories on first access via `_ensure_dir()`
    - Use module-level `__getattr__` for lazy path constant access
    - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.6_

  - [x] 1.3 Implement `src/uimp/common/__init__.py` and `src/uimp/common/config.py` — shared constants and config helpers
    - Extract `INSTRUMENTS`, `SESSION_TIMES`, `DEFAULT_PARAMS`, `PROFILE_ATR_MULT` from `uimp_v7_live_trader.py` and `uimp_v7_fyers_backtest.py`
    - Extract `load_config()`, `save_config()`, `load_token()`, `save_token()`, `atomic_write_json()` into `common/config.py`
    - Ensure no `sys.path` manipulation; use `from uimp.paths import ...` for path resolution
    - _Requirements: 4.1, 4.2, 4.3_

- [x] 2. Migrate domain modules into package
  - [x] 2.1 Migrate `uimp_v7_strategy_filters.py` → `src/uimp/strategy/strategy_filters.py`
    - Copy module content to new location
    - Replace any `sys.path` manipulation with proper package imports
    - Replace shared constants with imports from `uimp.common`
    - Replace path resolution with imports from `uimp.paths`
    - Ensure `__all__` is defined listing all public symbols
    - Update `src/uimp/strategy/__init__.py` to expose key symbols
    - _Requirements: 1.3, 4.1, 4.2_

  - [x] 2.2 Migrate `uimp_v7_fyers_backtest.py` → `src/uimp/engine/backtest.py`
    - Copy module content to new location
    - Replace `sys.path` manipulation and `SCRIPT_DIR` patterns with package imports
    - Replace shared constants with imports from `uimp.common`
    - Replace path resolution with imports from `uimp.paths`
    - Import strategy filters via `from uimp.strategy.strategy_filters import ...`
    - Ensure `main()` function exists for console script entry point
    - Ensure `__all__` is defined
    - _Requirements: 1.2, 3.3, 4.1, 4.2_

  - [x] 2.3 Migrate `uimp_v7_live_trader.py` → `src/uimp/engine/live_trader.py`
    - Copy module content to new location
    - Replace `sys.path` manipulation with package imports
    - Replace shared constants with imports from `uimp.common`
    - Replace path resolution with imports from `uimp.paths`
    - Import strategy filters via `from uimp.strategy.strategy_filters import ...`
    - Ensure `main()` function exists for console script entry point
    - Ensure `__all__` is defined
    - Update `src/uimp/engine/__init__.py` to expose key symbols
    - _Requirements: 1.2, 3.3, 4.1, 4.2_

  - [x] 2.4 Migrate `uimp_v9_learning_engine.py` → `src/uimp/strategy/learning_engine.py`
    - Copy module content to new location
    - Replace `sys.path` manipulation with package imports
    - Replace path resolution with imports from `uimp.paths`
    - Ensure `__all__` is defined
    - _Requirements: 1.3, 4.1, 4.2_

  - [x] 2.5 Migrate `uimp_v7_orchestrator.py` → `src/uimp/orchestrator/orchestrator.py`
    - Copy module content to new location
    - Replace `sys.path` manipulation with package imports
    - Replace path resolution with imports from `uimp.paths`
    - Ensure `__all__` is defined
    - Update `src/uimp/orchestrator/__init__.py` to expose key symbols
    - _Requirements: 1.4, 4.1, 4.2_

  - [x] 2.6 Migrate `uimp_v7_unified.py` → `src/uimp/ui/unified.py`
    - Copy module content to new location
    - Replace `sys.path` manipulation with package imports
    - Update all cross-module imports to use `from uimp.engine import ...`, `from uimp.strategy import ...`, `from uimp.orchestrator import ...`
    - Replace path resolution with imports from `uimp.paths`
    - Ensure `__all__` is defined
    - Update `src/uimp/ui/__init__.py`
    - _Requirements: 1.5, 4.1, 4.2_

  - [x] 2.7 Migrate `run_optimize_85.py` → `src/uimp/scripts/optimize.py` and `strategy_quality_sweep.py` → `src/uimp/scripts/sweep.py`
    - Copy module contents to new locations
    - Replace `sys.path` manipulation with package imports
    - Import backtest engine via `from uimp.engine.backtest import ...`
    - Ensure each has a `main()` function for console script entry points
    - Ensure `__all__` is defined in each
    - Update `src/uimp/scripts/__init__.py`
    - _Requirements: 1.6, 3.3, 4.1, 4.2_

- [x] 3. Checkpoint — Verify package imports
  - Ensure `python -c "import uimp; print(uimp.__version__)"` works after `pip install -e .`
  - Ensure all sub-package imports resolve: `from uimp.engine import backtest`, `from uimp.strategy import strategy_filters`, etc.
  - Ensure all tests pass, ask the user if questions arise.

- [x] 4. Create backward-compatible shim modules and update build config
  - [x] 4.1 Replace root-level modules with shim modules
    - Replace `uimp_v7_fyers_backtest.py` with shim that re-exports from `uimp.engine.backtest`
    - Replace `uimp_v7_live_trader.py` with shim that re-exports from `uimp.engine.live_trader`
    - Replace `uimp_v7_orchestrator.py` with shim that re-exports from `uimp.orchestrator.orchestrator`
    - Replace `uimp_v7_strategy_filters.py` with shim that re-exports from `uimp.strategy.strategy_filters`
    - Replace `uimp_v9_learning_engine.py` with shim that re-exports from `uimp.strategy.learning_engine`
    - Each shim emits `DeprecationWarning` with the new `uimp.*` import path
    - Each shim raises `ImportError` with descriptive message on failure
    - _Requirements: 2.1, 2.2, 2.3, 2.4_

  - [x] 4.2 Create entry point shim for `uimp_v7_unified.py` and `run_optimize_85.py`
    - Replace `uimp_v7_unified.py` with shim that delegates to `uimp.ui.unified` for Streamlit
    - Replace `run_optimize_85.py` with shim that delegates to `uimp.scripts.optimize.main()`
    - Replace `strategy_quality_sweep.py` with shim that delegates to `uimp.scripts.sweep.main()`
    - Each prints install instructions and exits non-zero on ImportError
    - _Requirements: 3.1, 3.2, 3.4_

  - [x] 4.3 Update `pyproject.toml` for src-layout
    - Remove `[tool.setuptools] py-modules` list
    - Set `[tool.setuptools.packages.find] where = ["src"]` and `include = ["uimp*"]`
    - Add `[project.scripts]` with `uimp-backtest`, `uimp-live`, `uimp-optimize` entry points
    - Set `[tool.pytest.ini_options] pythonpath = ["src"]`
    - Set `[tool.coverage.run] source = ["uimp"]`
    - Keep `include-package-data = true`
    - _Requirements: 5.1, 5.2, 5.3, 5.4, 5.5_

- [x] 5. Checkpoint — Verify shims and build config
  - Run `pip install -e .` and verify installation succeeds
  - Verify `from uimp_v7_live_trader import LiveTrader` works and emits DeprecationWarning
  - Verify `uimp-backtest --help` console script works
  - Ensure all tests pass, ask the user if questions arise.

- [x] 6. Update tests and verify full regression
  - [x] 6.1 Update AST-based path references in test files
    - Find test files that reference `ROOT / "uimp_v7_live_trader.py"` or similar for AST parsing
    - Update those paths to `ROOT / "src/uimp/engine/live_trader.py"` (or equivalent new locations)
    - Verify `sys.path.insert(0, str(ROOT))` in tests still works with shim modules at root
    - _Requirements: 6.3, 6.4_

  - [x] 6.2 Run full test suite and fix any failures
    - Run `venv_test/bin/python -m pytest tests/` and verify all 131 tests pass
    - Fix any import resolution issues, missing symbols, or path mismatches
    - Suppress `DeprecationWarning` from shims in pytest config if needed
    - _Requirements: 6.1, 6.2, 6.5_

  - [ ]* 6.3 Write property test for shim symbol identity (Property 1)
    - **Property 1: Shim symbol identity**
    - Parameterize over all (shim_module, target_module) pairs
    - For each public symbol in target module, verify `shim.symbol is target.symbol`
    - **Validates: Requirements 2.1, 2.2, 6.2**

  - [ ]* 6.4 Write property test for shim deprecation warning (Property 2)
    - **Property 2: Shim deprecation warning**
    - Parameterize over all shim modules
    - Verify exactly one `DeprecationWarning` emitted containing `uimp.*` path
    - **Validates: Requirements 2.3**

  - [ ]* 6.5 Write property test for clean imports (Property 3)
    - **Property 3: Clean imports — no sys.path manipulation**
    - Scan all `.py` files under `src/uimp/` via AST
    - Verify zero `sys.path.insert`, `sys.path.append`, or `SCRIPT_DIR` patterns
    - Verify all imports use `uimp.*` absolute or relative paths
    - Exclude `uimp/paths.py` from `Path(__file__)` check
    - **Validates: Requirements 4.1, 4.2, 7.2**

  - [ ]* 6.6 Write property tests for path resolution (Properties 4, 5, 6)
    - **Property 4: Project root traversal** — test at varying directory depths (1–10 and >10)
    - **Property 5: Environment variable override** — set env vars and verify path constants use them
    - **Property 6: Directory auto-creation** — access path constants in temp dirs, verify creation
    - **Validates: Requirements 7.3, 7.4, 7.5, 7.6**

- [x] 7. Create documentation
  - [x] 7.1 Create `docs/ARCHITECTURE.md`
    - Include directory tree diagram of `src/uimp/` at least 2 levels deep
    - Show all sub-packages and modules within each
    - Describe the dependency ordering (Level 0–7)
    - _Requirements: 8.1_

  - [x] 7.2 Create `docs/MIGRATION.md`
    - Include table mapping every old import path to new `uimp.*` path
    - Note that shim imports emit deprecation warnings
    - Include examples of updating import statements
    - _Requirements: 8.2_

  - [x] 7.3 Update `README.md`
    - Add `src/uimp/` package layout summary
    - Add installation instructions with `pip install -e .`
    - Document console script entry points (`uimp-backtest`, `uimp-live`, `uimp-optimize`)
    - _Requirements: 8.3_

  - [ ]* 7.4 Write property test for documentation-filesystem consistency (Property 7)
    - **Property 7: Documentation-filesystem consistency**
    - Parse directory tree from `docs/ARCHITECTURE.md` and verify files exist on disk
    - Parse import mapping table from `docs/MIGRATION.md` and verify both legacy and new imports resolve
    - **Validates: Requirements 8.4**

- [x] 8. Final checkpoint — Full validation
  - Run `venv_test/bin/python -m pytest tests/` and confirm all 131+ tests pass
  - Verify `pip install -e .` succeeds cleanly
  - Verify console scripts work: `uimp-backtest --help`, `uimp-live --help`, `uimp-optimize --help`
  - Verify `streamlit run uimp_v7_unified.py` launches without import errors
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional and can be skipped for faster MVP
- Each task references specific requirements for traceability
- Checkpoints ensure incremental validation
- Property tests validate universal correctness properties from the design document
- Unit tests validate specific examples and edge cases
- The existing `uimp_core/` package remains untouched at the project root (Requirement 1.7)
- Test runner: `venv_test/bin/python -m pytest tests/`
- All 131 existing tests must continue passing throughout the restructure

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2", "1.3"] },
    { "id": 2, "tasks": ["2.1", "2.4", "2.5"] },
    { "id": 3, "tasks": ["2.2", "2.3"] },
    { "id": 4, "tasks": ["2.6", "2.7"] },
    { "id": 5, "tasks": ["4.1", "4.2", "4.3"] },
    { "id": 6, "tasks": ["6.1"] },
    { "id": 7, "tasks": ["6.2", "6.3", "6.4", "6.5", "6.6"] },
    { "id": 8, "tasks": ["7.1", "7.2", "7.3"] },
    { "id": 9, "tasks": ["7.4"] }
  ]
}
```
