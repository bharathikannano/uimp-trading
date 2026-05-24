# Requirements Document

## Introduction

Restructure the UIMP trading platform from a flat collection of root-level Python modules into a well-organized package hierarchy. The current codebase has 6+ large modules (backtest, live trader, orchestrator, strategy filters, learning engine, Streamlit UI) all sitting at the project root with `uimp_v7_` prefixes. The goal is to create a proper `src/uimp/` package layout with logical sub-packages (engine, strategy, ui, scripts) while preserving all existing functionality, test coverage, and developer workflows.

## Glossary

- **UIMP**: Unified Indian Markets Platform — the trading application being restructured
- **Package_Layout**: The target `src/uimp/` directory structure containing sub-packages for each domain
- **Compatibility_Layer**: Root-level shim modules that re-export symbols from the new package locations, preserving backward compatibility for existing imports
- **Cross_Import**: A Python import statement where one module imports symbols from another module within the same project
- **Entry_Point**: A script or command that users invoke directly (e.g., `streamlit run`, `python run_optimize_85.py`)
- **Sub_Package**: A directory within the main `uimp` package containing related modules (e.g., `uimp.engine`, `uimp.strategy`)
- **Build_Configuration**: The `pyproject.toml` file that defines package metadata, dependencies, and tool settings

## Requirements

### Requirement 1: Package Directory Structure

**User Story:** As a developer, I want the codebase organized into logical sub-packages, so that I can navigate and maintain the code more easily.

#### Acceptance Criteria

1. THE Package_Layout SHALL organize source code under a `src/uimp/` root package with an `__init__.py` that exposes the package version as a `__version__` string attribute matching the version declared in `pyproject.toml`
2. THE Package_Layout SHALL contain a `src/uimp/engine/` sub-package with its own `__init__.py`, holding the backtesting module and live trading module such that `from uimp.engine import backtest` and `from uimp.engine import live_trader` resolve successfully
3. THE Package_Layout SHALL contain a `src/uimp/strategy/` sub-package with its own `__init__.py`, holding the strategy filters module and learning engine module such that `from uimp.strategy import strategy_filters` and `from uimp.strategy import learning_engine` resolve successfully
4. THE Package_Layout SHALL contain a `src/uimp/orchestrator/` sub-package with its own `__init__.py`, holding the portfolio management, compliance, and execution orchestration modules such that `from uimp.orchestrator import orchestrator` resolves successfully
5. THE Package_Layout SHALL contain a `src/uimp/ui/` sub-package with its own `__init__.py`, holding the Streamlit dashboard module such that `from uimp.ui import unified` resolves successfully
6. THE Package_Layout SHALL contain a `src/uimp/scripts/` sub-package with its own `__init__.py`, holding standalone optimization and sweep scripts such that `from uimp.scripts import optimize` resolves successfully
7. THE Package_Layout SHALL preserve the existing `uimp_core/` package at its current project-root location without moving or renaming it, such that `import uimp_core` continues to resolve successfully after restructuring
8. WHEN a developer runs `python -c "import uimp; print(uimp.__version__)"` from an environment where the package is installed, THE Package_Layout SHALL print the version string without raising an ImportError

### Requirement 2: Backward-Compatible Imports

**User Story:** As a developer, I want existing import statements to continue working after restructuring, so that the migration does not break downstream code or workflows.

#### Acceptance Criteria

1. THE Compatibility_Layer SHALL provide root-level shim modules (`uimp_v7_fyers_backtest.py`, `uimp_v7_live_trader.py`, `uimp_v7_orchestrator.py`, `uimp_v7_strategy_filters.py`, `uimp_v9_learning_engine.py`) that re-export all public symbols (defined as names listed in the source module's `__all__`, or if `__all__` is not defined, all module-level names not prefixed with an underscore) from the corresponding new package locations
2. WHEN an external script imports a symbol from a shim module, THE Compatibility_Layer SHALL return the identical object (same reference) as importing that symbol directly from the corresponding module in `src/uimp/`
3. WHEN a shim module is imported, THE Compatibility_Layer SHALL emit a Python `DeprecationWarning` via the `warnings` module whose message text contains the fully-qualified replacement import path in `uimp.*` format
4. IF any Compatibility_Layer failure occurs (missing target module, malformed import, missing dependency, or syntax error), THEN THE Compatibility_Layer SHALL raise an `ImportError` with a descriptive message indicating both the shim module name and the specific failure reason

### Requirement 3: Entry Point Preservation

**User Story:** As a user, I want to run the application using the same commands as before, so that my workflow is not disrupted.

#### Acceptance Criteria

1. WHEN a user runs `streamlit run uimp_v7_unified.py` from the project root, THE UIMP SHALL launch the Streamlit dashboard by delegating to `uimp.ui` and rendering the same pages, widgets, and data views as the pre-restructure version; IF any import failure occurs, THE UIMP SHALL prevent launch entirely and exit with a non-zero exit code
2. WHEN a user runs `python run_optimize_85.py` from the project root, THE UIMP SHALL execute the optimization script by delegating to `uimp.scripts` and producing the same output files and exit code as the pre-restructure version without import errors
3. THE Build_Configuration SHALL define console script entry points mapping `uimp-backtest` to `uimp.engine.backtest:main`, `uimp-live` to `uimp.engine.live_trader:main`, and `uimp-optimize` to `uimp.scripts.optimize:main` in the `[project.scripts]` section of `pyproject.toml`
4. IF a root-level shim entry point file cannot import its target module from the `uimp` package, THEN THE UIMP SHALL exit with a non-zero exit code and print an error message indicating the package is not installed and suggesting `pip install -e .`
5. WHEN a user runs any of the console script entry points (`uimp-backtest`, `uimp-live`, `uimp-optimize`) after installing the package with `pip install -e .`, THE UIMP SHALL invoke the corresponding module's `main` function and accept the same command-line arguments as the original scripts

### Requirement 4: Internal Import Resolution

**User Story:** As a developer, I want all cross-module imports within the new package to use relative or absolute package imports, so that the code is portable and does not depend on `sys.path` manipulation.

#### Acceptance Criteria

1. THE Package_Layout SHALL resolve all Cross_Import references using absolute imports rooted at `uimp` (e.g., `from uimp.engine.backtest import run_backtest`) or relative imports within the same sub-package
2. THE Package_Layout SHALL remove all `sys.path.insert` and `SCRIPT_DIR` manipulation from all `.py` files under `src/uimp/` including scripts
3. IF a circular import is detected during restructuring (verified by running `python -c "import uimp"` and observing an ImportError with circular reference), THEN THE Package_Layout SHALL break the cycle by extracting shared symbols into a `uimp.common` sub-package; IF the restructuring fails partway through, THE Package_Layout SHALL automatically revert all changes and restore the original structure with `sys.path` manipulation intact

### Requirement 5: Build Configuration Update

**User Story:** As a developer, I want `pyproject.toml` updated to reflect the new package layout, so that `pip install -e .` and packaging tools work correctly.

#### Acceptance Criteria

1. THE Build_Configuration SHALL use the `src` layout by setting `[tool.setuptools.packages.find] where = ["src"]` and setting `include = ["uimp*"]` to discover all sub-packages under the `uimp` namespace
2. THE Build_Configuration SHALL remove the `[tool.setuptools] py-modules` list so that only automatic package discovery under `src/` determines installable packages
3. THE Build_Configuration SHALL set `[tool.coverage.run] source = ["uimp"]` to reference the top-level `uimp` package as the coverage measurement target
4. THE Build_Configuration SHALL set `[tool.pytest.ini_options] pythonpath = ["src"]` so that pytest can import the `uimp` package without requiring a prior `pip install -e .`
5. WHEN a developer runs `pip install -e .` from the project root, THE Build_Configuration SHALL result in the `uimp` package being importable from the `src/` directory without import errors, including handling Python path conflicts and ensuring all declared dependencies are resolvable

### Requirement 6: Test Suite Compatibility

**User Story:** As a developer, I want all existing tests to pass without modification after restructuring, so that I have confidence the refactor introduced no regressions.

#### Acceptance Criteria

1. WHEN `pytest tests/` is executed after restructuring, THE UIMP SHALL produce the same number of passed, failed, skipped, and error results per test function as the pre-restructure baseline run
2. THE Package_Layout SHALL ensure test files can import public symbols using both absolute `uimp.*` package paths (e.g., `from uimp.engine.live_trader import atomic_write_json`) and the Compatibility_Layer shim modules (e.g., `from uimp_v7_strategy_filters import is_entry_time_allowed`)
3. IF a test uses AST-based import helpers that resolve source files by path (e.g., `ROOT / "uimp_v7_live_trader.py"`), THEN THE UIMP SHALL ensure those path references actually resolve successfully to a readable Python source file containing the expected function definitions, either by updating the path to the new location under `src/uimp/` or by placing a valid source file at the legacy path
4. WHEN a test file uses `sys.path.insert` to add the project root for importing legacy module names, THE UIMP SHALL ensure the Compatibility_Layer shim modules are present at the project root so that those imports resolve without modification to test code
5. IF `pytest tests/` reports a collection error or import failure after restructuring, THEN THE UIMP SHALL treat this as a test compatibility failure requiring resolution before the restructure is considered complete, regardless of whether the error existed before restructuring

### Requirement 7: Path Resolution for Runtime Artifacts

**User Story:** As a developer, I want log directories, config files, and data files to resolve correctly regardless of where the code is imported from, so that the application functions identically after restructuring.

#### Acceptance Criteria

1. THE Package_Layout SHALL define a `uimp.paths` module that exposes named path constants for log directories (`uimp_logs/`, `uimp_live_logs/`, `logs/`), config files (`.uimp_fyers_config.json`, `.uimp_fyers_token.json`), and data directories (`reports/`, `backtest_results/`) relative to the project root
2. WHEN any module within `src/uimp/` needs to write logs, read config, or access data files, THE module SHALL use `uimp.paths` rather than `__file__`-relative resolution or `sys.path`-based manipulation
3. THE `uimp.paths` module SHALL resolve the project root by traversing upward from the package location a maximum of 10 levels to find `pyproject.toml`
4. IF `pyproject.toml` is not found within the traversal limit, THEN THE `uimp.paths` module SHALL fall back to the current working directory as the project root and emit a warning via the standard `warnings` module
5. WHEN a path constant from `uimp.paths` is accessed and the corresponding environment variable is set (`UIMP_LOG_DIR`, `UIMP_CONFIG_FILE`, `UIMP_TOKEN_FILE`), THE `uimp.paths` module SHALL use the environment variable value instead of the computed default
6. WHEN a log or data directory path from `uimp.paths` is first accessed, THE `uimp.paths` module SHALL create the directory (including parent directories) if it does not already exist, including when using the fallback working directory as project root

### Requirement 8: Documentation and Migration Guide

**User Story:** As a developer, I want clear documentation of the new structure and a migration guide, so that I can understand the layout and update my workflows.

#### Acceptance Criteria

1. THE UIMP SHALL include an updated `docs/ARCHITECTURE.md` containing a directory tree diagram of the `src/uimp/` package hierarchy at least 2 levels deep, showing all sub-packages (`engine`, `strategy`, `orchestrator`, `ui`, `scripts`, `common`, `paths`) and the modules within each sub-package
2. THE UIMP SHALL include a `docs/MIGRATION.md` file containing a table that maps every old root-level import path from each Compatibility_Layer shim module (`uimp_v7_fyers_backtest`, `uimp_v7_live_trader`, `uimp_v7_orchestrator`, `uimp_v7_strategy_filters`, `uimp_v9_learning_engine`) to its corresponding new `uimp.*` package import path, and noting that direct shim imports emit a deprecation warning
3. THE UIMP SHALL update `README.md` to include the new `src/uimp/` package layout summary, installation instructions using `pip install -e .` with the src layout, and the console script entry points (`uimp-backtest`, `uimp-live`, `uimp-optimize`)
4. WHEN the `src/uimp/` package structure changes, THE UIMP SHALL ensure that the directory tree in `docs/ARCHITECTURE.md` and the import mappings in `docs/MIGRATION.md` match the actual file system layout and importable module paths
