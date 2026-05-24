"""Backward-compatibility shim — use 'from uimp.engine.backtest import <symbol>' instead."""
import warnings

try:
    warnings.warn(
        "Importing from 'uimp_v7_fyers_backtest' is deprecated. "
        "Use 'from uimp.engine.backtest import <symbol>' instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    from uimp.engine.backtest import *  # noqa: F401,F403
    from uimp.engine.backtest import __all__  # noqa: F401
except ImportError as e:
    raise ImportError(
        f"Shim module 'uimp_v7_fyers_backtest' failed to import target "
        f"'uimp.engine.backtest': {e}. "
        f"Ensure the package is installed: pip install -e ."
    ) from e
