"""Regression tests for shared trend indicator primitives."""

from __future__ import annotations

import ast
from pathlib import Path

import numpy as np
import pandas as pd

from uimp.indicators.trend import calc_supertrend, calc_supertrend_loop, calc_trama


ROOT = Path(__file__).resolve().parent.parent


def _load_live_helpers(names: set[str]) -> dict:
    tree = ast.parse((ROOT / "src/uimp/engine/live_trader.py").read_text())
    ns: dict = {}
    exec("import numpy as np\nimport pandas as pd\n", ns)

    def _njit_noop(*a, **kw):
        if len(a) == 1 and callable(a[0]):
            return a[0]
        return lambda fn: fn

    ns["njit"] = _njit_noop
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in names:
            exec(ast.unparse(node), ns)
    return ns


def _ohlc(n: int = 180) -> tuple[pd.Series, pd.Series, pd.Series]:
    rng = np.random.default_rng(7)
    close = pd.Series(np.cumsum(rng.normal(0.1, 1.2, n)) + 100.0)
    high = close + pd.Series(rng.uniform(0.2, 1.4, n))
    low = close - pd.Series(rng.uniform(0.2, 1.4, n))
    return high, low, close


def test_trama_matches_live_wrapper():
    _, _, close = _ohlc()
    ns = _load_live_helpers({"_calc_trama"})

    expected = ns["_calc_trama"](close, 50)
    actual = calc_trama(close, 50)

    pd.testing.assert_series_equal(actual, expected)


def test_supertrend_matches_live_wrapper():
    high, low, close = _ohlc()
    ns = _load_live_helpers({"_calc_supertrend"})

    expected = ns["_calc_supertrend"](high, low, close)
    actual = calc_supertrend(high, low, close)

    for actual_series, expected_series in zip(actual, expected):
        pd.testing.assert_series_equal(actual_series, expected_series)


def test_supertrend_loop_matches_live_wrapper():
    high, low, close = _ohlc(80)
    tr = pd.concat(
        [high - low, (high - close.shift(1)).abs(), (low - close.shift(1)).abs()],
        axis=1,
    ).max(axis=1)
    atr = tr.rolling(10).mean()
    hl2 = (high + low) / 2
    ub = (hl2 + 3.0 * atr).values.astype(np.float64).copy()
    lb = (hl2 - 3.0 * atr).values.astype(np.float64).copy()
    close_arr = close.values.astype(np.float64)
    ns = _load_live_helpers({"_calc_supertrend_loop"})

    expected = ns["_calc_supertrend_loop"](ub.copy(), lb.copy(), close_arr, len(close))
    actual = calc_supertrend_loop(ub.copy(), lb.copy(), close_arr, len(close))

    np.testing.assert_allclose(actual[0], expected[0], equal_nan=True)
    np.testing.assert_array_equal(actual[1], expected[1])
