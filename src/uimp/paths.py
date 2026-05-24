"""Centralized path resolution for runtime artifacts.

All modules within src/uimp/ should use this module for path resolution
rather than __file__-relative resolution or sys.path-based manipulation.

Path constants (LOG_DIR, LIVE_LOG_DIR, REPORTS_DIR, BACKTEST_RESULTS_DIR,
CONFIG_FILE, TOKEN_FILE) are lazily resolved on first access via module-level
__getattr__. Directory-type paths are auto-created on first access.

Environment variable overrides:
    UIMP_LOG_DIR      → overrides LOG_DIR and LIVE_LOG_DIR
    UIMP_CONFIG_FILE  → overrides CONFIG_FILE
    UIMP_TOKEN_FILE   → overrides TOKEN_FILE
"""

import os
import warnings
from pathlib import Path
from functools import lru_cache

_ENV_OVERRIDES = {
    "log_dir": "UIMP_LOG_DIR",
    "config_file": "UIMP_CONFIG_FILE",
    "token_file": "UIMP_TOKEN_FILE",
}

# Path constants that are directories (auto-created on access)
_DIR_CONSTANTS = {"LOG_DIR", "LIVE_LOG_DIR", "REPORTS_DIR", "BACKTEST_RESULTS_DIR"}

# Path constants that are files (not auto-created)
_FILE_CONSTANTS = {"CONFIG_FILE", "TOKEN_FILE"}

# All valid path constant names
_ALL_CONSTANTS = _DIR_CONSTANTS | _FILE_CONSTANTS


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


def _resolve_path(name: str) -> Path:
    """Resolve a path constant by name, applying env overrides and auto-creation."""
    root = project_root()

    if name == "LOG_DIR":
        env_val = os.environ.get(_ENV_OVERRIDES["log_dir"])
        if env_val:
            return _ensure_dir(Path(env_val))
        return _ensure_dir(root / "uimp_logs")

    elif name == "LIVE_LOG_DIR":
        env_val = os.environ.get(_ENV_OVERRIDES["log_dir"])
        if env_val:
            return _ensure_dir(Path(env_val))
        return _ensure_dir(root / "uimp_live_logs")

    elif name == "REPORTS_DIR":
        return _ensure_dir(root / "reports")

    elif name == "BACKTEST_RESULTS_DIR":
        return _ensure_dir(root / "backtest_results")

    elif name == "CONFIG_FILE":
        env_val = os.environ.get(_ENV_OVERRIDES["config_file"])
        if env_val:
            return Path(env_val)
        return root / ".uimp_fyers_config.json"

    elif name == "TOKEN_FILE":
        env_val = os.environ.get(_ENV_OVERRIDES["token_file"])
        if env_val:
            return Path(env_val)
        return root / ".uimp_fyers_token.json"

    raise AttributeError(f"module 'uimp.paths' has no attribute {name!r}")


def __getattr__(name: str) -> Path:
    """Lazy resolution of path constants on first access."""
    if name in _ALL_CONSTANTS:
        return _resolve_path(name)
    raise AttributeError(f"module 'uimp.paths' has no attribute {name!r}")
