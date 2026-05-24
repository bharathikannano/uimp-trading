"""Backward-compatibility entry point — use 'streamlit run -m uimp.ui.unified' instead."""
import sys
import warnings
from pathlib import Path

_SRC_ROOT = Path(__file__).resolve().parent / "src"
if _SRC_ROOT.exists() and str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))

warnings.warn(
    "Running 'uimp_v7_unified.py' directly is deprecated. "
    "Use 'streamlit run src/uimp/ui/unified.py' or 'python -m streamlit run src/uimp/ui/unified.py' instead.",
    DeprecationWarning,
    stacklevel=2,
)

try:
    from uimp.ui.unified import main

    main()
except ImportError as e:
    print(
        f"ERROR: Cannot import uimp package: {e}\n"
        "Install with: pip install -e .",
        file=sys.stderr,
    )
    sys.exit(1)
