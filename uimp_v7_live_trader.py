"""Backward-compatibility shim — use 'from uimp.engine.live_trader import <symbol>' instead."""
import warnings

try:
    warnings.warn(
        "Importing from 'uimp_v7_live_trader' is deprecated. "
        "Use 'from uimp.engine.live_trader import <symbol>' instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    from uimp.engine.live_trader import *  # noqa: F401,F403
    from uimp.engine.live_trader import __all__  # noqa: F401
except ImportError as e:
    raise ImportError(
        f"Shim module 'uimp_v7_live_trader' failed to import target "
        f"'uimp.engine.live_trader': {e}. "
        f"Ensure the package is installed: pip install -e ."
    ) from e
