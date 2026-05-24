"""Backward-compatibility shim — use 'from uimp.strategy.learning_engine import <symbol>' instead."""
import warnings

try:
    warnings.warn(
        "Importing from 'uimp_v9_learning_engine' is deprecated. "
        "Use 'from uimp.strategy.learning_engine import <symbol>' instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    from uimp.strategy.learning_engine import *  # noqa: F401,F403
    from uimp.strategy.learning_engine import __all__  # noqa: F401
except ImportError as e:
    raise ImportError(
        f"Shim module 'uimp_v9_learning_engine' failed to import target "
        f"'uimp.strategy.learning_engine': {e}. "
        f"Ensure the package is installed: pip install -e ."
    ) from e
