"""UIMP — Unified Indian Markets Platform."""
from importlib.metadata import version, PackageNotFoundError

try:
    __version__ = version("uimp")
except PackageNotFoundError:
    __version__ = "0.0.0-dev"
