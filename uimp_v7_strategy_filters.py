"""Backward-compatibility shim — use 'from uimp.strategy.strategy_filters import <symbol>' instead."""
import warnings

try:
    warnings.warn(
        "Importing from 'uimp_v7_strategy_filters' is deprecated. "
        "Use 'from uimp.strategy.strategy_filters import <symbol>' instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    from uimp.strategy.strategy_filters import *  # noqa: F401,F403
    from uimp.strategy.strategy_filters import __all__  # noqa: F401
except ImportError as e:
    raise ImportError(
        f"Shim module 'uimp_v7_strategy_filters' failed to import target "
        f"'uimp.strategy.strategy_filters': {e}. "
        f"Ensure the package is installed: pip install -e ."
    ) from e
