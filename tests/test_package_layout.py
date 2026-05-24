"""Package and architecture baseline checks."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from uimp.scripts.architecture_audit import collect_audit


ROOT = Path(__file__).resolve().parent.parent


def test_pyproject_packages_uimp_core():
    text = (ROOT / "pyproject.toml").read_text()
    assert 'where = ["src", "."]' in text
    assert 'include = ["uimp*", "uimp_core*"]' in text


def test_uimp_core_importable():
    assert importlib.util.find_spec("uimp_core") is not None
    assert importlib.util.find_spec("uimp_core.state.trade_db") is not None
    assert importlib.util.find_spec("uimp_core.execution.broker.base") is not None


def test_architecture_audit_collects_current_baseline():
    report = collect_audit(ROOT)
    assert report["totals"]["files"] >= 10
    assert report["totals"]["lines"] > 1000
    largest_paths = {item["path"] for item in report["largest_files"]}
    assert "src/uimp/ui/unified.py" in largest_paths
    assert "src/uimp/engine/live_trader.py" in largest_paths
