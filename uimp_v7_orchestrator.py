"""Backward-compatibility shim — use 'from uimp.orchestrator.orchestrator import <symbol>' instead."""
import warnings

try:
    warnings.warn(
        "Importing from 'uimp_v7_orchestrator' is deprecated. "
        "Use 'from uimp.orchestrator.orchestrator import <symbol>' instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    from uimp.orchestrator.orchestrator import *  # noqa: F401,F403
    from uimp.orchestrator.orchestrator import __all__  # noqa: F401
except ImportError as e:
    raise ImportError(
        f"Shim module 'uimp_v7_orchestrator' failed to import target "
        f"'uimp.orchestrator.orchestrator': {e}. "
        f"Ensure the package is installed: pip install -e ."
    ) from e
