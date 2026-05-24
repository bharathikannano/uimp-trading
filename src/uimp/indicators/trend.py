"""Trend indicator primitives shared by live and backtest engines."""

from __future__ import annotations

import numpy as np
import pandas as pd

try:
    from numba import njit
except ImportError:

    def njit(*a, **kw):
        """No-op decorator used when numba is not installed."""
        if len(a) == 1 and callable(a[0]):
            return a[0]
        return lambda fn: fn


def calc_trama(src: pd.Series, length: int = 50) -> pd.Series:
    """Triangular Moving Average using the 6-layer EMA cascade used by UIMP."""
    vf = 0.7
    e1 = src.ewm(span=length, adjust=False).mean()
    e2 = e1.ewm(span=length, adjust=False).mean()
    e3 = e2.ewm(span=length, adjust=False).mean()
    e4 = e3.ewm(span=length, adjust=False).mean()
    e5 = e4.ewm(span=length, adjust=False).mean()
    e6 = e5.ewm(span=length, adjust=False).mean()
    c1, c2 = -vf**3, 3 * vf**2 + 3 * vf**3
    c3 = -6 * vf**2 - 3 * vf - 3 * vf**3
    c4 = 1 + 3 * vf + vf**3 + 3 * vf**2
    return c1 * e6 + c2 * e5 + c3 * e4 + c4 * e3


@njit(cache=True)
def calc_supertrend_loop(ub, lb, close_arr, n):
    """Path-dependent SuperTrend band ratchet and state machine."""
    st = np.full(n, np.nan)
    d_arr = np.ones(n, dtype=np.int64)
    for i in range(1, n):
        if np.isnan(ub[i]) or np.isnan(lb[i]):
            continue
        if not (lb[i] > lb[i - 1] or close_arr[i - 1] < lb[i - 1]):
            lb[i] = lb[i - 1]
        if not (ub[i] < ub[i - 1] or close_arr[i - 1] > ub[i - 1]):
            ub[i] = ub[i - 1]

        if not np.isnan(st[i - 1]):
            if st[i - 1] == ub[i - 1]:
                if close_arr[i] <= ub[i]:
                    st[i] = ub[i]
                    d_arr[i] = 1
                else:
                    st[i] = lb[i]
                    d_arr[i] = -1
            else:
                if close_arr[i] >= lb[i]:
                    st[i] = lb[i]
                    d_arr[i] = -1
                else:
                    st[i] = ub[i]
                    d_arr[i] = 1
        else:
            if close_arr[i] <= ub[i]:
                st[i] = ub[i]
                d_arr[i] = 1
            else:
                st[i] = lb[i]
                d_arr[i] = -1
    return st, d_arr


def calc_supertrend(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    period: int = 10,
    mult: float = 3.0,
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Return SuperTrend line, bullish mask, and bearish mask."""
    tr = pd.concat(
        [
            high - low,
            (high - close.shift(1)).abs(),
            (low - close.shift(1)).abs(),
        ],
        axis=1,
    ).max(axis=1)
    atr = tr.rolling(period).mean()
    hl2 = (high + low) / 2
    ub = (hl2 + mult * atr).values.astype(np.float64).copy()
    lb = (hl2 - mult * atr).values.astype(np.float64).copy()
    close_arr = close.values.astype(np.float64)
    st, d_arr = calc_supertrend_loop(ub, lb, close_arr, len(close))

    st_line = pd.Series(st, index=close.index)
    st_bull = pd.Series(d_arr < 0, index=close.index)
    st_bear = pd.Series(d_arr > 0, index=close.index)
    return st_line, st_bull, st_bear
