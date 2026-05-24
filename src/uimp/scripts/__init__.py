"""UIMP scripts sub-package.

Keep this package initializer light so importing one CLI helper does not pull
in the heavy backtest/live modules during test collection or Streamlit reruns.
"""

__all__ = [
    "optimize_main",
    "sweep_main",
]


def __getattr__(name):
    if name == "optimize_main":
        from uimp.scripts.optimize import main

        return main
    if name == "sweep_main":
        from uimp.scripts.sweep import main

        return main
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
