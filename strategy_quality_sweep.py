"""Backward-compatibility entry point — use 'from uimp.scripts.sweep import main' instead."""
import sys
import warnings

warnings.warn(
    "Running 'strategy_quality_sweep.py' directly is deprecated. "
    "Use 'from uimp.scripts.sweep import main' instead.",
    DeprecationWarning,
    stacklevel=2,
)

try:
    from uimp.scripts.sweep import main
except ImportError as e:
    print(
        f"ERROR: Cannot import uimp package: {e}\n"
        "Install with: pip install -e .",
        file=sys.stderr,
    )
    sys.exit(1)

if __name__ == "__main__":
    main()
