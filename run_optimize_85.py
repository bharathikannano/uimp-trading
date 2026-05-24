"""Backward-compatibility entry point — use 'uimp-optimize' instead."""
import sys
import warnings

warnings.warn(
    "Running 'run_optimize_85.py' directly is deprecated. "
    "Use 'uimp-optimize' console script instead.",
    DeprecationWarning,
    stacklevel=2,
)

try:
    from uimp.scripts.optimize import main
except ImportError as e:
    print(
        f"ERROR: Cannot import uimp package: {e}\n"
        "Install with: pip install -e .",
        file=sys.stderr,
    )
    sys.exit(1)

if __name__ == "__main__":
    main()
