"""
UIMP V7.1 — Unified Trading Platform
=======================================
Single Streamlit app with parallel Backtest + Live Trading + Logs + Auto-Reports.

USAGE:
  streamlit run src/uimp/ui/unified.py

REQUIREMENTS:
  pip install streamlit plotly fyers-apiv3 pandas numpy scipy
"""

__all__ = [
    "get_algo_params",
]

import streamlit as st
import json
import os
import glob
import sys
import time
import threading
import types
from datetime import datetime, date, timedelta
from pathlib import Path
import pandas as pd
import numpy as np

_SRC_ROOT = Path(__file__).resolve().parents[2]
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))

try:
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots
    PLOTLY_OK = True
except ImportError:
    PLOTLY_OK = False

# Import engines — using package imports
from uimp.paths import LOG_DIR, LIVE_LOG_DIR, CONFIG_FILE, TOKEN_FILE, project_root
from uimp.common import (
    INSTRUMENTS, SESSION_TIMES, DEFAULT_PARAMS, PROFILE_ATR_MULT,
    load_config, save_config, load_token, save_token, atomic_write_json,
)

from uimp.engine.backtest import (
    compute_indicators, run_backtest, PROFILE_ATR_MULT as BT_PROFILE_ATR_MULT,
    DEFAULT_REDIRECT_URI,
)

from uimp.engine.live_trader import (
    LiveTrader, save_live_status, calculate_charges, TradeFeedLog,
    SESSION_STATE_FILE, StrategyStore, STRATEGY_STORE_FILE,
    fetch_live_quote, fetch_option_chain, format_option_symbol,
    fetch_dynamic_lot_size,
)

# Institutional orchestrator — available but hidden from UI for now
try:
    from uimp.orchestrator.orchestrator import (
        MasterOrchestrator, PortfolioManager, StrategyProfile,
        ComplianceEngine, ExecutionEngine, PerformanceAnalytics,
        FaultTolerance, AuditTrail, EventBus,
        INSTITUTIONAL_STRATEGIES,
    )
    _HAS_ORCHESTRATOR = True
except ImportError:
    _HAS_ORCHESTRATOR = False

try:
    from fyers_apiv3 import fyersModel
    FYERS_OK = True
except ImportError:
    FYERS_OK = False

# V9.0: Self-Learning Engine
try:
    from uimp.strategy.learning_engine import TradeMemory, LearningEngine, AdaptiveDecisionEngine
    _HAS_LEARNING = True
except ImportError:
    _HAS_LEARNING = False

# ============================================================================
# PAGE CONFIG
# ============================================================================

st.set_page_config(
    page_title="UIMP — Trading Platform",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# Use one canonical live-log directory everywhere in this UI. The live trader
# writes CSV/status/SQLite artifacts under LIVE_LOG_DIR; reading LOG_DIR here
# made the Paper Trade and Reports tabs look intermittent when UIMP_LOG_DIR was
# not set consistently at launch.
LOG_DIR = str(LIVE_LOG_DIR)
LIVE_LOG_DIR = str(LIVE_LOG_DIR)

STATUS_FILE = os.path.join(LIVE_LOG_DIR, "live_status.json")
HISTORY_DIR = os.path.join(LIVE_LOG_DIR, "history")
REPORTS_DIR = os.path.join(LIVE_LOG_DIR, "reports")
PAPER_STATUS_SUFFIX = "_paper"
ALGO_STATUS_SUFFIX = "_algo"
os.makedirs(HISTORY_DIR, exist_ok=True)
os.makedirs(REPORTS_DIR, exist_ok=True)


def get_algo_params() -> dict:
    """Return session algo params as a dict even when Streamlit stores None."""
    params = st.session_state.get('algo_params')
    return params if isinstance(params, dict) else {}


# ============================================================================
# STYLES
# ============================================================================

st.html("""
<style>
    /* ── Base ─────────────────────────────────────────────────── */
    @import url('https://fonts.googleapis.com/css2?family=DM+Sans:ital,opsz,wght@0,9..40,300;0,9..40,400;0,9..40,500;0,9..40,600;0,9..40,700&family=IBM+Plex+Mono:wght@400;500;600&display=swap');
    :root {
        --bg-primary:    #1C1C1C;
        --bg-surface:    #232323;
        --bg-sidebar:    #1C1C1C;
        --bg-card:       #282828;
        --bg-hover:      #333333;
        --border:        #3a3a3a;
        --border-soft:   #2f2f2f;
        --border-focus:  #FF6F61;
        --text-primary:  #F5E8D8;
        --text-secondary:#c4b8a8;
        --text-muted:    #8a7e70;
        --accent-blue:   #7dd3fc;
        --accent-green:  #DAA520;
        --accent-red:    #FF6F61;
        --accent-amber:  #DAA520;
        --accent-purple: #c4b5fd;
        --radius:        8px;
        --radius-lg:     10px;
        --font-body:     'DM Sans', -apple-system, sans-serif;
        --font-mono:     'IBM Plex Mono', monospace;
    }
    html, body, .stApp,
    [data-testid="stAppViewContainer"],
    [data-testid="stVerticalBlockBorderWrapper"] {
        background: var(--bg-primary) !important;
        color: var(--text-primary) !important;
        font-family: var(--font-body) !important;
    }
    html, body, .stApp { max-width: 100%; overflow-x: hidden; }
    * { box-sizing: border-box; }
    [data-testid="stHeader"], [data-testid="stToolbar"], .stDeployButton,
    #MainMenu, footer { display: none !important; visibility: hidden !important; }
    .main .block-container,
    [data-testid="stMainBlockContainer"] {
        padding-top: 18px !important;
        padding-bottom: 48px !important;
        max-width: 100% !important;
        width: 100% !important;
        padding-left: 2rem !important;
        padding-right: 2rem !important;
    }

    /* ── Typography ───────────────────────────────────────────── */
    h1, h2, h3, h4, h5, h6 {
        color: var(--text-primary) !important;
        font-family: var(--font-body) !important;
        font-weight: 600 !important;
        letter-spacing: -0.01em !important;
    }
    p, span, label, .stMarkdown {
        color: var(--text-primary);
        font-family: var(--font-body);
    }
    label, [data-testid="stWidgetLabel"] {
        color: var(--text-secondary) !important;
        font-family: var(--font-body) !important;
        font-size: 12px !important;
        font-weight: 500 !important;
    }
    code, pre, .stCode {
        font-family: var(--font-mono) !important;
    }

    /* ── Status dot ───────────────────────────────────────────── */
    .live-dot { display: inline-block; width: 10px; height: 10px; border-radius: 50%;
                margin-right: 8px; vertical-align: middle; }
    .live-dot.running { background: var(--accent-green); box-shadow: 0 0 8px var(--accent-green);
                        animation: glow 2s ease-in-out infinite; }
    .live-dot.paper { background: var(--accent-amber); box-shadow: 0 0 8px var(--accent-amber);
                      animation: glow 2s ease-in-out infinite; }
    .live-dot.stopped { background: var(--text-muted); }
    @keyframes glow { 0%,100%{opacity:1;} 50%{opacity:0.5;} }

    /* ── App header ───────────────────────────────────────────── */
    .app-header {
        display: flex; align-items: center; gap: 14px;
        padding: 12px 16px; margin-bottom: 16px;
        border: 1px solid var(--border);
        border-radius: var(--radius);
        background: var(--bg-card);
        box-shadow: 0 2px 8px rgba(0,0,0,0.3);
    }
    .app-header h1 {
        margin: 0 !important; font-size: 22px !important; font-weight: 700 !important;
        letter-spacing: 0 !important;
    }
    .status-badge {
        padding: 4px 10px; border-radius: var(--radius); font-size: 11px;
        font-weight: 600; letter-spacing:0; text-transform: uppercase;
    }
    .app-user {
        font-size: 12px;
        color: var(--text-muted);
        margin-left: auto;
        max-width: 45%;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
        text-align: right;
    }

    /* ── Metric cards ─────────────────────────────────────────── */
    div[data-testid="stMetric"] {
        background: var(--bg-card); border-radius: var(--radius);
        padding: 16px 18px; border: 1px solid var(--border);
        transition: border-color 0.15s;
    }
    div[data-testid="stMetric"]:hover { border-color: #DAA520; }
    div[data-testid="stMetric"] label {
        color: var(--text-muted) !important;
        font-family: var(--font-body) !important;
        font-size: 11px !important;
        font-weight: 500 !important;
        text-transform: uppercase !important;
        letter-spacing: 0.04em !important;
    }
    div[data-testid="stMetric"] [data-testid="stMetricValue"] {
        font-family: var(--font-mono) !important;
        font-size: 22px !important; font-weight: 600 !important;
    }

    /* ── Custom metric card (m-card) ──────────────────────────── */
    .m-card {
        background: var(--bg-card); border-radius: var(--radius-lg);
        padding: 20px 16px; text-align: center;
        border: 1px solid var(--border); transition: all 0.2s;
    }
    .m-card:hover { border-color: var(--border-focus); transform: translateY(-1px); }
    .m-card .label {
        color: var(--text-muted); font-size: 11px; font-weight: 500;
        font-family: var(--font-body);
        text-transform: uppercase; letter-spacing: 0.03em; margin-bottom: 6px;
    }
    .m-card .val { font-family: var(--font-mono); font-size: 24px; font-weight: 600; line-height: 1.2; }
    .m-card .sub { font-size: 11px; color: var(--text-muted); margin-top: 4px; }
    .green { color: var(--accent-green); } .red { color: var(--accent-red); }
    .blue { color: var(--accent-blue); } .yellow { color: var(--accent-amber); }
    .white { color: var(--text-primary); } .purple { color: var(--accent-purple); }

    /* ── Signal cards ─────────────────────────────────────────── */
    .signal-card { border-radius: var(--radius); padding: 14px 18px; margin: 6px 0;
        border-left: 3px solid; background: var(--bg-card); }
    .signal-long { border-color: var(--accent-green); }
    .signal-short { border-color: var(--accent-red); }

    /* ── Tabs ──────────────────────────────────────────────────── */
    .stTabs [data-baseweb="tab-list"] {
        gap: 6px;
        border-bottom: 1px solid var(--border);
        padding: 0 0 10px 0;
        background: transparent;
    }
    .stTabs [data-baseweb="tab"] {
        background: transparent;
        border-radius: var(--radius);
        padding: 9px 14px;
        color: var(--text-muted);
        border: 1px solid transparent;
        font-family: var(--font-body);
        font-weight: 500; font-size: 13px;
        transition: all 0.15s;
    }
    .stTabs [data-baseweb="tab"]:hover {
        color: #F5E8D8;
        background: var(--bg-hover);
        border-color: var(--border-soft);
    }
    .stTabs [aria-selected="true"] {
        color: #DAA520 !important;
        font-weight: 600 !important;
        background: var(--bg-card) !important;
        border: 1px solid #DAA520 !important;
    }

    /* ── Tables / Dataframes ──────────────────────────────────── */
    [data-testid="stDataFrame"] {
        border-radius: var(--radius);
        overflow: auto;
        max-width: 100%;
        width: 100% !important;
    }
    [data-testid="stDataFrame"] > div {
        max-width: 100% !important;
        overflow-x: auto !important;
    }

    /* ── Buttons ───────────────────────────────────────────────── */
    .stButton > button {
        border-radius: var(--radius) !important;
        border: 1px solid var(--border) !important;
        background: var(--bg-card) !important;
        color: #e8ecf0 !important;
        font-family: var(--font-body) !important;
        font-size: 13px !important;
        min-height: 40px !important;
        font-weight: 500 !important;
        white-space: nowrap !important;
        transition: all 0.15s !important;
    }
    .stButton > button * { white-space: nowrap !important; color: inherit !important; }
    .stButton > button:hover {
        border-color: #FF4500 !important;
        background: var(--bg-hover) !important;
        color: #F5E8D8 !important;
    }
    .stButton > button[kind="primary"],
    .stButton > button[data-testid="baseButton-primary"] {
        background: #FF6F61 !important;
        border: 1px solid #FF6F61 !important;
        color: #1C1C1C !important;
        border-radius: var(--radius) !important;
        font-weight: 600 !important;
        font-size: 13px !important;
        padding: 8px 24px !important;
    }
    .stButton > button[kind="primary"] *,
    .stButton > button[data-testid="baseButton-primary"] * {
        color: #1C1C1C !important;
    }
    .stButton > button[kind="primary"]:hover,
    .stButton > button[data-testid="baseButton-primary"]:hover {
        background: #FF4500 !important;
        border-color: #FF4500 !important;
        color: #F5E8D8 !important;
    }
    .stButton > button[kind="primary"]:hover *,
    .stButton > button[data-testid="baseButton-primary"]:hover * {
        color: #F5E8D8 !important;
    }
    .stButton > button[kind="secondary"],
    .stButton > button[data-testid="baseButton-secondary"] {
        background: var(--bg-card) !important;
        border: 1px solid var(--border) !important;
        color: #F5E8D8 !important;
    }
    .stButton > button[kind="secondary"] *,
    .stButton > button[data-testid="baseButton-secondary"] * {
        color: #F5E8D8 !important;
    }

    /* ── Expanders ─────────────────────────────────────────────── */
    [data-testid="stExpander"] {
        background: var(--bg-card); border: 1px solid var(--border);
        border-radius: var(--radius);
        overflow: hidden;
        margin-bottom: 10px;
    }
    [data-testid="stExpander"] details summary {
        min-height: 38px !important;
        color: var(--text-primary) !important;
    }

    /* ── Sidebar ──────────────────────────────────────────────── */
    [data-testid="stSidebar"] {
        background: var(--bg-primary) !important;
        border-right: 1px solid var(--border) !important;
    }
    [data-testid="stSidebar"] [data-testid="stSidebarContent"] {
        padding-top: 20px !important;
    }
    [data-testid="stSidebar"] .stMarkdown h3 {
        font-size: 16px !important; margin-bottom: 4px !important;
    }
    [data-testid="stSidebar"] [data-testid="stExpander"] {
        background: #20252b !important;
    }

    /* ── Inputs ───────────────────────────────────────────────── */
    div[data-baseweb="select"] > div,
    div[data-baseweb="input"] > div,
    div[data-baseweb="textarea"] textarea,
    input, textarea {
        background: var(--bg-card) !important;
        border-color: var(--border) !important;
        color: #e8ecf0 !important;
        border-radius: var(--radius) !important;
    }
    div[data-baseweb="select"] > div {
        color: #F5E8D8 !important;
    }
    div[data-baseweb="select"] svg,
    [data-testid="stSelectbox"] svg {
        color: #c4b8a8 !important;
    }
    /* Dropdown menu */
    [data-baseweb="popover"],
    [data-baseweb="menu"],
    ul[role="listbox"] {
        background: #282828 !important;
        border: 1px solid #3a3a3a !important;
        border-radius: var(--radius) !important;
    }
    [data-baseweb="menu"] li,
    ul[role="listbox"] li {
        color: #F5E8D8 !important;
        background: transparent !important;
    }
    [data-baseweb="menu"] li:hover,
    ul[role="listbox"] li:hover,
    [data-baseweb="menu"] li[aria-selected="true"],
    ul[role="listbox"] li[aria-selected="true"] {
        background: #333333 !important;
        color: #DAA520 !important;
    }
    [data-testid="stCheckbox"] label span {
        color: var(--text-secondary) !important;
    }

    /* ── Section dividers ─────────────────────────────────────── */
    hr { border-color: var(--border) !important; margin: 16px 0 !important; }

    /* ── Info / section cards ─────────────────────────────────── */
    .section-card {
        background: var(--bg-card); border: 1px solid var(--border);
        border-radius: var(--radius-lg); padding: 20px 24px; margin: 8px 0;
    }
    .section-title {
        font-size: 13px; font-weight: 600; color: var(--text-primary);
        font-family: var(--font-body);
        margin-bottom: 12px; display: flex; align-items: center; gap: 8px;
    }
    .section-subtitle {
        font-size: 12px; color: var(--text-secondary); margin-bottom: 16px;
    }

    /* ── Auth card ─────────────────────────────────────────────── */
    .auth-card {
        background: var(--bg-card); border: 1px solid var(--border);
        border-radius: var(--radius-lg); padding: 32px;
        max-width: 520px; margin: 40px auto;
    }
    .auth-card h3 { text-align: center; margin-bottom: 8px !important; }

    /* ── Suggestion pills ─────────────────────────────────────── */
    .suggestion {
        background: var(--bg-hover); border: 1px solid var(--border);
        border-radius: 8px; padding: 10px 14px; margin: 6px 0;
        font-size: 13px; color: var(--text-primary); line-height: 1.5;
    }
    .suggestion.warn { border-left: 3px solid var(--accent-amber); }
    .suggestion.good { border-left: 3px solid var(--accent-green); }
    .suggestion.bad  { border-left: 3px solid var(--accent-red); }

    /* ── Comparison highlight row ─────────────────────────────── */
    .winner-row { background: rgba(16,185,129,0.08) !important; }

    /* ── Responsive spacing ───────────────────────────────────── */
    @media (max-width: 1200px) {
        .main .block-container,
        [data-testid="stMainBlockContainer"] {
            padding-left: 1.5rem !important;
            padding-right: 1.5rem !important;
        }
    }
    @media (max-width: 900px) {
        html, body, .stApp { width: 100%; }
        .main .block-container,
        [data-testid="stMainBlockContainer"] {
            padding: 12px 14px 40px 14px !important;
            max-width: 100% !important;
            width: 100% !important;
        }
        [data-testid="stVerticalBlock"],
        [data-testid="stHorizontalBlock"],
        [data-testid="column"],
        [data-testid="stColumn"] {
            min-width: 0 !important;
            max-width: 100% !important;
        }
        [data-testid="stMainBlockContainer"] [data-testid="stHorizontalBlock"] {
            flex-wrap: wrap !important;
            gap: 0.75rem !important;
        }
        [data-testid="stMainBlockContainer"] [data-testid="stHorizontalBlock"] > [data-testid="column"],
        [data-testid="stMainBlockContainer"] [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
            flex: 1 1 210px !important;
            width: auto !important;
            min-width: 200px !important;
        }
        .app-header {
            display: grid;
            grid-template-columns: 12px minmax(0, 1fr) auto;
            grid-template-areas:
                "dot title badge"
                ". user user";
            align-items: center;
            gap: 7px 10px;
            padding: 14px;
            margin-bottom: 14px;
            box-shadow: none;
        }
        .app-header .live-dot {
            grid-area: dot;
            margin: 0;
            justify-self: center;
        }
        .app-header h1 {
            grid-area: title;
            font-size: 20px !important;
            line-height: 1.1 !important;
        }
        .app-header .status-badge {
            grid-area: badge;
            justify-self: end;
            font-size: 11px;
            padding: 5px 9px;
        }
        .app-header .app-user {
            grid-area: user;
            justify-self: end;
            margin-left: 0;
            max-width: 100%;
            font-size: 11px;
        }
        .stTabs [data-baseweb="tab-list"] {
            overflow-x: auto;
            flex-wrap: nowrap;
            scrollbar-width: none;
            -webkit-overflow-scrolling: touch;
            padding-bottom: 12px;
        }
        .stTabs [data-baseweb="tab-list"]::-webkit-scrollbar {
            display: none;
        }
        .stTabs [data-baseweb="tab"] {
            min-width: max-content;
            padding: 9px 13px;
            scroll-snap-align: start;
        }
        div[data-baseweb="select"] > div,
        div[data-baseweb="input"] > div,
        input, textarea {
            min-height: 44px !important;
            width: 100% !important;
        }
        .stButton > button {
            width: 100% !important;
            min-height: 46px !important;
        }
        [data-testid="stExpander"] details summary {
            min-height: 46px !important;
        }
        .section-card,
        .m-card,
        .signal-card {
            padding: 14px !important;
        }
        [data-testid="stSidebar"] [data-testid="stSidebarContent"] {
            padding: 16px 12px !important;
        }
        [data-testid="stSidebar"] [data-testid="column"],
        [data-testid="stSidebar"] [data-testid="stColumn"] {
            width: 50% !important;
            flex: 1 1 0 !important;
        }
    }
    @media (max-width: 480px) {
        .main .block-container,
        [data-testid="stMainBlockContainer"] {
            padding-left: 8px !important;
            padding-right: 8px !important;
        }
        .app-header {
            grid-template-columns: 10px minmax(0, 1fr) auto;
            padding: 10px;
        }
        .app-header h1 { font-size: 17px !important; }
        [data-testid="stMainBlockContainer"] [data-testid="stHorizontalBlock"] > [data-testid="column"],
        [data-testid="stMainBlockContainer"] [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
            flex-basis: 100% !important;
            min-width: 100% !important;
        }
        .stTabs [data-baseweb="tab"] {
            font-size: 11px;
            padding: 7px 9px;
        }
        .section-title { font-size: 12px; }
        div[data-testid="stMetric"] { padding: 10px 12px; }
        div[data-testid="stMetric"] [data-testid="stMetricValue"] { font-size: 18px !important; }
        .m-card { padding: 12px !important; }
        .m-card .val { font-size: 20px; }
        .stButton > button { font-size: 12px !important; min-height: 44px !important; }
        h1 { font-size: 20px !important; }
        h2 { font-size: 16px !important; }
        h3 { font-size: 14px !important; }
    }

    /* ── Mobile touch targets ─────────────────────────────────── */
    @media (pointer: coarse) {
        .stButton > button { min-height: 48px !important; }
        .stTabs [data-baseweb="tab"] { min-height: 44px; padding: 10px 14px; }
        [data-testid="stCheckbox"] { min-height: 44px; }
        div[data-baseweb="select"] > div { min-height: 48px !important; }
    }
</style>
""")

# ============================================================================
# SESSION STATE
# ============================================================================

def init_state():
    defaults = {
        'authenticated': False,
        'fyers_client': None,
        'fyers_name': '',
        'trader': None,
        'trader_thread': None,
        'running': False,
        'paper_trader': None,
        'paper_running': False,
        'auto_trader': None,
        'selected_instruments': [],
        'bt_results': None,          # backtest results
        'active_tab': 'live',        # which main tab
        'algo_running': False,       # algo trade active
        'algo_mode': 'PAPER',        # algo mode: PAPER or REAL
        'algo_params': None,         # algo strategy params
        'algo_instruments': [],      # algo selected instruments
        'algo_strategy_name': '',    # algo strategy name
        'algo_deploy_time': '',      # algo deploy timestamp
        'algo_qbt_results': None,    # algo quick backtest results
        'algo_multi_tf': False,      # multi-timeframe mode active
        'algo_tf_traders': {},       # {resolution: LiveTrader} for multi-TF
        'algo_tf_list': [],          # list of active TF resolutions
        'algo_paused': False,        # pause state for algo
        'strategy_store': None,      # StrategyStore instance
        'orchestrator': None,        # MasterOrchestrator instance
        'auth_autoconnect_key': '',
        'auth_autoconnect_message': '',
        'auth_auto_connected': False,
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v

init_state()


def get_strategy_store():
    """Get or create the shared StrategyStore instance."""
    if st.session_state.get('strategy_store') is None:
        st.session_state['strategy_store'] = StrategyStore()
    store = st.session_state['strategy_store']
    target_version = int(DEFAULT_PARAMS.get('apex_profile_version', 5) or 5)
    try:
        current_version = int((store.params or {}).get('apex_profile_version', 0) or 0)
    except Exception:
        current_version = 0
    saved_types = {str(t).upper() for t in ((store.params or {}).get('precision_entry_types') or [])}
    if (
        current_version < target_version
        or 'VWAP REVERT' not in saved_types
        or 'apex_regime_thresholds' not in (store.params or {})
        or (store.params or {}).get('tp_mode') == 'pct'
    ):
        store.params.update({
            'blocked_entry_types': DEFAULT_PARAMS.get('blocked_entry_types', ['EMA BOUNCE', 'RETEST']),
            'precision_entry_types': DEFAULT_PARAMS.get('precision_entry_types', ['TL BREAK', 'MOM ENTRY', 'VWAP REVERT', 'ZONE PULL']),
            'precision_regimes': DEFAULT_PARAMS.get('precision_regimes', ['TRENDING', 'BREAKOUT']),
            'precision_mcx_start_hhmm': int(DEFAULT_PARAMS.get('precision_mcx_start_hhmm', 900) or 900),
            'precision_mcx_end_hhmm': int(DEFAULT_PARAMS.get('precision_mcx_end_hhmm', 2300) or 2300),
            'apex_profile_enabled': True,
            'apex_min_confidence': DEFAULT_PARAMS.get('apex_min_confidence', 68),
            'apex_zone_pull_min_confidence': DEFAULT_PARAMS.get('apex_zone_pull_min_confidence', 72),
            'apex_regime_thresholds': DEFAULT_PARAMS.get('apex_regime_thresholds'),
            'apex_vwap_reversion_enabled': DEFAULT_PARAMS.get('apex_vwap_reversion_enabled', True),
            'apex_vwap_deviation_pct': DEFAULT_PARAMS.get('apex_vwap_deviation_pct', 0.5),
            'apex_avwap_enabled': DEFAULT_PARAMS.get('apex_avwap_enabled', True),
            'apex_volume_profile_enabled': DEFAULT_PARAMS.get('apex_volume_profile_enabled', True),
            'apex_premium_target_t1_pct': DEFAULT_PARAMS.get('apex_premium_target_t1_pct', 5.0),
            'apex_premium_target_t2_pct': DEFAULT_PARAMS.get('apex_premium_target_t2_pct', 10.0),
            'apex_premium_target_t3_pct': DEFAULT_PARAMS.get('apex_premium_target_t3_pct', 25.0),
            'tp_mode': DEFAULT_PARAMS.get('tp_mode', 'premium_pct'),
            'precision_end_hhmm': int(DEFAULT_PARAMS.get('precision_end_hhmm', 1505) or 1505),
            'apex_profile_version': target_version,
        })
        store.entry_types = list(DEFAULT_PARAMS.get('precision_entry_types', ['TL BREAK', 'MOM ENTRY', 'VWAP REVERT', 'ZONE PULL']))
        store.save()
    return store


def get_orchestrator():
    """Get or create the MasterOrchestrator instance."""
    if st.session_state.get('orchestrator') is None:
        store = get_strategy_store()
        capital = store.params.get('capital', 100000)
        st.session_state['orchestrator'] = MasterOrchestrator(total_capital=capital)
    return st.session_state['orchestrator']

# ============================================================================
# HELPERS
# ============================================================================

# Backtest data sources
PRESET_INSTRUMENTS = {
    "── Indices ──": None,
    "NIFTY 50": "NSE:NIFTY50-INDEX",
    "BANK NIFTY": "NSE:NIFTYBANK-INDEX",
    "SENSEX": "BSE:SENSEX-INDEX",
    "FINNIFTY": "NSE:FINNIFTY-INDEX",
    "── Commodities ──": None,
    "CRUDE OIL": "MCX:CRUDEOILM",
    "GOLD": "MCX:GOLDM",
    "SILVER": "MCX:SILVERM",
    "NATURAL GAS": "MCX:NATURALGAS",
    "── Stocks ──": None,
    "RELIANCE": "NSE:RELIANCE-EQ",
    "TCS": "NSE:TCS-EQ",
    "HDFC BANK": "NSE:HDFCBANK-EQ",
    "INFOSYS": "NSE:INFY-EQ",
    "ICICI BANK": "NSE:ICICIBANK-EQ",
    "SBI": "NSE:SBIN-EQ",
    "TATAMOTORS": "NSE:TATAMOTORS-EQ",
}

TIMEFRAMES = {
    "1 min": "1", "3 min": "3", "5 min": "5", "15 min": "15",
    "30 min": "30", "1 hour": "60", "4 hour": "240", "Daily": "D", "Weekly": "W",
}

PERIODS = {
    "1 Week": 7, "2 Weeks": 14, "1 Month": 30, "3 Months": 90,
    "6 Months": 180, "1 Year": 365, "2 Years": 730,
}


def get_profile_key(symbol):
    s = symbol.upper()
    if "BANKNIFTY" in s or "NIFTYBANK" in s: return "BANKNIFTY"
    if "FINNIFTY" in s: return "FINNIFTY"
    if "NIFTY" in s: return "NIFTY"
    if "SENSEX" in s: return "SENSEX"
    if "CRUDE" in s: return "CRUDEOIL"
    if "GOLD" in s: return "GOLD"
    if "SILVER" in s: return "SILVER"
    if "NATURALGAS" in s: return "NATURALGAS"
    return "NIFTY"


def fetch_data(fyers, symbol, days_back, interval):
    all_data = []
    end_date = datetime.now()
    remaining = days_back
    chunk = 365 if interval in ("D", "W") else (180 if interval == "240" else 90)
    while remaining > 0:
        fd = min(chunk, remaining)
        sd = end_date - timedelta(days=fd)
        data = {"symbol": symbol, "resolution": interval, "date_format": "1",
                "range_from": sd.strftime("%Y-%m-%d"), "range_to": end_date.strftime("%Y-%m-%d"),
                "cont_flag": "1"}
        resp = fyers.history(data=data)
        if resp.get('candles'):
            all_data.extend(resp['candles'])
        end_date = sd - timedelta(days=1)
        remaining -= fd
    if not all_data:
        return None
    df = pd.DataFrame(all_data, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
    # Fyers returns Unix timestamps; normalize to IST because the rest of the
    # live/algo checks use exchange-local session windows.
    df['date'] = pd.to_datetime(df['timestamp'], unit='s', utc=True).dt.tz_convert('Asia/Kolkata').dt.tz_localize(None)
    df = df.drop(columns=['timestamp']).sort_values('date').drop_duplicates(subset='date').reset_index(drop=True)
    return df


def _is_intraday_interval(interval):
    return str(interval).upper() not in ("D", "W")


def _backtest_fetch_days(period_days, interval, params=None):
    """Fetch warm-up history for intraday tests without expanding trade window."""
    days = max(1, int(period_days or 1))
    if not _is_intraday_interval(interval):
        return days
    warmup_days = 14
    if isinstance(params, dict):
        try:
            warmup_days = max(warmup_days, int(params.get('htf_warmup_days', 12) or 12))
        except Exception:
            pass
    return days + warmup_days


def _trade_start_for_period(df, period_days, interval):
    """Return the first timestamp where entries are allowed for the selected period."""
    if df is None or len(df) == 0 or 'date' not in df.columns:
        return None
    try:
        dates = pd.to_datetime(df['date']).dropna()
        if len(dates) == 0:
            return None
        latest = dates.max()
        days = max(1, int(period_days or 1))
        if _is_intraday_interval(interval) and days <= 14:
            sessions_needed = 5 if days <= 7 else 10
            sessions = sorted(dates.dt.normalize().drop_duplicates().tolist())
            if sessions:
                selected = sessions[-sessions_needed:]
                return pd.Timestamp(selected[0])
        return pd.Timestamp(latest) - timedelta(days=days)
    except Exception:
        return None


def _backtest_strategy_digest(kwargs):
    try:
        return json.dumps(kwargs or {}, sort_keys=True, default=str)
    except Exception:
        return str(kwargs or {})


def load_status(suffix=""):
    fname = f"live_status{suffix}.json" if suffix else "live_status.json"
    sf = os.path.join(LIVE_LOG_DIR, fname)
    if os.path.exists(sf):
        try:
            with open(sf) as f:
                return json.load(f)
        except:
            return None
    return None


def _paper_trader():
    trader = st.session_state.get('paper_trader')
    if trader is None and st.session_state.get('running') and not st.session_state.get('algo_running'):
        trader = st.session_state.get('trader')
    return trader


def _algo_trader():
    return st.session_state.get('auto_trader') or (
        st.session_state.get('trader') if st.session_state.get('algo_running') else None
    )


def _paper_running() -> bool:
    trader = _paper_trader()
    return bool(st.session_state.get('paper_running') or (trader and getattr(trader, 'running', False)))


def _algo_running() -> bool:
    trader = _algo_trader()
    return bool(st.session_state.get('algo_running') or (trader and getattr(trader, 'running', False)))


def _any_trading_running() -> bool:
    return _paper_running() or _algo_running()


def _sync_legacy_trader_slot():
    """Keep old code paths pointed at one active trader without blocking parallel lanes."""
    if _algo_running() and st.session_state.get('auto_trader') is not None:
        st.session_state['trader'] = st.session_state['auto_trader']
    elif _paper_running() and st.session_state.get('paper_trader') is not None:
        st.session_state['trader'] = st.session_state['paper_trader']
    else:
        st.session_state['trader'] = None
    st.session_state['running'] = _any_trading_running()


def _algo_status_suffixes():
    """Return status-file suffixes owned by the Auto Trade lane."""
    if st.session_state.get('algo_multi_tf'):
        tf_list = st.session_state.get('algo_tf_list', []) or []
        suffixes = [f"_algo_{tf}min" for tf in tf_list]
    else:
        suffixes = [ALGO_STATUS_SUFFIX]

    # Also include any existing multi-TF status files so Reports and monitor
    # survive browser refresh before session_state is fully reconstructed.
    try:
        for path in glob.glob(os.path.join(LOG_DIR, "live_status_algo_*min.json")):
            suffix = os.path.basename(path).replace("live_status", "").replace(".json", "")
            suffixes.append(suffix)
    except Exception:
        pass

    seen = set()
    out = []
    for suffix in suffixes:
        if suffix not in seen:
            out.append(suffix)
            seen.add(suffix)
    return out or [ALGO_STATUS_SUFFIX]


def _algo_primary_status():
    """Load the first available Auto Trade status, using algo-specific files."""
    for suffix in _algo_status_suffixes():
        status = load_status(suffix)
        if status:
            return status
    return None


def _all_live_statuses(include_default=False):
    """Load Paper + Auto statuses without mixing their runtime state."""
    suffixes = [PAPER_STATUS_SUFFIX, ALGO_STATUS_SUFFIX] + _algo_status_suffixes()

    statuses = []
    seen = set()
    for suffix in suffixes:
        if suffix in seen:
            continue
        seen.add(suffix)
        status = load_status(suffix)
        if status:
            statuses.append((suffix, status))
    if include_default and not statuses:
        status = load_status()
        if status:
            statuses.append(("", status))
    return statuses


def _combined_live_status(include_default=False):
    """Merge status snapshots for report/log views."""
    statuses = _all_live_statuses(include_default=include_default)
    if not statuses:
        return load_status() if include_default else {}

    combined = {
        'running': any(bool(s.get('running')) for _, s in statuses),
        'paper': all(bool(s.get('paper', True)) for _, s in statuses),
        'mode': 'MIXED' if len(statuses) > 1 else statuses[0][1].get('mode', 'PAPER'),
        'timestamp': max((s.get('timestamp') or '' for _, s in statuses), default=''),
        'last_update': max((s.get('last_update') or '' for _, s in statuses), default=''),
        'instruments': {},
        'completed_trades': [],
        'feed_log': [],
        'order_events': [],
    }

    for suffix, status in statuses:
        lane = 'PAPER' if suffix == PAPER_STATUS_SUFFIX else 'AUTO'
        trade_mode = str(status.get('mode') or ('PAPER' if status.get('paper', True) else 'REAL')).upper()
        for inst_name, inst_data in (status.get('instruments') or {}).items():
            display_inst = _canonical_instrument(inst_name)
            key = display_inst if display_inst not in combined['instruments'] else f"{lane}:{display_inst}"
            combined['instruments'][key] = inst_data
        for trade in status.get('completed_trades') or []:
            if isinstance(trade, dict) and 'mode' not in trade:
                trade = {**trade, 'mode': trade_mode}
            combined['completed_trades'].append(trade)
        combined['feed_log'].extend(status.get('feed_log') or [])
        combined['order_events'].extend(status.get('order_events') or [])

    combined['feed_log'] = combined['feed_log'][-100:]
    combined['order_events'] = combined['order_events'][-100:]
    return combined


def _restore_saved_trader_lane(fyers, suffix, trader_key, running_key, is_algo=False):
    """Restore one trader lane after a browser refresh."""
    if fyers is None or st.session_state.get(trader_key) is not None or st.session_state.get(running_key):
        return False

    try:
        saved = LiveTrader.load_session_state(suffix=suffix)
    except Exception:
        saved = None
    if saved is None:
        return False

    if not bool(saved.get('paper', True)):
        lane = "Auto Trade" if is_algo else "Paper Trade"
        st.warning(
            f"A previous REAL {lane} session was found on disk. For safety it was not "
            "auto-restored. Review broker positions, then start LIVE again if needed."
        )
        return False

    try:
        restored = LiveTrader.restore_from_disk(fyers, suffix=suffix)
    except Exception as e:
        st.warning(f"Could not auto-restore session: {e}")
        return False
    if restored is None:
        return False

    st.session_state[trader_key] = restored
    st.session_state[running_key] = True
    if is_algo:
        st.session_state.setdefault('algo_mode', 'PAPER')
        st.session_state.setdefault('algo_deploy_time', datetime.now().isoformat())
        st.session_state.setdefault('algo_instruments', list(getattr(restored, 'instruments', []) or []))
        st.session_state.setdefault('algo_params', dict(getattr(restored, 'params', {}) or {}))
        try:
            cfg_path = os.path.join(LOG_DIR, f"session_config_{date.today()}.json")
            if os.path.exists(cfg_path):
                with open(cfg_path) as _f:
                    cfg = json.load(_f)
                if cfg.get('was_algo', False):
                    st.session_state['algo_mode'] = cfg.get('mode', 'PAPER')
                    st.session_state['algo_strategy_id'] = cfg.get('strategy_id', st.session_state.get('algo_strategy_id', ''))
                    st.session_state['algo_strategy_name'] = cfg.get('strategy_name', st.session_state.get('algo_strategy_name', 'Strategy'))
                    st.session_state['algo_instruments'] = cfg.get('instruments', st.session_state['algo_instruments'])
                    st.session_state['algo_params'] = cfg.get('params', st.session_state['algo_params'])
                    st.session_state['algo_deploy_time'] = cfg.get('started_at', st.session_state['algo_deploy_time'])
        except Exception:
            pass

    _sync_legacy_trader_slot()
    try:
        t = threading.Thread(target=run_trader_thread,
                             args=(restored, running_key, suffix),
                             daemon=True)
        t.start()
        sw = threading.Thread(target=status_writer_loop,
                              args=(restored, 5, suffix),
                              daemon=True)
        sw.start()
        st.toast("Session restored. Positions and feed log recovered.", icon="✅")
    except Exception as e:
        st.warning(f"Session restored but background thread launch failed: {e}")
    return True


# Column name map: compact → full (supports both old & new CSV formats)
_CSV_COL_MAP = {
    'ts': 'timestamp', 'entry_time': 'timestamp', 'exit_time': 'exit_timestamp',
    'inst': 'instrument', 'dir': 'direction',
    'et': 'entry_type', 'sym': 'option_symbol', 'stk': 'strike',
    'ot': 'opt_type', 'd': 'delta', 'ep': 'entry_price',
    'sl': 'sl_price', 't1': 'tp1_price', 't2': 'tp2_price',
    'xp': 'exit_price', 'xr': 'exit_reason', 'gp': 'gross_pnl',
    'ch': 'charges', 'np': 'net_pnl', 'pp': 'pnl_pct',
    'sc': 'score', 'cf': 'confluence', 'se': 'spot_at_entry',
    'sx': 'spot_at_exit', 'bh': 'bars_held', 'st': 'st_dir',
    'capital': 'capital_deployed', 'cap_pct': 'capital_pct',
    'cap_total': 'capital_total',
}
_INST_EXPAND = {
    'NF': 'NIFTY', 'BN': 'BANKNIFTY', 'SX': 'SENSEX',
    'CO': 'CRUDEOILM', 'CRU': 'CRUDEOIL',
    'NG': 'NATGASM', 'NAT': 'NATURALGAS',
}
_ET_EXPAND = {'TLB': 'TL BREAK', 'ZP': 'ZONE PULL', 'RET': 'RETEST',
              'EMB': 'EMA BOUNCE', 'MOM': 'MOM ENTRY'}
_XR_EXPAND = {'STF': 'ST_FLIP', 'STL': 'STALE', 'SND': 'SESSION_END',
              'EXH': 'EXHAUST', 'MAN': 'MANUAL_STOP', 'CB': 'CIRCUIT_BREAKER',
              'REV': 'REVERSAL_EXIT'}


def _canonical_instrument(value):
    """Normalize instrument labels from status, CSV, DB, and compact feed rows."""
    if value is None:
        return value
    text = str(value).strip()
    if ':' in text and text.split(':', 1)[0] in ('PAPER', 'AUTO', 'REAL', 'LIVE'):
        text = text.split(':', 1)[1]
    return _INST_EXPAND.get(text, text)


def _num(value, default=0.0):
    """Convert a UI/log value to float, treating blanks and NaN as missing."""
    try:
        if value is None:
            return default
        if isinstance(value, str) and not value.strip():
            return default
        if pd.isna(value):
            return default
        return float(value)
    except Exception:
        return default


def get_capital_used(record) -> float:
    """Capital used for a trade/position, with aliases and computed fallback."""
    if record is None:
        return 0.0
    getter = record.get if hasattr(record, 'get') else lambda k, d=None: d
    for key in ('capital_deployed', 'capital_used', 'capital'):
        value = _num(getter(key), 0.0)
        if value > 0:
            return value
    entry_price = _num(getter('entry_premium'), 0.0) or _num(getter('entry_price'), 0.0) or _num(getter('entry'), 0.0)
    qty = _num(getter('qty'), 0.0)
    if qty <= 0:
        lots = _num(getter('lots'), 0.0)
        lot_size = _num(getter('lot_size'), 75.0)
        qty = lots * lot_size
    return round(entry_price * qty, 0) if entry_price > 0 and qty > 0 else 0.0


def get_capital_pct(record) -> float:
    """Capital-used percentage for a trade/position."""
    if record is None:
        return 0.0
    getter = record.get if hasattr(record, 'get') else lambda k, d=None: d
    for key in ('capital_pct', 'cap_pct'):
        value = _num(getter(key), 0.0)
        if value > 0:
            return value
    cap_total = _num(getter('capital_total'), 0.0) or _num(getter('cap_total'), 0.0)
    if cap_total <= 0:
        cap_total = _num(get_algo_params().get('capital'), 100000.0)
    used = get_capital_used(record)
    return (used / cap_total * 100) if cap_total > 0 and used > 0 else 0.0


def _expand_csv(df):
    """Expand compact CSV column names and codes to full names."""
    df = df.rename(columns={k: v for k, v in _CSV_COL_MAP.items() if k in df.columns})
    if 'timestamp' in df.columns and 'entry_time' not in df.columns:
        df['entry_time'] = df['timestamp']
    if 'exit_timestamp' in df.columns and 'exit_time' not in df.columns:
        df['exit_time'] = df['exit_timestamp']
    if 'instrument' in df.columns:
        df['instrument'] = df['instrument'].map(lambda x: _INST_EXPAND.get(x, x))
    if 'entry_type' in df.columns:
        df['entry_type'] = df['entry_type'].map(lambda x: _ET_EXPAND.get(x, x))
    if 'exit_reason' in df.columns:
        df['exit_reason'] = df['exit_reason'].map(lambda x: _XR_EXPAND.get(x, x))
    if 'capital_deployed' not in df.columns:
        df['capital_deployed'] = 0.0
    df['capital_deployed'] = df.apply(get_capital_used, axis=1)
    if 'capital_total' not in df.columns:
        df['capital_total'] = _num(get_algo_params().get('capital'), 100000.0)
    if 'capital_pct' not in df.columns:
        df['capital_pct'] = 0.0
    df['capital_pct'] = df.apply(get_capital_pct, axis=1)
    return df


def _normalize_trade_df(df, default_mode=None):
    """Normalize in-memory/CSV trade rows for monitor display."""
    if df is None or len(df) == 0:
        return pd.DataFrame()
    df = df.copy()
    if 'entry_price' not in df.columns and 'entry_premium' in df.columns:
        df['entry_price'] = df['entry_premium']
    if 'net_pnl' not in df.columns and 'pnl' in df.columns:
        df['net_pnl'] = df['pnl']
    if 'pnl' not in df.columns and 'net_pnl' in df.columns:
        df['pnl'] = df['net_pnl']
    if 'confluence' not in df.columns and 'conf' in df.columns:
        df['confluence'] = df['conf']
    if 'mode' not in df.columns and default_mode:
        df['mode'] = default_mode
    if 'instrument' in df.columns:
        df['instrument'] = df['instrument'].map(_canonical_instrument)
    if 'entry_type' in df.columns:
        df['entry_type'] = df['entry_type'].map(lambda x: _ET_EXPAND.get(x, x))
    if 'exit_reason' in df.columns:
        df['exit_reason'] = df['exit_reason'].map(lambda x: _XR_EXPAND.get(x, x))
    if 'direction' in df.columns:
        def _dir(v):
            s = str(v).upper()
            if s in ('1', '1.0', 'LONG', 'BUY'):
                return 'LONG'
            if s in ('-1', '-1.0', 'SHORT', 'SELL'):
                return 'SHORT'
            return v
        df['direction'] = df['direction'].map(_dir)
    if 'capital_deployed' not in df.columns:
        df['capital_deployed'] = 0.0
    df['capital_deployed'] = df.apply(get_capital_used, axis=1)
    if 'capital_total' not in df.columns:
        df['capital_total'] = _num(get_algo_params().get('capital'), 100000.0)
    if 'capital_pct' not in df.columns:
        df['capital_pct'] = 0.0
    df['capital_pct'] = df.apply(get_capital_pct, axis=1)
    if 'net_pnl' in df.columns:
        computed_result = df['net_pnl'].map(lambda v: 'WIN' if _num(v) > 0 else ('LOSS' if _num(v) < 0 else 'BE'))
        # Display result must match P&L everywhere, even if an older row stored BE.
        df['result'] = computed_result
    return df


def _filter_trade_mode(df, expected_mode=None):
    """Return rows matching PAPER/REAL/AUTO when that mode is known."""
    if df is None or len(df) == 0 or not expected_mode or 'mode' not in df.columns:
        return df
    mode = str(expected_mode).upper()
    mode_mask = df['mode'].fillna('').astype(str).str.upper().str.contains(mode)
    return df[mode_mask].copy() if mode_mask.any() else df


def _dedupe_sort_trades(df):
    """Keep one row per closed trade and sort by exit/entry time."""
    if df is None or len(df) == 0:
        return pd.DataFrame()
    df = _normalize_trade_df(df)
    # CSV strips exchange prefixes from option symbols while SQLite keeps them;
    # use stable trade identity fields for dedupe.
    keys = [c for c in ('entry_time', 'exit_time', 'instrument', 'entry_type') if c in df.columns]
    if keys:
        df = df.drop_duplicates(subset=keys, keep='last')
    sort_col = 'exit_time' if 'exit_time' in df.columns else (
        'entry_time' if 'entry_time' in df.columns else ('timestamp' if 'timestamp' in df.columns else None)
    )
    if sort_col:
        df = df.sort_values(sort_col, kind='stable')
    return df.reset_index(drop=True)


def _status_completed_trades_df(status):
    """Return completed trades from the active status JSON, not only CSV files."""
    trades = (status or {}).get('completed_trades') or []
    if not trades:
        return pd.DataFrame()
    rows = [t for t in trades if isinstance(t, dict)]
    if not rows:
        return pd.DataFrame()
    return _normalize_trade_df(pd.DataFrame(rows), default_mode=(status or {}).get('mode'))


def _monitor_trades_df(status, expected_mode=None):
    """Merge active status trades with today's CSV rows and remove duplicates."""
    frames = []
    csv_df = load_today_trades()
    if len(csv_df) > 0:
        frames.append(_normalize_trade_df(csv_df, default_mode=expected_mode))
    status_df = _status_completed_trades_df(status)
    if len(status_df) > 0:
        frames.append(status_df)
    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames, ignore_index=True, sort=False)
    df = _filter_trade_mode(df, expected_mode)
    return _dedupe_sort_trades(df)


def _trade_stats_by_instrument(trades_df):
    """Closed-trade metrics keyed by instrument for synced cards and dashboard."""
    trades_df = _normalize_trade_df(trades_df)
    if len(trades_df) == 0 or 'instrument' not in trades_df.columns:
        return {}
    pnl_col = 'net_pnl' if 'net_pnl' in trades_df.columns else ('pnl' if 'pnl' in trades_df.columns else None)
    stats = {}
    for inst, sub in trades_df.groupby('instrument', dropna=True):
        if not inst:
            continue
        pnl = sub[pnl_col].map(_num).sum() if pnl_col else 0.0
        gross = sub['gross_pnl'].map(_num).sum() if 'gross_pnl' in sub.columns else pnl
        charges = sub['charges'].map(_num).sum() if 'charges' in sub.columns else max(gross - pnl, 0.0)
        wins = int((sub[pnl_col].map(_num) > 0).sum()) if pnl_col else 0
        losses = int((sub[pnl_col].map(_num) < 0).sum()) if pnl_col else 0
        last = sub.iloc[-1]
        stats[str(inst)] = {
            'daily_pnl': float(pnl),
            'daily_gross_pnl': float(gross),
            'daily_charges': float(charges),
            'trades_today': int(len(sub)),
            'daily_wins': wins,
            'daily_losses': losses,
            'daily_capital_used': float(sum(get_capital_used(row) for _, row in sub.iterrows())),
            'last_entry_time': last.get('entry_time', ''),
            'last_exit_time': last.get('exit_time', ''),
            'last_exit_reason': last.get('exit_reason', '—'),
        }
    return stats


def _sync_instruments_with_trades(instruments, trades_df):
    """Overlay closed-trade totals onto runtime instrument state."""
    synced = {}
    for inst_name, inst_data in (instruments or {}).items():
        synced[_canonical_instrument(inst_name)] = dict(inst_data or {})
    for inst_name, stat in _trade_stats_by_instrument(trades_df).items():
        row = synced.setdefault(inst_name, {'position': None})
        row.update(stat)
    return synced


def _monitor_position_rows(status):
    """Compact row set that explains both open positions and scanning state."""
    rows = []
    for inst_name, inst_data in ((status or {}).get('instruments') or {}).items():
        inst_name = _canonical_instrument(inst_name)
        pos = inst_data.get('position') or {}
        if pos:
            position = f"OPEN {pos.get('dir_str', pos.get('direction', ''))}".strip()
            capital_used = get_capital_used(pos)
            unrealized = _num(pos.get('unrealized_pnl'), 0.0)
        else:
            position = "None"
            capital_used = (
                _num(inst_data.get('capital_deployed'), 0.0)
                or _num(inst_data.get('daily_capital_used'), 0.0)
            )
            unrealized = 0.0
        rows.append({
            'Instrument': inst_name,
            'Position': position,
            'Scan Status': inst_data.get('scan_status') or '—',
            'Detail': inst_data.get('scan_detail') or inst_data.get('last_data_error') or '—',
            'Last Candle': inst_data.get('last_candle_time') or '—',
            'Trades': int(inst_data.get('trades_today', 0) or 0),
            'Net PnL': _num(inst_data.get('daily_pnl'), 0.0),
            'Unrealized': unrealized,
            'Capital Used': capital_used,
        })
    return rows


def _signal_funnel_rows(status):
    """Explain where each instrument's latest setup stopped."""
    rows = []
    oi_map = (status or {}).get('oi_data') or {}
    for inst_name, inst_data in ((status or {}).get('instruments') or {}).items():
        inst_name = _canonical_instrument(inst_name)
        funnel = inst_data.get('signal_funnel') or {}
        audit = inst_data.get('candidate_audit') or {}
        blocked = audit.get('blocked') or {}
        top_block = '—'
        if blocked:
            top_block = max(blocked.items(), key=lambda kv: int(kv[1] or 0))[0]
        oi = oi_map.get(inst_name) or {}
        if oi:
            if oi.get('oi_valid', True) is False:
                flow_state = f"Invalid: {oi.get('invalid_reason', 'missing_open_interest')}"
            elif oi.get('stale'):
                flow_state = "Stale cache"
            else:
                pcr = _num(oi.get('pcr'), 0.0)
                flow_state = f"OK PCR {pcr:.2f}" if pcr else "OK"
        else:
            flow_state = "Not checked"
        rows.append({
            'Instrument': inst_name,
            'Raw': int(funnel.get('raw_candidate', audit.get('raw_candidates', 0)) or 0),
            'Score Pass': int(funnel.get('score_pass', audit.get('eligible_candidates', 0)) or 0),
            'Precision Pass': int(funnel.get('precision_pass', 0) or 0),
            'APEX Pass': int(funnel.get('apex_pass', 0) or 0),
            'Option Selected': int(funnel.get('option_selected', 0) or 0),
            'Trade Placed': int(funnel.get('trade_placed', 0) or 0),
            'Selected Type': funnel.get('selected_type') or '—',
            'Top Block': funnel.get('last_block') or top_block,
            'OI/PCR': flow_state,
            'Detail': inst_data.get('scan_detail') or '—',
        })
    return rows


def _expand_feed_records(records):
    """Expand compact feed-log rows from disk into dashboard-friendly labels."""
    if not records:
        return pd.DataFrame()
    event_expand = {
        'SIG': 'SIGNAL', 'ENT': 'ENTRY', 'EXT': 'EXIT', 'SLP': 'SL_PLACED',
        'TPP': 'TP_PLACED', 'SLH': 'SL_HIT', 'T1H': 'TP1_HIT',
        'T2H': 'TP2_HIT', 'TSL': 'TRAIL_SL', 'CHG': 'CHARGES',
        'CYC': 'CYCLE', 'ERR': 'ERROR', 'INF': 'INFO', 'BLK': 'BLOCKED',
        'SCN': 'SCAN', 'CB': 'CIRCUIT_BREAKER', 'CAN': 'CANDIDATE', 'WSM': 'WS_MARKET',
        'WSO': 'WS_ORDER', 'WST': 'WS_TRADE', 'WSP': 'WS_POSITION',
        'REG': 'REGIME',
    }
    rows = []
    for rec in records:
        if not isinstance(rec, dict):
            continue
        if 'timestamp' in rec or 'event' in rec:
            rows.append(rec)
        else:
            rows.append({
                'timestamp': rec.get('t'),
                'instrument': _INST_EXPAND.get(rec.get('i'), rec.get('i')),
                'event': event_expand.get(rec.get('e'), rec.get('e')),
                'message': rec.get('m'),
                'details': rec.get('d'),
            })
    return pd.DataFrame(rows)


def _expand_db_trade_rows(rows):
    """Expand TradeDB rows, including useful fields stored in the extra JSON blob."""
    if not rows:
        return pd.DataFrame()
    expanded = []
    for row in rows:
        item = dict(row)
        extra = {}
        try:
            extra = json.loads(item.get('extra') or '{}')
        except Exception:
            extra = {}
        for key in (
            'entry_premium', 'exit_premium', 'sl_price', 'tp1_price', 'tp2_price',
            'current_sl', 'bars_held', 'max_bars', 'spot_entry', 'spot_exit',
            'result', 'exit_reason', 'conf', 'delta',
        ):
            if key in extra and item.get(key) in (None, ''):
                item[key] = extra[key]
        if item.get('entry_price') in (None, ''):
            item['entry_price'] = item.get('entry_premium')
        if item.get('exit_price') in (None, ''):
            item['exit_price'] = item.get('exit_premium')
        if item.get('sl_initial') in (None, ''):
            item['sl_initial'] = item.get('sl_price')
        if item.get('tp1') in (None, ''):
            item['tp1'] = item.get('tp1_price')
        if item.get('tp2') in (None, ''):
            item['tp2'] = item.get('tp2_price')
        if item.get('confluence') in (None, ''):
            item['confluence'] = item.get('conf')
        expanded.append(item)
    return pd.DataFrame(expanded)


def _trade_date_str(value=None):
    """Return YYYY-MM-DD for date-like values used by reports and log loaders."""
    if value is None:
        return date.today().strftime("%Y-%m-%d")
    try:
        if isinstance(value, datetime):
            return value.date().isoformat()
        if isinstance(value, date):
            return value.isoformat()
        return pd.to_datetime(value).date().isoformat()
    except Exception:
        return str(value)[:10]


def load_trades_for_date(trade_date=None):
    trade_date = _trade_date_str(trade_date)
    frames = []

    # Primary source for legacy/backward compatibility: per-instrument CSV rows.
    pattern = os.path.join(LOG_DIR, f"uimp_live_*_{trade_date}.csv")
    files = glob.glob(pattern)
    for f in files:
        try:
            df = _expand_csv(pd.read_csv(f))
            if len(df) > 0:
                frames.append(df)
        except Exception:
            pass

    # Stable source for paper/auto reports: SQLite trade store. This survives
    # status-file resets and browser refreshes, and prevents missing rows when a
    # CSV write is delayed or not picked up by glob.
    try:
        from uimp_core.state.trade_db import TradeDB
        db_rows = TradeDB(Path(LIVE_LOG_DIR) / "trades.db").query_date(trade_date)
        db_df = _expand_db_trade_rows(db_rows)
        if len(db_df) > 0:
            frames.append(_normalize_trade_df(db_df))
    except Exception:
        pass

    if not frames:
        return pd.DataFrame()

    df = pd.concat(frames, ignore_index=True, sort=False)
    return _dedupe_sort_trades(df)


def load_today_trades():
    return load_trades_for_date(date.today())


def load_all_history():
    pattern = os.path.join(LOG_DIR, "uimp_live_*.csv")
    files = sorted(glob.glob(pattern))
    frames = []
    dates_seen = []
    for f in files:
        try:
            # Extract date from filename: uimp_live_INST_YYYY-MM-DD.csv
            fname = os.path.basename(f)
            parts = fname.replace(".csv", "").split("_")
            # Usually the last part is the date
            file_date = parts[-1] if len(parts) >= 3 else None
            if file_date:
                dates_seen.append(file_date)
            
            df = _expand_csv(pd.read_csv(f))
            if len(df) > 0:
                # If timestamp contains only time, prepend the file date
                if file_date and 'timestamp' in df.columns:
                    def _fix_ts(val):
                        if not isinstance(val, str) or not val: return val
                        # If string is short (just time like 10:45:58 or 13:45:30), prepend date
                        if len(val.strip()) <= 12:
                            return f"{file_date} {val.strip()}"
                        return val
                    df['timestamp'] = df['timestamp'].apply(_fix_ts)
                frames.append(df)
        except:
            pass

    # SQLite is the durable trade store. Add it to history so old CSV gaps and
    # status resets do not make reports disagree with the Paper Trade tab.
    try:
        from uimp_core.state.trade_db import TradeDB
        start = min(dates_seen) if dates_seen else "1970-01-01"
        db_rows = TradeDB(Path(LIVE_LOG_DIR) / "trades.db").query_range(start, date.today().isoformat())
        db_df = _expand_db_trade_rows(db_rows)
        if len(db_df) > 0:
            frames.append(db_df)
    except Exception:
        pass

    if not frames:
        return pd.DataFrame()
    return _dedupe_sort_trades(pd.concat(frames, ignore_index=True, sort=False))


def save_session_snapshot():
    today = date.today().strftime("%Y-%m-%d")
    snapshot = {
        'date': today,
        'instruments': st.session_state.get('selected_instruments', []),
        'params': DEFAULT_PARAMS,
        'status': _combined_live_status(include_default=True),
        'saved_at': datetime.now().isoformat(),
    }
    snap_file = os.path.join(HISTORY_DIR, f"session_{today}.json")
    atomic_write_json(snap_file, snapshot, indent=2)


def get_market_status():
    now = datetime.now()
    ist_time = now.hour * 100 + now.minute
    status = {}
    for name, inst in INSTRUMENTS.items():
        exchange = inst.get('exchange', 'NSE')
        sess = SESSION_TIMES.get(exchange, SESSION_TIMES['NSE'])
        is_open = sess['market_open'] <= ist_time <= sess['market_close']
        status[name] = {
            'open': is_open,
            'exchange': exchange,
            'hours': f"{sess['market_open']//100}:{sess['market_open']%100:02d} - {sess['market_close']//100}:{sess['market_close']%100:02d}",
            'closes_at': sess['market_close'],
        }
    return status


def run_trader_thread(trader, state_key="running", session_suffix=""):
    try:
        trader.run(poll_interval=60)
    except Exception as e:
        import traceback
        traceback.print_exc()
    finally:
        if state_key:
            if state_key == 'algo_running' and st.session_state.get('algo_multi_tf'):
                peers = [
                    t for t in st.session_state.get('algo_tf_traders', {}).values()
                    if t is not trader and getattr(t, 'running', False)
                ]
                if peers:
                    st.session_state['auto_trader'] = peers[0]
                st.session_state[state_key] = bool(peers)
            else:
                st.session_state[state_key] = False
        _sync_legacy_trader_slot()
        try:
            LiveTrader.clear_session_state(suffix=session_suffix)
        except Exception:
            pass


def status_writer_loop(trader, interval=5, suffix=""):
    while trader.running:
        save_live_status(trader, suffix=suffix)
        time.sleep(interval)
    save_live_status(trader, suffix=suffix)


# ============================================================================
# AUTO-REPORT GENERATOR
# ============================================================================

def generate_eod_report(report_date=None):
    """Generate end-of-day markdown report with full trade details."""
    today_str = _trade_date_str(report_date)
    trades_df = load_trades_for_date(today_str)
    status = _combined_live_status(include_default=True)

    lines = []
    lines.append(f"# UIMP V10 — Daily Report: {today_str}")
    lines.append(f"Generated: {datetime.now().strftime('%Y-%m-%d %I:%M:%S %p IST')}\n")

    if len(trades_df) > 0:
        pnl_col = 'net_pnl' if 'net_pnl' in trades_df.columns else 'pnl'
        total = len(trades_df)
        wins = int((trades_df[pnl_col] > 0).sum()) if pnl_col in trades_df.columns else 0
        losses = int((trades_df[pnl_col] < 0).sum()) if pnl_col in trades_df.columns else 0
        be = total - wins - losses
        total_pnl = trades_df[pnl_col].sum() if pnl_col in trades_df.columns else 0
        total_charges = trades_df['charges'].sum() if 'charges' in trades_df.columns else 0
        gross_pnl = trades_df['gross_pnl'].sum() if 'gross_pnl' in trades_df.columns else total_pnl
        wr = wins / total * 100 if total > 0 else 0
        total_capital = trades_df['capital_deployed'].sum() if 'capital_deployed' in trades_df.columns else 0
        total_lots = trades_df['lots'].sum() if 'lots' in trades_df.columns else total

        lines.append("## Session Summary\n")
        lines.append(f"| Metric | Value |")
        lines.append(f"|--------|-------|")
        lines.append(f"| Total Trades | {total} |")
        lines.append(f"| Win / Loss / BE | {wins}W / {losses}L / {be}BE |")
        lines.append(f"| Win Rate | {wr:.1f}% |")
        lines.append(f"| Total Lots Traded | {total_lots} |")
        lines.append(f"| Total Capital Used | ₹{total_capital:,.0f} |")
        lines.append(f"| Gross P&L | ₹{gross_pnl:+,.0f} |")
        lines.append(f"| Total Charges (Fyers) | ₹{total_charges:,.0f} |")
        lines.append(f"| **Net P&L** | **₹{total_pnl:+,.0f}** |")
        lines.append("")

        # Trade-by-trade detail
        lines.append("## Trade Log (Detailed)\n")
        lines.append("| # | Entry Time | Exit Time | Instrument | Direction | Lots | Capital Used | Cap % | Entry ₹ | Exit ₹ | Gross | Charges | Net | Exit Reason | Bars | SL Trail |")
        lines.append("|---|-----------|----------|------------|-----------|------|--------------|-------|---------|--------|-------|---------|-----|-------------|------|----------|")

        for idx, row in trades_df.iterrows():
            # Format times to 12-hour
            entry_t = '—'
            exit_t = '—'
            for col_name, var_name in [('entry_time', 'entry_t'), ('exit_time', 'exit_t')]:
                if col_name in row and row[col_name]:
                    try:
                        t_val = pd.to_datetime(row[col_name])
                        if var_name == 'entry_t':
                            entry_t = t_val.strftime('%I:%M:%S %p')
                        else:
                            exit_t = t_val.strftime('%I:%M:%S %p')
                    except Exception:
                        if var_name == 'entry_t':
                            entry_t = str(row[col_name])[-8:]
                        else:
                            exit_t = str(row[col_name])[-8:]

            inst = row.get('instrument', '—')
            direction = row.get('direction', '—')
            lots = row.get('lots', 1)
            qty = row.get('qty', lots * 75)
            capital = get_capital_used(row)
            capital_pct = get_capital_pct(row)
            entry_p = row.get('entry_price', 0)
            exit_p = row.get('exit_price', 0)
            gross = row.get('gross_pnl', 0)
            charges = row.get('charges', 0)
            net = row.get(pnl_col, 0)
            reason = row.get('exit_reason', '—')
            bars = row.get('bars_held', row.get('bars', '—'))
            max_bars = row.get('max_bars', 12)

            # SL trail info
            sl_init = row.get('sl_initial', row.get('sl_price', 0))
            sl_final = row.get('sl_final', row.get('current_sl', sl_init))
            if sl_init and sl_final:
                sl_trail = f"{sl_init:.0f}→{sl_final:.0f}"
            else:
                sl_trail = '—'

            lines.append(
                f"| {idx+1} | {entry_t} | {exit_t} | {inst} | {direction} | "
                f"{lots} ({qty}qty) | ₹{capital:,.0f} | {capital_pct:.1f}% | {entry_p:.2f} | {exit_p:.2f} | "
                f"₹{gross:+,.0f} | ₹{charges:.0f} | ₹{net:+,.0f} | {reason} | "
                f"{bars}/{max_bars} | {sl_trail} |"
            )
        lines.append("")

        # Best & worst trades
        if pnl_col in trades_df.columns:
            best_idx = trades_df[pnl_col].idxmax()
            worst_idx = trades_df[pnl_col].idxmin()
            best = trades_df.loc[best_idx]
            worst = trades_df.loc[worst_idx]

            lines.append("## Best & Worst Trades\n")
            best_entry_t = '—'
            try:
                best_entry_t = pd.to_datetime(best.get('entry_time', '')).strftime('%I:%M %p')
            except Exception:
                pass
            worst_entry_t = '—'
            try:
                worst_entry_t = pd.to_datetime(worst.get('entry_time', '')).strftime('%I:%M %p')
            except Exception:
                pass
            lines.append(f"**Best**: {best.get('instrument', '?')} {best.get('direction', '')} "
                        f"@ {best_entry_t} | {best.get('lots',1)} lot(s) | "
                        f"Exit: {best.get('exit_reason','—')} | **₹{best[pnl_col]:+,.0f}**")
            lines.append(f"**Worst**: {worst.get('instrument', '?')} {worst.get('direction', '')} "
                        f"@ {worst_entry_t} | {worst.get('lots',1)} lot(s) | "
                        f"Exit: {worst.get('exit_reason','—')} | **₹{worst[pnl_col]:+,.0f}**")
            lines.append("")

        # By instrument
        if 'instrument' in trades_df.columns:
            lines.append("## Performance by Instrument\n")
            lines.append("| Instrument | Trades | Lots | W/L | Net P&L | Charges | Capital Used | Cap % |")
            lines.append("|------------|--------|------|-----|---------|---------|-------------|------|")
            # Capital baseline for % column — use the largest capital_total seen,
            # else fall back to the configured strategy capital.
            session_cap = 0
            try:
                if 'capital_total' in trades_df.columns:
                    session_cap = float(trades_df['capital_total'].max() or 0)
            except Exception:
                pass
            if session_cap <= 0:
                session_cap = float(get_algo_params().get('capital', 100000))
            for inst in trades_df['instrument'].unique():
                sub = trades_df[trades_df['instrument'] == inst]
                inst_pnl = sub[pnl_col].sum() if pnl_col in sub.columns else 0
                inst_charges = sub['charges'].sum() if 'charges' in sub.columns else 0
                inst_wins = int((sub[pnl_col] > 0).sum()) if pnl_col in sub.columns else 0
                inst_losses = int((sub[pnl_col] < 0).sum()) if pnl_col in sub.columns else 0
                inst_lots = sub['lots'].sum() if 'lots' in sub.columns else len(sub)
                inst_capital = sub['capital_deployed'].sum() if 'capital_deployed' in sub.columns else 0
                # Average cap %: prefer recorded `capital_pct`, else compute against baseline
                if 'capital_pct' in sub.columns and len(sub) > 0:
                    avg_cap_pct = float(sub['capital_pct'].mean() or 0)
                elif session_cap > 0:
                    avg_cap_pct = (inst_capital / len(sub) / session_cap * 100) if len(sub) else 0
                else:
                    avg_cap_pct = 0
                lines.append(f"| {inst} | {len(sub)} | {inst_lots} | {inst_wins}/{inst_losses} | "
                           f"₹{inst_pnl:+,.0f} | ₹{inst_charges:,.0f} | ₹{inst_capital:,.0f} | "
                           f"{avg_cap_pct:.1f}% |")
            lines.append("")

        # By entry type
        if 'entry_type' in trades_df.columns:
            lines.append("## Entry Type Effectiveness\n")
            lines.append("| Entry Type | Trades | Win Rate | Avg P&L | Avg Bars |")
            lines.append("|------------|--------|----------|---------|----------|")
            for et in trades_df['entry_type'].unique():
                sub = trades_df[trades_df['entry_type'] == et]
                et_wins = int((sub[pnl_col] > 0).sum()) if pnl_col in sub.columns else 0
                et_wr = et_wins / len(sub) * 100 if len(sub) > 0 else 0
                et_avg = sub[pnl_col].mean() if pnl_col in sub.columns else 0
                et_bars = sub['bars_held'].mean() if 'bars_held' in sub.columns else (sub['bars'].mean() if 'bars' in sub.columns else 0)
                lines.append(f"| {et} | {len(sub)} | {et_wr:.0f}% | ₹{et_avg:+,.0f} | {et_bars:.1f} |")
            lines.append("")

        # By exit reason
        if 'exit_reason' in trades_df.columns:
            lines.append("## Exit Reason Analysis\n")
            lines.append("| Exit Reason | Count | Win Rate | Avg P&L |")
            lines.append("|-------------|-------|----------|---------|")
            for er in trades_df['exit_reason'].unique():
                sub = trades_df[trades_df['exit_reason'] == er]
                er_wins = int((sub[pnl_col] > 0).sum()) if pnl_col in sub.columns else 0
                er_wr = er_wins / len(sub) * 100 if len(sub) > 0 else 0
                er_avg = sub[pnl_col].mean() if pnl_col in sub.columns else 0
                lines.append(f"| {er} | {len(sub)} | {er_wr:.0f}% | ₹{er_avg:+,.0f} |")
            lines.append("")

        # Charges breakdown
        lines.append("## Charges Summary (Fyers F&O)\n")
        lines.append(f"| Item | Amount |")
        lines.append(f"|------|--------|")
        lines.append(f"| Total Charges | ₹{total_charges:,.0f} |")
        lines.append(f"| Per Trade Average | ₹{total_charges/total:,.0f} |" if total > 0 else "")
        lines.append(f"| Charges as % of Gross | {total_charges/abs(gross_pnl)*100:.1f}% |" if abs(gross_pnl) > 0 else "")
        lines.append("")

    else:
        lines.append("## Summary\n")
        lines.append(f"No trades executed for {today_str}.\n")

    # Backtest comparison (if backtest was run today)
    bt = st.session_state.get('bt_results')
    if bt:
        bt_trades = bt.get('trades', [])
        if bt_trades:
            bt_df = pd.DataFrame(bt_trades)
            bt_total = len(bt_df)
            bt_wins = int((bt_df['result'] == 'WIN').sum())
            bt_wr = bt_wins / bt_total * 100 if bt_total > 0 else 0

            lines.append("## Backtest vs Live Comparison\n")
            lines.append("| Metric | Backtest | Live |")
            lines.append("|--------|----------|------|")
            lines.append(f"| Trades | {bt_total} | {total if len(trades_df) > 0 else 0} |")
            lines.append(f"| Win Rate | {bt_wr:.1f}% | {wr:.1f}% |" if len(trades_df) > 0 else
                        f"| Win Rate | {bt_wr:.1f}% | — |")
            lines.append("")

    lines.append("---")
    lines.append(f"*Report generated by UIMP V10 Unified Platform*")

    report_text = "\n".join(lines)

    # Save to file
    report_file = os.path.join(REPORTS_DIR, f"report_{today_str}.md")
    with open(report_file, 'w') as f:
        f.write(report_text)

    # Keep the machine-readable report in sync with the markdown report. Older
    # auto-generated JSON files could stay stale after rebuilding a past date.
    trades_json = _normalize_trade_df(trades_df).to_dict('records') if len(trades_df) > 0 else []
    if len(trades_df) > 0:
        pnl_col_json = 'net_pnl' if 'net_pnl' in trades_df.columns else 'pnl'
        net_pnl_json = float(trades_df[pnl_col_json].map(_num).sum()) if pnl_col_json in trades_df.columns else 0.0
        gross_pnl_json = float(trades_df['gross_pnl'].map(_num).sum()) if 'gross_pnl' in trades_df.columns else net_pnl_json
        charges_json = float(trades_df['charges'].map(_num).sum()) if 'charges' in trades_df.columns else 0.0
        wins_json = int((trades_df[pnl_col_json].map(_num) > 0).sum()) if pnl_col_json in trades_df.columns else 0
        losses_json = int((trades_df[pnl_col_json].map(_num) < 0).sum()) if pnl_col_json in trades_df.columns else 0
    else:
        net_pnl_json = gross_pnl_json = charges_json = 0.0
        wins_json = losses_json = 0
    report_json_file = os.path.join(REPORTS_DIR, f"report_{today_str}.json")
    with open(report_json_file, 'w') as f:
        json.dump({
            'date': today_str,
            'mode': 'PAPER',
            'total_trades': len(trades_json),
            'total_wins': wins_json,
            'total_losses': losses_json,
            'win_rate': (wins_json / len(trades_json) * 100) if trades_json else 0,
            'gross_pnl': gross_pnl_json,
            'total_charges': charges_json,
            'net_pnl': net_pnl_json,
            'trades': trades_json,
            'generated': datetime.now().isoformat(),
        }, f, indent=2, default=str)

    return report_text, report_file


# ============================================================================
# AUTHENTICATION (shared between backtest and live)
# ============================================================================

def _auth_profile_ok(profile):
    if not isinstance(profile, dict):
        return False
    data = profile.get('data')
    return profile.get('s') == 'ok' or profile.get('code') == 200 or isinstance(data, dict)


def _auth_profile_name(profile):
    data = profile.get('data') if isinstance(profile, dict) else {}
    if not isinstance(data, dict):
        data = {}
    return (
        data.get('name') or data.get('display_name') or data.get('fy_id') or
        data.get('id') or 'Connected'
    )


def _infer_app_id_from_token(token):
    if not token or ':' not in token:
        return ''
    head = token.split(':', 1)[0].strip()
    if head and len(head) <= 32:
        return head
    return ''


def _fyers_token_from_env():
    token = os.environ.get("FYERS_ACCESS_TOKEN") or os.environ.get("UIMP_FYERS_ACCESS_TOKEN")
    return token.strip() if token else ''


def _connect_validated_fyers_token(token, app_id, source='saved_token'):
    token = (token or '').strip()
    app_id = (app_id or _infer_app_id_from_token(token) or '').strip()
    if not token:
        return False, '', "No token found."
    if not app_id:
        return False, '', "Saved token found, but FYERS App ID is missing."

    fyers = fyersModel.FyersModel(client_id=app_id, token=token, is_async=False, log_path="")
    profile = fyers.get_profile()
    if not _auth_profile_ok(profile):
        msg = profile.get('message', 'Profile validation failed') if isinstance(profile, dict) else str(profile)
        return False, '', msg

    name = _auth_profile_name(profile)
    st.session_state['fyers_client'] = fyers
    st.session_state['authenticated'] = True
    st.session_state['fyers_name'] = name
    st.session_state['auth_auto_connected'] = source != 'manual_token'
    st.session_state['auth_autoconnect_message'] = ''
    save_token({
        'access_token': token,
        'validated': True,
        'validated_at': datetime.now().isoformat(),
        'profile_name': name,
        'app_id': app_id,
        'source': source,
    })
    return True, name, ''


def _try_auto_connect_saved_token(force=False):
    if not FYERS_OK or st.session_state.get('authenticated'):
        return bool(st.session_state.get('authenticated'))

    config = load_config()
    env_token = _fyers_token_from_env()
    token = env_token or load_token()
    if not token:
        return False

    app_id = config.get('app_id') or _infer_app_id_from_token(token)
    connect_key = f"{app_id}:{token[:12]}:{len(token)}"
    if not force and st.session_state.get('auth_autoconnect_key') == connect_key:
        return False
    st.session_state['auth_autoconnect_key'] = connect_key

    try:
        ok, name, error = _connect_validated_fyers_token(
            token, app_id, source='env_token' if env_token else 'saved_token')
        if ok:
            st.session_state['auth_autoconnect_message'] = f"Auto-connected as {name}"
            return True
        st.session_state['auth_autoconnect_message'] = error
    except Exception as e:
        st.session_state['auth_autoconnect_message'] = f"Saved token could not be validated: {e}"
    return False


def render_auth():
    if not FYERS_OK:
        st.error("fyers-apiv3 not installed. Run: `pip install fyers-apiv3`")
        return

    config = load_config()
    browser_login_defaults = {
        'auth_app_id_input': config.get('app_id', ''),
        'auth_secret_key_input': config.get('secret_key', ''),
        'auth_redirect_uri_input': config.get('redirect_uri', 'https://fyers.in/'),
    }
    for _auth_key, _auth_default in browser_login_defaults.items():
        if _auth_key not in st.session_state:
            st.session_state[_auth_key] = _auth_default

    st.markdown("""
    <div class="auth-card">
        <h3>Connect to Fyers</h3>
        <p style="text-align:center; color:var(--text-secondary); font-size:13px; margin-bottom:0;">
            Paste your access token or complete browser login to get started.
        </p>
    </div>
    """, unsafe_allow_html=True)

    auth_msg = st.session_state.get('auth_autoconnect_message')
    if auth_msg:
        st.warning(auth_msg)

    _, auth_col, _ = st.columns([1, 2, 1])
    with auth_col:
        tab1, tab2 = st.tabs(["Paste Token", "Browser Login"])

        with tab1:
            st.markdown("")
            token = st.text_input("Access token", type="password", key="token_input",
                                  placeholder="Paste your Fyers access token")
            if st.button("Connect", width='stretch', type="primary", key="btn_token"):
                if token.strip():
                    try:
                        ok, name, error = _connect_validated_fyers_token(
                            token.strip(), config.get('app_id', ''), source='manual_token')
                        if ok:
                            st.success(f"Connected as **{name}**")
                            time.sleep(0.5)
                            st.rerun()
                        else:
                            st.error(f"Token invalid: {error}")
                    except Exception as e:
                        st.error(f"Connection error: {e}")
                else:
                    st.warning("Paste your token above")

        with tab2:
            st.markdown("")
            app_id = st.text_input("App ID", key="auth_app_id_input", placeholder="XXXX-100")
            secret = st.text_input("Secret Key", key="auth_secret_key_input",
                                   type="password", placeholder="Your secret key")
            redirect = st.text_input("Redirect URI", key="auth_redirect_uri_input")

            if st.button("Generate Login URL", width='stretch', key="btn_gen_url"):
                if app_id and secret:
                    save_config({'app_id': app_id.strip(), 'secret_key': secret.strip(),
                                 'redirect_uri': redirect.strip()})
                    try:
                        session = fyersModel.SessionModel(
                            client_id=app_id.strip(), secret_key=secret.strip(),
                            redirect_uri=redirect.strip(), response_type="code",
                            grant_type="authorization_code"
                        )
                        auth_url = session.generate_authcode()
                        st.session_state['auth_session'] = session
                        st.markdown(f"[Open Fyers Login]({auth_url})")
                        st.caption("After login, paste the full redirect URL below.")
                    except Exception as e:
                        st.error(f"Error: {e}")
                else:
                    st.warning("Enter App ID and Secret Key")

            redirect_url = st.text_input("Redirect URL after login", key="redirect_url_input",
                                         placeholder="Paste the full URL from browser")
            if st.button("Complete Login", width='stretch', type="primary", key="btn_complete"):
                if redirect_url and 'auth_session' in st.session_state:
                    from urllib.parse import urlparse, parse_qs
                    parsed = urlparse(redirect_url)
                    params = parse_qs(parsed.query)
                    auth_code = params.get('auth_code', [None])[0]
                    if not auth_code and 's=' in redirect_url:
                        auth_code = redirect_url.split('s=')[1].split('&')[0]
                    if not auth_code and 'code=' in redirect_url:
                        auth_code = redirect_url.split('code=')[1].split('&')[0]

                    if auth_code:
                        try:
                            sess = st.session_state['auth_session']
                            sess.set_token(auth_code)
                            resp = sess.generate_token()
                            if resp.get('s') == 'ok' or 'access_token' in resp:
                                token = resp['access_token']
                                cfg = load_config()
                                ok, name, error = _connect_validated_fyers_token(
                                    token, cfg.get('app_id', ''), source='browser_login')
                                if ok:
                                    st.success(f"Connected as **{name}**")
                                    time.sleep(0.5)
                                    st.rerun()
                                else:
                                    st.error(f"Token generated but profile check failed: {error}")
                            else:
                                st.error(f"Token failed: {resp}")
                        except Exception as e:
                            st.error(f"Login error: {e}")
                    else:
                        st.error("Could not find auth_code in URL.")


# ============================================================================
# SHARED STRATEGY EDITOR (sidebar)
# ============================================================================

def _render_perf_hud():
    """Tiny performance HUD in the sidebar — surfaces the perf wins from
    TECH_STACK_ANALYSIS so the user can verify them at a glance.
    """
    # Detect optional accelerators
    try:
        import numba  # noqa: F401
        numba_status = ('✓ enabled', '#22c55e')
    except ImportError:
        numba_status = ('off (install numba)', '#f59e0b')
    try:
        from streamlit_autorefresh import st_autorefresh  # noqa: F401
        autoref_status = ('✓ enabled', '#22c55e')
    except ImportError:
        autoref_status = ('off (install streamlit-autorefresh)', '#f59e0b')

    # Cache hit count for live-data fetcher (Streamlit doesn't expose stats
    # so we count via session_state)
    cache_age = None
    ts = st.session_state.get('paper_live_data_ts')
    if ts:
        try:
            cache_age = int((datetime.now() - datetime.fromisoformat(ts)).total_seconds())
        except Exception:
            pass

    # Last live-status write timestamp (if a trader has been running)
    status_age = None
    try:
        s_path = os.path.join(LOG_DIR, "live_status.json")
        if os.path.exists(s_path):
            mtime = os.path.getmtime(s_path)
            status_age = int(time.time() - mtime)
    except Exception:
        pass

    cache_line = (f"{cache_age}s ago" if cache_age is not None else "—")
    status_line = (f"{status_age}s ago" if status_age is not None else "no session")

    with st.sidebar:
        with st.expander("⚡ Performance", expanded=False):
            st.markdown(
                f'<div style="font-size:11px;color:#aaa;line-height:1.7;">'
                f'<div>Numba JIT (SuperTrend): '
                f'<b style="color:{numba_status[1]};">{numba_status[0]}</b></div>'
                f'<div>Auto-refresh (10s monitor): '
                f'<b style="color:{autoref_status[1]};">{autoref_status[0]}</b></div>'
                f'<div>Atomic state writes: <b style="color:#22c55e;">✓ enabled</b></div>'
                f'<div>Live-data cache: <b style="color:#90caf9;">{cache_line}</b></div>'
                f'<div>Status file age: <b style="color:#90caf9;">{status_line}</b></div>'
                f'</div>'
                f'<div style="font-size:10px;color:#666;margin-top:6px;">'
                f'Optional perf deps: <code>pip install -e ".[perf]"</code>'
                f'</div>',
                unsafe_allow_html=True)


def _render_strategy_editor():
    """Render the shared strategy editor in sidebar."""
    store = get_strategy_store()
    p = store.params

    # Tiny perf HUD at the top of the sidebar
    _render_perf_hud()

    with st.sidebar:
        st.markdown("#### Strategy")
        st.caption(f"Synced across all tabs")

        # Strategy name + preset in one row
        new_name = st.text_input("Name", value=store.name, key="ss_name",
                                 label_visibility="collapsed", placeholder="Strategy name")
        if new_name != store.name:
            store.name = new_name
            store.save()

        preset_choice = st.selectbox("Preset", ["-- Keep Current --"] + list(ALGO_PRESETS.keys()),
                                      index=0, key="ss_preset", label_visibility="collapsed")
        if preset_choice != "-- Keep Current --":
            preset = ALGO_PRESETS[preset_choice]
            if preset:
                store.params.update(preset)
                if 'entry_types' in preset:
                    store.entry_types = preset['entry_types']
                    store.params['precision_entry_types'] = list(preset['entry_types'])
                store.save()
                st.rerun()

        # ── Signal Filters ──
        with st.expander("Signal Filters", expanded=False):
            new_minconf = st.slider("Min Confluence", 2, 8, p.get('min_confluence', 5), key="ss_minconf")
            new_minscore = st.slider("Min Score", 0, 60, p.get('min_score', 25), step=5, key="ss_minscore")
            new_minadx = st.slider("Min ADX", 10, 35, p.get('min_adx', 20), key="ss_minadx")
            new_minconftl = st.slider("Min Conf TL/Retest", 1, 6, p.get('min_conf_tl', 4), key="ss_minconftl")

        # ── Risk & Targets ──
        with st.expander("Risk & Targets", expanded=False):
            new_slatr = st.slider("SL ATR", 0.5, 3.0, p.get('sl_atr_mult', 1.5), step=0.1, key="ss_slatr")
            new_tp1 = st.slider("TP1 R:R", 0.5, 3.0, p.get('tp1_mult', 1.0), step=0.5, key="ss_tp1")
            new_tp2 = st.slider("TP2 R:R", 1.0, 5.0, p.get('tp2_mult', 2.0), step=0.5, key="ss_tp2")
            new_max = st.slider("MAX R:R", 1.5, 8.0, p.get('max_mult', 3.0), step=0.5, key="ss_max")
            new_trail = st.slider("Trail ATR", 1.0, 4.0, p.get('trail_atr_mult', 2.0), step=0.1, key="ss_trail")
            new_max_opt_loss = st.slider("Max Option Loss %", 5, 50,
                                          int(p.get('max_option_loss_pct', 20)),
                                          step=5, key="ss_max_opt_loss")

        # ── Trade Controls ──
        with st.expander("Trade Controls", expanded=False):
            new_maxloss = st.slider("Max Daily Losses", 1, 10, p.get('max_daily_losses', 3), key="ss_maxloss")
            new_stale = st.slider("Stale Exit Bars", 10, 100, p.get('stale_bars', 40), step=5, key="ss_stale")
            new_bias = st.slider("Bias Lock Bars", 3, 30, p.get('bias_lock_bars', 10), key="ss_bias")

        # ── Capital ──
        with st.expander("Capital & Position", expanded=False):
            cap_options = [50000, 100000, 200000, 500000, 1000000]
            current_cap = p.get('capital', 100000)
            cap_idx = cap_options.index(current_cap) if current_cap in cap_options else 1
            new_capital = st.selectbox("Capital", cap_options, index=cap_idx,
                                        format_func=lambda x: f"₹{x:,.0f}", key="ss_capital")
            new_risk = st.slider("Risk/Trade %", 0.5, 1.5,
                                 min(float(p.get('risk_pct', 1.5) or 1.5), 1.5),
                                 step=0.5, key="ss_risk")
            new_lots = st.number_input("Lots", 1, 20, p.get('lots', 1), key="ss_lots")

        # ── Toggles ──
        st.markdown("")
        tc1, tc2 = st.columns(2)
        with tc1:
            new_trama = st.checkbox("TRAMA", value=p.get('trama_filter', False), key="ss_trama")
            new_realistic = st.checkbox("Realistic", value=store.realistic_mode, key="ss_realistic",
                                         help="Slippage + spread + theta")
            new_rev_guard = st.checkbox("Reversal Guard",
                                        value=p.get('reversal_guard_enabled', True),
                                        key="ss_rev_guard",
                                        help="Exit when HTF/price/OI flips against the open trade")
        with tc2:
            new_rsi = st.checkbox("RSI Guard", value=p.get('rsi_guard', False), key="ss_rsi")
            new_oi = st.checkbox("OI Data", value=store.oi_enabled, key="ss_oi",
                                  help="Open Interest signals")
            new_oi_veto = st.checkbox("OI Entry Veto",
                                      value=p.get('oi_entry_veto_enabled', True),
                                      key="ss_oi_veto",
                                      help="Block CE/PE entries contradicted by OI/PCR")

        # Detect changes and save
        updated = {}
        if new_minconf != p.get('min_confluence', 5): updated['min_confluence'] = new_minconf
        if new_minscore != p.get('min_score', 25): updated['min_score'] = new_minscore
        if new_minadx != p.get('min_adx', 20): updated['min_adx'] = new_minadx
        if new_minconftl != p.get('min_conf_tl', 4): updated['min_conf_tl'] = new_minconftl
        if new_slatr != p.get('sl_atr_mult', 1.5): updated['sl_atr_mult'] = new_slatr
        if new_tp1 != p.get('tp1_mult', 1.0): updated['tp1_mult'] = new_tp1
        if new_tp2 != p.get('tp2_mult', 2.0): updated['tp2_mult'] = new_tp2
        if new_max != p.get('max_mult', 3.0): updated['max_mult'] = new_max
        if new_trail != p.get('trail_atr_mult', 2.0): updated['trail_atr_mult'] = new_trail
        if new_max_opt_loss != int(p.get('max_option_loss_pct', 20)): updated['max_option_loss_pct'] = float(new_max_opt_loss)
        if new_maxloss != p.get('max_daily_losses', 3): updated['max_daily_losses'] = new_maxloss
        if new_stale != p.get('stale_bars', 40): updated['stale_bars'] = new_stale
        if new_bias != p.get('bias_lock_bars', 10): updated['bias_lock_bars'] = new_bias
        if new_capital != p.get('capital', 100000): updated['capital'] = new_capital
        if new_risk != p.get('risk_pct', 1.5): updated['risk_pct'] = new_risk
        if new_lots != p.get('lots', 1): updated['lots'] = new_lots
        if new_trama != p.get('trama_filter', False): updated['trama_filter'] = new_trama
        if new_rsi != p.get('rsi_guard', False): updated['rsi_guard'] = new_rsi
        if new_rev_guard != p.get('reversal_guard_enabled', True): updated['reversal_guard_enabled'] = new_rev_guard
        if new_oi_veto != p.get('oi_entry_veto_enabled', True): updated['oi_entry_veto_enabled'] = new_oi_veto

        if updated:
            store.update_params(**updated)
        if new_realistic != store.realistic_mode:
            store.realistic_mode = new_realistic
            store.save()
        if new_oi != store.oi_enabled:
            store.oi_enabled = new_oi
            store.save()


# ============================================================================
# BACKTEST TAB
# ============================================================================

def render_backtest():
    """Full backtest interface."""
    connected = st.session_state.get('authenticated', False)
    if not connected:
        st.info("Connect to Fyers first.")
        return

    fyers = st.session_state['fyers_client']

    # ── Setup section ──
    st.markdown('<div class="section-title">Setup</div>', unsafe_allow_html=True)

    c1, c2, c3, c4, c5 = st.columns([2, 1, 1, 1, 1])

    all_opts = list(PRESET_INSTRUMENTS.keys())
    selectable = {k: v for k, v in PRESET_INSTRUMENTS.items() if v is not None}

    with c1:
        selected = st.selectbox("Instrument", all_opts, index=1, key="bt_inst")
    with c2:
        sel_tf = st.selectbox("Timeframe", list(TIMEFRAMES.keys()), index=2, key="bt_tf")
        tf_val = TIMEFRAMES[sel_tf]
    with c3:
        sel_period = st.selectbox("Period", list(PERIODS.keys()), index=5, key="bt_period")
        period_days = PERIODS[sel_period]
    with c4:
        if 'bt_capital' not in st.session_state:
            st.session_state.bt_capital = 100000
        CAP_OPTS = [25000, 50000, 100000, 200000, 500000, 1000000, 2000000, 5000000]
        cap_idx = CAP_OPTS.index(st.session_state.bt_capital) if st.session_state.bt_capital in CAP_OPTS else 2
        capital = st.selectbox("Capital", options=CAP_OPTS, index=cap_idx,
                                format_func=lambda x: f"₹{x:,.0f}", key="bt_cap")
        st.session_state.bt_capital = capital
    with c5:
        if 'bt_risk' not in st.session_state:
            st.session_state.bt_risk = 1.5
        RISK_OPTS = [0.25, 0.5, 0.75, 1.0, 1.5]
        risk_idx = RISK_OPTS.index(st.session_state.bt_risk) if st.session_state.bt_risk in RISK_OPTS else RISK_OPTS.index(1.5)
        risk_pct = st.selectbox("Risk", options=RISK_OPTS, index=risk_idx,
                                 format_func=lambda x: f"{x}%", key="bt_risk_sel")
        st.session_state.bt_risk = risk_pct

    risk_budget = float(capital) * float(risk_pct) / 100.0
    estimated_round_trip_cost = 350.0
    if risk_budget <= estimated_round_trip_cost:
        st.error(
            f"Risk budget is only ₹{risk_budget:,.0f}, below modeled round-trip cost "
            f"₹{estimated_round_trip_cost:,.0f}. At this setting protected trades can still "
            "show as losses. Prefer higher capital or fewer lots instead of exceeding the APEX 1.5% risk cap."
        )
    elif risk_budget <= estimated_round_trip_cost * 1.25:
        st.warning(
            f"Risk budget ₹{risk_budget:,.0f} is very close to modeled cost "
            f"₹{estimated_round_trip_cost:,.0f}. Results may be thin after charges."
        )

    # Custom symbol (hidden in expander to keep UI clean)
    custom_sym = None
    with st.expander("Custom symbol", expanded=False):
        custom_sym = st.text_input("Fyers symbol", placeholder="e.g. NSE:WIPRO-EQ", key="bt_custom")

    if custom_sym:
        final_symbol = custom_sym.strip().upper()
        display_name = final_symbol.split(":")[-1].replace("-EQ", "").replace("-INDEX", "")
    elif selected in selectable:
        final_symbol = selectable[selected]
        display_name = selected
    else:
        final_symbol = None
        display_name = None

    # ── Live-tradability + liquidity preview ──────────────────────────
    # Catch the "I backtested GOLD but live can't trade it" trap before deploy.
    # Shows which lot size + dynamic broker value will actually be used.
    if final_symbol:
        _pk = get_profile_key(final_symbol)
        _live_meta = INSTRUMENTS.get(_pk) or {}
        if not _live_meta:
            st.session_state.pop('_bt_dyn_lot', None)
            st.warning(f"⚠️ **{display_name}** is **not in the live trader's instrument list**. "
                       f"You can backtest it, but the Auto Trade engine has no support for this "
                       f"symbol — results won't translate to live deploy.")
        else:
            _hard_lot = int(_live_meta.get('lot_size', 0))
            try:
                _dyn_lot = fetch_dynamic_lot_size(fyers, _pk)
            except Exception:
                _dyn_lot = _hard_lot
            mismatch = (_dyn_lot != _hard_lot)
            badge_color = '#f59e0b' if mismatch else '#22c55e'
            mismatch_note = (f" · broker reports <b style=\"color:#f59e0b;\">{_dyn_lot}</b>, "
                              f"table has {_hard_lot} — backtest will use broker value"
                              if mismatch else "")
            st.markdown(
                f'<div style="margin:6px 0;padding:8px 14px;border-radius:8px;'
                f'background:{badge_color}11;border-left:3px solid {badge_color};font-size:12px;color:#ccc;">'
                f'✓ Live-tradable as <b>{_pk}</b> · lot size '
                f'<b style="color:{badge_color};">{_dyn_lot}</b>{mismatch_note}'
                f' · {("MCX futures" if _live_meta.get("is_mcx") else "Index options")}'
                f'</div>',
                unsafe_allow_html=True)
            # Stash so the run-backtest path can pass it as lot_size_override
            st.session_state['_bt_dyn_lot'] = _dyn_lot
    else:
        st.session_state.pop('_bt_dyn_lot', None)

    # Strategy summary (compact)
    store = get_strategy_store()
    p = store.params
    with st.expander("Strategy params (edit in sidebar)", expanded=False):
        pc1, pc2, pc3, pc4 = st.columns(4)
        pc1.metric("Confluence", f"{p.get('min_confluence', 5)} / Score {p.get('min_score', 25)}")
        pc2.metric("SL / TP", f"{p.get('sl_atr_mult', 1.5):.1f}x / {p.get('tp1_mult', 1.0)}-{p.get('tp2_mult', 2.0)}x")
        pc3.metric("ADX / Stale", f"≥{p.get('min_adx', 20)} / {p.get('stale_bars', 40)}b")
        pc4.metric("Mode", f"{'Real' if store.realistic_mode else 'Ideal'} {'+ OI' if store.oi_enabled else ''}")

    # RUN BUTTON
    _, run_col, _ = st.columns([2, 1, 2])
    with run_col:
        run_bt = st.button("Run Backtest", width='stretch', type="primary", key="bt_run")

    if run_bt:
        if not final_symbol:
            st.error("Select an instrument first")
        else:
            profile_key = get_profile_key(final_symbol)
            fetch_days = _backtest_fetch_days(period_days, tf_val, store.params)
            progress = st.progress(0, text="Fetching data + warm-up...")
            df = fetch_data(fyers, final_symbol, fetch_days, tf_val)
            progress.progress(40, text="Data loaded. Running backtest...")

            if df is None or len(df) < 100:
                progress.empty()
                st.error(f"Not enough data for {final_symbol}. Check Fyers subscription or try shorter period.")
            else:
                trade_start_date = _trade_start_for_period(df, period_days, tf_val)
                bt_kwargs = store.get_backtest_kwargs()
                # Override capital/risk from tab-specific selectors
                bt_kwargs['capital'] = capital
                bt_kwargs['risk_pct'] = risk_pct
                bt_kwargs['trade_start_date'] = trade_start_date
                # Pass the broker-resolved lot size so backtest qty == live qty.
                # Eliminates the previous 16-17% P&L drift for BANKNIFTY/MIDCPNIFTY.
                _dyn_lot = st.session_state.get('_bt_dyn_lot')
                if _dyn_lot:
                    bt_kwargs['lot_size_override'] = int(_dyn_lot)
                strategy_digest = _backtest_strategy_digest({
                    k: v for k, v in bt_kwargs.items()
                    if k != 'trade_start_date'
                })
                trades, equity, bt_data, learning_info = run_backtest(
                    df, inst_name=profile_key, **bt_kwargs
                )
                progress.progress(100, text="Done!")
                progress.empty()

                st.session_state.bt_results = {
                    'trades': trades, 'equity': equity, 'data': bt_data,
                    'capital': capital, 'display_name': display_name,
                    'symbol': final_symbol, 'tf': sel_tf, 'period': sel_period,
                    'risk_pct': risk_pct,
                    'result_id': datetime.now().strftime('%Y%m%d%H%M%S%f'),
                    'strategy_digest': strategy_digest,
                    'strategy_context': {
                        'entry_types': bt_kwargs.get('precision_entry_types'),
                        'regimes': bt_kwargs.get('precision_regimes'),
                        'blocked_entry_types': bt_kwargs.get('blocked_entry_types'),
                        'end_hhmm': bt_kwargs.get('precision_end_hhmm'),
                    },
                    'fetch_days': fetch_days,
                    'trade_start_date': trade_start_date.isoformat() if trade_start_date is not None else None,
                    'data_from': str(df['date'].min()) if df is not None and len(df) else '',
                    'data_to': str(df['date'].max()) if df is not None and len(df) else '',
                    'signal_audit': (learning_info or {}).get('signal_audit', {}),
                    'opportunity_replay': (learning_info or {}).get('opportunity_replay', {}),
                    'timestamp': datetime.now().isoformat(),
                }
                # V9.0: Store learning info for the Learning Dashboard tab
                if learning_info:
                    st.session_state['last_learning_info'] = learning_info
                st.rerun()

    # Show results
    r = st.session_state.get('bt_results')
    if r:
        current_bt_kwargs = store.get_backtest_kwargs()
        current_bt_kwargs['capital'] = capital
        current_bt_kwargs['risk_pct'] = risk_pct
        _dyn_lot = st.session_state.get('_bt_dyn_lot')
        if _dyn_lot:
            current_bt_kwargs['lot_size_override'] = int(_dyn_lot)
        current_digest = _backtest_strategy_digest(current_bt_kwargs)

        def _same_number(a, b):
            try:
                return abs(float(a) - float(b)) < 0.0001
            except Exception:
                return a == b

        selection_matches = (
            r.get('symbol') == final_symbol
            and r.get('tf') == sel_tf
            and r.get('period') == sel_period
            and _same_number(r.get('capital'), capital)
            and (r.get('risk_pct') is None or _same_number(r.get('risk_pct'), risk_pct))
        )
        strategy_matches = (
            not r.get('strategy_digest')
            or r.get('strategy_digest') == current_digest
        )
        if selection_matches and strategy_matches:
            _render_bt_results(r)
        else:
            old_bits = [
                str(r.get('display_name') or r.get('symbol') or 'previous selection'),
                str(r.get('tf') or 'TF?'),
                str(r.get('period') or 'period?'),
            ]
            st.warning(
                "The visible backtest settings no longer match the saved result. "
                f"Last result was for {' · '.join(old_bits)}. "
                "Click **Run Backtest** again to refresh the trade log for the current selection."
            )


def _render_bt_results(r):
    """Render backtest results."""
    trades = r['trades']
    equity = np.array(r['equity'])
    data = r['data']
    cap = r['capital']
    dname = r['display_name']

    tdf = pd.DataFrame(trades) if trades else pd.DataFrame()
    total = len(tdf)

    if total == 0:
        st.warning(f"No trades for {dname}. Try lower confluence, longer period, or a different timeframe.")
        return

    if 'capital_deployed' not in tdf.columns:
        if 'entry' in tdf.columns:
            qty_series = tdf['qty'] if 'qty' in tdf.columns else tdf.get('lot_size', pd.Series([75] * len(tdf)))
            tdf['capital_deployed'] = (tdf['entry'].astype(float) * qty_series.astype(float)).round(0)
        else:
            tdf['capital_deployed'] = 0.0
    if 'capital_pct' not in tdf.columns:
        tdf['capital_pct'] = ((tdf['capital_deployed'] / cap * 100).round(2) if cap > 0 else 0.0)
    if 'risk_budget' not in tdf.columns:
        risk_pct_for_result = float(r.get('risk_pct', 1.5) or 1.5)
        tdf['risk_budget'] = round(float(cap or 0) * risk_pct_for_result / 100.0, 2)
    # Older in-session backtest rows used capital_deployed for 1R risk, so
    # every row showed ₹1,500 at 1.5% risk. Backfill an estimated deployment
    # until the user reruns on the patched engine.
    try:
        legacy_cap_is_risk = (
            'capital_deployed' in tdf.columns
            and 'risk_budget' in tdf.columns
            and np.allclose(tdf['capital_deployed'].astype(float), tdf['risk_budget'].astype(float), rtol=0, atol=0.01)
        )
    except Exception:
        legacy_cap_is_risk = False
    if legacy_cap_is_risk and ('capital_used_basis' not in tdf.columns or tdf['capital_used_basis'].fillna('').eq('').all()):
        def _legacy_est_cap(row):
            try:
                spot = float(row.get('entry', 0) or 0)
                qty = float(row.get('qty', row.get('lot_size', 75)) or 0)
                name = str(dname or '').upper()
                if spot <= 0 or qty <= 0:
                    return 0.0, 0.0
                if 'CRUDE' in name or 'NATGAS' in name or 'MCX' in name:
                    return round(spot * qty * 0.14, 2), round(spot, 2)
                base = 350.0 if 'BANK' in name else 250.0
                if 'SENSEX' in name:
                    base = 450.0
                elif 'FINNIFTY' in name:
                    base = 220.0
                elif 'MIDCPNIFTY' in name:
                    base = 120.0
                premium = min(max(base, spot * 0.0025), spot * 0.0125)
                return round(premium * qty, 2), round(premium, 2)
            except Exception:
                return 0.0, 0.0

        _legacy_est = tdf.apply(_legacy_est_cap, axis=1)
        tdf['capital_deployed'] = [x[0] for x in _legacy_est]
        tdf['estimated_premium'] = [x[1] for x in _legacy_est]
        tdf['capital_pct'] = ((tdf['capital_deployed'] / cap * 100).round(2) if cap > 0 else 0.0)
        tdf['capital_used_basis'] = 'ui_legacy_estimated_atm_option_premium'

    def _bt_row_text(row, key, default=''):
        try:
            value = row.get(key, default)
            if pd.isna(value):
                return default
            return str(value)
        except Exception:
            return default

    def _fallback_entry_logic(row):
        side = _bt_row_text(row, 'dir', 'TRADE')
        etype = _bt_row_text(row, 'type', 'UNKNOWN')
        score = row.get('score', 0)
        conf = row.get('conf', 0)
        regime = _bt_row_text(row, 'regime', 'normal')
        return f"{side} {etype}: historical row; score {score}, conf {conf}, context {regime}."

    def _fallback_exit_logic(row):
        reason = _bt_row_text(row, 'exit_reason', 'EXIT')
        bars = row.get('bars', 0)
        pnl = row.get('net_pnl', row.get('pnl', 0))
        mfe_r = row.get('mfe_r', 0)
        mae_r = row.get('mae_r', 0)
        return f"{reason}: held {bars} bars; P&L Rs {float(pnl or 0):+.0f}; MFE {float(mfe_r or 0):.2f}R; MAE {float(mae_r or 0):.2f}R."

    def _fallback_failure_reason(row):
        result = _bt_row_text(row, 'result', '')
        reason = _bt_row_text(row, 'exit_reason', '')
        if result == 'WIN':
            return 'Worked: profitable trade; keep this entry family in regime review.'
        if result == 'OPEN':
            return 'Unfinished: still open at end of tested data.'
        if 'TIME' in reason or 'THETA' in reason:
            return 'Failed: trade became stale before reaching target.'
        if 'REVERSAL' in reason or 'FLIP' in reason:
            return 'Failed: opposite pressure arrived before target.'
        if 'SL' in reason or 'STOP' in reason:
            return 'Failed: stop hit before setup produced enough favorable movement.'
        if result == 'BE':
            return 'Flat: limited edge, exited near breakeven.'
        return 'Review: older row has no full candle-level diagnostic; rerun backtest for detailed journal.'

    def _fallback_future_fix(row):
        result = _bt_row_text(row, 'result', '')
        reason = _bt_row_text(row, 'exit_reason', '')
        if result == 'WIN':
            return 'Keep: include in positive regime statistics.'
        if result == 'OPEN':
            return 'Review: extend data or force EOD close.'
        if 'TIME' in reason or 'THETA' in reason:
            return 'Improve: require faster first-leg momentum.'
        if 'REVERSAL' in reason or 'FLIP' in reason:
            return 'Improve: cut earlier when reversal score overtakes entry score.'
        if 'SL' in reason or 'STOP' in reason:
            return 'Improve: require one extra confirmation for this setup family.'
        return 'Improve: compare against missed-profit replay before changing thresholds.'

    _journal_backfills = {
        'entry_logic': _fallback_entry_logic,
        'exit_logic': _fallback_exit_logic,
        'failure_reason': _fallback_failure_reason,
        'future_fix': _fallback_future_fix,
    }
    for _col, _fn in _journal_backfills.items():
        if _col not in tdf.columns:
            tdf[_col] = tdf.apply(_fn, axis=1)
        else:
            _blank = tdf[_col].fillna('').astype(str).str.strip().eq('')
            if _blank.any():
                tdf.loc[_blank, _col] = tdf[_blank].apply(_fn, axis=1)
    if 'trade_grade' not in tdf.columns:
        tdf['trade_grade'] = tdf['result'].map({'WIN': 'B', 'LOSS': 'D', 'BE': 'C', 'OPEN': 'OPEN'}).fillna('C')
    if 'mfe_r' not in tdf.columns:
        tdf['mfe_r'] = 0.0
    if 'mae_r' not in tdf.columns:
        tdf['mae_r'] = 0.0

    wins = int((tdf['result'] == 'WIN').sum())
    losses = int((tdf['result'] == 'LOSS').sum())
    be = int((tdf['result'] == 'BE').sum())
    open_at_eod = int((tdf['result'] == 'OPEN').sum()) if 'result' in tdf.columns else 0
    # Win rate excludes OPEN positions — they didn't actually close
    closed = wins + losses + be
    wr = (wins / closed * 100) if closed > 0 else 0

    # Surface any open-at-EOD positions prominently so the user knows the
    # backtest didn't simulate their exits.
    if open_at_eod > 0:
        try:
            still = tdf[tdf['result'] == 'OPEN']
            mtm = float(still['pnl'].sum()) if 'pnl' in still.columns else 0
            rows_html = ''
            for _, row in still.iterrows():
                _entry = row.get('entry_date', '—')
                _bars = int(row.get('bars', 0))
                _dir = row.get('dir', '—')
                _ep = float(row.get('entry', 0) or 0)
                _xp = float(row.get('exit', 0) or 0)
                _p = float(row.get('pnl', 0) or 0)
                _color = '#22c55e' if _p >= 0 else '#ef4444'
                rows_html += (
                    f'<div style="display:flex;justify-content:space-between;'
                    f'padding:4px 8px;font-size:11px;color:#ccc;'
                    f'border-left:3px solid #3b82f6;margin:2px 0;'
                    f'background:rgba(59,130,246,0.05);">'
                    f'<span><b>{_dir}</b> @ {_ep:.1f} · {_bars} bars · '
                    f'last close {_xp:.1f} · {_entry}</span>'
                    f'<span style="color:{_color};">MTM ₹{_p:+,.0f}</span>'
                    f'</div>'
                )
            st.markdown(
                f'<div style="margin:6px 0;padding:10px 14px;border-radius:8px;'
                f'background:#3b82f615;border-left:3px solid #3b82f6;">'
                f'<div style="font-size:12px;font-weight:700;color:#3b82f6;">'
                f'ℹ️ {open_at_eod} position{"s" if open_at_eod != 1 else ""} '
                f'still open at end of data (MTM ₹{mtm:+,.0f})</div>'
                f'<div style="font-size:11px;color:#999;margin-top:4px;">'
                f'These didn&apos;t close in the simulation window — '
                f'they&apos;re excluded from WR / PF but tracked separately. '
                f'In live trading they would continue or be force-closed at EOD.'
                f'</div>{rows_html}</div>',
                unsafe_allow_html=True)
        except Exception:
            pass
    net_pct = (equity[-1] / cap - 1) * 100
    peak = np.maximum.accumulate(equity)
    dd = ((equity - peak) / peak * 100).min()
    # Profit factor excludes open positions (their P&L is mark-to-market, not realized)
    closed_tdf = tdf[tdf['result'] != 'OPEN'] if 'result' in tdf.columns else tdf
    pnl_metric_col = 'net_pnl' if 'net_pnl' in closed_tdf.columns else 'pnl'
    gp = closed_tdf[closed_tdf[pnl_metric_col] > 0][pnl_metric_col].sum() if len(closed_tdf) else 0
    gl = abs(closed_tdf[closed_tdf[pnl_metric_col] < 0][pnl_metric_col].sum()) if len(closed_tdf) else 0
    pf = gp / gl if gl > 0 else 0

    # ── Results header ──
    st.markdown(f"""
    <div style="display:flex; align-items:baseline; gap:12px; margin:8px 0 16px 0;">
        <span style="font-size:18px; font-weight:600; color:var(--text-primary);">{dname}</span>
        <span style="font-size:13px; color:var(--text-muted);">{r['tf']} · {r['period']}</span>
    </div>
    """, unsafe_allow_html=True)
    if r.get('trade_start_date') and r.get('fetch_days'):
        try:
            _trade_start_label = pd.Timestamp(r['trade_start_date']).strftime('%Y-%m-%d')
        except Exception:
            _trade_start_label = str(r.get('trade_start_date'))
        _data_from = r.get('data_from') or ''
        _data_to = r.get('data_to') or ''
        st.caption(
            f"Fetched {r['fetch_days']} calendar days for indicator warm-up; "
            f"entries counted from {_trade_start_label}. Data: {_data_from} to {_data_to}."
        )
    strategy_context = r.get('strategy_context') or {}
    if strategy_context:
        entry_types = strategy_context.get('entry_types') or 'All enabled'
        regimes = strategy_context.get('regimes') or 'All regimes'
        blocked = strategy_context.get('blocked_entry_types') or []
        end_hhmm = strategy_context.get('end_hhmm')
        st.caption(
            f"Strategy snapshot: entries {entry_types}; regimes {regimes}; "
            f"blocked {blocked or 'none'}; entry cutoff {end_hhmm or 'session default'}."
        )

    # ── Key metrics row ──
    def mcard(col, label, value, color="white", sub=""):
        with col:
            st.markdown(f'''<div class="m-card">
                <div class="label">{label}</div>
                <div class="val {color}">{value}</div>
                <div class="sub">{sub}</div>
            </div>''', unsafe_allow_html=True)

    total_bt_capital_used = float(tdf['capital_deployed'].sum() or 0)
    avg_bt_capital_used = total_bt_capital_used / total if total else 0
    avg_bt_risk_budget = float(tdf['risk_budget'].mean() or 0) if 'risk_budget' in tdf.columns and total else 0
    m1, m2, m3, m4, m5, m6, m7 = st.columns(7)
    mcard(m1, "NET P&L", f"{net_pct:+.2f}%", "green" if net_pct >= 0 else "red", f"₹{equity[-1]-cap:+,.0f}")
    mcard(m2, "TRADES", f"{total}", "blue", f"{wins}W  {losses}L  {be}BE")
    mcard(m3, "WIN RATE", f"{wr:.1f}%", "green" if wr >= 50 else "red", f"{wins} of {total}")
    mcard(m4, "PROFIT FACTOR", f"{pf:.2f}", "green" if pf >= 1 else "red", f"₹+{gp:,.0f} / ₹-{gl:,.0f}")
    mcard(m5, "MAX DD", f"{dd:.2f}%", "red", "from peak")
    mcard(m6, "FINAL", f"₹{equity[-1]:,.0f}", "green" if equity[-1] >= cap else "red", f"from ₹{cap:,.0f}")
    mcard(m7, "CAPITAL USED", f"₹{total_bt_capital_used:,.0f}", "blue", f"avg ₹{avg_bt_capital_used:,.0f} · risk ₹{avg_bt_risk_budget:,.0f}")
    if wr >= 95 and closed < 30:
        st.warning(
            f"95%+ win rate is based on only {closed} closed trades. Treat it as a strict filter result, "
            "not a statistically mature edge yet."
        )
    elif wr < 95:
        st.info(
            f"Current win rate is {wr:.1f}%. The APEX 95+ Guard preset targets fewer, cleaner trades; "
            "raise capital or reduce cost drag if realistic costs dominate the risk budget."
        )

    audit = r.get('signal_audit') or {}
    if audit:
        with st.expander("Signal audit", expanded=total < 5):
            a1, a2, a3, a4 = st.columns(4)
            a1.metric("Trade-window bars", f"{int(audit.get('trade_window_bars', 0)):,}")
            a2.metric("Flat bars scanned", f"{int(audit.get('flat_bars', 0)):,}")
            a3.metric("Raw candidates", f"{int(audit.get('raw_candidates', 0)):,}")
            a4.metric("Eligible candidates", f"{int(audit.get('eligible_candidates', 0)):,}")
            blocked = audit.get('blocked') or {}
            by_type = audit.get('by_type') or {}
            bc1, bc2 = st.columns(2)
            with bc1:
                if blocked:
                    blocked_df = pd.DataFrame([
                        {'Block reason': str(k).replace('_', ' ').title(), 'Count': int(v)}
                        for k, v in sorted(blocked.items(), key=lambda kv: kv[1], reverse=True)
                    ])
                    st.dataframe(blocked_df, width='stretch', hide_index=True)
                else:
                    st.caption("No blocked candidates in the selected window.")
            with bc2:
                if by_type:
                    type_df = pd.DataFrame([
                        {'Signal type': str(k), 'Count': int(v)}
                        for k, v in sorted(by_type.items(), key=lambda kv: kv[1], reverse=True)
                    ])
                    st.dataframe(type_df, width='stretch', hide_index=True)
                else:
                    st.caption("No raw signal candidates in the selected window.")

    opportunity = r.get('opportunity_replay') or {}
    opp_rows_raw = opportunity.get('rows') or []
    opp_df = pd.DataFrame(opp_rows_raw) if opp_rows_raw else pd.DataFrame()
    if opportunity:
        with st.expander("Missed profitable entries replay", expanded=False):
            st.caption(
                "Backtest-only replay: every raw candidate is checked against the next same-day bars. "
                "This uses future bars for analysis, so it is evidence for strategy tuning, not a live signal."
            )
            o1, o2, o3, o4 = st.columns(4)
            o1.metric("Candidates replayed", f"{int(opportunity.get('candidates_seen', 0)):,}")
            o2.metric("Profitable skipped", f"{int(opportunity.get('profitable_skipped', 0)):,}")
            o3.metric("Potential net", f"₹{float(opportunity.get('missed_net_pnl', 0) or 0):+,.0f}")
            if not opp_df.empty and 'net_pnl' in opp_df.columns:
                o4.metric("Best missed", f"₹{float(opp_df['net_pnl'].max()):+,.0f}")
            else:
                o4.metric("Best missed", "₹0")

            br1, br2 = st.columns(2)
            with br1:
                by_reason = opportunity.get('missed_by_reason') or {}
                if by_reason:
                    st.dataframe(pd.DataFrame([
                        {'Skip reason': str(k).replace('_', ' ').title(), 'Replay winners': int(v)}
                        for k, v in sorted(by_reason.items(), key=lambda kv: kv[1], reverse=True)
                    ]), hide_index=True, width='stretch')
                else:
                    st.caption("No replay-positive skipped candidates.")
            with br2:
                by_type = opportunity.get('missed_by_type') or {}
                if by_type:
                    st.dataframe(pd.DataFrame([
                        {'Entry type': str(k), 'Replay winners': int(v)}
                        for k, v in sorted(by_type.items(), key=lambda kv: kv[1], reverse=True)
                    ]), hide_index=True, width='stretch')
                else:
                    st.caption("No entry-type opportunity clusters yet.")

    # Realism costs
    if 'realism_cost' in tdf.columns:
        total_realism = tdf['realism_cost'].sum()
        if total_realism > 0:
            avg_rc = total_realism / total
            avg_risk_used = avg_bt_risk_budget or 0
            cost_ratio = (avg_rc / avg_risk_used * 100) if avg_risk_used > 0 else 0
            ratio_msg = (
                f" · Cost is {cost_ratio:.0f}% of per-trade risk"
                if cost_ratio > 0 else ""
            )
            st.markdown(f"""
            <div class="suggestion warn">
                Realistic mode — costs: ₹{total_realism:,.0f} (slippage + spread + theta) · Avg ₹{avg_rc:,.0f}/trade{ratio_msg}
            </div>
            """, unsafe_allow_html=True)

    st.markdown("")

    # Sub-tabs
    tab_ov, tab_ch, tab_an, tab_tl = st.tabs(["Overview", "Charts", "Analysis", "Trade Log"])

    with tab_ov:
        ov1, ov2 = st.columns(2)
        with ov1:
            st.markdown('<div class="section-title">Entry Type Performance</div>', unsafe_allow_html=True)
            type_rows = []
            for et in tdf['type'].unique():
                sub = tdf[tdf['type'] == et]
                w = (sub['result'] == 'WIN').sum()
                type_rows.append({
                    'Type': et, 'Trades': len(sub),
                    'Est. Capital Used': f"₹{sub['capital_deployed'].sum():,.0f}",
                    'Risk Budget': f"₹{sub['risk_budget'].sum():,.0f}" if 'risk_budget' in sub.columns else "—",
                    'Win Rate': f"{w/len(sub)*100:.0f}%" if len(sub) > 0 else "—",
                    'Avg Net': f"₹{sub['pnl'].mean():+,.0f}",
                    'Total Net': f"₹{sub['pnl'].sum():+,.0f}"
                })
            st.dataframe(pd.DataFrame(type_rows), hide_index=True, width='stretch')

        with ov2:
            st.markdown('<div class="section-title">Exit Reasons</div>', unsafe_allow_html=True)
            if 'exit_reason' in tdf.columns:
                ex_rows = []
                for er in tdf['exit_reason'].unique():
                    sub = tdf[tdf['exit_reason'] == er]
                    w = (sub['result'] == 'WIN').sum()
                    ex_rows.append({
                        'Exit': er, 'Count': len(sub),
                        'Est. Capital Used': f"₹{sub['capital_deployed'].sum():,.0f}",
                        'Risk Budget': f"₹{sub['risk_budget'].sum():,.0f}" if 'risk_budget' in sub.columns else "—",
                        'Win Rate': f"{w/len(sub)*100:.0f}%" if len(sub) > 0 else "—",
                        'Avg Net': f"₹{sub['pnl'].mean():+,.0f}"
                    })
                st.dataframe(pd.DataFrame(ex_rows), hide_index=True, width='stretch')

            st.markdown("")
            st.markdown('<div class="section-title">Direction</div>', unsafe_allow_html=True)
            dir_rows = []
            for dr in ['LONG', 'SHORT']:
                sub = tdf[tdf['dir'] == dr]
                if len(sub) > 0:
                    w = (sub['result'] == 'WIN').sum()
                    dir_rows.append({
                        'Dir': dr, 'Trades': len(sub),
                        'Est. Capital Used': f"₹{sub['capital_deployed'].sum():,.0f}",
                        'Risk Budget': f"₹{sub['risk_budget'].sum():,.0f}" if 'risk_budget' in sub.columns else "—",
                        'Win Rate': f"{w/len(sub)*100:.0f}%",
                        'Total Net': f"₹{sub['pnl'].sum():+,.0f}"
                    })
            if dir_rows:
                st.dataframe(pd.DataFrame(dir_rows), hide_index=True, width='stretch')

    with tab_ch:
        if PLOTLY_OK:
            _chart_layout = dict(
                template='plotly_dark', paper_bgcolor='rgba(0,0,0,0)',
                plot_bgcolor='#0a0e14',
                font=dict(color='#8896aa', size=11),
                yaxis=dict(gridcolor='#1e2a3a', zerolinecolor='#1e2a3a'),
                xaxis=dict(gridcolor='#1e2a3a', zerolinecolor='#1e2a3a'),
                margin=dict(l=50, r=20, t=20, b=40),
            )

            # Equity curve
            fig_eq = go.Figure()
            fig_eq.add_trace(go.Scatter(
                x=data['date'], y=equity, fill='tozeroy',
                line=dict(color='#3b82f6', width=1.5),
                fillcolor='rgba(59,130,246,0.06)', name='Equity'))
            fig_eq.add_hline(y=cap, line_dash="dash", line_color="#2d3748",
                             annotation_text=f"Start ₹{cap:,.0f}",
                             annotation_font_color="#5c6b7f")
            fig_eq.update_layout(**_chart_layout, height=360, yaxis_title="Equity (₹)")
            st.plotly_chart(fig_eq, width='stretch')

            # Trade PnL bars
            bar_colors = ['#10b981' if p > 0 else '#ef4444' for p in tdf['pnl_pct']]
            fig_bar = go.Figure()
            fig_bar.add_trace(go.Bar(x=list(range(total)), y=tdf['pnl_pct'],
                marker_color=bar_colors, opacity=0.8))
            fig_bar.add_hline(y=0, line_color="#2d3748")
            fig_bar.update_layout(**_chart_layout, height=240,
                xaxis_title="Trade #", yaxis_title="PnL %")
            st.plotly_chart(fig_bar, width='stretch')

            # Cumulative by entry type
            fig_cum = go.Figure()
            type_colors = {'TL BREAK': '#3b82f6', 'ZONE PULL': '#06b6d4',
                           'RETEST': '#10b981', 'MOM ENTRY': '#f59e0b'}
            for et in tdf['type'].unique():
                sub = tdf[tdf['type'] == et].copy()
                sub['cum'] = sub['pnl_pct'].cumsum()
                fig_cum.add_trace(go.Scatter(
                    x=list(range(len(sub))), y=sub['cum'], mode='lines',
                    name=et, line=dict(color=type_colors.get(et, '#8896aa'), width=2)))
            fig_cum.update_layout(**_chart_layout, height=280,
                xaxis_title="Trade # (per type)", yaxis_title="Cum PnL %")
            st.plotly_chart(fig_cum, width='stretch')

    with tab_an:
        # Score vs Win Rate
        an1, an2 = st.columns(2)
        with an1:
            st.markdown("##### Score vs Win Rate")
            score_bins = [(0, 40, "0-40"), (40, 55, "40-55"), (55, 70, "55-70"), (70, 85, "70-85"), (85, 101, "85+")]
            score_data = []
            for lo, hi, label in score_bins:
                sub = tdf[(tdf['score'] >= lo) & (tdf['score'] < hi)]
                if len(sub) > 0:
                    w = (sub['result'] == 'WIN').sum()
                    score_data.append({'Score': label, 'Trades': len(sub),
                                       'WR': f"{w/len(sub)*100:.0f}%",
                                       'Avg PnL': f"{sub['pnl_pct'].mean():+.3f}%"})
            if score_data:
                st.dataframe(pd.DataFrame(score_data), hide_index=True, width='stretch')

        with an2:
            # Loss analysis summary
            st.markdown("##### Key Insights")
            insights = []
            best_type, best_pnl = None, -999
            for et in tdf['type'].unique():
                avg = tdf[tdf['type'] == et]['pnl_pct'].mean()
                if avg > best_pnl:
                    best_pnl, best_type = avg, et
            if best_type:
                insights.append(f"✅ Best entry: {best_type} ({best_pnl:+.3f}% avg)")

            if 'exit_reason' in tdf.columns:
                stale = tdf[tdf['exit_reason'] == 'STALE']
                if len(stale) > total * 0.15:
                    insights.append(f"⏰ {len(stale)} stale exits ({len(stale)/total*100:.0f}%) — reduce stale bars or raise TP")

            if 'dollar_pnl' in tdf.columns:
                insights.append(f"💰 Total: ₹{tdf['dollar_pnl'].sum():+,.0f}")

            for ins in insights:
                st.markdown(ins)

        st.markdown("##### Missed Profit Replay")
        if opp_df.empty:
            st.caption("No skipped candidate produced positive replay P&L after the modeled stop/target/cost checks.")
        else:
            opp_show = opp_df.copy()
            for dt_col in ['entry_time', 'exit_time']:
                if dt_col in opp_show.columns:
                    opp_show[dt_col] = pd.to_datetime(opp_show[dt_col], errors='coerce').dt.strftime('%Y-%m-%d %H:%M')
            preferred_cols = [
                'entry_time', 'exit_time', 'type', 'dir', 'skip_reason',
                'entry', 'exit', 'stop', 'target1', 'net_pnl', 'gross_pnl',
                'realism_cost', 'pnl_r', 'mfe_r', 'mae_r', 'max_premium_pct',
                'bars', 'score', 'conf', 'conviction', 'regime', 'strategy_hint'
            ]
            opp_cols = [c for c in preferred_cols if c in opp_show.columns]
            st.dataframe(
                opp_show[opp_cols].head(80).rename(columns={
                    'entry_time': 'Entry Time',
                    'exit_time': 'Replay Exit',
                    'type': 'Type',
                    'dir': 'Dir',
                    'skip_reason': 'Why Skipped',
                    'entry': 'Entry',
                    'exit': 'Exit',
                    'stop': 'Stop',
                    'target1': 'T1',
                    'net_pnl': 'Replay Net ₹',
                    'gross_pnl': 'Gross ₹',
                    'realism_cost': 'Costs ₹',
                    'pnl_r': 'R',
                    'mfe_r': 'MFE R',
                    'mae_r': 'MAE R',
                    'max_premium_pct': 'Max Prem %',
                    'bars': 'Bars',
                    'score': 'Score',
                    'conf': 'Conf',
                    'conviction': 'Conviction',
                    'regime': 'Regime',
                    'strategy_hint': 'Strategy Test',
                }),
                hide_index=True,
                width='stretch',
                height=420,
            )
            st.markdown("##### What To Test Next")
            hints = []
            if 'skip_reason' in opp_df.columns:
                top_reason = str(opp_df['skip_reason'].value_counts().idxmax())
                if top_reason == 'apex_precision_or_regime':
                    hints.append("Test the top replay-positive entry type as an opt-in regime rule, not a global enable.")
                elif top_reason == 'conviction_precision':
                    hints.append("Test a 25% early scout for medium-conviction setups, then scale only after APEX confirmation.")
                elif top_reason == 'score_below_floor':
                    hints.append("Test a lower score floor only when MFE/MAE and session window are favorable.")
                elif top_reason == 'bias_lock':
                    hints.append("Test shortening bias lock after a strong opposite-direction reversal candidate.")
                elif top_reason == 'would_pass_current_gates':
                    hints.append("Review entry priority: some replay-positive candidates passed gates but lost to another candidate or active position.")
            if 'type' in opp_df.columns and len(opp_df):
                best_type = str(opp_df.groupby('type')['net_pnl'].sum().sort_values(ascending=False).index[0])
                hints.append(f"Prioritize a controlled experiment around **{best_type}**; it has the highest replay-positive net cluster.")
            if not hints:
                hints.append("No reliable missed-profit cluster yet; keep current gates and gather more sample.")
            for h in hints:
                st.markdown(f"- {h}")

    with tab_tl:
        result_key_src = r.get('result_id') or r.get('timestamp') or f"{dname}_{r.get('tf')}_{r.get('period')}"
        result_key = ''.join(ch if str(ch).isalnum() else '_' for ch in str(result_key_src))[-48:]
        type_options = sorted([str(x) for x in tdf.get('type', pd.Series(dtype=str)).dropna().unique().tolist()])
        raw_results = [str(x) for x in tdf.get('result', pd.Series(dtype=str)).dropna().unique().tolist()]
        preferred_results = ['WIN', 'LOSS', 'BE', 'OPEN']
        result_options = [x for x in preferred_results if x in raw_results]
        result_options += sorted([x for x in raw_results if x not in result_options])

        st.markdown("#### Trade Log")
        f1, f2 = st.columns(2)
        with f1:
            filter_type = st.multiselect(
                "Type",
                type_options,
                default=type_options,
                key=f"bt_ftype_{result_key}",
            )
        with f2:
            filter_result = st.multiselect(
                "Result",
                result_options,
                default=result_options,
                key=f"bt_fresult_{result_key}",
            )

        filtered = tdf[tdf['type'].isin(filter_type) & tdf['result'].isin(filter_result)]
        st.caption(
            f"Showing {len(filtered)} of {total} trades for "
            f"{dname} · {r.get('tf')} · {r.get('period')}."
        )

        with st.expander("Trade Review Summary", expanded=True):
            review_closed = filtered[filtered['result'] != 'OPEN'].copy() if 'result' in filtered.columns else filtered.copy()
            c1, c2, c3 = st.columns(3)
            with c1:
                loss_count = int((review_closed.get('result', pd.Series(dtype=str)) == 'LOSS').sum()) if len(review_closed) else 0
                st.metric("Failed Trades", loss_count)
            with c2:
                avg_mfe_r = float(review_closed['mfe_r'].mean()) if len(review_closed) and 'mfe_r' in review_closed.columns else 0.0
                st.metric("Avg MFE", f"{avg_mfe_r:.2f}R")
            with c3:
                avg_mae_r = float(review_closed['mae_r'].mean()) if len(review_closed) and 'mae_r' in review_closed.columns else 0.0
                st.metric("Avg MAE", f"{avg_mae_r:.2f}R")
            summary_cols = [c for c in ['failure_reason', 'future_fix'] if c in review_closed.columns]
            if summary_cols and len(review_closed):
                fail_summary = (
                    review_closed[summary_cols]
                    .fillna('')
                    .astype(str)
                    .replace('', np.nan)
                    .dropna(how='all')
                )
                if 'failure_reason' in fail_summary.columns and len(fail_summary):
                    top_failures = fail_summary['failure_reason'].value_counts().head(5).reset_index()
                    top_failures.columns = ['Most Common Trade Review Notes', 'Count']
                    st.dataframe(top_failures, hide_index=True, width='stretch', height=220)

        show_df = filtered.copy()
        if 'entry_date' in show_df.columns:
            show_df['entry_date'] = pd.to_datetime(show_df['entry_date']).dt.strftime('%Y-%m-%d %H:%M')
        if 'exit_date' in show_df.columns:
            show_df['exit_date'] = pd.to_datetime(show_df['exit_date']).dt.strftime('%Y-%m-%d %H:%M')

        money_col = 'net_pnl' if 'net_pnl' in show_df.columns else 'pnl'
        cols = [c for c in ['entry_date', 'exit_date', 'type', 'dir', 'entry', 'exit',
                money_col, 'estimated_premium', 'capital_deployed', 'capital_pct',
                'risk_budget', 'pnl_pct', 'result', 'score', 'conf', 'bars',
                'exit_reason', 'trade_grade', 'mfe_r', 'mae_r',
                'entry_logic', 'exit_logic', 'failure_reason', 'future_fix'] if c in show_df.columns]
        st.dataframe(show_df[cols].rename(columns={
            'entry_date': 'Entry Time',
            'exit_date': 'Exit Time',
            'type': 'Type',
            'dir': 'Dir',
            'entry': 'Entry',
            'exit': 'Exit',
            'net_pnl': 'Net P&L ₹',
            'pnl': 'Net P&L ₹',
            'estimated_premium': 'Est. Premium ₹',
            'capital_deployed': 'Est. Capital Used ₹',
            'capital_pct': 'Cap %',
            'risk_budget': 'Risk Budget ₹',
            'pnl_pct': 'Move %',
            'result': 'Result',
            'score': 'Score',
            'conf': 'Conf',
            'bars': 'Bars',
            'exit_reason': 'Exit Reason',
            'trade_grade': 'Grade',
            'mfe_r': 'MFE R',
            'mae_r': 'MAE R',
            'entry_logic': 'Entry Logic Summary',
            'exit_logic': 'Exit Logic Summary',
            'failure_reason': 'Why It Failed / Worked',
            'future_fix': 'Next Improvement',
        }), hide_index=True, width='stretch', height=640)

        csv = show_df.to_csv(index=False)
        st.download_button("Download Filtered Trade Log (CSV)", csv,
                           f"uimp_v7_bt_{dname}_{r['tf']}.csv", "text/csv",
                           width='stretch')


# ============================================================================
# LIVE TRADING TAB
# ============================================================================

def _paper_next_weekly_expiry(inst_name: str):
    """Compute the next weekly expiry date for an NSE/BSE index instrument.
    Uses INSTRUMENTS[inst_name]['expiry_day'] (0=Mon … 6=Sun). MCX returns None.
    """
    inst = INSTRUMENTS.get(inst_name) or {}
    if inst.get('is_mcx'):
        return None
    target_dow = int(inst.get('expiry_day', 3))
    today = date.today()
    days_ahead = (target_dow - today.weekday()) % 7
    if days_ahead == 0:
        # On expiry day itself — keep today if before market close, else roll a week
        days_ahead = 0 if datetime.now().hour < 15 else 7
    return today + timedelta(days=days_ahead)


# Streamlit cache for live-data fetch — short TTL (15s) so Fyers isn't hammered
# on every interaction (button click triggers a full Streamlit rerun).
# `_fyers_id` is used purely for cache keying — `fyers` itself isn't hashable.
@st.cache_data(ttl=15, show_spinner=False)
def _paper_fetch_live_data_cached(_fyers_id: str, inst_name: str,
                                    cache_bust: int = 0) -> dict:
    """Wrapper that pulls the live Fyers client from session_state by id and delegates.
    `cache_bust` lets a button click force a refresh by incrementing.
    """
    fyers = st.session_state.get('fyers_client')
    if fyers is None:
        return {'instrument': inst_name, 'error': 'Not authenticated'}
    return _paper_fetch_live_data(fyers, inst_name)


def _paper_fetch_live_data(fyers, inst_name: str, target_delta: float = 0.45) -> dict:
    """Pull live spot + ATM strike + ATM CE/PE premium + option symbol from Fyers.
    Returns a dict the UI can render. Falls back gracefully when fields are missing.
    Lot size is resolved dynamically from the broker (with TTL cache) so the
    margin/preview math matches what the live trader will actually use.

    For UI-side caching, prefer `_paper_fetch_live_data_cached(_fyers_id, inst_name, bust)`.
    """
    # Resolve lot size live (broker → fallback to hardcoded table)
    try:
        _dyn_lot = fetch_dynamic_lot_size(fyers, inst_name)
    except Exception:
        _dyn_lot = (INSTRUMENTS.get(inst_name) or {}).get('lot_size', 0)
    inst = INSTRUMENTS.get(inst_name)
    out = {
        'instrument': inst_name, 'exchange': (inst or {}).get('exchange', '—'),
        'lot_size': int(_dyn_lot or (inst or {}).get('lot_size', 0)),
        'strike_gap': (inst or {}).get('strike_gap', 0),
        'spot': None, 'spot_change_pct': None,
        'atm_strike': None, 'atm_ce_premium': None, 'atm_pe_premium': None,
        'atm_ce_oi': None, 'atm_pe_oi': None, 'pcr': None, 'iv': None,
        'expiry': None, 'option_symbol_ce': None, 'option_symbol_pe': None,
        'fetched_at': datetime.now().isoformat(), 'error': None, 'is_mcx': False,
    }
    if inst is None:
        out['error'] = f"Unknown instrument: {inst_name}"
        return out

    # MCX: fetch futures LTP only — futures, not options, are typical here
    if inst.get('is_mcx'):
        out['is_mcx'] = True
        try:
            from uimp.engine.live_trader import _mcx_near_month_symbol
            fut_sym = _mcx_near_month_symbol(inst.get('mcx_base'))
            q = fetch_live_quote(fyers, fut_sym)
            if q:
                out['spot'] = q.get('ltp')
                out['spot_change_pct'] = q.get('change_pct')
                out['option_symbol_ce'] = fut_sym  # we trade the future directly
            else:
                out['error'] = "Could not fetch MCX futures quote"
        except Exception as e:
            out['error'] = f"MCX fetch failed: {str(e)[:80]}"
        return out

    # NSE / BSE: fetch spot, derive ATM, get option chain
    try:
        q = fetch_live_quote(fyers, inst['spot_symbol'])
        if q and q.get('ltp', 0) > 0:
            spot = float(q['ltp'])
            out['spot'] = spot
            out['spot_change_pct'] = q.get('change_pct', 0)
            # ATM = nearest strike multiple of strike_gap
            gap = inst.get('strike_gap', 50)
            atm = int(round(spot / gap) * gap)
            out['atm_strike'] = atm
            # Next weekly expiry
            expiry = _paper_next_weekly_expiry(inst_name)
            out['expiry'] = expiry.isoformat() if expiry else None
            if expiry:
                out['option_symbol_ce'] = format_option_symbol(inst_name, expiry, atm, 'CE')
                out['option_symbol_pe'] = format_option_symbol(inst_name, expiry, atm, 'PE')
        else:
            out['error'] = "Spot price unavailable"
            return out
    except Exception as e:
        out['error'] = f"Spot fetch failed: {str(e)[:80]}"
        return out

    # Option chain → ATM CE/PE premium + OI + PCR
    try:
        chain = fetch_option_chain(fyers, inst_name, strike_count=10)
        if chain and isinstance(chain, dict):
            calls = chain.get('calls') or []
            puts = chain.get('puts') or []
            atm = out['atm_strike']
            ce = next((c for c in calls if int(c.get('strike_price', c.get('strike', 0))) == atm), None)
            pe = next((p for p in puts if int(p.get('strike_price', p.get('strike', 0))) == atm), None)
            if ce:
                out['atm_ce_premium'] = float(ce.get('ltp', ce.get('option_price', 0)) or 0)
                out['atm_ce_oi'] = int(ce.get('oi', 0) or 0)
            if pe:
                out['atm_pe_premium'] = float(pe.get('ltp', pe.get('option_price', 0)) or 0)
                out['atm_pe_oi'] = int(pe.get('oi', 0) or 0)
            # PCR (put/call OI ratio)
            total_pe_oi = sum(int(p.get('oi', 0) or 0) for p in puts)
            total_ce_oi = sum(int(c.get('oi', 0) or 0) for c in calls)
            if total_ce_oi > 0:
                out['pcr'] = round(total_pe_oi / total_ce_oi, 2)
            # Best-effort IV
            if ce and ce.get('iv'):
                out['iv'] = float(ce['iv'])
    except Exception as e:
        # Quote worked, option chain didn't — still useful
        out['error'] = (out.get('error') or '') + f" Chain unavailable ({str(e)[:60]})"
    return out


def _paper_render_live_data_card(live: dict, lots: int, capital: int):
    """Render the live-data summary card for one instrument."""
    # Local helper: dict.get may return None even when default is supplied (key exists, value None).
    # `_num(x, d)` coerces None → default safely so f-strings never see None.
    def _num(v, d=0.0):
        try:
            return float(d) if v is None else float(v)
        except (TypeError, ValueError):
            return float(d)

    inst_name = live.get('instrument', '—')
    lot_size = int(_num(live.get('lot_size'), 0))
    spot = live.get('spot')
    spot_change = live.get('spot_change_pct')
    err = live.get('error')

    # Margin = ATM premium × lot_size × lots for index options;
    # for MCX, use spot (futures LTP) × lot_size × ~14% SPAN margin proxy
    if live.get('is_mcx'):
        margin_per_lot = _num(spot) * lot_size * 0.14 if spot else 0
        symbol_for_trade = live.get('option_symbol_ce') or '—'
        premium_line = f"Futures @ ₹{_num(spot):,.1f}" if spot else "—"
    else:
        ce_prem = _num(live.get('atm_ce_premium'))
        pe_prem = _num(live.get('atm_pe_premium'))
        prem = ce_prem + pe_prem
        # When entering, we buy ONE side, so premium per lot = avg premium × lot_size
        avg_prem = (prem / 2) if prem > 0 else 0
        margin_per_lot = avg_prem * lot_size
        symbol_for_trade = (live.get('option_symbol_ce') or '—')
        if ce_prem > 0 or pe_prem > 0:
            premium_line = f"CE ₹{ce_prem:.1f} · PE ₹{pe_prem:.1f}"
        else:
            premium_line = "—"

    total_margin = margin_per_lot * max(1, lots)
    exposure_pct = (total_margin / capital * 100) if capital else 0
    exp_color = '#22c55e' if exposure_pct < 30 else ('#f59e0b' if exposure_pct < 60 else '#ef4444')
    spot_color = '#22c55e' if _num(spot_change) >= 0 else '#ef4444'

    expiry_str = live.get('expiry') or 'MCX (no expiry)'
    fetched = (live.get('fetched_at') or '')[11:19]
    spot_str = f"₹{_num(spot):,.1f}" if spot else "—"
    chg_str = f"{_num(spot_change):+.2f}%" if spot_change is not None else "—"

    # Build the card
    err_block = (f'<div style="margin-top:6px;padding:6px 10px;border-radius:6px;'
                 f'background:#ef444415;border-left:3px solid #ef4444;'
                 f'font-size:11px;color:#ef9999;">⚠ {err}</div>') if err else ''
    st.markdown(
        f'<div style="background:rgba(255,255,255,0.02);border:1px solid #1e3a5f;'
        f'border-radius:10px;padding:12px 14px;margin-bottom:8px;">'
        f'<div style="display:flex;justify-content:space-between;align-items:center;">'
        f'<div>'
        f'<span style="font-weight:700;color:#e0e0e0;font-size:16px;">{inst_name}</span>'
        f'<span style="margin-left:8px;font-size:11px;color:#666;">{live.get("exchange","")}</span>'
        f'<span style="margin-left:8px;font-size:11px;color:#666;">'
        f'lot {lot_size} · exp {expiry_str}</span>'
        f'</div>'
        f'<div style="text-align:right;">'
        f'<div style="font-size:18px;font-weight:700;color:#e0e0e0;">{spot_str}</div>'
        f'<div style="font-size:11px;color:{spot_color};">{chg_str}</div>'
        f'</div></div>'
        f'<div style="display:grid;grid-template-columns:repeat(4,1fr);gap:8px;'
        f'margin-top:10px;font-size:12px;color:#aaa;">'
        f'<div><span style="color:#666;">ATM strike</span><br>'
        f'<b>{live.get("atm_strike") or "—"}</b></div>'
        f'<div><span style="color:#666;">ATM premium</span><br><b>{premium_line}</b></div>'
        f'<div><span style="color:#666;">PCR</span><br>'
        f'<b>{live.get("pcr") if live.get("pcr") is not None else "—"}</b></div>'
        f'<div><span style="color:#666;">Updated</span><br><b>{fetched}</b></div>'
        f'</div>'
        f'<div style="display:grid;grid-template-columns:repeat(4,1fr);gap:8px;'
        f'margin-top:6px;font-size:12px;color:#aaa;">'
        f'<div><span style="color:#666;">Option symbol</span><br>'
        f'<code style="color:#90caf9;font-size:11px;">{symbol_for_trade}</code></div>'
        f'<div><span style="color:#666;">Margin / lot</span><br>'
        f'<b>₹{margin_per_lot:,.0f}</b></div>'
        f'<div><span style="color:#666;">Lots</span><br><b>{lots}</b></div>'
        f'<div><span style="color:#666;">Total margin</span><br>'
        f'<b style="color:{exp_color};">₹{total_margin:,.0f} ({exposure_pct:.0f}%)</b></div>'
        f'</div>{err_block}</div>',
        unsafe_allow_html=True)
    return {'margin_per_lot': margin_per_lot, 'total_margin': total_margin,
            'avg_premium': margin_per_lot / lot_size if lot_size else 0,
            'spot': spot, 'atm_strike': live.get('atm_strike'),
            'option_symbol': symbol_for_trade, 'error': err}


def _paper_render_welcome():
    """One-paragraph 'Why Paper Trade?' explainer, dismissible after first read."""
    if st.session_state.get('paper_welcome_dismissed', False):
        return
    st.markdown(
        '<div style="margin:6px 0 12px 0;padding:14px 18px;border-radius:12px;'
        'background:linear-gradient(135deg,#f59e0b22 0%,#16213e 100%);'
        'border:1px solid #f59e0b55;">'
        '<div style="display:flex;align-items:center;gap:10px;margin-bottom:6px;">'
        '<span style="font-size:18px;">📝</span>'
        '<span style="font-size:15px;font-weight:700;color:#e0e0e0;">Why Paper Trade?</span>'
        '</div>'
        '<div style="font-size:12px;color:#bbb;line-height:1.55;">'
        'Paper trades use the <b>same engine</b> as live — same signals, same exits, same charges — '
        'but no real orders. It is the fastest way to: '
        '<b style="color:#f59e0b;">validate a new strategy</b> on today\'s market, '
        '<b style="color:#f59e0b;">measure realistic slippage</b> against a backtest, '
        'and <b style="color:#f59e0b;">build confidence</b> before going live. '
        'Once paper shows ≥ 10 trades with ≥ 50% win rate over a few days, '
        'graduate to live in the Auto Trade tab.'
        '</div></div>',
        unsafe_allow_html=True)
    c1, c2 = st.columns([5, 1])
    with c2:
        if st.button("Got it", key="paper_welcome_dismiss", width='stretch'):
            st.session_state['paper_welcome_dismissed'] = True
            st.rerun()


def _paper_render_performance_card(stats: dict):
    """Top-of-tab summary card: paper sessions over the last 14 days.
    Renders compactly when nothing exists, with a P&L color treatment otherwise.
    """
    sessions = int(stats.get('sessions', 0) or 0)
    trades = int(stats.get('trades', 0) or 0)
    wins = int(stats.get('wins', 0) or 0)
    losses = int(stats.get('losses', 0) or 0)
    wr = float(stats.get('wr', 0) or 0)
    net_pnl = float(stats.get('net_pnl', 0) or 0)
    last_sess = stats.get('last_session')

    if sessions == 0:
        st.markdown(
            '<div style="margin:6px 0 12px 0;padding:10px 14px;border-radius:10px;'
            'background:rgba(255,255,255,0.02);border:1px solid rgba(255,255,255,0.06);">'
            '<span style="font-size:12px;color:#888;">'
            '📊 No paper sessions in the last 14 days. Your next start will be your baseline.'
            '</span></div>',
            unsafe_allow_html=True)
        return

    color = '#22c55e' if net_pnl >= 0 else '#ef4444'
    last_str = str(last_sess) if last_sess else '—'
    st.markdown(
        f'<div style="margin:6px 0 12px 0;padding:14px 18px;border-radius:12px;'
        f'background:linear-gradient(135deg,{color}11 0%,#16213e 100%);'
        f'border:1px solid {color}55;">'
        f'<div style="display:flex;align-items:center;gap:10px;margin-bottom:8px;">'
        f'<span style="font-size:11px;color:#888;text-transform:uppercase;letter-spacing:0;">'
        f'Your paper baseline · last 14 days</span>'
        f'<span style="font-size:11px;color:#666;">· last session {last_str}</span>'
        f'</div>'
        f'<div style="display:grid;grid-template-columns:repeat(4,1fr);gap:14px;">'
        f'<div><div style="font-size:11px;color:#888;">Sessions</div>'
        f'<div style="font-size:22px;font-weight:700;color:#e0e0e0;">{sessions}</div></div>'
        f'<div><div style="font-size:11px;color:#888;">Trades</div>'
        f'<div style="font-size:22px;font-weight:700;color:#e0e0e0;">{trades}</div>'
        f'<div style="font-size:11px;color:#888;">{wins}W / {losses}L</div></div>'
        f'<div><div style="font-size:11px;color:#888;">Win rate</div>'
        f'<div style="font-size:22px;font-weight:700;'
        f'color:{"#22c55e" if wr>=50 else "#f59e0b" if wr>=35 else "#ef4444"};">{wr:.0f}%</div>'
        f'<div style="font-size:11px;color:#666;">target ≥ 50%</div></div>'
        f'<div><div style="font-size:11px;color:#888;">Net P&L</div>'
        f'<div style="font-size:22px;font-weight:700;color:{color};">₹{net_pnl:+,.0f}</div>'
        f'<div style="font-size:11px;color:#666;">across all sessions</div></div>'
        f'</div></div>',
        unsafe_allow_html=True)


def _paper_render_risk_preview(selected, lots_inputs, sp):
    """Show estimated 1R risk per trade (rupees lost if SL hits) per selected instrument."""
    capital = int(sp.get('capital', 100000))
    risk_pct = float(sp.get('risk_pct', 1.5))
    risk_inr = capital * risk_pct / 100
    rows = []
    for n in selected:
        if n not in INSTRUMENTS:
            continue
        lots = int(lots_inputs.get(n, 1) or 1)
        lot_size = INSTRUMENTS[n].get('lot_size', 0)
        # 1R == risk_pct of capital, split if multiple instruments selected
        per_inst_risk = risk_inr / max(1, len(selected))
        # rough qty / loss-per-point math
        qty = lots * lot_size
        # Per-point loss in rupees if we held the option premium and SL is N points away;
        # actual SL distance depends on signal ATR, so we present range based on 0.5–2.0 ATR
        rows.append({
            'inst': n, 'lots': lots, 'qty': qty,
            'risk_inr': per_inst_risk,
            'risk_per_pt': per_inst_risk / max(1, qty),
        })
    if not rows:
        return
    cards = ""
    for r in rows:
        cards += (
            f'<div style="padding:8px 12px;border-radius:8px;background:rgba(255,255,255,0.02);'
            f'border:1px solid rgba(255,255,255,0.06);min-width:140px;flex:1;">'
            f'<div style="font-size:11px;color:#888;">{r["inst"]} · {r["lots"]} lot{"s" if r["lots"]!=1 else ""}</div>'
            f'<div style="font-size:18px;font-weight:700;color:#f59e0b;">₹{r["risk_inr"]:,.0f}</div>'
            f'<div style="font-size:10px;color:#666;">≈ ₹{r["risk_per_pt"]:.1f}/pt move ({r["qty"]} qty)</div>'
            f'</div>'
        )
    st.markdown(
        f'<div style="margin:6px 0 4px 0;font-size:11px;color:#888;text-transform:uppercase;'
        f'letter-spacing:0;">Per-trade risk (1R) at {risk_pct}% of ₹{capital:,}</div>'
        f'<div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px;">{cards}</div>',
        unsafe_allow_html=True)


def render_live_setup():
    """Paper Trade tab — strict real-market data flow: live spot, ATM premium, real margin."""
    market_status = get_market_status()
    fyers = st.session_state.get('fyers_client')
    store = get_strategy_store()
    sp = store.params
    capital = int(sp.get('capital', 100000))

    # ── Header strip with friendly explanation + refresh ──────────────
    hdr_col1, hdr_col2 = st.columns([3, 1])
    with hdr_col1:
        st.markdown(
            '<div style="display:flex;align-items:center;gap:10px;margin-bottom:6px;">'
            '<span style="font-size:22px;font-weight:700;color:#e0e0e0;">📝 Paper Trade</span>'
            '<span style="padding:3px 10px;border-radius:12px;font-size:11px;'
            'background:#f59e0b22;color:#f59e0b;border:1px solid #f59e0b55;">'
            'LIVE DATA · NO REAL ORDERS</span>'
            '</div>'
            '<div style="font-size:12px;color:#888;margin-bottom:6px;">'
            'Strategy testing with <b>real Fyers market data</b> '
            '(spot prices, ATM premiums, OI). Lot sizes and margins reflect current SEBI/NSE/BSE specs.'
            '</div>',
            unsafe_allow_html=True)
    with hdr_col2:
        if st.button("🔄 Refresh live data", width='stretch', key="paper_refresh_live",
                      help="Re-pull live spot prices, ATM premiums, and OI from Fyers"):
            # Bust the cache for this paint
            st.session_state.pop('paper_live_data_cache', None)
            st.session_state.pop('paper_live_data_ts', None)
            st.rerun()

    # First-run explainer (dismissible)
    _paper_render_welcome()

    # Paper baseline summary card (last 14 days from logs)
    try:
        _baseline = _algo_load_paper_baseline(days_back=14)
        _paper_render_performance_card(_baseline)
    except Exception:
        pass

    # ── Step 1 · Instrument selection ─────────────────────────────────
    st.markdown("##### Step 1 · Select instruments")
    # Auto-check instruments from Learning tab's auto-scan
    _auto_insts = st.session_state.pop('_learn_auto_check_insts', None)
    num_cols = min(len(INSTRUMENTS), 5)
    cols = st.columns(num_cols)
    selected = []
    inst_items = list(INSTRUMENTS.items())
    for idx, (name, inst) in enumerate(inst_items):
        with cols[idx % num_cols]:
            mkt = market_status[name]
            status_dot = "🟢" if mkt['open'] else "🔴"
            default_checked = (
                name in (_auto_insts or []) or
                st.session_state.get(f"live_chk_{name}",
                                              name in st.session_state.get('selected_instruments', []) or
                                              name in ('NIFTY', 'BANKNIFTY'))
            )
            is_checked = st.checkbox(
                f"{status_dot} {name}",
                value=default_checked,
                key=f"live_chk_{name}",
                help=f"{mkt['exchange']} · {mkt['hours']} IST · lot {inst['lot_size']}"
            )
            st.caption(f"{mkt['exchange']} · lot **{inst['lot_size']}**")
            if is_checked:
                selected.append(name)

    st.session_state['selected_instruments'] = selected
    if not selected:
        st.info("Pick at least one instrument to load live market data.")
        return

    # ── Step 2 · Live market data preview ─────────────────────────────
    st.markdown("##### Step 2 · Live market data & sizing")

    # Cache the live data for 30 seconds so refresh re-fetches but normal interactions don't
    cache = st.session_state.get('paper_live_data_cache') or {}
    cache_ts = st.session_state.get('paper_live_data_ts')
    cache_age = None
    if cache_ts:
        try:
            cache_age = (datetime.now() - datetime.fromisoformat(cache_ts)).total_seconds()
        except Exception:
            cache_age = None
    refresh_needed = (cache_age is None) or (cache_age > 30) or any(n not in cache for n in selected)
    if refresh_needed and fyers is not None:
        with st.spinner("Fetching live spot, ATM premium, OI from Fyers..."):
            for n in selected:
                try:
                    cache[n] = _paper_fetch_live_data(fyers, n)
                except Exception as e:
                    cache[n] = {'instrument': n, 'error': f"Fetch failed: {str(e)[:80]}"}
            st.session_state['paper_live_data_cache'] = cache
            st.session_state['paper_live_data_ts'] = datetime.now().isoformat()
            cache_age = 0
    if cache_age is not None:
        freshness = "🟢 fresh" if cache_age < 15 else ("🟡 30s old" if cache_age < 60 else "🔴 stale, click Refresh")
        st.caption(f"Live data status: {freshness} · last pull {int(cache_age)}s ago")

    # Per-instrument lot count input — exposes real margin in cards above
    lots_inputs = {}
    lot_cols = st.columns(min(len(selected), 5))
    for idx, n in enumerate(selected):
        with lot_cols[idx % len(lot_cols)]:
            lots_inputs[n] = st.number_input(
                f"{n} lots", min_value=1, max_value=50,
                value=int(st.session_state.get(f"paper_lots_{n}", 1)),
                key=f"paper_lots_{n}",
                help=f"Each lot = {INSTRUMENTS[n]['lot_size']} qty")

    # Per-trade risk preview (helps user see the rupee impact of risk_pct × capital)
    _paper_render_risk_preview(selected, lots_inputs, sp)

    # Render the live-data card per instrument
    summary = {}
    for n in selected:
        live = cache.get(n) or {'instrument': n, 'error': 'No data — click Refresh'}
        live['lot_size'] = INSTRUMENTS[n]['lot_size']  # ensure current
        live['exchange'] = INSTRUMENTS[n]['exchange']
        info = _paper_render_live_data_card(live, lots_inputs[n], capital)
        summary[n] = info

    # Aggregate margin bar
    total_margin = sum(v.get('total_margin', 0) for v in summary.values())
    total_pct = (total_margin / capital * 100) if capital else 0
    bar_color = '#22c55e' if total_pct < 40 else ('#f59e0b' if total_pct < 70 else '#ef4444')
    st.markdown(
        f'<div style="margin:8px 0;padding:10px 14px;border-radius:10px;'
        f'background:rgba(255,255,255,0.02);border:1px solid rgba(255,255,255,0.06);">'
        f'<div style="display:flex;justify-content:space-between;font-size:12px;color:#888;'
        f'margin-bottom:4px;">'
        f'<span>Total margin across selected instruments</span>'
        f'<span style="color:{bar_color};">'
        f'₹{total_margin:,.0f} / ₹{capital:,} ({total_pct:.0f}%)</span></div>'
        f'<div style="height:8px;border-radius:4px;background:rgba(255,255,255,0.06);overflow:hidden;">'
        f'<div style="height:100%;width:{min(100, total_pct):.0f}%;background:{bar_color};'
        f'border-radius:4px;"></div></div></div>',
        unsafe_allow_html=True)
    if total_pct > 70:
        st.warning("High exposure (>70% of capital). Consider reducing lot counts.")

    # ── Step 3 · Strategy params reference + delta ────────────────────
    with st.expander("⚙️ Strategy Parameters (synced from sidebar)", expanded=False):
        st.caption("📌 Edit in sidebar → Strategy Config")
        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("Min Conf", sp.get('min_confluence', 5))
        c1.metric("Capital", f"₹{capital:,.0f}")
        c2.metric("Min Score", sp.get('min_score', 25))
        c2.metric("Risk/Trade", f"{sp.get('risk_pct', 1.5)}%")
        c3.metric("SL ATR", f"{sp.get('sl_atr_mult', 1.5):.1f}")
        c3.metric("TP1/TP2", f"{sp.get('tp1_mult', 1.0)}/{sp.get('tp2_mult', 2.0)}")
        c4.metric("Max Losses", sp.get('max_daily_losses', 3))
        c4.metric("Min ADX", f"≥{sp.get('min_adx', 20)}")
        c5.metric("OI Analysis", "✅" if store.oi_enabled else "❌")
        c5.metric("Realistic", "✅" if store.realistic_mode else "❌")

    delta_target = st.slider(
        "Target Option Delta", 0.3, 0.6, 0.45, 0.05, key="live_delta",
        help="The strike-selection target delta. 0.45 ≈ near-ATM. Higher delta = closer to ATM, "
              "more responsive but pricier; lower delta = OTM, cheaper but slower.")

    st.markdown("---")

    is_running = _paper_running()

    # ── Auto-restore from disk after browser refresh ──────────────────────
    if not is_running and st.session_state.get('paper_trader') is None:
        saved = LiveTrader.load_session_state(suffix=PAPER_STATUS_SUFFIX)
        if saved is not None:
            if not bool(saved.get('paper', True)):
                st.warning(
                    "A previous REAL trading session was found on disk. "
                    "For safety, it was not auto-restored. Review broker positions, "
                    "then start LIVE again with a fresh confirmation if needed."
                )
                return
            # A session was running before the refresh — try to restore
            fyers = st.session_state.get('fyers_client')
            if fyers is not None:
                restored = LiveTrader.restore_from_disk(fyers, suffix=PAPER_STATUS_SUFFIX)
                if restored is not None:
                    st.session_state['paper_trader'] = restored
                    st.session_state['paper_running'] = True
                    _sync_legacy_trader_slot()
                    is_running = True

                    # Re-launch background threads
                    t = threading.Thread(target=run_trader_thread,
                                         args=(restored, 'paper_running', PAPER_STATUS_SUFFIX),
                                         daemon=True)
                    t.start()
                    sw = threading.Thread(target=status_writer_loop,
                                          args=(restored, 5, PAPER_STATUS_SUFFIX),
                                          daemon=True)
                    sw.start()

                    st.toast("♻️ Session restored from disk after refresh!", icon="✅")
            else:
                st.warning("⚠️ A live session was running before refresh, but Fyers is not connected. "
                           "Please re-authenticate to restore your session.")
    # ─────────────────────────────────────────────────────────────────────

    if is_running:
        col1, col2, col3 = st.columns([1, 2, 1])
        with col2:
            st.markdown("""
            <div style="text-align: center; padding: 12px; background: rgba(245,158,11,0.1);
                 border-radius: 12px; border: 1px solid rgba(245,158,11,0.3);">
                <span class="live-dot paper"></span>
                <span style="font-size: 16px; font-weight: 600;">PAPER TRADING ACTIVE</span>
            </div>
            """, unsafe_allow_html=True)
        _, stop_col, _ = st.columns([2, 1, 2])
        with stop_col:
            if st.button("Stop Trading", width='stretch', type="secondary", key="live_stop"):
                trader = _paper_trader()
                if trader:
                    trader.running = False
                st.session_state['paper_running'] = False
                _sync_legacy_trader_slot()
                LiveTrader.clear_session_state(suffix=PAPER_STATUS_SUFFIX)
                save_session_snapshot()
                # Auto-generate EOD report
                generate_eod_report()
                st.rerun()
    else:
        # ── Live-data readiness check — never hard-block, always offer a path ──
        ready_insts = [n for n in selected if cache.get(n) and cache[n].get('spot')]
        missing_insts = [n for n in selected if n not in ready_insts]

        # Per-instrument status row so the user can see exactly what's wrong
        if selected:
            pill_html = '<div style="display:flex;gap:6px;flex-wrap:wrap;margin:6px 0 10px 0;">'
            for n in selected:
                if n in ready_insts:
                    c, label = '#22c55e', '✓ live data'
                else:
                    err = (cache.get(n) or {}).get('error') or 'no spot yet'
                    c, label = '#f59e0b', f'⚠ {err[:48]}'
                pill_html += (
                    f'<div style="padding:4px 10px;border-radius:8px;background:{c}11;'
                    f'border:1px solid {c}66;font-size:12px;color:#ddd;">'
                    f'<b>{n}</b> <span style="color:{c};">· {label}</span></div>'
                )
            pill_html += '</div>'
            st.markdown(pill_html, unsafe_allow_html=True)

        # Advanced toggle: skip the live-data gate entirely (useful after market hours)
        # Honor auto-flag from Learning tab if set
        _auto_skip = st.session_state.pop('_learn_auto_skip_gate', None)
        _skip_default = _auto_skip if _auto_skip is not None else st.session_state.get('paper_skip_gate', False)
        skip_gate = st.checkbox(
            "Skip live-data gate (after-hours testing — uses defaults if quote unavailable)",
            value=_skip_default,
            key="paper_skip_gate",
            help="Use this if Fyers isn't returning quotes (weekend, broker outage) but you still "
                  "want to wire up a paper session with current strategy params.")

        # Learning engine toggle — honor auto-flag from Learning tab if set
        _auto_learn = st.session_state.pop('_learn_auto_enable_learning', None)
        _learn_default = _auto_learn if _auto_learn is not None else st.session_state.get('paper_learning_enabled', True)
        learning_enabled = st.checkbox(
            "🧠 Enable Learning Engine",
            value=_learn_default,
            key="paper_learning_enabled",
            help="When enabled, the system learns from each trade: blocks losing entry types, "
                  "boosts winning ones, and adapts thresholds per regime. View results in the Learning tab.")

        # Effective start list: all selected if skipping gate, else only those with data
        start_list = list(selected) if skip_gate else list(ready_insts)
        if missing_insts and not skip_gate:
            st.info(
                f"**{len(missing_insts)} instrument{'s' if len(missing_insts)!=1 else ''}** missing live "
                f"data: {', '.join(missing_insts)}. **Start** below will use only the {len(ready_insts)} "
                f"instrument{'s' if len(ready_insts)!=1 else ''} with data — or check **Skip live-data gate** "
                f"to include them all with default sizing.")

        # Only truly block when there is NOTHING to trade
        nothing_ready = len(start_list) == 0
        if nothing_ready:
            st.warning("No instruments are ready. Either click 🔄 Refresh live data, "
                        "tick **Skip live-data gate**, or pick instruments with live quotes.")

        btn_label = (
            "▶ Start Paper Trading"
            if not missing_insts or skip_gate
            else f"▶ Start with {len(start_list)} ready · skip {len(missing_insts)}"
        )

        # ── Action row — quick-deploy chips ─────────────────────────────
        # 1h / 4h auto-stop the trader; 'Full' runs until EOD or you click Stop.
        a1, a2, a3, a4 = st.columns([2, 1, 1, 1])
        live_start = a1.button(btn_label, width='stretch', type="primary",
                                 key="live_start", disabled=nothing_ready,
                                 help="Run a full paper session until EOD or you stop it")
        deploy_1h = a2.button("⏱ 1h test", width='stretch', type="secondary",
                                key="live_start_1h", disabled=nothing_ready,
                                help="Run for 60 minutes then auto-stop with a summary")
        deploy_4h = a3.button("⏱ 4h test", width='stretch', type="secondary",
                                key="live_start_4h", disabled=nothing_ready,
                                help="Run for 4 hours then auto-stop")
        deploy_eod = a4.button("🌙 Until EOD", width='stretch', type="secondary",
                                 key="live_start_eod", disabled=nothing_ready,
                                 help="Same as Start — explicit label for full session")
        # Resolve to a single trigger + optional stop_after_minutes
        any_start = live_start or deploy_1h or deploy_4h or deploy_eod
        quick_stop_min = 60 if deploy_1h else (240 if deploy_4h else None)
        if any_start:
                fyers = st.session_state['fyers_client']
                store = get_strategy_store()
                params = {**store.params}
                params['oi_enabled'] = store.oi_enabled
                params['target_delta'] = float(st.session_state.get('live_delta', 0.45))
                # Use the per-instrument lots the user set above (real lot sizes, real margin)
                params['inst_lots'] = {n: int(lots_inputs.get(n, 1)) for n in start_list}
                # Quick-deploy auto-stop (1h / 4h chips set this; full session leaves it unset)
                if quick_stop_min:
                    params['stop_after_minutes'] = quick_stop_min
                # Mutate the selected list so downstream blocks use the effective set
                selected = start_list

                trader = LiveTrader(fyers, instruments=selected, params=params,
                                    paper=True, session_suffix=PAPER_STATUS_SUFFIX)
                # Apply per-instrument lots into the trader so paper sizing matches the cards
                for inst_name, lots_count in params['inst_lots'].items():
                    if inst_name in trader.states:
                        trader.states[inst_name]['lots'] = lots_count
                trader.running = True
                st.session_state['paper_trader'] = trader
                st.session_state['paper_running'] = True
                _sync_legacy_trader_slot()

                # Save initial state to disk so refresh can restore
                trader.save_session_state()

                t = threading.Thread(target=run_trader_thread,
                                     args=(trader, 'paper_running', PAPER_STATUS_SUFFIX),
                                     daemon=True)
                t.start()
                sw = threading.Thread(target=status_writer_loop,
                                      args=(trader, 5, PAPER_STATUS_SUFFIX),
                                      daemon=True)
                sw.start()

                # Stamp the live-data snapshot (spot/ATM/premium/symbol) so the session
                # config tells us what real-market conditions the session started under.
                snapshot = {}
                for n in selected:
                    live = cache.get(n) or {}
                    snapshot[n] = {
                        'spot': live.get('spot'),
                        'atm_strike': live.get('atm_strike'),
                        'atm_ce_premium': live.get('atm_ce_premium'),
                        'atm_pe_premium': live.get('atm_pe_premium'),
                        'pcr': live.get('pcr'),
                        'option_symbol_ce': live.get('option_symbol_ce'),
                        'option_symbol_pe': live.get('option_symbol_pe'),
                        'expiry': live.get('expiry'),
                        'lot_size': INSTRUMENTS[n]['lot_size'],
                        'lots': int(params['inst_lots'].get(n, 1)),
                    }
                config_log = {
                    'started_at': datetime.now().isoformat(),
                    'instruments': selected, 'params': params, 'mode': 'PAPER',
                    'live_market_snapshot': snapshot,
                }
                log_file = os.path.join(LOG_DIR, f"session_config_{date.today()}.json")
                atomic_write_json(log_file, config_log, indent=2)
                st.rerun()


def _render_oi_panel(status):
    """Render Open Interest analysis panel from live trader OI data."""
    oi_data = status.get('oi_data', {})
    if not oi_data:
        store = get_strategy_store()
        if not store.oi_enabled:
            st.info("OI Analysis is disabled. Enable it in sidebar → Strategy Config → OI Analysis.")
        else:
            st.info("No OI data yet. OI is fetched during live trading cycles (NSE/BSE indices only).")
        return

    for inst_name, oi in oi_data.items():
        if not oi:
            continue

        pcr = oi.get('pcr', 0)
        pcr_signal = oi.get('pcr_signal', 'NEUTRAL')
        max_pain = oi.get('max_pain', 0)
        support = oi.get('oi_support', 0)
        resistance = oi.get('oi_resistance', 0)
        spot = oi.get('spot_price', 0)
        bias = oi.get('oi_bias', 'NEUTRAL')
        conf = oi.get('oi_confluence', 0)

        bias_colors = {"BULLISH": "#22c55e", "BEARISH": "#ef4444", "NEUTRAL": "#f59e0b"}
        bias_color = bias_colors.get(bias, "#888")

        st.markdown(f"""
        <div style="background: linear-gradient(135deg, #0f3460 0%, #16213e 100%); border-radius: 12px;
             padding: 16px 20px; margin-bottom: 12px; border: 1px solid #1e3a5f;">
            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px;">
                <span style="font-size:18px; font-weight:700; color:#e0e0e0;">{inst_name}</span>
                <span style="padding:3px 12px; border-radius:8px; font-size:12px; font-weight:600;
                      background:{bias_color}22; color:{bias_color}; border:1px solid {bias_color}55;">
                    {bias} · +{conf} conf
                </span>
            </div>
            <div style="display:grid; grid-template-columns:1fr 1fr 1fr 1fr; gap:12px; font-size:13px;">
                <div style="text-align:center;">
                    <div style="color:#888; font-size:11px;">PCR</div>
                    <div style="font-size:20px; font-weight:700; color:{bias_color};">{pcr:.2f}</div>
                    <div style="color:#888; font-size:11px;">{pcr_signal}</div>
                </div>
                <div style="text-align:center;">
                    <div style="color:#888; font-size:11px;">MAX PAIN</div>
                    <div style="font-size:20px; font-weight:700; color:#64b5f6;">{max_pain:,.0f}</div>
                    <div style="color:#888; font-size:11px;">Spot: {spot:,.0f}</div>
                </div>
                <div style="text-align:center;">
                    <div style="color:#888; font-size:11px;">OI SUPPORT</div>
                    <div style="font-size:20px; font-weight:700; color:#22c55e;">{support:,.0f}</div>
                    <div style="color:#888; font-size:11px;">Put OI: {oi.get('oi_support_oi', 0):,.0f}</div>
                </div>
                <div style="text-align:center;">
                    <div style="color:#888; font-size:11px;">OI RESISTANCE</div>
                    <div style="font-size:20px; font-weight:700; color:#ef4444;">{resistance:,.0f}</div>
                    <div style="color:#888; font-size:11px;">Call OI: {oi.get('oi_resistance_oi', 0):,.0f}</div>
                </div>
            </div>
        </div>
        """, unsafe_allow_html=True)

        # Buildup signals
        buildups = oi.get('buildup_signals', [])
        if buildups:
            with st.expander(f"📈 OI Buildup/Unwinding Signals ({len(buildups)})", expanded=False):
                bdf = pd.DataFrame(buildups)
                if len(bdf) > 0:
                    bdf = bdf.rename(columns={
                        'strike': 'Strike', 'type': 'Opt', 'signal': 'Signal',
                        'oi': 'OI', 'change_oi': 'Change', 'change_pct': 'Chg%'
                    })
                    st.dataframe(bdf, width='stretch', hide_index=True)


def render_live_monitor(status_suffix=""):
    """Live trading monitor with positions, instruments, charts, feed."""
    status = load_status(status_suffix)
    if not status:
        st.info("Waiting for first data cycle...")
        return

    mode = str(status.get('mode') or ('PAPER' if status.get('paper', True) else 'REAL')).upper()
    expected_trade_mode = 'PAPER' if 'PAPER' in mode else ('REAL' if 'REAL' in mode else None)
    trades_snapshot = _monitor_trades_df(status, expected_mode=expected_trade_mode)
    instruments = _sync_instruments_with_trades(status.get('instruments', {}), trades_snapshot)

    # ── Enhanced Quick Metrics Row ──
    total_pnl = sum(d.get('daily_pnl', 0) for d in instruments.values())
    total_gross = sum(d.get('daily_gross_pnl', 0) for d in instruments.values())
    total_charges = sum(d.get('daily_charges', 0) for d in instruments.values())
    total_trades = sum(d.get('trades_today', 0) for d in instruments.values())
    total_wins = sum(d.get('daily_wins', 0) for d in instruments.values())
    total_losses = sum(d.get('daily_losses', 0) for d in instruments.values())
    active_pos = sum(1 for d in instruments.values() if d.get('position'))
    wr = (total_wins / total_trades * 100) if total_trades > 0 else 0

    if instruments:
        m1, m2, m3, m4, m5 = st.columns(5)
        with m1:
            st.metric("💰 Day P&L", f"₹{total_pnl:+,.0f}")
        with m2:
            st.metric("📊 Trades", f"{total_trades}")
        with m3:
            st.metric("✅ Wins", f"{total_wins}")
        with m4:
            st.metric("❌ Losses", f"{total_losses}")
        with m5:
            st.metric("🎯 Win Rate", f"{wr:.0f}%")

        st.markdown("---")

    # Detailed metrics row
    m1, m2, m3, m4, m5, m6 = st.columns(6)
    m1.metric("Net PnL", f"₹{total_pnl:+,.0f}")
    m2.metric("Gross PnL", f"₹{total_gross:+,.0f}")
    m3.metric("Charges", f"₹{total_charges:,.0f}")
    m4.metric("Trades", f"{total_trades} ({total_wins}W/{total_losses}L)")
    m5.metric("Win Rate", f"{wr:.0f}%")
    m6.metric("Active", active_pos)

    # Sub-tabs
    ltab_pos, ltab_inst, ltab_funnel, ltab_oi, ltab_log, ltab_feed, ltab_acc = st.tabs([
        "Positions", "Instruments", "Signal Funnel", "📊 OI Analysis", "Trade Log", "Feed Log", "Accuracy"
    ])

    with ltab_pos:
        has_pos = False
        for inst_name, inst_data in instruments.items():
            pos = inst_data.get('position')
            if pos is None:
                continue
            has_pos = True
            _render_position_card(inst_name, pos)
        rows = _monitor_position_rows(status)
        if rows:
            label = "Position & Scan State" if not has_pos else "All Instruments"
            with st.expander(label, expanded=not has_pos):
                st.dataframe(pd.DataFrame(rows), width='stretch', hide_index=True)
        broker = status.get('broker_snapshot') or {}
        paper_positions = broker.get('positions') or []
        if paper_positions:
            with st.expander("Paper Engine Positions", expanded=True):
                st.dataframe(pd.DataFrame(paper_positions), width='stretch', hide_index=True)
        if not has_pos:
            market_status = get_market_status()
            open_mkts = [n for n in instruments if market_status.get(n, {}).get('open', False)]
            if open_mkts:
                st.info(f"No active positions. Scanning {', '.join(open_mkts)}. See the scan table above for the exact per-instrument reason.")
            else:
                st.warning("All selected markets are closed. Trader will resume when markets open.")

    with ltab_inst:
        market_status = get_market_status()
        num_cols = min(len(instruments), 4)
        cols = st.columns(num_cols)
        for idx, (inst_name, inst_data) in enumerate(instruments.items()):
            with cols[idx % num_cols]:
                net_pnl = inst_data.get('daily_pnl', 0)
                gross_pnl = inst_data.get('daily_gross_pnl', 0)
                charges = inst_data.get('daily_charges', 0)
                mkt = market_status.get(inst_name, {})
                mkt_dot = "🟢" if mkt.get('open') else "🔴"
                pnl_color = "#22c55e" if net_pnl >= 0 else "#ef4444"
                lots = inst_data.get('lots', 1)
                qty = inst_data.get('qty', lots * 75)
                capital_used = (
                    _num(inst_data.get('capital_deployed'), 0.0)
                    or _num(inst_data.get('daily_capital_used'), 0.0)
                )
                last_entry_time = inst_data.get('last_entry_time', '')
                last_exit_time = inst_data.get('last_exit_time', '')
                last_exit_reason = inst_data.get('last_exit_reason', '—')
                # Convert to 12hr
                try:
                    if last_entry_time:
                        last_entry_time = pd.to_datetime(last_entry_time).strftime('%I:%M %p')
                    if last_exit_time:
                        last_exit_time = pd.to_datetime(last_exit_time).strftime('%I:%M %p')
                except Exception:
                    pass

                st.markdown(f"""
                <div style="background: rgba(255,255,255,0.03); border-radius: 12px; padding: 16px;
                     border: 1px solid rgba(255,255,255,0.06);">
                    <div style="font-size: 18px; font-weight: 600;">{mkt_dot} {inst_name}</div>
                    <div style="font-size: 12px; color: #888; margin-bottom: 8px;">{mkt.get('exchange','')} · {mkt.get('hours','')}</div>
                    <div style="color: {pnl_color}; font-size: 24px; font-weight: 700;">₹{net_pnl:+,.0f}</div>
                    <div style="font-size: 12px; color: #888;">Gross ₹{gross_pnl:+,.0f} · Charges ₹{charges:,.0f}</div>
                    <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 4px; margin-top: 10px; font-size: 13px; color: #aaa;">
                        <div>Trades: {inst_data.get('trades_today', 0)}</div>
                        <div>W/L: {inst_data.get('daily_wins',0)}/{inst_data.get('daily_losses',0)}</div>
                        <div>Lots: {lots} ({qty} qty)</div>
                        <div>Capital Used: ₹{capital_used:,.0f}</div>
                        <div>Entry: {last_entry_time or '—'}</div>
                        <div>Exit: {last_exit_time or '—'}</div>
                        <div>Reason: {last_exit_reason}</div>
                        <div>Candle: {str(inst_data.get('last_candle_time','—'))[-8:]}</div>
                    </div>
                </div>
                """, unsafe_allow_html=True)

    with ltab_funnel:
        funnel_rows = _signal_funnel_rows(status)
        if funnel_rows:
            st.caption("Latest scan funnel: raw candidate -> score pass -> precision pass -> APEX pass -> option selected -> trade placed.")
            st.dataframe(pd.DataFrame(funnel_rows), width='stretch', hide_index=True)
            st.caption("Use this table when trades are quiet: it shows whether the blocker is score, precision, APEX, option selection, or broker execution.")
        else:
            st.info("Signal funnel will appear after the first completed scan cycle.")

    with ltab_oi:
        _render_oi_panel(status)

    with ltab_log:
        trades_df = trades_snapshot
        if len(trades_df) > 0:
            st.caption("Showing the synced trade snapshot from SQLite, CSV, and the active status buffer.")
            # Convert timestamps to 12-hour format for display
            df_display = trades_df.copy()
            for col in ['entry_time', 'exit_time', 'timestamp']:
                if col in df_display.columns:
                    try:
                        df_display[col] = pd.to_datetime(df_display[col]).dt.strftime('%I:%M:%S %p')
                    except Exception:
                        pass

            # Compute duration if entry/exit times available
            if 'entry_time' in trades_df.columns and 'exit_time' in trades_df.columns:
                try:
                    t_entry = pd.to_datetime(trades_df['entry_time'])
                    t_exit = pd.to_datetime(trades_df['exit_time'])
                    df_display['duration'] = ((t_exit - t_entry).dt.total_seconds() / 60).round(0).astype(int).astype(str) + ' min'
                except Exception:
                    pass

            # Preferred column order: time, instrument, direction, entry/exit, reason, pnl, lots, capital
            preferred_cols = [
                'entry_time', 'exit_time', 'duration', 'instrument', 'direction', 'entry_type',
                'lots', 'qty', 'strike', 'opt_type',
                'entry_price', 'exit_price', 'exit_reason',
                'gross_pnl', 'charges', 'net_pnl',
                'capital_deployed', 'capital_pct', 'score', 'confluence', 'pnl_pct',
            ]
            display_cols = [c for c in preferred_cols if c in df_display.columns]
            if not display_cols:
                display_cols = [c for c in df_display.columns if c not in ['paper', 'session_id']]

            # Rename for readability
            col_names = {
                'entry_time': 'Entry Time', 'exit_time': 'Exit Time', 'duration': 'Duration',
                'instrument': 'Instrument', 'direction': 'Direction', 'entry_type': 'Type',
                'lots': 'Lots', 'qty': 'Qty', 'strike': 'Strike', 'opt_type': 'Opt',
                'entry_price': 'Entry ₹', 'exit_price': 'Exit ₹', 'exit_reason': 'Exit Reason',
                'gross_pnl': 'Gross ₹', 'charges': 'Charges ₹', 'net_pnl': 'Net ₹',
                'capital_deployed': 'Capital Used ₹', 'capital_pct': 'Cap %',
                'score': 'Score', 'confluence': 'Conf',
                'pnl_pct': 'PnL %',
            }
            st.dataframe(
                df_display[display_cols].rename(columns=col_names),
                width='stretch', height=400, hide_index=True
            )

            # Trade cards (detailed view for each trade)
            with st.expander("Detailed Trade Cards"):
                for idx, row in trades_df.iterrows():
                    result = row.get('result', row.get('net_pnl', 0))
                    if isinstance(result, str):
                        is_win = result == 'WIN'
                    else:
                        is_win = float(result) > 0 if result else False
                    card_color = "#22c55e" if is_win else "#ef4444"
                    entry_t = row.get('entry_time', '—')
                    exit_t = row.get('exit_time', '—')
                    try:
                        entry_t = pd.to_datetime(entry_t).strftime('%I:%M:%S %p')
                        exit_t = pd.to_datetime(exit_t).strftime('%I:%M:%S %p')
                    except Exception:
                        pass
                    net = row.get('net_pnl', row.get('pnl', 0))
                    gross = row.get('gross_pnl', net)
                    charges = row.get('charges', 0)
                    lots = row.get('lots', 1)
                    qty = row.get('qty', lots * 75)
                    capital = get_capital_used(row)
                    capital_pct = get_capital_pct(row)
                    reason = row.get('exit_reason', '—')

                    st.markdown(f"""
                    <div style="background: rgba(255,255,255,0.02); border-left: 3px solid {card_color};
                         border-radius: 8px; padding: 12px 16px; margin-bottom: 8px;">
                        <div style="display:flex; justify-content:space-between;">
                            <span style="font-weight:600; color:{card_color};">
                                {row.get('instrument','—')} {row.get('direction','—')}
                            </span>
                            <span style="font-weight:700; color:{card_color};">₹{net:+,.0f}</span>
                        </div>
                        <div style="display:grid; grid-template-columns:repeat(4,1fr); gap:8px; margin-top:8px; font-size:12px; color:#aaa;">
                            <div>Entry: {entry_t}</div>
                            <div>Exit: {exit_t}</div>
                            <div>Reason: <b>{reason}</b></div>
                            <div>Lots: {lots} ({qty} qty)</div>
                            <div>Entry ₹: {row.get('entry_price','—')}</div>
                            <div>Exit ₹: {row.get('exit_price','—')}</div>
                            <div>Gross: ₹{gross:+,.0f}</div>
                            <div>Charges: ₹{charges:.0f}</div>
                            <div>Capital Used: ₹{capital:,.0f} ({capital_pct:.1f}%)</div>
                            <div>Score: {row.get('score','—')}</div>
                            <div>Type: {row.get('entry_type','—')}</div>
                            <div>Duration: {row.get('bars_held', '—')} bars</div>
                        </div>
                    </div>
                    """, unsafe_allow_html=True)

            # Cumulative PnL chart
            pnl_col = 'net_pnl' if 'net_pnl' in trades_df.columns else 'pnl'
            if PLOTLY_OK and pnl_col in trades_df.columns:
                trades_df['cum_pnl'] = trades_df[pnl_col].cumsum()
                fig = go.Figure()
                fig.add_trace(go.Scatter(x=list(range(1, len(trades_df) + 1)), y=trades_df['cum_pnl'],
                    mode='lines+markers', line=dict(color='#6366f1', width=2),
                    fill='tozeroy', fillcolor='rgba(99,102,241,0.08)'))
                fig.update_layout(title="Cumulative Net PnL", xaxis_title="Trade #",
                                  yaxis_title="PnL (₹)", height=300,
                                  margin=dict(l=40, r=20, t=40, b=30))
                st.plotly_chart(fig, width='stretch')
        else:
            active = []
            for inst_name, inst_data in (status.get('instruments') or {}).items():
                pos = inst_data.get('position')
                if pos:
                    active.append((inst_name, pos))
            if active:
                st.info(f"No completed trades yet, but {len(active)} paper position(s) are open. "
                        "Rows will appear here immediately after exit.")
                st.dataframe(pd.DataFrame([
                    {
                        'Instrument': inst,
                        'Direction': pos.get('dir_str', pos.get('direction')),
                        'Type': pos.get('entry_type'),
                        'Lots': pos.get('lots'),
                        'Qty': pos.get('qty'),
                        'Entry': pos.get('entry_premium', pos.get('entry_price')),
                        'Unrealized': pos.get('unrealized_pnl', 0),
                        'Capital Used': get_capital_used(pos),
                    }
                    for inst, pos in active
                ]), width='stretch', hide_index=True)
            else:
                st.info("No completed paper trades yet and no paper positions are currently open. "
                        "Check Feed Log or the Positions scan table for why entries are waiting.")

    with ltab_feed:
        feed_entries = status.get('feed_log', [])
        if feed_entries:
            feed_instruments = sorted(set(e.get('instrument', '') for e in feed_entries))
            feed_filter = st.selectbox("Filter", ["ALL"] + feed_instruments, key="live_feed_filter")
            if feed_filter != "ALL":
                feed_entries = [e for e in feed_entries if e.get('instrument') == feed_filter]

            event_colors = {
                'SIGNAL': '#6366f1', 'ENTRY': '#22c55e', 'EXIT': '#ef4444',
                'TP1_HIT': '#eab308', 'TP2_HIT': '#eab308', 'TRAIL_SL': '#f97316',
                'SL_PLACED': '#94a3b8', 'TP_PLACED': '#94a3b8',
                'CHARGES': '#a78bfa', 'ERROR': '#dc2626', 'INFO': '#64748b',
            }
            for entry in reversed(feed_entries):
                ts = entry.get('timestamp', '')
                inst = entry.get('instrument', '')
                event = entry.get('event', '')
                msg = entry.get('message', '')
                color = event_colors.get(event, '#888')
                st.markdown(f"""
                <div style="display: flex; gap: 10px; padding: 4px 0; border-bottom: 1px solid rgba(255,255,255,0.04); font-size: 13px;">
                    <span style="color: #666; min-width: 70px;">{ts[-8:]}</span>
                    <span style="color: #aaa; min-width: 80px; font-weight: 500;">{inst}</span>
                    <span style="color: {color}; min-width: 80px; font-weight: 600;">{event}</span>
                    <span style="color: #ccc;">{msg}</span>
                </div>
                """, unsafe_allow_html=True)
        else:
            st.info("Feed log appears as signals are detected and trades execute.")

        feed_file = os.path.join(LOG_DIR, f"uimp_feed_{date.today().strftime('%Y-%m-%d')}.jsonl")
        if os.path.exists(feed_file):
            with st.expander("Full Feed Log File"):
                try:
                    with open(feed_file) as f:
                        lines = f.readlines()
                    st.caption(f"{len(lines)} entries")
                    feed_data = [json.loads(line) for line in lines[-200:]]
                    st.dataframe(_expand_feed_records(feed_data), width='stretch', height=400)
                except Exception as e:
                    st.error(f"Error: {e}")

    with ltab_acc:
        _render_accuracy_report()


def _render_position_card(inst_name, pos):
    dir_str = pos.get('dir_str', 'LONG')
    is_long = dir_str == 'LONG'
    color = "#22c55e" if is_long else "#ef4444"
    opt_type = pos.get('opt_type', 'CE')
    is_futures = opt_type == 'FUT'
    instrument_label = f"{pos.get('strike', '')} {opt_type}" if not is_futures else "FUTURES"

    # Entry time in 12-hour format
    entry_time_raw = pos.get('entry_time', '')
    if entry_time_raw:
        try:
            if isinstance(entry_time_raw, str):
                et = datetime.fromisoformat(entry_time_raw)
            else:
                et = entry_time_raw
            entry_time_12 = et.strftime('%I:%M:%S %p')
        except Exception:
            entry_time_12 = str(entry_time_raw)[-8:]
    else:
        entry_time_12 = '—'

    lots = pos.get('lots', 1)
    qty = pos.get('qty', 0)
    lot_size = qty // lots if lots > 0 else qty
    capital_used = get_capital_used(pos)
    capital_pct = get_capital_pct(pos)
    initial_sl = pos.get('initial_sl', pos.get('sl_price', 0))
    current_sl = pos.get('current_sl', pos.get('sl_price', 0))
    sl_moved = abs(current_sl - initial_sl) if initial_sl and current_sl else 0
    bars_held = pos.get('bars_held', 0)
    max_bars = pos.get('max_bars', 12)
    unrealized = pos.get('unrealized_pnl', 0)
    unreal_color = "#22c55e" if unrealized >= 0 else "#ef4444"

    st.markdown(f"""
    <div class="signal-card {'signal-long' if is_long else 'signal-short'}">
        <div style="display: flex; justify-content: space-between; align-items: center;">
            <div>
                <span style="font-size: 20px; font-weight: 700; color: {color};">{inst_name} {dir_str}</span>
                <span style="font-size: 14px; color: #888; margin-left: 12px;">{pos.get('entry_type', '')}</span>
            </div>
            <div style="text-align: right;">
                <div style="font-size: 13px; color: #888;">Instrument</div>
                <div style="font-size: 16px; font-weight: 600;">{instrument_label}</div>
            </div>
        </div>
        <div style="display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-top: 14px;">
            <div><div style="font-size: 11px; color: #888;">ENTRY</div>
                <div style="font-size: 15px; font-weight: 500;">₹{pos.get('entry_premium', 0):.2f}</div></div>
            <div><div style="font-size: 11px; color: #888;">CURRENT SL</div>
                <div style="font-size: 15px; color: #ef4444;">₹{current_sl:.2f}</div></div>
            <div><div style="font-size: 11px; color: #888;">SCORE</div>
                <div style="font-size: 15px;">{pos.get('score', 0)}</div></div>
            <div><div style="font-size: 11px; color: #888;">UNREALIZED</div>
                <div style="font-size: 15px; color: {unreal_color};">₹{unrealized:+,.0f}</div></div>
        </div>
        <div style="display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-top: 10px;">
            <div><div style="font-size: 11px; color: #888;">ENTRY TIME</div>
                <div style="font-size: 13px; font-weight: 500;">{entry_time_12}</div></div>
            <div><div style="font-size: 11px; color: #888;">LOTS</div>
                <div style="font-size: 13px;">{lots} ({qty} qty)</div></div>
            <div><div style="font-size: 11px; color: #888;">CAPITAL USED</div>
                <div style="font-size: 13px;">₹{capital_used:,.0f} ({capital_pct:.1f}%)</div></div>
            <div><div style="font-size: 11px; color: #888;">BARS</div>
                <div style="font-size: 13px;">{bars_held}/{max_bars}</div></div>
        </div>
        <div style="margin-top: 10px; padding-top: 8px; border-top: 1px solid rgba(255,255,255,0.06); font-size: 12px; color: #888;">
            SL Trail: ₹{initial_sl:.2f} → ₹{current_sl:.2f} (moved {sl_moved:.1f} pts) ·
            Delta: {abs(pos.get('delta', 0)):.3f} · Conf: {pos.get('conf', 0)} ·
            RSI: {pos.get('rsi', 0):.1f} · ST: {pos.get('st_dir', '—')}
        </div>
    </div>
    """, unsafe_allow_html=True)


def _render_accuracy_report():
    all_trades = load_all_history()
    if len(all_trades) == 0:
        st.info("Accuracy report builds as trades execute across sessions.")
        return

    total = len(all_trades)
    pnl_col = 'net_pnl' if 'net_pnl' in all_trades.columns else 'pnl'
    if pnl_col in all_trades.columns:
        wins = int((all_trades[pnl_col] > 0).sum())
        losses = int((all_trades[pnl_col] < 0).sum())
        total_pnl = all_trades[pnl_col].sum()
        avg_win = all_trades[all_trades[pnl_col] > 0][pnl_col].mean() if wins > 0 else 0
        avg_loss = all_trades[all_trades[pnl_col] < 0][pnl_col].mean() if losses > 0 else 0
        gross_p = all_trades[all_trades[pnl_col] > 0][pnl_col].sum()
        gross_l = abs(all_trades[all_trades[pnl_col] < 0][pnl_col].sum())
        pf = gross_p / gross_l if gross_l > 0 else float('inf')
        total_charges = all_trades['charges'].sum() if 'charges' in all_trades.columns else 0
        total_capital_used = all_trades['capital_deployed'].sum() if 'capital_deployed' in all_trades.columns else 0

        a1, a2, a3, a4, a5, a6 = st.columns(6)
        a1.metric("Total Trades", total)
        a2.metric("Win Rate", f"{wins/total*100:.1f}%" if total > 0 else "—")
        a3.metric("Net PnL", f"₹{total_pnl:+,.0f}")
        a4.metric("Profit Factor", f"{pf:.2f}" if pf != float('inf') else "∞")
        a5.metric("Total Charges", f"₹{total_charges:,.0f}")
        a6.metric("Capital Used", f"₹{total_capital_used:,.0f}")

    if 'instrument' in all_trades.columns and pnl_col in all_trades.columns:
        st.markdown("##### By Instrument")
        by_inst = all_trades.groupby('instrument').agg(
            trades=(pnl_col, 'count'), wins=(pnl_col, lambda x: (x > 0).sum()),
            total_pnl=(pnl_col, 'sum'),
            capital_used=('capital_deployed', 'sum'),
        ).reset_index()
        by_inst['wr'] = (by_inst['wins'] / by_inst['trades'] * 100).round(1)
        st.dataframe(by_inst.rename(columns={
            'instrument': 'Instrument', 'trades': 'Trades', 'wins': 'Wins',
            'total_pnl': 'PnL (₹)', 'capital_used': 'Capital Used (₹)', 'wr': 'Win Rate %'
        }), width='stretch', hide_index=True)

    if 'entry_type' in all_trades.columns and pnl_col in all_trades.columns:
        st.markdown("##### By Entry Type")
        by_type = all_trades.groupby('entry_type').agg(
            trades=(pnl_col, 'count'), wins=(pnl_col, lambda x: (x > 0).sum()),
            total_pnl=(pnl_col, 'sum'), avg_pnl=(pnl_col, 'mean'),
            capital_used=('capital_deployed', 'sum'),
        ).reset_index()
        by_type['wr'] = (by_type['wins'] / by_type['trades'] * 100).round(1)
        st.dataframe(by_type.rename(columns={
            'entry_type': 'Entry Type', 'trades': 'Trades', 'wins': 'Wins',
            'total_pnl': 'PnL (₹)', 'avg_pnl': 'Avg PnL',
            'capital_used': 'Capital Used (₹)', 'wr': 'Win Rate %'
        }), width='stretch', hide_index=True)


# ============================================================================
# LOGS & REPORTS TAB
# ============================================================================

def render_logs_reports():
    """Combined logs viewer, live trade log, and auto-generated reports."""
    trade_tab, report_tab, log_tab = st.tabs(["Live Trades", "Daily Reports", "System Logs"])

    # ── Live Trades (real-time) ──
    with trade_tab:
        st.markdown('<div class="section-title">Today\'s Trades</div>', unsafe_allow_html=True)

        # Get completed trades from the stable merged source first:
        # SQLite + CSV + active status buffer. This keeps Reports consistent
        # even after refreshes or when the status JSON rotates.
        live_status = _combined_live_status(include_default=True) or {}
        trades_df = _monitor_trades_df(live_status)
        completed = trades_df.to_dict('records') if len(trades_df) > 0 else []

        # Also try loading from JSON report if no live/DB/CSV trades are found.
        if not completed:
            today_str = date.today().strftime("%Y-%m-%d")
            json_report = os.path.join(REPORTS_DIR, f"report_{today_str}.json")
            if os.path.exists(json_report):
                try:
                    with open(json_report) as f:
                        rdata = json.load(f)
                    completed = rdata.get('trades', [])
                except Exception:
                    pass

        if completed:
            # Running P&L summary
            total_net = sum(t.get('net_pnl', t.get('pnl', 0)) for t in completed)
            total_gross = sum(t.get('gross_pnl', 0) for t in completed)
            total_charges = sum(t.get('charges', 0) for t in completed)
            total_capital_used = sum(get_capital_used(t) for t in completed)
            wins = sum(1 for t in completed if t.get('result') == 'WIN')
            losses = sum(1 for t in completed if t.get('result') == 'LOSS')
            wr = (wins / len(completed) * 100) if completed else 0

            m1, m2, m3, m4, m5 = st.columns(5)
            m1.metric("Net P&L", f"₹{total_net:+,.0f}")
            m2.metric("Trades", f"{len(completed)}", f"{wins}W / {losses}L")
            m3.metric("Win Rate", f"{wr:.0f}%")
            m4.metric("Charges", f"₹{total_charges:,.0f}")
            m5.metric("Capital Used", f"₹{total_capital_used:,.0f}")

            st.markdown("")

            # Trade-by-trade table
            trade_rows = []
            for i, t in enumerate(completed, 1):
                exit_time = t.get('exit_time', t.get('time', ''))
                if len(exit_time) > 10:
                    exit_time = exit_time[11:19]
                d = t.get('direction', '')
                if isinstance(d, int):
                    d = 'LONG' if d == 1 else 'SHORT'
                net = t.get('net_pnl', t.get('pnl', 0))
                capital_used = get_capital_used(t)
                capital_pct = get_capital_pct(t)
                trade_rows.append({
                    '#': i,
                    'Time': exit_time,
                    'Instrument': t.get('instrument', ''),
                    'Dir': d,
                    'Type': t.get('entry_type', ''),
                    'Exit': t.get('exit_reason', ''),
                    'Capital Used': f"₹{capital_used:,.0f}",
                    'Cap %': f"{capital_pct:.1f}%",
                    'Gross': f"₹{t.get('gross_pnl', 0):+,.0f}",
                    'Charges': f"₹{t.get('charges', 0):,.0f}",
                    'Net': f"₹{net:+,.0f}",
                    'Result': t.get('result', ''),
                })
            st.dataframe(pd.DataFrame(trade_rows), hide_index=True, width='stretch')
        else:
            is_running = _any_trading_running()
            if is_running:
                st.caption("No trades yet. Waiting for signals...")
            else:
                st.caption("No trades today. Start a paper trade or auto trade session.")

    # ── Daily Reports (auto-generated at market close) ──
    with report_tab:
        st.markdown('<div class="section-title">Daily Reports</div>', unsafe_allow_html=True)
        st.caption("Reports are auto-generated when market closes. You can also rebuild any date from the synced paper-trade log.")

        report_day = st.date_input("Report date", value=date.today(), key="daily_report_date")
        if st.button("Generate / Refresh Report", key="gen_report"):
            report_text, report_file = generate_eod_report(report_day)
            st.success(f"Report saved: {os.path.basename(report_file)}")

        report_files = sorted(glob.glob(os.path.join(REPORTS_DIR, "report_*.md")), reverse=True)
        if report_files:
            for rf in report_files[:10]:
                fname = os.path.basename(rf)
                report_date = fname.replace("report_", "").replace(".md", "")
                with st.expander(f"{report_date}"):
                    with open(rf) as f:
                        content = f.read()
                    st.markdown(content)
                    st.download_button(f"Download", content, fname, "text/markdown",
                                       key=f"dl_{fname}")
        else:
            st.caption("No reports yet. Reports appear automatically after each trading day.")

    # ── System Logs ──
    with log_tab:
        st.markdown('<div class="section-title">System Logs</div>', unsafe_allow_html=True)
        today = date.today().strftime("%Y-%m-%d")
        log_file = os.path.join(LIVE_LOG_DIR, f"uimp_live_{today}.log")
        if os.path.exists(log_file):
            with open(log_file) as f:
                lines = f.readlines()
            st.code("".join(lines[-80:]), language="text")
        else:
            st.caption("No log file yet. Logs appear after trader starts.")

        with st.expander("All log files"):
            all_files = sorted(glob.glob(os.path.join(LIVE_LOG_DIR, "*")), reverse=True)
            for f in all_files[:20]:
                fname = os.path.basename(f)
                fsize = os.path.getsize(f)
                st.caption(f"`{fname}` — {fsize:,} bytes")


# ============================================================================
# ALGO TRADE TAB
# ============================================================================

# Preset strategy templates
ALGO_PRESETS = {
    "Custom": {},
    "APEX 95+ Guard": {
        'min_confluence': 3, 'min_score': 50, 'min_adx': 12, 'sl_atr_mult': 2.0,
        'tp1_mult': 2.0, 'tp2_mult': 3.0, 'max_daily_losses': 3, 'stale_bars': 45,
        'entry_types': ['TL BREAK', 'MOM ENTRY', 'VWAP REVERT'],
        'precision_entry_types': ['TL BREAK', 'MOM ENTRY', 'VWAP REVERT'],
        'precision_regimes': ['TRENDING', 'BREAKOUT'],
        'precision_convictions': ['HIGH', 'EXTREME'],
        'precision_start_hhmm': 930,
        'precision_end_hhmm': 1520,
        'precision_mcx_start_hhmm': 900,
        'precision_mcx_end_hhmm': 2300,
        'precision_min_score': 45,
        'precision_min_conf': 5,
        'blocked_entry_types': ['ZONE PULL', 'EMA BOUNCE'],
        'apex_min_confidence': 68,
        'apex_vwap_reversion_enabled': True,
        'apex_vwap_deviation_pct': 0.5,
        'apex_premium_target_t1_pct': 5.0,
        'apex_premium_target_t2_pct': 10.0,
        'apex_premium_target_t3_pct': 25.0,
        'tp_mode': 'premium_pct',
        'trama_filter': False, 'rsi_guard': True,
    },
    "APEX Balanced Volume": {
        'min_confluence': 3, 'min_score': 50, 'min_adx': 12, 'sl_atr_mult': 2.0,
        'tp1_mult': 2.0, 'tp2_mult': 3.0, 'max_daily_losses': 3, 'stale_bars': 45,
        'entry_types': ['TL BREAK', 'MOM ENTRY', 'VWAP REVERT', 'ZONE PULL'],
        'precision_entry_types': ['TL BREAK', 'MOM ENTRY', 'VWAP REVERT', 'ZONE PULL'],
        'precision_regimes': ['TRENDING', 'BREAKOUT'],
        'precision_convictions': ['HIGH', 'EXTREME'],
        'precision_start_hhmm': 930,
        'precision_end_hhmm': 1520,
        'precision_mcx_start_hhmm': 900,
        'precision_mcx_end_hhmm': 2300,
        'precision_min_score': 45,
        'precision_min_conf': 5,
        'blocked_entry_types': ['EMA BOUNCE', 'RETEST'],
        'apex_min_confidence': 68,
        'apex_zone_pull_min_confidence': 80,
        'apex_vwap_reversion_enabled': True,
        'apex_vwap_deviation_pct': 0.5,
        'candidate_audit_enabled': True,
        'tp_mode': 'premium_pct',
        'trama_filter': False, 'rsi_guard': True,
    },
    "Conservative": {
        'min_confluence': 6, 'min_score': 35, 'min_adx': 22, 'sl_atr_mult': 1.8,
        'tp1_mult': 1.0, 'tp2_mult': 2.0, 'max_daily_losses': 2, 'stale_bars': 30,
        'entry_types': ['TL BREAK', 'RETEST'],
        'precision_entry_types': ['TL BREAK', 'RETEST'],
        'trama_filter': True, 'rsi_guard': True,
    },
    "Aggressive": {
        'min_confluence': 4, 'min_score': 20, 'min_adx': 18, 'sl_atr_mult': 1.2,
        'tp1_mult': 1.5, 'tp2_mult': 3.0, 'max_daily_losses': 3, 'stale_bars': 50,
        'entry_types': ['TL BREAK', 'RETEST', 'EMA BOUNCE', 'MOM ENTRY'],
        'precision_entry_types': ['TL BREAK', 'RETEST', 'EMA BOUNCE', 'MOM ENTRY'],
        'trama_filter': False, 'rsi_guard': False,
    },
    "Momentum Only": {
        'min_confluence': 4, 'min_score': 30, 'min_adx': 20, 'sl_atr_mult': 1.5,
        'tp1_mult': 1.5, 'tp2_mult': 2.5, 'max_daily_losses': 3, 'stale_bars': 35,
        'entry_types': ['TL BREAK', 'MOM ENTRY'],
        'precision_entry_types': ['TL BREAK', 'MOM ENTRY'],
        'trama_filter': False, 'rsi_guard': False,
    },
    "Zone Specialist": {
        'min_confluence': 5, 'min_score': 30, 'min_adx': 20, 'sl_atr_mult': 1.5,
        'tp1_mult': 1.0, 'tp2_mult': 2.0, 'max_daily_losses': 3, 'stale_bars': 40,
        'entry_types': ['RETEST', 'EMA BOUNCE'],
        'precision_entry_types': ['RETEST', 'EMA BOUNCE'],
        'trama_filter': True, 'rsi_guard': False,
    },
}

ALL_ENTRY_TYPES = ['TL BREAK', 'ZONE PULL', 'VWAP REVERT', 'RETEST', 'EMA BOUNCE', 'MOM ENTRY']


# ============================================================================
# AUTO TRADE — ALGO TRADING HELPERS (production safety layer)
# ============================================================================

ALGO_AUDIT_DIR = os.path.join(LOG_DIR, "algo_audit")
try:
    os.makedirs(ALGO_AUDIT_DIR, exist_ok=True)
except Exception:
    pass


def _algo_compute_strategy_id(params: dict, instruments: list, name: str) -> str:
    """Deterministic SHA-256 hash of the deployable config — used as immutable strategy_id."""
    import hashlib
    # Keep only fields that affect trading behavior; drop volatile/UI-only fields.
    drop_keys = {'inst_lots'}  # lots are sizing, not strategy
    sanitized = {k: v for k, v in (params or {}).items() if k not in drop_keys}
    payload = json.dumps({
        'name': name,
        'instruments': sorted(instruments or []),
        'params': sanitized,
    }, sort_keys=True, default=str)
    h = hashlib.sha256(payload.encode('utf-8')).hexdigest()
    return h[:12]  # short id


def _coerce_money(value):
    """Parse broker money fields that may arrive as numbers or formatted strings."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float, np.integer, np.floating)):
        try:
            return float(value)
        except Exception:
            return None
    try:
        text = str(value).strip().replace(',', '').replace('₹', '').replace('Rs.', '').replace('Rs', '')
        if text.startswith('(') and text.endswith(')'):
            text = '-' + text[1:-1]
        return float(text)
    except Exception:
        return None


def _extract_available_funds(funds_resp):
    """Return (available_amount, source_label) from common FYERS funds shapes."""
    if not isinstance(funds_resp, dict):
        return None, 'empty response'

    containers = []
    for key in ('fund_limit', 'fundLimit', 'funds', 'limits'):
        val = funds_resp.get(key)
        if val:
            containers.append(val)
    data = funds_resp.get('data')
    if isinstance(data, dict):
        for key in ('fund_limit', 'fundLimit', 'funds', 'limits'):
            val = data.get(key)
            if val:
                containers.append(val)
        containers.append(data)
    elif isinstance(data, list):
        containers.append(data)

    rows = []
    for container in containers:
        if isinstance(container, list):
            rows.extend([r for r in container if isinstance(r, dict)])
        elif isinstance(container, dict):
            rows.append(container)

    money_keys = (
        'equityAmount', 'commodityAmount', 'amount', 'value', 'balance',
        'availableBalance', 'available_balance', 'availableMargin',
        'available_margin', 'available', 'cash', 'clearBalance',
        'clear_balance', 'withdrawableBalance', 'withdrawable_balance',
        'collateral', 'net',
    )

    candidates = []
    totals = []
    utilized = []
    for row in rows:
        title = str(row.get('title') or row.get('name') or row.get('label') or '').strip()
        title_l = title.lower()
        rid = str(row.get('id', row.get('code', ''))).strip()
        score = 0
        if rid == '10':
            score += 5
        if any(tok in title_l for tok in ('available balance', 'available margin', 'clear balance', 'withdrawable')):
            score += 5
        elif 'available' in title_l:
            score += 4
        if 'total' in title_l and 'balance' in title_l:
            score += 1
        if any(tok in title_l for tok in ('utilized', 'used', 'blocked', 'payin', 'payout')):
            score -= 3

        values = []
        for key in money_keys:
            if key in row:
                parsed = _coerce_money(row.get(key))
                if parsed is not None:
                    values.append(parsed)
        if not values:
            for key, val in row.items():
                if str(key).lower() in ('id', 'code'):
                    continue
                parsed = _coerce_money(val)
                if parsed is not None:
                    values.append(parsed)
        if values:
            amount = max(values)
            candidates.append((score, amount, title or rid or 'fund row'))
            if 'total' in title_l and 'balance' in title_l:
                totals.append(amount)
            if 'utilized' in title_l or 'used' in title_l:
                utilized.append(amount)

    preferred = [c for c in candidates if c[0] >= 4]
    if preferred:
        preferred.sort(key=lambda c: (c[0], c[1]), reverse=True)
        return preferred[0][1], preferred[0][2]

    if totals and utilized:
        return max(max(totals) - max(utilized), 0.0), 'total balance minus utilized'

    if candidates:
        candidates.sort(key=lambda c: (c[0], c[1]), reverse=True)
        return candidates[0][1], candidates[0][2]

    for key in money_keys:
        parsed = _coerce_money(funds_resp.get(key))
        if parsed is not None:
            return parsed, key
    return None, 'available balance not found'


def _latest_bar_time(df):
    """Return the last candle time from a history DataFrame, avoiding RangeIndex."""
    if df is None or len(df) == 0:
        return None
    value = None
    if hasattr(df, 'columns') and 'date' in df.columns:
        non_null = df['date'].dropna()
        if len(non_null):
            value = non_null.iloc[-1]
    if value is None and getattr(df, 'index', None) is not None and not isinstance(df.index, pd.RangeIndex):
        value = df.index[-1]
    if value is None:
        return None
    ts = pd.to_datetime(value, errors='coerce')
    if pd.isna(ts):
        return None
    if getattr(ts, 'tzinfo', None) is not None:
        ts = ts.tz_convert('Asia/Kolkata').tz_localize(None)
    return ts.to_pydatetime()


def _minutes_from_hhmm(value):
    try:
        v = int(value)
        return (v // 100) * 60 + (v % 100)
    except Exception:
        return None


def _history_symbol_for_preflight(inst_name):
    inst = INSTRUMENTS.get(inst_name, {})
    if inst.get('spot_symbol'):
        return inst.get('spot_symbol')
    try:
        from uimp.engine.live_trader import _mcx_near_month_symbol
        if inst.get('mcx_base'):
            return _mcx_near_month_symbol(inst.get('mcx_base'))
    except Exception:
        pass
    return None


def _broker_position_symbol(pos):
    for key in ('symbol', 'tradingsymbol', 'tradingSymbol', 'fyToken', 'description'):
        val = pos.get(key) if isinstance(pos, dict) else None
        if val:
            return str(val).strip()
    return 'position'


def _position_matches_auto_universe(pos, instruments):
    """True when a broker position belongs to the selected auto-trade instruments."""
    symbol = _broker_position_symbol(pos).upper()
    if not symbol:
        return False
    no_exchange = symbol.split(':', 1)[-1]
    if no_exchange.endswith('-EQ'):
        return False

    for inst_name in instruments or []:
        inst = INSTRUMENTS.get(inst_name, {})
        spot = str(inst.get('spot_symbol') or '').upper()
        prefix = str(inst.get('option_prefix') or '').upper()
        prefix_no_exchange = prefix.split(':', 1)[-1] if prefix else ''
        mcx_base = str(inst.get('mcx_base') or '').upper()

        if spot and symbol == spot:
            return True
        if prefix and symbol.startswith(prefix):
            return True
        if prefix_no_exchange and no_exchange.startswith(prefix_no_exchange):
            return True
        if mcx_base and (symbol.startswith(f"MCX:{mcx_base}") or no_exchange.startswith(mcx_base)):
            return True

    return False


def _algo_preflight_checks(fyers, instruments, params, realistic_mode=True):
    """Run all pre-deployment system checks. Returns list of dicts with name/ok/detail/severity."""
    checks = []

    # 1. Broker connection / token
    try:
        t0 = time.time()
        prof = fyers.get_profile() if fyers else None
        latency_ms = int((time.time() - t0) * 1000)
        if prof and (prof.get('s') == 'ok' or 'data' in prof):
            checks.append({'name': 'Broker session', 'ok': True,
                           'detail': f"OK · {prof.get('data',{}).get('name','—')} · {latency_ms}ms",
                           'severity': 'info'})
        else:
            checks.append({'name': 'Broker session', 'ok': False,
                           'detail': prof.get('message', 'No response') if prof else 'No client',
                           'severity': 'critical'})
            latency_ms = None
    except Exception as e:
        checks.append({'name': 'Broker session', 'ok': False,
                       'detail': f"Error: {str(e)[:80]}", 'severity': 'critical'})
        latency_ms = None

    # 2. API latency
    if latency_ms is not None:
        if latency_ms < 500:
            checks.append({'name': 'API latency', 'ok': True,
                           'detail': f"{latency_ms}ms (good)", 'severity': 'info'})
        elif latency_ms < 1500:
            checks.append({'name': 'API latency', 'ok': True,
                           'detail': f"{latency_ms}ms (acceptable)", 'severity': 'warn'})
        else:
            checks.append({'name': 'API latency', 'ok': False,
                           'detail': f"{latency_ms}ms (slow — may cause slippage)",
                           'severity': 'warn'})

    # 3. Available funds
    try:
        funds_resp = fyers.funds() if hasattr(fyers, 'funds') else None
        if funds_resp and (funds_resp.get('s') == 'ok' or str(funds_resp.get('code', '')) == '200'):
            avail, fund_source = _extract_available_funds(funds_resp)
            capital_needed = float((params or {}).get('capital', 100000) or 0)
            if avail is not None and avail >= capital_needed:
                checks.append({'name': 'Funds available', 'ok': True,
                               'detail': f"₹{avail:,.0f} available · sizing will use broker funds · {fund_source}",
                               'severity': 'info',
                               'available_funds': avail, 'fund_source': fund_source})
            elif avail is not None:
                checks.append({'name': 'Funds available', 'ok': True,
                               'detail': f"₹{avail:,.0f} available; below configured capital ₹{capital_needed:,.0f}, entries will resize/skip by instrument · {fund_source}",
                               'severity': 'warn',
                               'available_funds': avail, 'fund_source': fund_source})
            else:
                checks.append({'name': 'Funds available', 'ok': False,
                               'detail': f"Funds endpoint OK, {fund_source}",
                               'severity': 'warn'})
        else:
            msg = funds_resp.get('message') if isinstance(funds_resp, dict) else None
            checks.append({'name': 'Funds available', 'ok': False,
                           'detail': msg or "Funds endpoint unavailable", 'severity': 'warn'})
    except Exception as e:
        checks.append({'name': 'Funds available', 'ok': False,
                       'detail': f"Funds check failed: {str(e)[:60]}", 'severity': 'warn'})

    # 4. Existing broker exposure
    try:
        pos_resp = fyers.positions() if hasattr(fyers, 'positions') else None
        if pos_resp and pos_resp.get('s') == 'ok':
            positions = pos_resp.get('netPositions', []) or []
            open_positions = []
            for p in positions:
                qty = p.get('netQty', p.get('qty', p.get('quantity', 0)))
                try:
                    qty = float(qty or 0)
                except Exception:
                    qty = 0
                if abs(qty) > 0:
                    open_positions.append(p)
            if open_positions:
                relevant = [
                    p for p in open_positions
                    if _position_matches_auto_universe(p, instruments)
                ]
                unrelated = [p for p in open_positions if p not in relevant]
                if relevant:
                    names = [_broker_position_symbol(p) for p in relevant[:3]]
                    more = f" +{len(relevant) - 3} more" if len(relevant) > 3 else ""
                    checks.append({'name': 'Existing positions', 'ok': False,
                                   'detail': f"{len(relevant)} auto-trade position open: {', '.join(names)}{more}",
                                   'severity': 'critical'})
                else:
                    names = [_broker_position_symbol(p) for p in unrelated[:3]]
                    more = f" +{len(unrelated) - 3} more" if len(unrelated) > 3 else ""
                    checks.append({'name': 'Existing positions', 'ok': True,
                                   'detail': f"{len(unrelated)} unrelated broker position open: {', '.join(names)}{more}",
                                   'severity': 'warn'})
            else:
                checks.append({'name': 'Existing positions', 'ok': True,
                               'detail': "No broker positions open", 'severity': 'info'})
        else:
            checks.append({'name': 'Existing positions', 'ok': False,
                           'detail': "Could not read broker positions", 'severity': 'warn'})
    except Exception as e:
        checks.append({'name': 'Existing positions', 'ok': False,
                       'detail': f"Position check failed: {str(e)[:60]}", 'severity': 'warn'})

    # 5. Orderbook / pending protective orders
    try:
        ob_resp = fyers.orderbook() if hasattr(fyers, 'orderbook') else None
        if ob_resp and ob_resp.get('s') == 'ok':
            orders = ob_resp.get('orderBook', []) or []
            pending = []
            for o in orders:
                status = o.get('status', o.get('orderStatus', ''))
                if status not in (1, 2, 5) and str(status).lower() not in ('filled', 'cancelled', 'rejected'):
                    pending.append(o)
            if pending:
                checks.append({'name': 'Pending orders', 'ok': False,
                               'detail': f"{len(pending)} active broker orders already exist",
                               'severity': 'critical'})
            else:
                checks.append({'name': 'Pending orders', 'ok': True,
                               'detail': "No active broker orders", 'severity': 'info'})
        else:
            checks.append({'name': 'Pending orders', 'ok': False,
                           'detail': "Could not read orderbook", 'severity': 'warn'})
    except Exception as e:
        checks.append({'name': 'Pending orders', 'ok': False,
                       'detail': f"Orderbook check failed: {str(e)[:60]}", 'severity': 'warn'})

    checks.append({'name': 'GTT status', 'ok': True,
                   'detail': "Not used: engine places intraday SL/TP orders",
                   'severity': 'info'})

    # 6. System time drift (vs Fyers server / IST)
    try:
        from datetime import timezone
        now = datetime.now()
        ist_offset = timedelta(hours=5, minutes=30)
        utc_now = datetime.now(timezone.utc)
        expected_ist = (utc_now + ist_offset).replace(tzinfo=None)
        drift_sec = abs((now - expected_ist).total_seconds())
        if drift_sec < 2:
            checks.append({'name': 'Clock sync (IST)', 'ok': True,
                           'detail': f"Drift {drift_sec:.1f}s", 'severity': 'info'})
        elif drift_sec < 10:
            checks.append({'name': 'Clock sync (IST)', 'ok': True,
                           'detail': f"Drift {drift_sec:.1f}s (acceptable)", 'severity': 'warn'})
        else:
            checks.append({'name': 'Clock sync (IST)', 'ok': False,
                           'detail': f"Drift {drift_sec:.0f}s — sync your system clock!",
                           'severity': 'critical'})
    except Exception as e:
        checks.append({'name': 'Clock sync (IST)', 'ok': True,
                       'detail': f"Could not verify ({str(e)[:40]})", 'severity': 'warn'})

    # 5. Market hours (any selected instrument open?)
    try:
        mkt = get_market_status()
        open_insts = [n for n in (instruments or []) if mkt.get(n, {}).get('open')]
        if open_insts:
            checks.append({'name': 'Market open', 'ok': True,
                           'detail': f"Open: {', '.join(open_insts)}", 'severity': 'info'})
        else:
            now = datetime.now()
            # Pre-market window — still OK if deploying soon
            if 9 <= now.hour < 16:
                checks.append({'name': 'Market open', 'ok': True,
                               'detail': "Pre/post session — algo will wait", 'severity': 'warn'})
            else:
                checks.append({'name': 'Market open', 'ok': False,
                               'detail': "All selected markets closed",
                               'severity': 'warn'})
    except Exception:
        checks.append({'name': 'Market open', 'ok': True, 'detail': 'Unknown', 'severity': 'warn'})

    # 6. Data freshness (try a tiny 1-min history pull on first instrument)
    try:
        if instruments:
            inst0 = instruments[0]
            test_sym = _history_symbol_for_preflight(inst0)
            if test_sym:
                df = fetch_data(fyers, test_sym, days_back=1, interval="1")
                if df is not None and len(df) > 0:
                    last_t = _latest_bar_time(df)
                    if last_t is not None:
                        now_ist = datetime.now()
                        age_min = (now_ist - last_t).total_seconds() / 60
                        exchange = INSTRUMENTS.get(inst0, {}).get('exchange', 'NSE')
                        sess = SESSION_TIMES.get(exchange, SESSION_TIMES.get('NSE', {}))
                        open_m = _minutes_from_hhmm(sess.get('market_open', 915))
                        close_m = _minutes_from_hhmm(sess.get('market_close', 1530))
                        now_m = now_ist.hour * 60 + now_ist.minute
                        last_m = last_t.hour * 60 + last_t.minute
                        market_open_now = (
                            open_m is not None and close_m is not None
                            and open_m <= now_m <= close_m
                        )
                        closed_today_with_close_bar = (
                            close_m is not None
                            and now_ist.date() == last_t.date()
                            and now_m > close_m
                            and last_m >= close_m - 20
                        )
                        time_label = last_t.strftime('%H:%M IST')
                        if market_open_now and age_min < 10:
                            checks.append({'name': 'Data freshness', 'ok': True,
                                           'detail': f"Last bar {age_min:.0f}m ago ({inst0})",
                                           'severity': 'info'})
                        elif market_open_now and age_min < 60:
                            checks.append({'name': 'Data freshness', 'ok': True,
                                           'detail': f"Last bar {age_min:.0f}m ago ({inst0}, delayed)",
                                           'severity': 'warn'})
                        elif closed_today_with_close_bar:
                            checks.append({'name': 'Data freshness', 'ok': True,
                                           'detail': f"Last bar {time_label} ({inst0}, market closed)",
                                           'severity': 'info'})
                        elif not market_open_now and age_min < 3 * 24 * 60:
                            checks.append({'name': 'Data freshness', 'ok': True,
                                           'detail': f"Last session bar {time_label} ({inst0})",
                                           'severity': 'warn'})
                        else:
                            checks.append({'name': 'Data freshness', 'ok': False,
                                           'detail': f"Stale: last bar {age_min:.0f}m old",
                                           'severity': 'warn'})
                    else:
                        checks.append({'name': 'Data freshness', 'ok': True,
                                       'detail': "Data ok (no timestamp)", 'severity': 'info'})
                else:
                    checks.append({'name': 'Data freshness', 'ok': False,
                                   'detail': "No history returned", 'severity': 'warn'})
    except Exception as e:
        checks.append({'name': 'Data freshness', 'ok': True,
                       'detail': f"Skipped ({str(e)[:40]})", 'severity': 'warn'})

    # 7. Risk params sanity
    try:
        cap = (params or {}).get('capital', 100000)
        risk = (params or {}).get('risk_pct', 1.5)
        if risk > 1.5:
            checks.append({'name': 'Risk per trade', 'ok': False,
                           'detail': f"{risk}% exceeds APEX 1.5% hard cap",
                           'severity': 'warn'})
        else:
            checks.append({'name': 'Risk per trade', 'ok': True,
                           'detail': f"{risk}% of ₹{cap:,.0f}", 'severity': 'info'})
    except Exception:
        pass

    # 8. Realistic-mode advisory (for REAL deploys)
    if not realistic_mode:
        checks.append({'name': 'Realistic backtest', 'ok': False,
                       'detail': "Realistic mode OFF — backtest may overstate edge",
                       'severity': 'warn'})
    else:
        checks.append({'name': 'Realistic backtest', 'ok': True,
                       'detail': "Slippage + spread + theta modeled", 'severity': 'info'})

    return checks


def _algo_render_preflight(checks):
    """Render pre-flight readiness panel. Returns (all_critical_passed, all_ok)."""
    crit_fail = any((not c['ok']) and c['severity'] == 'critical' for c in checks)
    any_warn = any((not c['ok']) or c['severity'] == 'warn' for c in checks)
    all_ok = all(c['ok'] and c['severity'] == 'info' for c in checks)

    if all_ok:
        banner_color, banner_text = '#22c55e', '✅ ALL SYSTEMS GO'
    elif crit_fail:
        banner_color, banner_text = '#ef4444', '🛑 BLOCKED — critical checks failing'
    else:
        banner_color, banner_text = '#f59e0b', '⚠️ READY WITH CAUTIONS'

    st.markdown(
        f'<div style="background:linear-gradient(135deg,{banner_color}11 0%,#16213e 100%);'
        f'border-radius:12px;padding:14px 18px;margin:12px 0;'
        f'border:1px solid {banner_color}66;display:flex;align-items:center;gap:14px;">'
        f'<span style="font-size:20px;font-weight:800;color:{banner_color};">{banner_text}</span>'
        f'<span style="font-size:12px;color:#888;">Pre-flight system checks for algo deployment</span>'
        f'</div>',
        unsafe_allow_html=True)

    # Render checks in a 2-column grid
    n = len(checks)
    cols = st.columns(2)
    for i, c in enumerate(checks):
        with cols[i % 2]:
            if c['ok'] and c['severity'] == 'info':
                icon, color = '✅', '#22c55e'
            elif c['severity'] == 'critical':
                icon, color = '🛑', '#ef4444'
            else:
                icon, color = '⚠️', '#f59e0b'
            st.markdown(
                f'<div style="display:flex;align-items:center;gap:10px;padding:8px 12px;'
                f'margin:3px 0;border-radius:8px;background:rgba(255,255,255,0.02);'
                f'border-left:3px solid {color};">'
                f'<span style="font-size:14px;">{icon}</span>'
                f'<span style="font-weight:600;color:#e0e0e0;min-width:140px;font-size:13px;">{c["name"]}</span>'
                f'<span style="color:#bbb;font-size:12px;">{c["detail"]}</span>'
                f'</div>',
                unsafe_allow_html=True)

    return (not crit_fail), all_ok


def _algo_evaluate_deployment_gate(qbt_results, params):
    """
    Production-grade deployment gate. Returns (passed: bool, reasons: list[str], stats: dict).
    Aggregates across instruments and applies:
      - min total trades
      - min win rate
      - profit factor >= threshold
      - max DD within configured cap
      - net P&L positive
    """
    min_trades = int(params.get('gate_min_trades', 10))
    min_wr = float(params.get('gate_min_wr', 45.0))
    min_pf = float(params.get('gate_min_pf', 1.3))
    max_dd_pct_cap = float(params.get('gate_max_dd_pct', 5.0))

    reasons_pass = []
    reasons_fail = []
    stats = {'trades': 0, 'wins': 0, 'losses': 0, 'wr': 0,
             'gross_win': 0, 'gross_loss': 0, 'pf': 0,
             'net_pnl': 0, 'max_dd_pct': 0}

    if not qbt_results:
        return False, ["Run Quick Backtest first"], stats

    total_trades, total_wins, total_losses = 0, 0, 0
    gross_win, gross_loss = 0.0, 0.0
    total_pnl = 0.0
    total_capital = 0.0
    worst_dd_pct = 0.0

    for inst, r in qbt_results.items():
        if 'error' in r:
            continue
        trades = r.get('trades', []) or []
        equity = np.array(r.get('equity', []))
        cap = r.get('capital', 100000)
        total_capital += cap

        if len(trades) > 0:
            tdf = pd.DataFrame(trades)
            pcol = 'net_pnl' if 'net_pnl' in tdf.columns else ('pnl' if 'pnl' in tdf.columns else None)
            if pcol:
                wins_df = tdf[tdf[pcol] > 0]
                loss_df = tdf[tdf[pcol] < 0]
                total_wins += len(wins_df)
                total_losses += len(loss_df)
                gross_win += float(wins_df[pcol].sum()) if len(wins_df) else 0
                gross_loss += float(abs(loss_df[pcol].sum())) if len(loss_df) else 0
            total_trades += len(tdf)

        if len(equity) > 0:
            total_pnl += float(equity[-1] - cap)
            peak = np.maximum.accumulate(equity)
            dd = (equity - peak) / peak * 100  # %
            worst = float(dd.min()) if len(dd) else 0
            if worst < worst_dd_pct:
                worst_dd_pct = worst

    wr = (total_wins / total_trades * 100) if total_trades else 0
    pf = (gross_win / gross_loss) if gross_loss > 0 else (float('inf') if gross_win > 0 else 0)
    stats.update({
        'trades': total_trades, 'wins': total_wins, 'losses': total_losses,
        'wr': wr, 'gross_win': gross_win, 'gross_loss': gross_loss,
        'pf': pf, 'net_pnl': total_pnl, 'max_dd_pct': worst_dd_pct,
    })

    # Evaluate
    if total_trades < min_trades:
        reasons_fail.append(f"Trades {total_trades} < min {min_trades}")
    else:
        reasons_pass.append(f"Trades {total_trades} ≥ {min_trades}")
    if total_pnl <= 0:
        reasons_fail.append(f"Net P&L ₹{total_pnl:+,.0f} not positive")
    else:
        reasons_pass.append(f"Net P&L ₹{total_pnl:+,.0f}")
    if wr < min_wr:
        reasons_fail.append(f"Win Rate {wr:.0f}% < {min_wr:.0f}%")
    else:
        reasons_pass.append(f"WR {wr:.0f}% ≥ {min_wr:.0f}%")
    if pf < min_pf:
        reasons_fail.append(f"Profit Factor {pf:.2f} < {min_pf:.2f}")
    else:
        reasons_pass.append(f"PF {pf:.2f} ≥ {min_pf:.2f}")
    if abs(worst_dd_pct) > max_dd_pct_cap:
        reasons_fail.append(f"Max DD {worst_dd_pct:.1f}% exceeds cap {max_dd_pct_cap:.1f}%")
    else:
        reasons_pass.append(f"Max DD {worst_dd_pct:.1f}% within cap")

    passed = len(reasons_fail) == 0
    return passed, (reasons_pass if passed else reasons_fail), stats


def _algo_write_audit_record(strategy_id, name, mode, instruments, params,
                              gate_stats=None, preflight=None, extra=None):
    """Append immutable audit record for every deploy (paper or real)."""
    rec = {
        'timestamp': datetime.now().isoformat(),
        'strategy_id': strategy_id,
        'strategy_name': name,
        'mode': mode,
        'instruments': instruments,
        'params': {k: v for k, v in (params or {}).items() if k != 'entry_types_enabled'},
        'entry_types': (params or {}).get('entry_types_enabled', []),
        'gate_stats': gate_stats or {},
        'preflight': [{'name': c['name'], 'ok': c['ok'], 'detail': c['detail']}
                      for c in (preflight or [])],
        'extra': extra or {},
    }
    try:
        path = os.path.join(ALGO_AUDIT_DIR, f"deploy_{date.today()}_{strategy_id}.json")
        # Append (one JSON object per line) — immutable audit pattern.
        # The JSONL appender stays as plain `a` mode: a single write of a small
        # object is already atomic on POSIX (PIPE_BUF) and any partial line
        # would just be a corrupt suffix, not a corrupt prior record.
        line_path = os.path.join(ALGO_AUDIT_DIR, f"audit_{date.today()}.jsonl")
        with open(line_path, 'a') as f:
            f.write(json.dumps(rec, default=str) + "\n")
        # Per-deploy audit file: atomic write so SIGKILL never produces an empty file
        atomic_write_json(path, rec, indent=2)
        return path
    except Exception as e:
        return f"ERROR:{e}"


ALGO_STRATEGIES_FILE = os.path.join(LOG_DIR, "algo_strategies.json")


def _algo_load_strategies() -> dict:
    """Load saved strategies dict {name: payload}."""
    try:
        if os.path.exists(ALGO_STRATEGIES_FILE):
            with open(ALGO_STRATEGIES_FILE, 'r') as f:
                return json.load(f) or {}
    except Exception:
        pass
    return {}


def _algo_save_strategy(name: str, payload: dict) -> bool:
    """Persist a named strategy. Returns True on success. Atomic write — safe under kill -9."""
    try:
        store = _algo_load_strategies()
        store[name] = {**payload, 'saved_at': datetime.now().isoformat()}
        return atomic_write_json(ALGO_STRATEGIES_FILE, store, indent=2)
    except Exception:
        return False


def _algo_delete_strategy(name: str) -> bool:
    try:
        store = _algo_load_strategies()
        if name in store:
            del store[name]
            return atomic_write_json(ALGO_STRATEGIES_FILE, store, indent=2)
    except Exception:
        pass
    return False


# Risk profile presets — one-click sane defaults for all circuit breakers.
ALGO_RISK_PROFILES = {
    'Conservative': {
        'icon': '🛡️', 'color': '#22c55e',
        'tagline': 'Capital protection first — best for beginners and live first-runs',
        'risk_pct': 0.5,
        'daily_loss_limit_pct': 1.5, 'max_drawdown_pct': 3.0,
        'max_consecutive_losses': 2, 'cooldown_min_after_cb': 60,
        'per_instrument_loss_cap_pct': 0.8, 'per_hour_loss_cap_pct': 0.8,
        'max_open_positions': 1, 'max_slippage_pct': 0.15,
        'max_option_loss_pct': 15.0, 'reversal_guard_min_confirmations': 2,
    },
    'Balanced': {
        'icon': '⚖️', 'color': '#3b82f6',
        'tagline': 'Reasonable risk for steady growth — recommended for most users',
        'risk_pct': 1.0,
        'daily_loss_limit_pct': 2.0, 'max_drawdown_pct': 5.0,
        'max_consecutive_losses': 3, 'cooldown_min_after_cb': 30,
        'per_instrument_loss_cap_pct': 1.5, 'per_hour_loss_cap_pct': 1.5,
        'max_open_positions': 2, 'max_slippage_pct': 0.25,
        'max_option_loss_pct': 20.0, 'reversal_guard_min_confirmations': 3,
    },
    'Aggressive': {
        'icon': '🚀', 'color': '#f59e0b',
        'tagline': 'Higher size & frequency — only after a proven edge in paper',
        'risk_pct': 1.5,
        'daily_loss_limit_pct': 2.0, 'max_drawdown_pct': 8.0,
        'max_consecutive_losses': 5, 'cooldown_min_after_cb': 15,
        'per_instrument_loss_cap_pct': 3.0, 'per_hour_loss_cap_pct': 3.0,
        'max_open_positions': 3, 'max_slippage_pct': 0.40,
        'max_option_loss_pct': 25.0, 'reversal_guard_min_confirmations': 3,
    },
}


def _algo_render_step_indicator(current_step: int, ui_mode: str = "Standard"):
    """Visual numbered step bar at the top of the Auto Trade tab."""
    steps = [
        ("1", "Strategy", "Pick a preset or saved config"),
        ("2", "Instruments", "Choose markets and lot sizes"),
        ("3", "Risk", "Profile + circuit breakers"),
        ("4", "Backtest", "Verify edge over recent days"),
        ("5", "Deploy", "Paper or live with safety gates"),
    ]
    chips = []
    for i, (num, name, hint) in enumerate(steps, start=1):
        if i < current_step:
            bg, color, icon = '#22c55e22', '#22c55e', '✓'
        elif i == current_step:
            bg, color, icon = '#3b82f622', '#60a5fa', num
        else:
            bg, color, icon = '#ffffff08', '#666', num
        # Single-line HTML — no leading whitespace so CommonMark stays in HTML block mode.
        chips.append(
            f'<div style="flex:1;min-width:120px;padding:8px 12px;border-radius:10px;'
            f'background:{bg};border:1px solid {color}55;text-align:left;">'
            f'<div style="display:flex;align-items:center;gap:8px;">'
            f'<span style="background:{color};color:#0b1020;font-weight:800;width:22px;'
            f'height:22px;border-radius:50%;display:inline-flex;align-items:center;'
            f'justify-content:center;font-size:12px;">{icon}</span>'
            f'<span style="font-weight:700;color:#e0e0e0;font-size:13px;">{name}</span>'
            f'</div>'
            f'<div style="margin-top:4px;font-size:11px;color:#888;">{hint}</div>'
            f'</div>'
        )
    html = (
        '<div style="display:flex;gap:8px;flex-wrap:wrap;margin:8px 0 14px 0;">'
        + ''.join(chips) + '</div>'
    )
    st.markdown(html, unsafe_allow_html=True)


def _algo_render_preset_cards(presets: dict, current_key: str, key_prefix: str = "ap"):
    """Render preset choices as clickable cards. Returns the selected key."""
    keys = list(presets.keys())
    if not keys:
        return current_key
    cols = st.columns(min(len(keys), 4))
    selected = current_key if current_key in keys else keys[0]
    for i, k in enumerate(keys):
        with cols[i % len(cols)]:
            p = presets[k] or {}
            tag = p.get('description', '')
            target = p.get('target_wr', '')
            tf = p.get('timeframe', '')
            is_sel = (k == selected)
            border = '2px solid #6366f1' if is_sel else '1px solid #1e3a5f'
            bg = 'linear-gradient(135deg,#1e2a4d 0%,#1a2744 100%)' if is_sel else 'rgba(255,255,255,0.02)'
            badge = ('<span style="position:absolute;top:-8px;right:8px;padding:1px 8px;'
                     'border-radius:8px;font-size:10px;background:#6366f1;color:#fff;">SELECTED</span>'
                     if is_sel else '')
            wr_tf = (
                ((f'WR {target} · ') if target else '')
                + ((f'TF {tf}') if tf else '')
            )
            st.markdown(
                f'<div style="position:relative;padding:12px;border-radius:10px;background:{bg};'
                f'border:{border};min-height:88px;margin-bottom:6px;">'
                f'{badge}'
                f'<div style="font-weight:700;color:#e0e0e0;font-size:14px;margin-bottom:4px;">{k}</div>'
                f'<div style="font-size:11px;color:#aaa;line-height:1.4;">{tag}</div>'
                f'<div style="font-size:11px;color:#666;margin-top:6px;">{wr_tf}</div>'
                f'</div>',
                unsafe_allow_html=True)
            if st.button(("✓ Selected" if is_sel else "Use this"),
                          key=f"{key_prefix}_pick_{k}", width='stretch',
                          type=("secondary" if is_sel else "primary"),
                          disabled=is_sel):
                selected = k
    return selected


def _algo_render_risk_profile_cards(current: str, key_prefix: str = "ap_risk",
                                      capital: int = 100000):
    """Render Conservative/Balanced/Aggressive cards (with rupee amounts). Returns selected key."""
    keys = list(ALGO_RISK_PROFILES.keys())
    cols = st.columns(len(keys))
    selected = current if current in keys else 'Balanced'
    for i, k in enumerate(keys):
        with cols[i]:
            p = ALGO_RISK_PROFILES[k]
            is_sel = (k == selected)
            color = p['color']
            border = f"2px solid {color}" if is_sel else '1px solid #1e3a5f'
            bg = f'linear-gradient(135deg,{color}11 0%,#16213e 100%)' if is_sel else 'rgba(255,255,255,0.02)'
            # Translate percentages into rupee amounts based on capital
            risk_inr = int(capital * p['risk_pct'] / 100)
            daily_inr = int(capital * p['daily_loss_limit_pct'] / 100)
            dd_inr = int(capital * p['max_drawdown_pct'] / 100)
            st.markdown(
                f'<div style="padding:14px;border-radius:12px;background:{bg};'
                f'border:{border};min-height:170px;">'
                f'<div style="display:flex;align-items:center;gap:8px;margin-bottom:6px;">'
                f'<span style="font-size:22px;">{p["icon"]}</span>'
                f'<span style="font-weight:800;color:#e0e0e0;font-size:16px;">{k}</span>'
                f'</div>'
                f'<div style="font-size:12px;color:#aaa;line-height:1.4;margin-bottom:10px;">{p["tagline"]}</div>'
                f'<div style="display:grid;grid-template-columns:1fr;gap:2px;font-size:11px;color:#888;">'
                f'<div>Risk per trade: <b style="color:{color};">{p["risk_pct"]}%</b> '
                f'<span style="color:#666;">(≈ ₹{risk_inr:,})</span></div>'
                f'<div>Daily loss limit: <b style="color:{color};">{p["daily_loss_limit_pct"]}%</b> '
                f'<span style="color:#666;">(stops at ₹{daily_inr:,} down)</span></div>'
                f'<div>Max drawdown: <b style="color:{color};">{p["max_drawdown_pct"]}%</b> '
                f'<span style="color:#666;">(circuit-breaker at ₹{dd_inr:,})</span></div>'
                f'<div>Concurrent positions: <b style="color:{color};">≤ {p["max_open_positions"]}</b></div>'
                f'</div></div>',
                unsafe_allow_html=True)
            if st.button(("✓ Selected" if is_sel else f"Use {k}"),
                          key=f"{key_prefix}_{k}", width='stretch',
                          type=("secondary" if is_sel else "primary"),
                          disabled=is_sel):
                selected = k
    return selected


def _algo_render_instrument_card(name: str, inst: dict, mkt: dict, is_selected: bool,
                                   lots: int, est_premium: int, capital: int):
    """Visual instrument tile with status, lot size, margin preview."""
    open_dot = "🟢" if mkt.get('open') else "🔴"
    capital_per_lot = est_premium * inst['lot_size']
    margin = capital_per_lot * max(1, lots)
    margin_pct = margin / capital * 100 if capital else 0
    color = '#22c55e' if margin_pct < 30 else ('#f59e0b' if margin_pct < 60 else '#ef4444')
    border = '2px solid #6366f1' if is_selected else '1px solid #1e3a5f'
    bg = 'rgba(99,102,241,0.06)' if is_selected else 'rgba(255,255,255,0.02)'
    st.markdown(
        f'<div style="padding:12px;border-radius:10px;background:{bg};'
        f'border:{border};min-height:128px;">'
        f'<div style="display:flex;justify-content:space-between;align-items:center;">'
        f'<span style="font-weight:700;color:#e0e0e0;font-size:15px;">{open_dot} {name}</span>'
        f'<span style="font-size:11px;color:#888;">{mkt.get("exchange","")}</span>'
        f'</div>'
        f'<div style="font-size:11px;color:#888;margin:4px 0;">{mkt.get("hours","")}</div>'
        f'<div style="margin-top:6px;font-size:12px;color:#aaa;">'
        f'Lot size: <b style="color:#90caf9;">{inst["lot_size"]}</b></div>'
        f'<div style="font-size:12px;color:#aaa;">'
        f'Margin: <b style="color:{color};">₹{margin:,.0f}</b> '
        f'<span style="color:#666;">({margin_pct:.0f}% of cap)</span></div>'
        f'</div>',
        unsafe_allow_html=True)


def _algo_compute_health_score(params: dict, instruments: list, enabled_types: list,
                                 qbt_stats: dict = None) -> dict:
    """Compute a 0-100 strategy health score + recommendations."""
    score = 100
    reasons = []  # list of (delta, reason)

    # Risk per trade
    rp = params.get('risk_pct', 1.5)
    if rp > 1.5:
        score -= 15; reasons.append(('-15', f"Risk/trade {rp}% exceeds APEX 1.5% cap"))

    # Daily loss limit
    dll = params.get('daily_loss_limit_pct', 2.0)
    if dll > 5:
        score -= 10; reasons.append(('-10', f"Daily loss limit {dll}% is high"))

    # Concurrent positions
    mop = params.get('max_open_positions', 2)
    if mop > 4:
        score -= 5; reasons.append(('-5', f"{mop} concurrent positions raises correlation risk"))

    # Entry type breadth
    if len(enabled_types) > 4:
        score -= 5; reasons.append(('-5', "All entry types enabled — consider tightening"))
    elif len(enabled_types) < 2:
        score -= 5; reasons.append(('-5', "Only 1 entry type — low diversification"))

    # Instruments count
    if len(instruments) > 4:
        score -= 5; reasons.append(('-5', "Many instruments — capital may be diluted"))

    # Realism / OI
    if not params.get('oi_enabled'):
        reasons.append(('0', "OI confirmation is OFF (optional but recommended)"))

    # QBT outcome influence
    if qbt_stats:
        if qbt_stats.get('trades', 0) == 0:
            score -= 15; reasons.append(('-15', "No backtest yet — strongly recommended"))
        else:
            if qbt_stats.get('wr', 0) < 40:
                score -= 15; reasons.append(('-15', f"Backtest WR {qbt_stats['wr']:.0f}% < 40%"))
            elif qbt_stats.get('wr', 0) >= 55:
                score += 5; reasons.append(('+5', f"Backtest WR {qbt_stats['wr']:.0f}% strong"))
            if qbt_stats.get('net_pnl', 0) < 0:
                score -= 10; reasons.append(('-10', "Backtest unprofitable"))
            elif qbt_stats.get('pf', 0) >= 1.5:
                score += 5; reasons.append(('+5', f"Profit factor {qbt_stats['pf']:.2f} strong"))
    else:
        reasons.append(('0', "Run Quick Backtest to refine this score"))

    score = max(0, min(100, score))
    if score >= 80:
        rating, color = 'EXCELLENT', '#22c55e'
    elif score >= 60:
        rating, color = 'GOOD', '#3b82f6'
    elif score >= 40:
        rating, color = 'CAUTION', '#f59e0b'
    else:
        rating, color = 'RISKY', '#ef4444'

    return {'score': score, 'rating': rating, 'color': color, 'reasons': reasons}


def _algo_render_insights_card(health: dict, params: dict, instruments: list,
                                 inst_lots: dict, qbt_stats: dict = None):
    """Live strategy insights — health, projected metrics, recommendations."""
    capital = params.get('capital', 100000)

    # Projected daily trades — heuristic from QBT or default
    if qbt_stats and qbt_stats.get('trades', 0) > 0:
        # QBT is 5 days — divide by 5
        proj_trades = qbt_stats['trades'] / 5
        proj_pnl_low = qbt_stats.get('net_pnl', 0) / 5 * 0.6
        proj_pnl_high = qbt_stats.get('net_pnl', 0) / 5 * 1.4
        bt_source = "from 5-day backtest"
    else:
        proj_trades = len(instruments) * 1.5  # rough heuristic: 1-2 setups/day per instrument
        proj_pnl_low = -capital * 0.005
        proj_pnl_high = capital * 0.012
        bt_source = "heuristic (run backtest for accuracy)"

    # Capital deployed estimate
    total_margin = 0
    for inst_name in instruments:
        if inst_name in INSTRUMENTS:
            lot_size = INSTRUMENTS[inst_name]['lot_size']
            est_premium = 250 if 'NIFTY' in inst_name and 'BANK' not in inst_name else 350
            total_margin += est_premium * lot_size * inst_lots.get(inst_name, 1)
    deployed_pct = total_margin / capital * 100 if capital else 0

    # Build reasons HTML — flat, no leading whitespace per line
    reasons_html = ""
    for delta, msg in health['reasons'][:6]:
        d_color = '#22c55e' if delta.startswith('+') else ('#ef4444' if delta.startswith('-') else '#888')
        reasons_html += (
            f'<div style="display:flex;gap:8px;padding:3px 0;font-size:12px;color:#bbb;">'
            f'<span style="color:{d_color};font-weight:700;min-width:32px;">{delta}</span>'
            f'<span>{msg}</span></div>'
        )

    pnl_color = '#22c55e' if proj_pnl_high > 0 else '#ef4444'
    reasons_inner = (reasons_html if reasons_html
                     else '<div style="color:#888;font-size:12px;">No notes — looks good.</div>')
    st.markdown(
        '<div style="background:linear-gradient(135deg,#0f3460 0%,#16213e 100%);'
        'border-radius:14px;padding:16px 20px;margin:12px 0;border:1px solid #1e3a5f;">'
        '<div style="display:grid;grid-template-columns:1fr 2fr;gap:18px;">'
        f'<div style="text-align:center;padding:12px;border-radius:10px;'
        f'background:{health["color"]}11;border:1px solid {health["color"]}55;">'
        '<div style="font-size:11px;color:#888;text-transform:uppercase;letter-spacing:0;">Health Score</div>'
        f'<div style="font-size:48px;font-weight:800;color:{health["color"]};line-height:1.1;">{health["score"]}</div>'
        f'<div style="font-size:13px;font-weight:700;color:{health["color"]};margin-top:2px;">{health["rating"]}</div>'
        '</div>'
        '<div>'
        '<div style="display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-bottom:10px;">'
        '<div>'
        '<div style="font-size:11px;color:#888;text-transform:uppercase;">Capital deployed</div>'
        f'<div style="font-size:18px;font-weight:700;color:#90caf9;">₹{total_margin:,.0f}</div>'
        f'<div style="font-size:11px;color:#666;">{deployed_pct:.0f}% of ₹{capital:,.0f}</div>'
        '</div>'
        '<div>'
        '<div style="font-size:11px;color:#888;text-transform:uppercase;">Projected trades/day</div>'
        f'<div style="font-size:18px;font-weight:700;color:#e0e0e0;">~{proj_trades:.1f}</div>'
        f'<div style="font-size:11px;color:#666;">{bt_source}</div>'
        '</div>'
        '<div>'
        '<div style="font-size:11px;color:#888;text-transform:uppercase;">Projected daily P&L</div>'
        f'<div style="font-size:18px;font-weight:700;color:{pnl_color};">₹{proj_pnl_low:+,.0f} → ₹{proj_pnl_high:+,.0f}</div>'
        f'<div style="font-size:11px;color:#666;">{bt_source}</div>'
        '</div></div>'
        '<div style="max-height:110px;overflow-y:auto;padding-top:6px;'
        'border-top:1px solid rgba(255,255,255,0.08);">'
        f'{reasons_inner}'
        '</div></div></div></div>',
        unsafe_allow_html=True)


def _algo_render_sticky_actions(qbt_ready: bool, gate_passed: bool, preflight_ok: bool,
                                  is_multi: bool, ack_ok: bool, tfs_str: str = ""):
    """Sticky-feeling, prominent action bar at the bottom of the configurator."""
    st.markdown(
        '<div style="margin:14px 0 6px 0;padding:8px 0;border-top:1px solid rgba(255,255,255,0.10);">'
        '<div style="font-size:11px;color:#888;text-transform:uppercase;'
        'letter-spacing:0;margin-bottom:6px;">Actions</div></div>',
        unsafe_allow_html=True)

    if is_multi:
        c1, c2, c3 = st.columns([1, 1, 1])
        with c1:
            run_qbt = st.button("🔬 Quick Backtest", width='stretch',
                                 type="secondary", key="algo_quickbt")
        with c2:
            deploy_paper = st.button(f"▶ Deploy Multi-TF Paper ({tfs_str})",
                                      width='stretch', type="primary",
                                      key="algo_deploy_paper")
        with c3:
            st.caption("REAL deploy disabled in Multi-TF mode (paper only).")
        return run_qbt, deploy_paper, False
    else:
        c1, c2, c3 = st.columns([1, 1, 1])
        with c1:
            run_qbt = st.button("🔬 Quick Backtest", width='stretch',
                                 type="secondary", key="algo_quickbt")
        with c2:
            deploy_paper = st.button("▶ Deploy Paper", width='stretch',
                                      type="primary", key="algo_deploy_paper")
        with c3:
            real_ok = gate_passed and preflight_ok and ack_ok
            if real_ok:
                deploy_real = st.button("🔴 Deploy REAL", width='stretch',
                                         type="secondary", key="algo_deploy_real")
            else:
                deploy_real = st.button("🔒 Deploy REAL", width='stretch',
                                         type="secondary", key="algo_deploy_real",
                                         disabled=True)
                blockers = []
                if not qbt_ready:
                    blockers.append("run Backtest")
                elif not gate_passed:
                    blockers.append("gate fails")
                if not preflight_ok:
                    blockers.append("pre-flight critical")
                if not ack_ok:
                    blockers.append('type "DEPLOY REAL"')
                st.caption("🔒 " + " · ".join(blockers))
        return run_qbt, deploy_paper, deploy_real


def _algo_render_next_step_chip(selected_instruments, enabled_types, qbt_ready,
                                  gate_passed, preflight_ok, ack_ok, is_multi):
    """Compact chip showing the user what to do next (always visible)."""
    msg, color, icon = None, '#3b82f6', '▶'
    if not selected_instruments:
        msg, color, icon = "Pick at least one instrument", '#f59e0b', '⚠'
    elif not enabled_types:
        msg, color, icon = "Enable at least one entry type", '#f59e0b', '⚠'
    elif not qbt_ready:
        msg, color, icon = "Run Quick Backtest to evaluate this strategy", '#3b82f6', '🔬'
    elif not gate_passed:
        msg, color, icon = "Backtest didn't clear the gate — try a different preset or risk profile", '#f59e0b', '⚠'
    elif not preflight_ok:
        msg, color, icon = "Run Pre-flight checks before deploying", '#3b82f6', '🚀'
    elif is_multi:
        msg, color, icon = "Ready to deploy Multi-TF paper", '#22c55e', '✓'
    elif not ack_ok:
        msg, color, icon = 'Paper-ready. To go LIVE: type "DEPLOY REAL" in the confirmation', '#22c55e', '✓'
    else:
        msg, color, icon = "All systems go — Deploy Paper or Deploy REAL", '#22c55e', '✅'
    st.markdown(
        f'<div style="margin:6px 0 10px 0;padding:8px 14px;border-radius:8px;'
        f'background:{color}11;border-left:4px solid {color};display:flex;align-items:center;gap:10px;">'
        f'<span style="font-size:16px;">{icon}</span>'
        f'<span style="font-size:13px;color:#e0e0e0;"><b>Next:</b> {msg}</span>'
        f'</div>',
        unsafe_allow_html=True)


def _algo_render_welcome():
    """Compact welcome banner shown only the first time, dismissible."""
    if st.session_state.get('algo_welcome_dismissed', False):
        return
    st.markdown(
        '<div style="margin:8px 0 12px 0;padding:14px 18px;border-radius:12px;'
        'background:linear-gradient(135deg,#1e3a5f33 0%,#16213e 100%);'
        'border:1px solid #1e3a5f;">'
        '<div style="display:flex;align-items:center;gap:10px;margin-bottom:6px;">'
        '<span style="font-size:18px;">👋</span>'
        '<span style="font-size:15px;font-weight:700;color:#e0e0e0;">Welcome to Auto Trade</span>'
        '</div>'
        '<div style="font-size:12px;color:#aaa;line-height:1.5;">'
        'Pick a <b style="color:#90caf9;">strategy preset</b>, choose your <b style="color:#90caf9;">instruments and lot size</b>, '
        'select a <b style="color:#90caf9;">risk profile</b>, run a <b style="color:#90caf9;">5-day backtest</b>, '
        'then <b style="color:#90caf9;">Deploy Paper</b> (safe practice) or <b style="color:#90caf9;">Deploy REAL</b> '
        '(live money — requires gate pass, pre-flight ok, and typed confirmation).'
        '</div>'
        '<div style="font-size:11px;color:#666;margin-top:6px;">'
        'Tip: edit <b>Capital</b> and base <b>Risk %</b> in the left sidebar under <i>Strategy Config</i>.'
        '</div></div>',
        unsafe_allow_html=True)
    c1, c2 = st.columns([5, 1])
    with c2:
        if st.button("Got it", key="algo_welcome_dismiss", width='stretch'):
            st.session_state['algo_welcome_dismissed'] = True
            st.rerun()


def _algo_friendly_validation(selected_instruments, enabled_types, inst_lots, capital):
    """Inline validation messages. Returns list of (severity, message)."""
    msgs = []
    if not selected_instruments:
        msgs.append(('error', 'Select at least one instrument to trade.'))
    if not enabled_types:
        msgs.append(('error', 'Enable at least one entry type — the algo needs setups to scan.'))
    if selected_instruments and inst_lots:
        total_margin = 0
        for inst in selected_instruments:
            if inst in INSTRUMENTS:
                lot = INSTRUMENTS[inst]['lot_size']
                prem = 250 if 'NIFTY' in inst and 'BANK' not in inst else 350
                total_margin += prem * lot * inst_lots.get(inst, 1)
        if capital and total_margin > capital * 0.8:
            msgs.append(('warn', f"Margin ₹{total_margin:,.0f} is >80% of capital — leaves little room for losses."))
    return msgs


# Friendly trail-mode metadata (human-readable labels, descriptions, technical key)
ALGO_TRAIL_MODES = {
    'Lock-In Profit (Aggressive)': {
        'tech_key': 'V10 Aggressive (Points)',
        'icon': '🔒', 'color': '#22c55e',
        'desc': 'Locks profit at fixed point levels (1pt→0, 3pt→1, …). Best when moves are decisive.',
        'best_for': 'Trending markets, momentum entries',
    },
    'Adaptive ATR Trail (Balanced)': {
        'tech_key': 'V7 ATR-Based',
        'icon': '📐', 'color': '#3b82f6',
        'desc': 'Trails the stop by N×ATR — adapts to current volatility automatically.',
        'best_for': 'Mixed conditions, anyone unsure which to use',
    },
    'Premium Step Trail (Options-aware)': {
        'tech_key': 'V9 Staged Premium',
        'icon': '🎯', 'color': '#f59e0b',
        'desc': 'Trails based on option premium % moves in stages — accounts for theta/IV.',
        'best_for': 'Buying option premium, calmer trends',
    },
}


def _algo_render_trail_mode_cards(current_label: str, key_prefix: str = "ap_trail"):
    """Visual cards for exit/trail mode selection. Returns selected label."""
    keys = list(ALGO_TRAIL_MODES.keys())
    cols = st.columns(len(keys))
    selected = current_label if current_label in keys else keys[1]  # default balanced
    for i, k in enumerate(keys):
        with cols[i]:
            m = ALGO_TRAIL_MODES[k]
            is_sel = (k == selected)
            color = m['color']
            border = f"2px solid {color}" if is_sel else '1px solid #1e3a5f'
            bg = f'linear-gradient(135deg,{color}11 0%,#16213e 100%)' if is_sel else 'rgba(255,255,255,0.02)'
            st.markdown(
                f'<div style="padding:12px;border-radius:10px;background:{bg};'
                f'border:{border};min-height:118px;">'
                f'<div style="display:flex;align-items:center;gap:8px;margin-bottom:6px;">'
                f'<span style="font-size:18px;">{m["icon"]}</span>'
                f'<span style="font-weight:700;color:#e0e0e0;font-size:13px;">{k}</span>'
                f'</div>'
                f'<div style="font-size:11px;color:#aaa;line-height:1.4;margin-bottom:6px;">{m["desc"]}</div>'
                f'<div style="font-size:10px;color:#666;"><b>Best for:</b> {m["best_for"]}</div>'
                f'</div>',
                unsafe_allow_html=True)
            if st.button(("✓ Selected" if is_sel else "Use this"),
                          key=f"{key_prefix}_{i}", width='stretch',
                          type=("secondary" if is_sel else "primary"),
                          disabled=is_sel):
                selected = k
    return selected


def _algo_load_paper_baseline(days_back: int = 14) -> dict:
    """Scan recent paper-mode session_config + trade CSVs to compute a paper baseline.
    Returns: {sessions, trades, wins, wr, net_pnl, days, last_session}.
    """
    stats = {'sessions': 0, 'trades': 0, 'wins': 0, 'losses': 0,
             'wr': 0.0, 'net_pnl': 0.0, 'days': 0, 'last_session': None}
    try:
        cutoff = date.today() - timedelta(days=days_back)
        # Scan session_config files to find PAPER deploys
        cfgs = sorted(glob.glob(os.path.join(LOG_DIR, "session_config_*.json")))
        paper_dates = []
        for path in cfgs:
            try:
                with open(path) as f:
                    cfg = json.load(f)
                if cfg.get('mode') not in ('PAPER', 'MULTI-TF PAPER'):
                    continue
                # session_config_YYYY-MM-DD.json — date in filename
                ds = os.path.basename(path).replace('session_config_', '').replace('.json', '')
                try:
                    d = datetime.strptime(ds, '%Y-%m-%d').date()
                except Exception:
                    continue
                if d < cutoff:
                    continue
                paper_dates.append(d)
                stats['sessions'] += 1
                if stats['last_session'] is None or d > stats['last_session']:
                    stats['last_session'] = d
            except Exception:
                continue
        # Aggregate trade CSVs for the paper dates
        for d in paper_dates:
            patterns = glob.glob(os.path.join(LOG_DIR, f"uimp_live_*_{d.isoformat()}.csv"))
            for p in patterns:
                try:
                    df = pd.read_csv(p)
                    if df.empty:
                        continue
                    pcol = 'net_pnl' if 'net_pnl' in df.columns else ('pnl' if 'pnl' in df.columns else None)
                    if pcol is None:
                        continue
                    stats['trades'] += len(df)
                    stats['wins'] += int((df[pcol] > 0).sum())
                    stats['losses'] += int((df[pcol] < 0).sum())
                    stats['net_pnl'] += float(df[pcol].sum())
                except Exception:
                    continue
        stats['days'] = len(set(paper_dates))
        if stats['trades'] > 0:
            stats['wr'] = stats['wins'] / stats['trades'] * 100
    except Exception:
        pass
    return stats


def _algo_render_migration_wizard(qbt_stats: dict, gate_passed: bool,
                                    preflight_ok: bool, paper_stats: dict):
    """4-step paper→live migration wizard. Renders a compact 4-step status row.
    Defensive against partial dicts — any missing field defaults to 0.
    """
    qbt_stats = qbt_stats or {}
    paper_stats = paper_stats or {}

    def _gnum(d, k, default=0):
        v = d.get(k)
        return default if v is None else v

    # Step 1: Backtest passed?
    qbt_trades = int(_gnum(qbt_stats, 'trades', 0))
    s1_ok = bool(qbt_stats and qbt_trades > 0 and gate_passed)
    if qbt_trades > 0:
        s1_text = (f"{qbt_trades}T · {float(_gnum(qbt_stats, 'wr', 0)):.0f}%WR "
                   f"· ₹{float(_gnum(qbt_stats, 'net_pnl', 0)):+,.0f}")
    else:
        s1_text = "Not run yet"
    # Step 2: Paper baseline?
    p_trades = int(_gnum(paper_stats, 'trades', 0))
    p_wr = float(_gnum(paper_stats, 'wr', 0))
    s2_ok = bool(p_trades >= 10 and p_wr >= 40)
    if int(_gnum(paper_stats, 'sessions', 0)) > 0:
        s2_text = (f"{int(_gnum(paper_stats, 'sessions', 0))} sessions · "
                   f"{p_trades} trades · {p_wr:.0f}%WR · "
                   f"₹{float(_gnum(paper_stats, 'net_pnl', 0)):+,.0f}")
    else:
        s2_text = "No paper sessions in last 14 days"
    # Step 3: System pre-flight
    s3_ok = bool(preflight_ok)
    s3_text = "Critical checks pass" if preflight_ok else "Pre-flight not run / failing"
    # Step 4: Graduated-live readiness (combine all)
    s4_ok = s1_ok and s2_ok and s3_ok

    steps = [
        ("1", "Backtest", s1_text, s1_ok),
        ("2", "Paper baseline", s2_text, s2_ok),
        ("3", "System ready", s3_text, s3_ok),
        ("4", "Live-safe", "All four green → graduated live unlocked" if s4_ok
              else "Complete the steps to unlock graduated live", s4_ok),
    ]
    chips = []
    for num, name, detail, ok in steps:
        color = '#22c55e' if ok else '#f59e0b'
        icon = '✓' if ok else '○'
        chips.append(
            f'<div style="flex:1;min-width:160px;padding:10px 12px;border-radius:10px;'
            f'background:{color}11;border-left:4px solid {color};">'
            f'<div style="display:flex;align-items:center;gap:6px;font-size:12px;color:#888;">'
            f'<span style="color:{color};font-weight:800;">{icon} Step {num}</span>'
            f'<span style="color:#aaa;font-weight:600;">— {name}</span>'
            f'</div>'
            f'<div style="font-size:11px;color:#bbb;margin-top:3px;">{detail}</div>'
            f'</div>'
        )
    html = (
        '<div style="display:flex;gap:8px;flex-wrap:wrap;margin:8px 0;">'
        + ''.join(chips) + '</div>'
    )
    st.markdown(html, unsafe_allow_html=True)
    return s4_ok


def _render_risk_thermometer(daily_pnl: float, capital: float,
                               max_dd_limit_pct: float = 5.0,
                               entry_block_pct: float = 3.0):
    """Vertical risk thermometer — green / yellow / red zones for daily drawdown."""
    pct = (daily_pnl / capital * 100) if capital else 0
    # Loss is negative; thermometer shows how close to the floor we are
    loss_pct = abs(min(0, pct))  # 0 if profitable, otherwise abs(drawdown)
    fill_pct = min(100, loss_pct / max_dd_limit_pct * 100) if max_dd_limit_pct else 0
    # Zones based on % of max DD limit consumed
    if loss_pct < entry_block_pct * 0.5:
        zone_color, zone_label = '#22c55e', 'NORMAL'
    elif loss_pct < entry_block_pct:
        zone_color, zone_label = '#f59e0b', 'CAUTION'
    elif loss_pct < max_dd_limit_pct:
        zone_color, zone_label = '#f97316', 'ENTRY-BLOCK'
    else:
        zone_color, zone_label = '#ef4444', 'HARD-STOP'
    pnl_color = '#22c55e' if pct >= 0 else '#ef4444'
    arrow_top = 100 - fill_pct  # invert: 0% drawdown at top
    st.markdown(
        f'<div style="background:rgba(255,255,255,0.02);border-radius:10px;'
        f'padding:12px 14px;border:1px solid #1e3a5f;height:100%;">'
        f'<div style="font-size:11px;color:#888;text-transform:uppercase;letter-spacing:0;">'
        f'Risk Thermometer</div>'
        f'<div style="display:flex;gap:14px;align-items:center;margin-top:8px;">'
        # Vertical bar
        f'<div style="position:relative;width:18px;height:140px;border-radius:10px;'
        f'background:linear-gradient(to top,#ef4444 0%,#ef4444 {100-100*max_dd_limit_pct/max_dd_limit_pct:.0f}%,'
        f'#f97316 {100-100*entry_block_pct/max_dd_limit_pct:.0f}%,'
        f'#f59e0b {100-100*(entry_block_pct*0.5)/max_dd_limit_pct:.0f}%,'
        f'#22c55e 100%);'
        f'border:1px solid #333;">'
        f'<div style="position:absolute;top:{arrow_top:.0f}%;left:-6px;width:30px;height:2px;'
        f'background:#fff;box-shadow:0 0 4px rgba(255,255,255,0.6);"></div>'
        f'</div>'
        # Numbers
        f'<div style="flex:1;">'
        f'<div style="font-size:24px;font-weight:800;color:{pnl_color};">₹{daily_pnl:+,.0f}</div>'
        f'<div style="font-size:12px;color:#aaa;">{pct:+.2f}% · zone: '
        f'<b style="color:{zone_color};">{zone_label}</b></div>'
        f'<div style="font-size:11px;color:#666;margin-top:6px;">'
        f'• Caution at -{entry_block_pct*0.5:.1f}% · '
        f'• Entry block at -{entry_block_pct:.1f}% · '
        f'• Hard stop at -{max_dd_limit_pct:.1f}%</div>'
        f'</div></div></div>',
        unsafe_allow_html=True)


def _render_circuit_breaker_card(metrics, params):
    """Large card showing the 3 CB states with color transitions."""
    pnl = metrics.get('pnl', 0)
    capital = params.get('capital', 100000)
    daily_loss_pct = params.get('daily_loss_limit_pct', 2.0)
    max_dd_pct = params.get('max_drawdown_pct', 5.0)
    drawdown_pct = abs(min(0, pnl / capital * 100)) if capital else 0
    consec = metrics.get('losses', 0)
    max_consec = params.get('max_consecutive_losses', 3)

    if drawdown_pct >= max_dd_pct:
        state, color, icon = 'HARD-STOP', '#ef4444', '🛑'
        desc = 'Drawdown limit hit — trading halted.'
    elif drawdown_pct >= daily_loss_pct or consec >= max_consec:
        state, color, icon = 'ENTRY-BLOCKED', '#f97316', '⛔'
        desc = ('Daily-loss limit hit — new entries blocked, open positions managed.'
                if drawdown_pct >= daily_loss_pct
                else f'{consec} consecutive losses — cooldown active.')
    elif drawdown_pct >= daily_loss_pct * 0.66:
        state, color, icon = 'WARNING', '#f59e0b', '⚠️'
        desc = 'Within 33% of daily-loss limit — be careful.'
    else:
        state, color, icon = 'NORMAL', '#22c55e', '✓'
        desc = 'All risk metrics within bounds.'

    st.markdown(
        f'<div style="background:linear-gradient(135deg,{color}11 0%,#16213e 100%);'
        f'border-radius:10px;padding:14px 18px;border:1px solid {color}66;height:100%;">'
        f'<div style="font-size:11px;color:#888;text-transform:uppercase;letter-spacing:0;">'
        f'Circuit Breaker</div>'
        f'<div style="display:flex;align-items:center;gap:10px;margin-top:6px;">'
        f'<span style="font-size:28px;">{icon}</span>'
        f'<span style="font-size:20px;font-weight:800;color:{color};">{state}</span>'
        f'</div>'
        f'<div style="font-size:12px;color:#bbb;margin-top:6px;line-height:1.45;">{desc}</div>'
        f'<div style="font-size:11px;color:#666;margin-top:8px;">'
        f'Drawdown: {drawdown_pct:.2f}% / {max_dd_pct:.1f}% · '
        f'Consec: {consec}/{max_consec}</div>'
        f'</div>',
        unsafe_allow_html=True)


def _render_position_card_enhanced(inst_name: str, pos: dict, max_hold_bars: int = 12):
    """Section 9 — enriched position card: live P&L pulse, staged-SL bar, time-in-trade gauge."""
    direction = pos.get('dir_str', pos.get('direction', 'LONG'))
    is_long = direction == 'LONG'
    dir_color = '#22c55e' if is_long else '#ef4444'
    entry_price = pos.get('entry_price', 0) or 0
    entry_premium = pos.get('entry_premium', 0) or 0
    cur_premium = pos.get('current_premium', entry_premium) or entry_premium
    unreal = pos.get('unrealized_pnl', 0) or 0
    pnl_color = '#22c55e' if unreal >= 0 else '#ef4444'

    bars_held = pos.get('bars_held', 0) or 0
    max_b = pos.get('max_bars', max_hold_bars) or max_hold_bars
    bars_pct = min(100, (bars_held / max(1, max_b)) * 100)
    if bars_pct < 50:
        time_color = '#22c55e'
    elif bars_pct < 75:
        time_color = '#3b82f6'
    elif bars_pct < 90:
        time_color = '#f59e0b'
    else:
        time_color = '#ef4444'

    # Staged trailing SL (V9-style 4 stages: BE-lock, 30%, 50%, 70% peak trail)
    stage = int(pos.get('trail_stage', 0) or 0)  # 0..4
    stage = max(0, min(4, stage))
    stage_labels = ['Entry', 'BE-lock', '30% trail', '50% trail', '70% trail']
    stage_segs = ''.join([
        f'<div style="flex:1;height:8px;border-radius:3px;margin-right:3px;'
        f'background:{"#22c55e" if i < stage else "rgba(255,255,255,0.08)"};'
        f'border:1px solid {"#22c55e88" if i < stage else "rgba(255,255,255,0.12)"};"></div>'
        for i in range(4)
    ])

    # Theta estimate (rough): assume ~0.03%/bar premium decay if held
    theta_per_bar_pct = 0.03
    theta_loss_est = entry_premium * theta_per_bar_pct / 100 * bars_held
    pos_lots = pos.get('lots', 1)

    entry_t = pos.get('entry_time', '')
    try:
        if entry_t:
            entry_t = datetime.fromisoformat(entry_t).strftime('%I:%M:%S %p')
    except Exception:
        pass

    sl = pos.get('current_sl', pos.get('sl_price', 0))
    tp1 = pos.get('tp1_price', 0)
    tp2 = pos.get('tp2_price', 0)
    score = pos.get('score', '—')
    entry_type = pos.get('entry_type', '')
    # Capital used (frozen at entry by _execute_entry) — falls back to
    # premium × qty when older pos dicts didn't stamp these fields.
    cap_dep = get_capital_used(pos)
    cap_pct = get_capital_pct(pos)

    st.markdown(
        f'<div style="background:linear-gradient(135deg,rgba(255,255,255,0.03) 0%,#16213e 100%);'
        f'border-left:4px solid {dir_color};border-radius:10px;padding:12px 16px;margin-bottom:10px;'
        f'border-top:1px solid rgba(255,255,255,0.04);border-right:1px solid rgba(255,255,255,0.04);'
        f'border-bottom:1px solid rgba(255,255,255,0.04);">'
        # Header
        f'<div style="display:flex;justify-content:space-between;align-items:center;">'
        f'<div>'
        f'<span style="font-size:16px;font-weight:700;color:{dir_color};">{inst_name} {direction}</span>'
        f'<span style="font-size:12px;color:#888;margin-left:10px;">{entry_type}</span>'
        f'<span style="font-size:11px;color:#666;margin-left:10px;">@ {entry_t}</span>'
        f'</div>'
        f'<div style="text-align:right;">'
        f'<div style="font-size:22px;font-weight:800;color:{pnl_color};">₹{unreal:+,.0f}</div>'
        f'<div style="font-size:11px;color:#888;">{pos_lots} lot{"s" if pos_lots != 1 else ""} · '
        f'Capital Used ₹{cap_dep:,.0f} ({cap_pct:.1f}%)</div>'
        f'</div>'
        f'</div>'
        # Price row
        f'<div style="display:grid;grid-template-columns:repeat(4,1fr);gap:6px;margin-top:10px;'
        f'font-size:12px;color:#aaa;">'
        f'<div><span style="color:#666;">Entry</span><br><b>{entry_price:.1f}</b></div>'
        f'<div><span style="color:#666;">SL</span><br><b style="color:#ef9999;">{sl:.1f}</b></div>'
        f'<div><span style="color:#666;">TP1</span><br><b style="color:#9bd0a3;">{tp1:.1f}</b></div>'
        f'<div><span style="color:#666;">TP2</span><br><b style="color:#9bd0a3;">{tp2:.1f}</b></div>'
        f'</div>'
        # Premium row + theta
        f'<div style="display:grid;grid-template-columns:repeat(4,1fr);gap:6px;margin-top:6px;'
        f'font-size:12px;color:#aaa;">'
        f'<div><span style="color:#666;">Entry prem</span><br>₹{entry_premium:.1f}</div>'
        f'<div><span style="color:#666;">Now prem</span><br><b style="color:{pnl_color};">₹{cur_premium:.1f}</b></div>'
        f'<div><span style="color:#666;">Theta burn (est)</span><br><span style="color:#ef9999;">↓ ₹{theta_loss_est:.1f}</span></div>'
        f'<div><span style="color:#666;">Signal score</span><br>{score}</div>'
        f'</div>'
        # Staged SL progress bar
        f'<div style="margin-top:10px;">'
        f'<div style="display:flex;justify-content:space-between;font-size:10px;color:#888;'
        f'margin-bottom:4px;text-transform:uppercase;letter-spacing:0;">'
        f'<span>Trail Stage</span><span style="color:#22c55e;">{stage_labels[stage]}</span></div>'
        f'<div style="display:flex;">{stage_segs}</div>'
        f'</div>'
        # Time-in-trade bar
        f'<div style="margin-top:10px;">'
        f'<div style="display:flex;justify-content:space-between;font-size:10px;color:#888;'
        f'margin-bottom:4px;text-transform:uppercase;letter-spacing:0;">'
        f'<span>Time in Trade</span>'
        f'<span style="color:{time_color};">{bars_held} / {max_b} bars ({bars_pct:.0f}%)</span></div>'
        f'<div style="height:6px;background:rgba(255,255,255,0.06);border-radius:3px;overflow:hidden;">'
        f'<div style="height:100%;width:{bars_pct:.0f}%;background:{time_color};border-radius:3px;'
        f'transition:width 0.3s;"></div></div>'
        f'</div>'
        f'</div>',
        unsafe_allow_html=True)


def _autopilot_build_config(store, sp, preset_name: str = "Precision"):
    """Produce a complete, opinionated algo_params dict for one-click Autopilot.
    The simple Auto path intentionally mirrors the Paper/Backtest precision
    strategy. Execution guardrails are added here, but signal filters and entry
    types come from the shared StrategyStore defaults.
    """
    profile = ALGO_RISK_PROFILES.get('Conservative', {})
    enabled_types = list(sp.get('precision_entry_types') or ['TL BREAK', 'MOM ENTRY', 'VWAP REVERT', 'ZONE PULL'])

    cfg = {**store.params}
    cfg.update({
        'entry_types_enabled': enabled_types,
        'oi_enabled': store.oi_enabled,
        'trail_mode': 'V7 ATR-Based',          # adaptive trail, best default
        'risk_pct': min(float(sp.get('risk_pct', profile.get('risk_pct', 1.5)) or 1.5), 1.5),
        'apex_profile_enabled': True,
        'apex_profile_version': DEFAULT_PARAMS.get('apex_profile_version', 6),
        'apex_min_confidence': sp.get('apex_min_confidence', 68),
        'apex_zone_pull_min_confidence': sp.get('apex_zone_pull_min_confidence', 72),
        'apex_midday_min_score': 80,
        'apex_loss_streak_cooldown': 3,
        'apex_regime_thresholds': sp.get('apex_regime_thresholds', DEFAULT_PARAMS.get('apex_regime_thresholds')),
        'apex_vwap_reversion_enabled': sp.get('apex_vwap_reversion_enabled', True),
        'apex_vwap_deviation_pct': sp.get('apex_vwap_deviation_pct', 0.5),
        'apex_avwap_enabled': sp.get('apex_avwap_enabled', True),
        'apex_volume_profile_enabled': sp.get('apex_volume_profile_enabled', True),
        'apex_premium_target_t1_pct': sp.get('apex_premium_target_t1_pct', 5.0),
        'apex_premium_target_t2_pct': sp.get('apex_premium_target_t2_pct', 10.0),
        'apex_premium_target_t3_pct': sp.get('apex_premium_target_t3_pct', 25.0),
        'tp_mode': sp.get('tp_mode', DEFAULT_PARAMS.get('tp_mode', 'premium_pct')),
        'apex_min_dte_for_naked_buy': 3,
        'apex_delta_min': 0.40,
        'apex_delta_max': 0.60,
        'blocked_entry_types': sp.get('blocked_entry_types', ['EMA BOUNCE', 'RETEST']),
        'precision_entry_types': enabled_types,
        'precision_regimes': sp.get('precision_regimes', ['TRENDING', 'BREAKOUT']),
        'precision_end_hhmm': int(sp.get('precision_end_hhmm', 1520) or 1520),
        'precision_mcx_start_hhmm': int(sp.get('precision_mcx_start_hhmm', 900) or 900),
        'precision_mcx_end_hhmm': int(sp.get('precision_mcx_end_hhmm', 2300) or 2300),
        'candidate_audit_enabled': True,
        'no_new_entry_mins_before_close': 10,
        # Risk circuit breakers
        'daily_loss_limit_pct': min(float(profile.get('daily_loss_limit_pct', 1.5) or 1.5), 2.0),
        'max_drawdown_pct':     profile.get('max_drawdown_pct', 3.0),
        'max_consecutive_losses': profile.get('max_consecutive_losses', 2),
        'cooldown_min_after_cb': profile.get('cooldown_min_after_cb', 60),
        'per_instrument_loss_cap_pct': profile.get('per_instrument_loss_cap_pct', 0.8),
        'per_hour_loss_cap_pct':       profile.get('per_hour_loss_cap_pct', 0.8),
        'max_open_positions':          profile.get('max_open_positions', 1),
        # Execution
        'order_type': 'LIMIT',
        'use_limit_entry_orders': True,
        'entry_limit_buffer_pct': 0.25,
        'max_slippage_pct': profile.get('max_slippage_pct', 0.15),
        'sl_order_type': 'SL-L',
        'order_retries': 2,
        'partial_fill_action': 'Cancel Remainder',
        'order_tag_prefix': 'AUTOPILOT',
        'warmup_bars': 30,
        'reconcile_secs': 60,
        # Auto-start / auto-close — true autopilot
        'auto_start': True,
        'auto_start_time': '09:20',
        'auto_close_eod': True,
        # Notifications: enable error + CB + EOD
        'notif_events': ['Circuit Breaker', 'Error', 'EOD Summary'],
        'notif_target': '',
        # Gate thresholds
        'gate_min_trades': 10, 'gate_min_wr': 45.0,
        'gate_min_pf': 1.3, 'gate_max_dd_pct': 5.0,
        # Graduated-live first session = always. The actual max-trade cap is
        # applied only when starting LIVE, not for Auto PAPER.
        'graduated_live': True,
    })
    return cfg, enabled_types


def _autopilot_status_line(status: dict | None, params: dict) -> str:
    """One-line plain-language description of what the algo is doing right now."""
    if not status:
        return "Waiting for first data cycle…"

    instruments = status.get('instruments') or {}
    # Active positions?
    active = [(n, d.get('position')) for n, d in instruments.items() if d.get('position')]
    if active:
        names = ", ".join(n for n, _ in active)
        return f"Managing {len(active)} open position{'s' if len(active) != 1 else ''} · {names}"

    # Cooldown / consec losses?
    max_consec = max((int(d.get('consec_losses', 0)) for d in instruments.values()), default=0)
    cb_limit = int(params.get('max_consecutive_losses', 3))
    if max_consec >= cb_limit:
        return f"Cooldown active — {max_consec} consecutive losses (limit {cb_limit})"

    # Market hours?
    try:
        mkt = get_market_status()
        all_insts = list(instruments.keys()) or list(INSTRUMENTS.keys())
        open_now = [n for n in all_insts if mkt.get(n, {}).get('open')]
        if not open_now:
            return "Waiting for market open"
    except Exception:
        pass

    # Loss limit hit?
    pnl = sum(float(d.get('daily_pnl', 0) or 0) for d in instruments.values())
    cap = float(params.get('capital', 100000) or 0)
    if cap > 0 and (pnl / cap * 100) <= -float(params.get('daily_loss_limit_pct', 2.0)):
        return f"Daily loss limit reached (₹{pnl:+,.0f}) — entries blocked"

    return "Scanning markets for setups…"


def _render_algo_block_diagnostics(status: dict | None, params: dict):
    """'Why no trades?' panel — surfaces per-instrument block counters so the
    user can see exactly which filter / gate is rejecting signals.
    Only renders when the trader has been alive and there are blocks to report.
    """
    if not status:
        return
    instruments = status.get('instruments') or {}
    if not instruments:
        return

    # Aggregate across instruments
    total_trades_today = sum(int(d.get('trades_today', 0) or 0) for d in instruments.values())
    open_pos = sum(1 for d in instruments.values() if d.get('position'))
    if total_trades_today > 0 or open_pos > 0:
        return  # already trading — no need to surface this

    agg = {}
    rows = []
    for inst_name, d in instruments.items():
        bc = d.get('block_counters') or {}
        if bc:
            for reason, n in bc.items():
                agg[reason] = agg.get(reason, 0) + int(n)
            rows.append((inst_name, dict(bc),
                          d.get('last_block_reason'), d.get('last_block_at'),
                          bool(d.get('indicators_ready', False))))

    # Friendly labels for technical reasons
    _LABEL = {
        'filter:time-of-day': '⏰ Time-of-day blocked (opening/last-minutes/lunch)',
        'filter:loss-streak cooldown': '🛑 Loss-streak cooldown active',
        'filter:need': '🔁 Multi-bar confirmation pending',
        'daily_drawdown_guard':  '💸 Daily drawdown limit hit',
        'mcx_loss_cap':          '⚠ MCX risk too high vs budget',
        'indicators_warming_up': '⏳ Indicators warming up (need ≥220 bars)',
    }

    has_any = bool(agg)
    color = '#f59e0b' if has_any else '#3b82f6'
    if not has_any:
        st.markdown(
            f'<div style="margin:6px 0;padding:10px 14px;border-radius:8px;'
            f'background:{color}11;border-left:3px solid {color};font-size:12px;color:#bbb;">'
            f'ℹ️ <b>No trades yet today.</b> The algo is scanning — no setups have '
            f'cleared the confluence + filters yet. This is normal early in the session '
            f'or on quiet days.'
            f'</div>',
            unsafe_allow_html=True)
        return

    # Build aggregate summary line
    top3 = sorted(agg.items(), key=lambda kv: kv[1], reverse=True)[:3]
    summary = " · ".join(f"{_LABEL.get(k, k)} ({n})" for k, n in top3)

    # Per-instrument detail
    rows_html = ''
    for inst_name, bc, last_reason, last_at, ind_ready in rows:
        lines = ''
        for k, n in sorted(bc.items(), key=lambda kv: kv[1], reverse=True):
            lines += (f'<div style="font-size:11px;color:#bbb;'
                      f'padding:2px 8px;">'
                      f'{_LABEL.get(k, k)} <b style="color:#f59e0b;">{n}×</b></div>')
        ready_chip = (f'<span style="font-size:10px;padding:1px 6px;border-radius:6px;'
                      f'background:{"#22c55e22" if ind_ready else "#f59e0b22"};'
                      f'color:{"#22c55e" if ind_ready else "#f59e0b"};">'
                      f'{"indicators ready" if ind_ready else "indicators warming"}</span>')
        last_at_str = (last_at or '')[11:19]
        rows_html += (
            f'<div style="padding:6px 10px;margin:4px 0;'
            f'background:rgba(255,255,255,0.02);border-radius:6px;'
            f'border-left:2px solid #f59e0b66;">'
            f'<div style="display:flex;justify-content:space-between;align-items:center;">'
            f'<span style="font-weight:700;color:#e0e0e0;">{inst_name}</span>'
            f'<span style="font-size:11px;color:#666;">last block: {last_at_str} '
            f'· {last_reason or "—"} · {ready_chip}</span></div>'
            f'{lines}</div>'
        )

    st.markdown(
        f'<div style="margin:6px 0;padding:12px 16px;border-radius:10px;'
        f'background:{color}11;border-left:4px solid {color};">'
        f'<div style="font-size:13px;font-weight:700;color:{color};margin-bottom:4px;">'
        f'🔍 Why no trades? — top reasons</div>'
        f'<div style="font-size:12px;color:#ccc;margin-bottom:6px;">{summary}</div>'
        f'{rows_html}'
        f'</div>',
        unsafe_allow_html=True)


def _render_live_trigger_diagnostics(status: dict | None):
    """Show whether live trading is scanning, blocked, or connected to broker."""
    if not status:
        st.info("Waiting for the first live status heartbeat.")
        return

    broker = status.get('broker_snapshot') or {}
    instruments = status.get('instruments') or {}
    mode = status.get('mode', 'PAPER')
    available = bool(broker.get('available'))
    pending_orders = broker.get('pending_orders') or []
    protective_orders = broker.get('protective_orders') or []
    broker_positions = broker.get('positions') or []
    ws_status = status.get('ws_status') or {}
    market_ws = ws_status.get('market') or {}
    order_ws = ws_status.get('orders') or {}
    broker_auth_failed = bool(broker.get('auth_failed'))

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Engine", "RUNNING" if status.get('running') else "STOPPED")
    c2.metric("Mode", mode)
    c3.metric("Broker", "AVAILABLE" if available else "CHECK FAILED")
    pos_label = "Paper Positions" if mode == 'PAPER' else "Broker Positions"
    order_label = "Paper SL/TP" if mode == 'PAPER' else "Pending Orders"
    c4.metric(pos_label, len(broker_positions))
    c5.metric(order_label, len(pending_orders))

    w1, w2, w3, w4 = st.columns(4)
    w1.metric("Market WS", "CONNECTED" if market_ws.get('connected') else str(market_ws.get('state') or 'OFF').upper())
    w2.metric("WS Quotes", int(market_ws.get('cached_symbols', 0) or 0))
    w3.metric("Order WS", "CONNECTED" if order_ws.get('connected') else str(order_ws.get('state') or 'OFF').upper())
    w4.metric("Order Callbacks", int(order_ws.get('message_count', 0) or 0))

    if market_ws.get('last_error'):
        st.warning(f"Market WebSocket: {market_ws.get('last_error')}")
    elif market_ws.get('last_tick_at'):
        st.caption(f"Market WebSocket last tick: {str(market_ws.get('last_tick_at'))[11:19]} · {market_ws.get('last_symbol') or '—'}")

    if order_ws.get('last_error') and broker_auth_failed:
        st.warning("Order WebSocket stopped because FYERS rejected the broker token. Reconnect with a fresh access token.")
    elif order_ws.get('last_error'):
        st.warning(f"Order WebSocket: {order_ws.get('last_error')}")
    elif order_ws.get('last_event_at'):
        st.caption(f"Order WebSocket last callback: {str(order_ws.get('last_event_at'))[11:19]}")

    if broker_auth_failed:
        st.error(broker.get('error') or "FYERS authentication failed. Reconnect with a fresh access token.")
        if broker.get('error_detail'):
            st.caption(str(broker.get('error_detail'))[:260])
    elif broker.get('error'):
        st.error(f"Broker check error: {broker.get('error')}")
    elif mode == 'REAL':
        st.success(f"Broker availability checked at {str(broker.get('checked_at') or '')[11:19] or '—'}.")
    else:
        st.info("Paper mode: showing engine-tracked positions and simulated SL/TP orders.")

    gtt_status = broker.get('gtt_status') or 'not_checked'
    if gtt_status == 'not_used_intraday_sl_tp_orders':
        st.caption("GTT status: this engine does not place broker GTT orders. It places intraday entry, SL and TP orders, then monitors the orderbook.")
    else:
        st.caption(f"GTT status: {gtt_status}")

    rows = []
    for inst_name, data in instruments.items():
        rows.append({
            'Instrument': inst_name,
            'Scan Status': data.get('scan_status') or '—',
            'Detail': data.get('scan_detail') or '—',
            'Last Candle': data.get('last_candle_time') or '—',
            'Last Scan': str(data.get('last_scan_at') or '')[11:19] or '—',
            'Last Cycle': str(data.get('last_cycle_at') or '')[11:19] or '—',
            'Bars': data.get('last_data_bars', 0),
            'Indicators Ready': 'Yes' if data.get('indicators_ready') else 'No',
            'Last Signal': data.get('last_signal_summary') or '—',
            'Position': 'Open' if data.get('position') else 'None',
            'Trades Today': data.get('trades_today', 0),
            'Last Block': data.get('last_block_reason') or '—',
        })

    if rows:
        st.dataframe(pd.DataFrame(rows), width='stretch', hide_index=True)
    else:
        st.info("No instruments are attached to this live session yet.")

    block_rows = []
    for inst_name, data in instruments.items():
        for reason, count in (data.get('block_counters') or {}).items():
            block_rows.append({'Instrument': inst_name, 'Reason': reason, 'Count': count})
    if block_rows:
        st.caption("Block counters explain why the engine did not place a trade after scanning.")
        st.dataframe(pd.DataFrame(block_rows).sort_values(['Count'], ascending=False),
                     width='stretch', hide_index=True)

    b1, b2 = st.columns(2)
    with b1:
        st.subheader(pos_label)
        if broker_positions:
            st.dataframe(pd.DataFrame(broker_positions), width='stretch', hide_index=True)
        else:
            st.info("No paper positions open." if mode == 'PAPER' else "No broker positions reported.")
    with b2:
        st.subheader("Paper Protective Orders" if mode == 'PAPER' else "Protective Orders")
        if protective_orders:
            st.dataframe(pd.DataFrame(protective_orders), width='stretch', hide_index=True)
        else:
            st.info("No paper SL/TP orders active." if mode == 'PAPER' else "No SL/TP protective orders reported.")

    if pending_orders:
        st.subheader("Pending Orderbook")
        st.dataframe(pd.DataFrame(pending_orders), width='stretch', hide_index=True)


def _render_algo_activity_strip(status: dict | None, params: dict):
    """Always-visible single-line activity status at the top of the monitor."""
    line = _autopilot_status_line(status, params)
    # Pick a color based on the phase
    if any(k in line.lower() for k in ('cooldown', 'limit reached', 'blocked')):
        color = '#ef4444'
    elif 'waiting' in line.lower():
        color = '#f59e0b'
    elif 'managing' in line.lower():
        color = '#22c55e'
    else:
        color = '#3b82f6'
    now_str = datetime.now().strftime('%I:%M:%S %p')
    st.markdown(
        f'<div style="margin:6px 0 10px 0;padding:8px 14px;border-radius:8px;'
        f'background:{color}11;border-left:4px solid {color};'
        f'display:flex;align-items:center;justify-content:space-between;">'
        f'<span style="font-size:13px;color:#e0e0e0;"><b style="color:{color};">▸</b> {line}</span>'
        f'<span style="font-size:11px;color:#888;">{now_str} IST</span>'
        f'</div>',
        unsafe_allow_html=True)


# ── Trader watchdog — auto-restart if the trader thread dies ─────────────────
# Streamlit can sometimes orphan background threads (memory pressure, dev
# reload, OS signal). This watchdog ticks every render and re-spawns the
# trader + status-writer threads if they're no longer alive but the session
# state says the algo is supposed to be running.
_WATCHDOG_LAST_CHECK = {'ts': 0.0}


def _algo_watchdog_tick():
    """Called on every render in main(). Cheap — only does work every 30s."""
    now = time.time()
    if now - _WATCHDOG_LAST_CHECK['ts'] < 30:
        return
    _WATCHDOG_LAST_CHECK['ts'] = now

    trader = _algo_trader()
    if not trader or not _algo_running():
        return

    # Check the trader thread is alive. We registered no name on spawn so
    # detect by enumerating daemon threads and matching by function name.
    try:
        alive_trader = any(t.is_alive() and getattr(t, '_target', None)
                            and t._target.__name__ == 'run_trader_thread'
                            for t in threading.enumerate())
        alive_writer = any(t.is_alive() and getattr(t, '_target', None)
                            and t._target.__name__ == 'status_writer_loop'
                            for t in threading.enumerate())
    except Exception:
        return

    if not alive_trader and trader.running:
        try:
            t = threading.Thread(target=run_trader_thread,
                                 args=(trader, 'algo_running', ALGO_STATUS_SUFFIX),
                                 daemon=True)
            t.start()
            st.toast("🩺 Watchdog: trader thread re-spawned", icon="⚙️")
        except Exception:
            pass
    if not alive_writer and trader.running:
        try:
            sw = threading.Thread(target=status_writer_loop,
                                  args=(trader, 5, ALGO_STATUS_SUFFIX),
                                  daemon=True)
            sw.start()
        except Exception:
            pass


def _render_simple_auto_trade(fyers, store, sp):
    """Compact Auto Trade — same shape as the Backtest tab: 5 selectors + 1 button.
    Mirrors `render_backtest` so the user sees one consistent dashboard pattern
    across the two tabs. Power-user knobs all live under one Advanced expander.
    """
    capital_default = int(sp.get('capital', 100000))
    risk_default = min(float(sp.get('risk_pct', 1.5) or 1.5), 1.5)

    # Default Auto path intentionally has one strategy. Extra presets/saved
    # strategies live behind the advanced builder so LIVE deploy is not confusing.
    preset_name = "Precision"
    st.session_state['algo_preset'] = preset_name
    st.markdown(
        '<div style="margin:4px 0 12px 0;padding:10px 14px;border-radius:8px;'
        'background:#1e3a5f22;border-left:4px solid #60a5fa;font-size:13px;color:#ddd;">'
        '<b>Live Auto Strategy:</b> Same precision profile as Paper/Backtest. '
        'Use <b>Show advanced strategy builder</b> only when you want to experiment with presets.'
        '</div>',
        unsafe_allow_html=True)

    # ── Row of selectors — one clear live-trade path ───────────────────
    c1, c2, c3, c4 = st.columns([2, 1, 1, 1])

    with c1:
        all_insts = list(INSTRUMENTS.keys())
        default_picked = st.session_state.get(
            'aps_markets',
            [i for i in all_insts if i in ('NIFTY', 'BANKNIFTY')])
        markets = st.multiselect(
            "Markets", all_insts, default=default_picked,
            key='aps_markets',
            help="Pick the instruments you want the algo to scan",
        )

    with c2:
        CAP_OPTS = [25000, 50000, 100000, 200000, 500000, 1000000, 2000000, 5000000]
        cap_idx = CAP_OPTS.index(capital_default) if capital_default in CAP_OPTS else 2
        capital = st.selectbox(
            "Capital", CAP_OPTS, index=cap_idx,
            format_func=lambda x: f"₹{x:,.0f}", key='aps_capital',
        )

    with c3:
        RISK_OPTS = [0.25, 0.5, 0.75, 1.0, 1.5]
        risk_idx = RISK_OPTS.index(risk_default) if risk_default in RISK_OPTS else RISK_OPTS.index(1.5)
        risk_pct = st.selectbox(
            "Risk", RISK_OPTS, index=risk_idx,
            format_func=lambda x: f"{x}%", key='aps_risk',
        )

    with c4:
        mode = st.selectbox(
            "Mode", ["PAPER", "LIVE"], index=0,
            key='aps_mode',
            help="PAPER = simulated · LIVE = real money (requires ack)",
        )

    simple_real_ack_ok = True
    if mode == 'LIVE':
        with st.expander("LIVE confirmation", expanded=st.session_state.get('aps_real_ack', '').strip().upper() != 'DEPLOY REAL'):
            st.warning("LIVE mode places real broker orders. Type the exact phrase below before starting.")
            st.text_input("Type DEPLOY REAL to enable Start LIVE",
                          key='aps_real_ack', placeholder="DEPLOY REAL")
        simple_real_ack_ok = (
            st.session_state.get('aps_real_ack', '').strip().upper() == 'DEPLOY REAL'
        )

    # ── Strategy params reference (collapsed, same as Backtest) ──────────
    with st.expander("Strategy params (edit in sidebar) · Advanced settings", expanded=False):
        pc1, pc2, pc3, pc4 = st.columns(4)
        pc1.metric("Confluence", f"{sp.get('min_confluence', 5)} / Score {sp.get('min_score', 25)}")
        pc2.metric("SL / TP", f"{sp.get('sl_atr_mult', 1.5):.1f}x / "
                             f"{sp.get('tp1_mult', 1.0)}-{sp.get('tp2_mult', 2.0)}x")
        pc3.metric("ADX / Stale", f"≥{sp.get('min_adx', 20)} / {sp.get('stale_bars', 40)}b")
        pc4.metric("Filters", "Precision profile")
        st.caption("The default Auto path uses the same precision strategy as Paper/Backtest. "
                   "Turn on the advanced builder only for preset experiments.")

    # ── Run button + Autopilot shortcut ─────────────────────────────────
    btn1, btn2, btn3 = st.columns([1, 1, 1])
    with btn1:
        run_qbt = st.button("🔬 Run Backtest", width='stretch', type="secondary",
                              key='aps_qbt',
                              disabled=not markets)
    with btn2:
        start_btn = st.button(f"▶ Start {mode}", width='stretch', type="primary",
                                key='aps_start',
                                disabled=(not markets or (mode == 'LIVE' and not simple_real_ack_ok)))
        if mode == 'LIVE' and not simple_real_ack_ok:
            st.caption('Type "DEPLOY REAL" first.')
    with btn3:
        autopilot = st.button("🤖 Autopilot", width='stretch', type="secondary",
                                key='aps_autopilot',
                                help="Same precision profile as Paper, with safe paper-deploy defaults",
                                disabled=not markets)

    if not markets:
        st.info("Pick at least one market to enable the buttons.")
        return

    # ── Build full config from the 5 selectors + the chosen preset ──────
    sp_local = dict(sp)
    sp_local['capital'] = int(capital)
    sp_local['risk_pct'] = float(risk_pct)
    cfg, enabled_types = _autopilot_build_config(
        types.SimpleNamespace(params=sp_local, oi_enabled=store.oi_enabled,
                                realistic_mode=store.realistic_mode),
        sp_local, preset_name=preset_name)
    cfg['inst_lots'] = {n: 1 for n in markets}
    strategy_name = f"Live Auto Strategy · {mode}"
    algo_strategy_id = _algo_compute_strategy_id(cfg, markets, strategy_name)

    if mode == 'LIVE':
        with st.expander("LIVE readiness checks", expanded=bool(st.session_state.get('simple_live_preflight_results'))):
            st.caption("Checks broker availability, funds, existing positions, pending orders and the engine's SL/TP order model before a real-money start.")
            if st.button("Run LIVE checks", key="simple_live_preflight", width='stretch'):
                with st.spinner("Checking broker readiness..."):
                    st.session_state['simple_live_preflight_results'] = _algo_preflight_checks(
                        fyers, markets, cfg, realistic_mode=store.realistic_mode)
                    st.session_state['simple_live_preflight_time'] = datetime.now().isoformat()
            if st.session_state.get('simple_live_preflight_results'):
                _algo_render_preflight(st.session_state['simple_live_preflight_results'])

    # ── Action handling ─────────────────────────────────────────────────
    if run_qbt:
        with st.spinner("Running 5-day backtest…"):
            _run_algo_quick_backtest(fyers, cfg, markets,
                                       realistic_mode=store.realistic_mode)
        st.rerun()

    if autopilot:
        # Same as Engage Autopilot — backtest first, deploy via Start button next
        ap_cfg = dict(cfg)
        ap_cfg['stop_after_minutes'] = 60  # 1h sandbox
        st.session_state['_autopilot_armed'] = {
            'cfg': ap_cfg, 'instruments': markets,
            'types': enabled_types, 'name': "Autopilot · Precision",
            'stop_after': 60,
        }
        with st.spinner("Backtesting Autopilot config…"):
            _run_algo_quick_backtest(fyers, ap_cfg, markets,
                                       realistic_mode=store.realistic_mode)
        st.success("✅ Autopilot armed for paper deploy. Click **▶ Start PAPER** to launch.")

    if start_btn and mode == 'LIVE':
        with st.spinner("Running LIVE readiness checks..."):
            live_checks = _algo_preflight_checks(
                fyers, markets, cfg, realistic_mode=store.realistic_mode)
        st.session_state['simple_live_preflight_results'] = live_checks
        st.session_state['simple_live_preflight_time'] = datetime.now().isoformat()
        live_preflight_ok, _ = _algo_render_preflight(live_checks)
        if not live_preflight_ok:
            st.error("LIVE start blocked because a critical readiness check failed.")
            return

    if start_btn:
        # If autopilot is armed, prefer its config
        _armed = st.session_state.pop('_autopilot_armed', None)
        if _armed:
            cfg = _armed['cfg']; markets = _armed['instruments']
            enabled_types = _armed['types']; strategy_name = _armed['name']

        is_paper = (mode == 'PAPER')
        mode_str = 'PAPER' if is_paper else 'REAL'
        trader = LiveTrader(fyers, instruments=markets, params=cfg,
                            paper=is_paper, session_suffix=ALGO_STATUS_SUFFIX)
        for n in markets:
            if n in trader.states:
                trader.states[n]['lots'] = int(cfg['inst_lots'].get(n, 1))
        trader.running = True
        st.session_state['auto_trader'] = trader
        st.session_state['algo_running'] = True
        _sync_legacy_trader_slot()
        st.session_state['algo_mode'] = mode_str
        st.session_state['algo_strategy_id'] = algo_strategy_id
        st.session_state['algo_strategy_name'] = strategy_name
        st.session_state['algo_instruments'] = markets
        st.session_state['algo_params'] = cfg
        st.session_state['algo_deploy_time'] = datetime.now().isoformat()
        st.session_state['algo_multi_tf'] = False
        st.session_state['algo_tf_list'] = []
        st.session_state['algo_last_heartbeat'] = datetime.now().isoformat()
        trader.save_session_state()
        t = threading.Thread(target=run_trader_thread,
                             args=(trader, 'algo_running', ALGO_STATUS_SUFFIX),
                             daemon=True); t.start()
        sw = threading.Thread(target=status_writer_loop,
                              args=(trader, 5, ALGO_STATUS_SUFFIX),
                              daemon=True); sw.start()
        try:
            config_log = {
                'started_at': datetime.now().isoformat(),
                'strategy_name': strategy_name, 'strategy_id': algo_strategy_id,
                'instruments': markets,
                'params': {k: v for k, v in cfg.items() if k != 'entry_types_enabled'},
                'entry_types': enabled_types, 'mode': mode_str, 'was_algo': True,
            }
            atomic_write_json(os.path.join(LOG_DIR, f"session_config_{date.today()}.json"),
                                 config_log, indent=2)
        except Exception:
            pass
        _algo_write_audit_record(algo_strategy_id, strategy_name, mode_str,
                                  markets, cfg, gate_stats=None,
                                  preflight=st.session_state.get('algo_preflight_results'))
        st.session_state['reset_aps_real_ack'] = True
        st.rerun()

    # ── Show backtest results inline (mirrors Backtest tab) ─────────────
    qbt = st.session_state.get('algo_qbt_results')
    if qbt:
        _render_algo_qbt_results(qbt)


def _algo_render_kill_switch():
    """Always-visible big red emergency stop banner shown when algo is running."""
    is_paused = st.session_state.get('algo_paused', False)
    mode = st.session_state.get('algo_mode', 'PAPER')
    is_real = mode == 'REAL'
    color = '#ef4444' if is_real else '#f59e0b'
    label = '🛑 EMERGENCY KILL — close all & stop' if is_real else '⏹ Emergency Stop'
    st.markdown(
        f'<div style="position:sticky;top:0;z-index:100;padding:8px 12px;'
        f'border-radius:10px;background:{color}15;border:2px solid {color}88;'
        f'margin-bottom:10px;">'
        f'<div style="display:flex;align-items:center;gap:12px;">'
        f'<span style="font-size:18px;font-weight:800;color:{color};">{label}</span>'
        f'<span style="font-size:11px;color:#bbb;">'
        f'Closes open positions and stops the trader thread immediately.</span>'
        f'</div></div>',
        unsafe_allow_html=True)
    k1, k2 = st.columns([1, 5])
    with k1:
        if st.button("🛑 KILL ALL", type="primary", key="algo_kill_switch", width='stretch'):
            trader = _algo_trader()
            try:
                if trader:
                    # Force exit all open positions first
                    for inst_name in trader.instruments:
                        try:
                            if trader.states[inst_name].get('position') is not None:
                                trader._execute_exit(inst_name, 'KILL_SWITCH')
                        except Exception:
                            pass
                    trader.running = False
                for t in st.session_state.get('algo_tf_traders', {}).values():
                    for inst_name in t.instruments:
                        try:
                            if t.states[inst_name].get('position') is not None:
                                t._execute_exit(inst_name, 'KILL_SWITCH')
                        except Exception:
                            pass
                    t.running = False
            except Exception:
                pass
            st.session_state['auto_trader'] = None
            st.session_state['algo_running'] = False
            st.session_state['algo_paused'] = False
            _sync_legacy_trader_slot()
            try:
                LiveTrader.clear_session_state(suffix=ALGO_STATUS_SUFFIX)
                for tf_res in st.session_state.get('algo_tf_list', []) or []:
                    LiveTrader.clear_session_state(suffix=f"_algo_{tf_res}min")
            except Exception:
                pass
            try:
                save_session_snapshot()
                generate_eod_report()
            except Exception:
                pass
            st.success("Kill switch activated — all positions force-closed.")
            time.sleep(0.6)
            st.rerun()
    with k2:
        sid = st.session_state.get('algo_strategy_id', '—')
        deploy_t = st.session_state.get('algo_deploy_time', '—')
        last_hb = st.session_state.get('algo_last_heartbeat')
        hb_age = '—'
        hb_color = '#888'
        if last_hb:
            try:
                hb_age_sec = (datetime.now() - datetime.fromisoformat(last_hb)).total_seconds()
                hb_age = f"{int(hb_age_sec)}s"
                hb_color = '#22c55e' if hb_age_sec < 30 else ('#f59e0b' if hb_age_sec < 90 else '#ef4444')
            except Exception:
                pass
        st.markdown(
            f'<div style="padding:6px 12px;font-size:12px;color:#999;">'
            f'<b>Strategy ID:</b> <code style="color:#90caf9;">{sid}</code> &nbsp;·&nbsp; '
            f'<b>Deployed:</b> {str(deploy_t)[:19].replace("T"," ")} &nbsp;·&nbsp; '
            f'<b>Heartbeat:</b> <span style="color:{hb_color};">{hb_age} ago</span> &nbsp;·&nbsp; '
            f'<b>Mode:</b> <span style="color:{"#ef4444" if is_real else "#f59e0b"};">{mode}</span>'
            f'</div>',
            unsafe_allow_html=True)


def render_auto_trade():
    """Auto Trade tab — strategy builder, quick backtest, deploy & monitor."""
    # V11: Reset REAL deploy ack if requested (fixes StreamlitAPIException)
    if st.session_state.get('reset_algo_real_ack'):
        st.session_state['algo_real_ack'] = ''
        st.session_state['reset_algo_real_ack'] = False
    if st.session_state.get('reset_aps_real_ack'):
        st.session_state['aps_real_ack'] = ''
        st.session_state['reset_aps_real_ack'] = False

    connected = st.session_state.get('authenticated', False)
    if not connected:
        st.info("Connect to Fyers first (use the auth section above).")
        return

    fyers = st.session_state['fyers_client']
    algo_running = _algo_running()

    if algo_running:
        _render_algo_monitor()
        return

    # Get strategy store early (used throughout)
    store = get_strategy_store()
    sp = store.params

    # ── Title + optional advanced UI (Simple is the normal Auto path) ──
    title_col, mode_col = st.columns([3, 2])
    with title_col:
        st.markdown(
            '<div style="display:flex;align-items:center;gap:10px;margin-bottom:6px;">'
            '<span style="font-size:24px;font-weight:700;color:#e0e0e0;">Auto Trade</span>'
            '<span style="padding:3px 10px;border-radius:12px;font-size:11px;'
            'background:#1e3a5f;color:#90caf9;">Pick · Test · Deploy</span>'
            '</div>',
            unsafe_allow_html=True)
    with mode_col:
        show_advanced = st.checkbox(
            "Show advanced strategy builder",
            value=bool(st.session_state.get('algo_show_advanced_builder', False)),
            key="algo_show_advanced_builder",
            help="Keep this off for the same compact flow as Paper Trade.")
        if show_advanced:
            current_mode = st.session_state.get('algo_ui_mode', 'Standard')
            if current_mode not in ("Standard", "Pro"):
                current_mode = "Standard"
            if st.session_state.get('algo_ui_mode_widget') not in (None, "Standard", "Pro"):
                st.session_state.pop('algo_ui_mode_widget', None)
            ui_mode = st.radio(
                "UI Mode",
                ["Standard", "Pro"],
                index=["Standard", "Pro"].index(current_mode),
                horizontal=True, key="algo_ui_mode_widget",
                label_visibility="collapsed",
                help="Standard = guided builder · Pro = every control visible")
        else:
            ui_mode = "Simple"
        st.session_state['algo_ui_mode'] = ui_mode

    # ── Simple mode: minimal, opinionated path ──────────────────────
    if ui_mode == "Simple":
        _render_simple_auto_trade(fyers, store, sp)
        return

    # ── Welcome banner (Standard / Pro only) ─────────────────────────
    _algo_render_welcome()

    # Save / Load / Reset strip — clearer columns with helper captions
    saved = _algo_load_strategies()
    sav_col1, sav_col2, sav_col3, sav_col4, sav_col5 = st.columns([2, 2, 1, 1, 1])
    with sav_col1:
        save_name = st.text_input("Save as", value="", key="algo_save_name",
                                    placeholder="e.g. NIFTY Aggressive 5min",
                                    label_visibility="collapsed",
                                    help="Name your current configuration so you can re-load it later")
        st.caption("Name your config")
    with sav_col2:
        load_choice = st.selectbox("Load saved", ["—"] + sorted(saved.keys()), index=0,
                                     key="algo_load_choice", label_visibility="collapsed",
                                     help="Re-load a previously saved strategy")
        st.caption(f"{len(saved)} saved")
    with sav_col3:
        do_save = st.button("💾 Save", width='stretch', key="algo_save_btn",
                             help="Save current configuration",
                             disabled=not save_name.strip())
        st.caption(" ")
    with sav_col4:
        do_load = st.button("📂 Load", width='stretch', key="algo_load_btn",
                             help="Load the selected strategy",
                             disabled=(load_choice == "—"))
        st.caption(" ")
    with sav_col5:
        do_reset = st.button("↻ Reset", width='stretch', key="algo_reset_btn",
                              help="Clear all auto-trade widget values back to defaults")
        st.caption(" ")

    if do_reset:
        # Wipe every algo_* widget value from session state
        wipe_keys = [k for k in list(st.session_state.keys())
                     if k.startswith('algo_') and k not in ('algo_ui_mode',)]
        for k in wipe_keys:
            st.session_state.pop(k, None)
        # Also reset the strategy id cache so insights recompute cleanly
        st.session_state['algo_step1_done'] = False
        st.session_state['algo_step3_done'] = False
        st.success("Configuration reset to defaults.")
        time.sleep(0.4)
        st.rerun()

    # Apply load BEFORE the rest renders so widget defaults pick it up
    if do_load and load_choice in saved:
        try:
            payload = saved[load_choice]
            # Hydrate session state widgets
            for k in ('algo_name','algo_preset','algo_deploy_mode'):
                if k in payload:
                    st.session_state[k] = payload[k]
            # Re-apply enabled types (checkboxes)
            for et in ALL_ENTRY_TYPES:
                st.session_state[f"algo_et_{et}"] = (et in payload.get('entry_types', []))
            # Re-apply instruments
            for inst in INSTRUMENTS.keys():
                st.session_state[f"algo_inst_{inst}"] = (inst in payload.get('instruments', []))
            # Risk profile selection
            if 'risk_profile' in payload:
                st.session_state['algo_risk_profile'] = payload['risk_profile']
            st.success(f"Loaded strategy: **{load_choice}**")
            time.sleep(0.4)
            st.rerun()
        except Exception as e:
            st.error(f"Load failed: {e}")

    # ── Step Indicator ───────────────────────────────────────────────
    # Determine which step the user is on (best-effort, drives the highlight)
    _qbt_done = bool(st.session_state.get('algo_qbt_results'))
    if not st.session_state.get('algo_step1_done', False):
        current_step = 1
    elif not st.session_state.get('algo_step2_done', True):
        current_step = 2
    elif not st.session_state.get('algo_step3_done', True):
        current_step = 3
    elif not _qbt_done:
        current_step = 4
    else:
        current_step = 5
    _algo_render_step_indicator(current_step, ui_mode)

    # ── Step 1: Strategy Picker — visual preset cards (only source) ───
    st.markdown("##### Step 1 · Pick a Strategy")
    st.caption("Each preset is a tested combination of entry types and filters. You can fine-tune later.")
    preset_keys = list(ALGO_PRESETS.keys())
    current_preset = st.session_state.get('algo_preset', preset_keys[0] if preset_keys else None)
    picked_preset = _algo_render_preset_cards(ALGO_PRESETS, current_preset, key_prefix="ap")
    if picked_preset != current_preset:
        st.session_state['algo_preset'] = picked_preset
        st.session_state['algo_step1_done'] = True
        # Hydrate entry-type checkboxes from preset's entry_types so visual cards match
        try:
            default_types = ALGO_PRESETS.get(picked_preset, {}).get('entry_types', ALL_ENTRY_TYPES)
            for et in ALL_ENTRY_TYPES:
                st.session_state[f"algo_et_{et}"] = (et in default_types)
        except Exception:
            pass
        st.rerun()

    # Strategy name + deploy mode (preset dropdown removed — cards are the canonical chooser)
    name_col, tf_col = st.columns([3, 2])
    with name_col:
        strategy_name = st.text_input("Strategy Name", value="My Strategy", key="algo_name",
                                       help="Give your strategy a name for identification (used in logs)")
    with tf_col:
        algo_deploy_mode = st.selectbox("Deploy Mode", ["Single Timeframe", "Multi-Timeframe Compare"],
                                         index=0, key="algo_deploy_mode",
                                         help="Multi-TF runs the same strategy in parallel on different candle sizes (paper only)")
    # Keep algo_preset session key valid (cards write it directly)
    if 'algo_preset' not in st.session_state and preset_keys:
        st.session_state['algo_preset'] = preset_keys[0]
    preset_choice = st.session_state.get('algo_preset', preset_keys[0] if preset_keys else None)
    st.session_state['algo_step1_done'] = True

    preset = ALGO_PRESETS[preset_choice]

    # ── Multi-TF selection (only visible in multi-TF mode) ────────────
    AVAILABLE_TFS = {"1 min": "1", "3 min": "3", "5 min": "5", "15 min": "15"}
    selected_tfs = ["5"]  # default single TF
    if algo_deploy_mode == "Multi-Timeframe Compare":
        st.markdown("**Timeframes to Compare** — each runs independently in paper mode")
        tf_cols = st.columns(len(AVAILABLE_TFS))
        selected_tfs = []
        for idx, (label, val) in enumerate(AVAILABLE_TFS.items()):
            with tf_cols[idx]:
                default_on = val in ("3", "5", "15")
                if st.checkbox(label, value=default_on, key=f"algo_tf_{val}"):
                    selected_tfs.append(val)
        if not selected_tfs:
            st.warning("Select at least one timeframe.")
            return

    # ── Step 2 · Markets & Setups ─────────────────────────────────────
    st.markdown("##### Step 2 · Markets & Setups")
    st.caption("Choose **which markets** to trade and **which setup types** the algo should scan.")

    # Entry Types with Select-All / Recommended quick-toggles
    et_hdr_col1, et_hdr_col2, et_hdr_col3 = st.columns([3, 1, 1])
    with et_hdr_col1:
        st.markdown("**Entry Types** — what setups the algo will scan for")
    with et_hdr_col2:
        if st.button("✓ Recommended", key="algo_et_recommend", width='stretch',
                      help="Enable only the preset's recommended entry types"):
            rec = preset.get('entry_types', ALL_ENTRY_TYPES)
            for et in ALL_ENTRY_TYPES:
                st.session_state[f"algo_et_{et}"] = (et in rec)
            st.rerun()
    with et_hdr_col3:
        if st.button("⎯ All", key="algo_et_all", width='stretch',
                      help="Enable all entry types"):
            for et in ALL_ENTRY_TYPES:
                st.session_state[f"algo_et_{et}"] = True
            st.rerun()

    et_cols = st.columns(len(ALL_ENTRY_TYPES))
    default_types = preset.get('entry_types', ALL_ENTRY_TYPES)
    enabled_types = []
    type_labels = {
        'TL BREAK':   ('🔺 TL Break',   'Trendline breakout — most aggressive, highest priority'),
        'ZONE PULL':  ('🎯 Zone Pull',  'Price pulls back to a demand/supply zone — patient entry'),
        'VWAP REVERT': ('↩ VWAP Revert', 'Stretched move snaps back toward VWAP with confirmation'),
        'RETEST':     ('🔄 Retest',     'Price retests a break-of-structure level — confirms direction'),
        'EMA BOUNCE': ('📐 EMA Bounce', 'Price bounces off EMA21 — momentum continuation'),
        'MOM ENTRY':  ('🚀 MOM Entry',  'Pure momentum continuation — last-resort, lowest priority'),
    }
    for idx, et in enumerate(ALL_ENTRY_TYPES):
        with et_cols[idx]:
            label, hlp = type_labels[et]
            if st.checkbox(label, value=(et in default_types), key=f"algo_et_{et}", help=hlp):
                enabled_types.append(et)

    if not enabled_types:
        st.warning("Enable at least one entry type — the algo has nothing to scan otherwise.")
        return
    else:
        st.caption(f"📊 **{len(enabled_types)} setup type{'s' if len(enabled_types) != 1 else ''}** enabled — "
                   f"more setups = more trades but also more noise.")

    # Instruments — visual checkboxes with live market status
    st.markdown("**Instruments** — which markets the algo will trade")
    market_status = get_market_status()
    inst_cols = st.columns(len(INSTRUMENTS))
    selected_instruments = []
    for idx, (name, inst) in enumerate(INSTRUMENTS.items()):
        with inst_cols[idx]:
            mkt = market_status[name]
            dot = "🟢" if mkt['open'] else "🔴"
            status_txt = "OPEN" if mkt['open'] else "closed"
            if st.checkbox(f"{dot} {name}", value=True, key=f"algo_inst_{name}",
                          help=f"{mkt['exchange']} | Lot size: {inst['lot_size']} | Currently {status_txt}"):
                selected_instruments.append(name)
            st.caption(f"{mkt['exchange']} · Lot {inst['lot_size']}")

    if not selected_instruments:
        st.warning("Select at least one instrument to trade.")
        return
    else:
        open_count = sum(1 for n in selected_instruments if market_status.get(n, {}).get('open'))
        st.caption(f"📈 **{len(selected_instruments)} instrument{'s' if len(selected_instruments) != 1 else ''}** selected · "
                   f"{open_count} open now · {len(selected_instruments) - open_count} closed (will wait)")

    # store and sp already defined at top of function

    # ── Lot Calculator ────────────────────────────────────────
    if selected_instruments:
        st.markdown("**Position Sizing**")
        lot_cols = st.columns(len(selected_instruments) + 1)
        inst_lots = {}
        with lot_cols[0]:
            st.metric("Capital", f"₹{sp.get('capital', 100000):,}")
            st.metric("Risk/Trade", f"{sp.get('risk_pct', 1.5)}%")

        for idx, inst_name in enumerate(selected_instruments):
            with lot_cols[idx + 1]:
                lot_size = INSTRUMENTS[inst_name]['lot_size']
                # ATM premium estimate (fixed for now, live would fetch from Fyers)
                est_premium = 250 if 'NIFTY' in inst_name and 'BANK' not in inst_name else 350
                capital_per_lot = est_premium * lot_size
                max_affordable = int(sp.get('capital', 100000) * 0.6 / capital_per_lot)  # 60% max exposure
                lots = st.number_input(f"{inst_name} Lots", min_value=1, max_value=max(1, max_affordable),
                                       value=1, key=f"algo_lots_{inst_name}")
                inst_lots[inst_name] = lots
                st.caption(f"Lot={lot_size} | ₹{capital_per_lot:,}/lot")
                st.caption(f"Margin: ₹{capital_per_lot * lots:,}")

        total_margin = sum(
            inst_lots.get(inst, 1) * (250 if 'BANK' not in inst else 350) * INSTRUMENTS[inst]['lot_size']
            for inst in selected_instruments
        )

        # Exposure gauge
        exposure_pct = total_margin / sp.get('capital', 100000) * 100
        exp_color = '#4CAF50' if exposure_pct < 50 else ('#FFC107' if exposure_pct < 80 else '#F44336')
        st.markdown(
            f'<div style="padding:8px 16px;border-radius:8px;background:rgba(255,255,255,0.02);'
            f'margin:8px 0;border:1px solid rgba(255,255,255,0.06);">'
            f'<div style="display:flex;justify-content:space-between;font-size:12px;'
            f'color:#888;margin-bottom:4px;">'
            f'<span>Max Capital Exposure</span>'
            f'<span style="color:{exp_color};">'
            f'₹{total_margin:,.0f} / ₹{sp.get("capital",100000):,} ({exposure_pct:.0f}%)</span>'
            f'</div>'
            f'<div style="height:6px;border-radius:3px;background:rgba(255,255,255,0.06);">'
            f'<div style="height:100%;width:{min(100, exposure_pct)}%;'
            f'background:{exp_color};border-radius:3px;"></div></div></div>',
            unsafe_allow_html=True)
        if exposure_pct > 80:
            st.warning("High exposure! Consider reducing lots or adding more capital.")

    # ── Parameters (synced from sidebar Strategy Config) ────────────
    with st.expander("⚙️ Strategy Parameters (synced)", expanded=False):
        st.caption("📌 Edit in sidebar → Strategy Config")
        p1, p2, p3, p4, p5 = st.columns(5)
        with p1:
            st.markdown("##### Entry Filters")
            st.metric("Min Conf", sp.get('min_confluence', 5))
            st.metric("Min Score", sp.get('min_score', 25))
            st.metric("Min ADX", sp.get('min_adx', 20))
        with p2:
            st.markdown("##### Risk Mgmt")
            st.metric("SL ATR", f"{sp.get('sl_atr_mult', 1.5):.1f}")
            st.metric("Max Losses", sp.get('max_daily_losses', 3))
            st.metric("Capital", f"₹{sp.get('capital', 100000):,.0f}")
        with p3:
            st.markdown("##### Targets")
            st.metric("TP1/TP2 R:R", f"{sp.get('tp1_mult', 1.0)}/{sp.get('tp2_mult', 2.0)}")
            st.metric("Risk/Trade", f"{sp.get('risk_pct', 1.5)}%")
        with p4:
            st.markdown("##### Timing")
            st.metric("Stale Bars", sp.get('stale_bars', 40))
            st.metric("Trail ATR", f"{sp.get('trail_atr_mult', 2.0):.1f}")
            st.metric("Bias Lock", sp.get('bias_lock_bars', 10))
            st.metric("Cooldown", f"{sp.get('cooldown_bars', 2)} bars")
        with p5:
            st.markdown("##### Flags")
            st.metric("OI Analysis", "✅" if store.oi_enabled else "❌")
            st.metric("Realistic BT", "✅" if store.realistic_mode else "❌")
            st.metric("TRAMA/RSI", f"{'✅' if sp.get('trama_filter') else '❌'}/{'✅' if sp.get('rsi_guard') else '❌'}")

        # ── Session Timing ─────────────────────────────────────────
        st.markdown("##### Session Timing")
        t1, t2, t3, t4 = st.columns(4)
        with t1:
            session_start = st.time_input("Entry Start", value=datetime.strptime("09:35", "%H:%M").time(), key="algo_sess_start")
            sp['session_start'] = session_start.hour * 100 + session_start.minute
        with t2:
            session_end = st.time_input("Entry End", value=datetime.strptime("15:00", "%H:%M").time(), key="algo_sess_end")
            sp['session_end'] = session_end.hour * 100 + session_end.minute
        with t3:
            force_close = st.time_input("Force Close", value=datetime.strptime("15:10", "%H:%M").time(), key="algo_force_close")
            sp['force_close'] = force_close.hour * 100 + force_close.minute
        with t4:
            st.caption("No entries before Entry Start or after Entry End. All positions force-closed at Force Close time.")

        # ── Cooldown & Max Hold ────────────────────────────────────
        cd1, cd2 = st.columns(2)
        with cd1:
            cooldown_bars = st.slider("Cooldown (bars)", 1, 10, sp.get('cooldown_bars', 2), key="algo_cooldown")
            sp['cooldown_bars'] = cooldown_bars
        with cd2:
            max_hold = st.slider("Max Hold (bars)", 4, 60, sp.get('stale_bars', 12), key="algo_max_hold")
            sp['max_hold_bars'] = max_hold

    # ── Exit Strategy — friendly trail-mode cards ────────────────────
    st.markdown("**Exit Strategy** — how the algo manages a winning trade")
    st.caption("Pick how the stop-loss should trail as the trade moves in your favor.")
    current_trail_label = st.session_state.get('algo_trail_mode_label', 'Adaptive ATR Trail (Balanced)')
    picked_trail_label = _algo_render_trail_mode_cards(current_trail_label, key_prefix="ap_trail")
    if picked_trail_label != current_trail_label:
        st.session_state['algo_trail_mode_label'] = picked_trail_label
        st.rerun()
    # Map back to engine's tech key
    trail_mode = ALGO_TRAIL_MODES[picked_trail_label]['tech_key']

    if trail_mode == "V10 Aggressive (Points)":
        with st.expander("📊 Trail Levels (when price moves N points → lock SL at +M points)", expanded=False):
            st.caption("**Read as:** when price moves *Trigger* points in your favor, "
                       "the stop-loss locks at entry + *Lock* points. Lower locks = tighter, "
                       "higher = let it run.")
            default_levels = [(1,0),(3,1),(5,3),(7,5),(10,8),(15,12),(20,17),(30,26)]
            cols = st.columns([1,1,1,1])
            trail_levels = []
            for i, (trig, lock) in enumerate(default_levels):
                col_idx = i % 4
                with cols[col_idx]:
                    t = st.number_input(f"Stage {i+1} — Trigger pts", value=trig, min_value=1,
                                          key=f"algo_tl_t{i}")
                    l = st.number_input(f"Stage {i+1} — Lock pts", value=lock, min_value=0,
                                          key=f"algo_tl_l{i}")
                    trail_levels.append((t, l))

    # ── Step 3 · Risk Profile (one-click cards + custom override) ──────
    st.markdown("##### Step 3 · Risk Profile")
    _cap_now = sp.get('capital', 100000)
    st.caption(f"How aggressive should the algo be with your **₹{_cap_now:,}** capital? "
               f"Conservative = safer, Aggressive = bigger positions and bigger drawdowns. "
               f"You can fine-tune individual circuit breakers below.")
    current_risk = st.session_state.get('algo_risk_profile', 'Balanced')
    picked_risk = _algo_render_risk_profile_cards(current_risk, key_prefix="ap_risk", capital=_cap_now)
    if picked_risk != current_risk:
        st.session_state['algo_risk_profile'] = picked_risk
        # Clear stored custom overrides so the new profile's defaults apply on next render
        for k in ('algo_daily_loss','algo_max_dd','algo_max_consec','algo_cb_cooldown',
                  'algo_inst_loss_cap','algo_hour_loss_cap','algo_max_open','algo_max_slip',
                  'algo_max_opt_loss','algo_rev_confirm'):
            st.session_state.pop(k, None)
        st.rerun()
    profile = ALGO_RISK_PROFILES[picked_risk]

    # Apply profile defaults — user can still override via Custom expander
    daily_loss_pct = float(st.session_state.get('algo_daily_loss', profile['daily_loss_limit_pct']))
    max_dd_pct = float(st.session_state.get('algo_max_dd', profile['max_drawdown_pct']))
    max_consec_losses = int(st.session_state.get('algo_max_consec', profile['max_consecutive_losses']))
    cooldown_min_after_cb = int(st.session_state.get('algo_cb_cooldown', profile['cooldown_min_after_cb']))
    per_inst_loss_pct = float(st.session_state.get('algo_inst_loss_cap', profile['per_instrument_loss_cap_pct']))
    per_hour_loss_pct = float(st.session_state.get('algo_hour_loss_cap', profile['per_hour_loss_cap_pct']))
    max_open_positions = int(st.session_state.get('algo_max_open',
                                                    min(len(selected_instruments), profile['max_open_positions'])))
    max_option_loss_pct = float(st.session_state.get(
        'algo_max_opt_loss', profile.get('max_option_loss_pct', sp.get('max_option_loss_pct', 20.0))))
    reversal_guard_min_confirmations = int(st.session_state.get(
        'algo_rev_confirm', profile.get('reversal_guard_min_confirmations', 3)))
    block_on_news = bool(st.session_state.get('algo_block_news', False))

    with st.expander("⚙️ Customize Circuit Breakers (advanced)", expanded=(ui_mode == "Pro")):
        st.caption(f"Profile **{picked_risk}** sets defaults — override only if you know what you're changing.")
        cb1, cb2, cb3, cb4 = st.columns(4)
        with cb1:
            daily_loss_pct = st.number_input("Daily Loss Limit %", min_value=0.5, max_value=10.0,
                                              value=float(profile['daily_loss_limit_pct']),
                                              step=0.5, key="algo_daily_loss",
                                              help="Halt trading for the day when net loss hits this % of capital")
        with cb2:
            max_dd_pct = st.number_input("Max Drawdown %", min_value=1.0, max_value=20.0,
                                          value=float(profile['max_drawdown_pct']),
                                          step=0.5, key="algo_max_dd",
                                          help="Hard stop when peak-to-trough drawdown exceeds this")
        with cb3:
            max_consec_losses = st.number_input("Max Consecutive Losses", min_value=1, max_value=10,
                                                 value=int(profile['max_consecutive_losses']),
                                                 step=1, key="algo_max_consec",
                                                 help="Cooldown after this many losses in a row")
        with cb4:
            cooldown_min_after_cb = st.number_input("Cooldown after CB (min)", min_value=0, max_value=180,
                                                     value=int(profile['cooldown_min_after_cb']),
                                                     step=5, key="algo_cb_cooldown",
                                                     help="Minutes to wait after a circuit breaker trips before resuming")

        cb5, cb6, cb7, cb8 = st.columns(4)
        with cb5:
            per_inst_loss_pct = st.number_input("Per-Instrument Loss Cap %", min_value=0.2, max_value=5.0,
                                                 value=float(profile['per_instrument_loss_cap_pct']),
                                                 step=0.1, key="algo_inst_loss_cap",
                                                 help="Stop trading a single instrument after losing this % of capital on it")
        with cb6:
            per_hour_loss_pct = st.number_input("Per-Hour Loss Cap %", min_value=0.5, max_value=5.0,
                                                 value=float(profile['per_hour_loss_cap_pct']),
                                                 step=0.1, key="algo_hour_loss_cap",
                                                 help="Pause trading if the last 60 minutes lost more than this")
        with cb7:
            max_open_positions = st.number_input("Max Concurrent Positions", min_value=1, max_value=10,
                                                  value=min(len(selected_instruments), int(profile['max_open_positions'])),
                                                  step=1, key="algo_max_open",
                                                  help="Cap simultaneous open positions across all instruments")
        with cb8:
            block_on_news = st.checkbox("Block 5m around news", value=False,
                                         key="algo_block_news",
                                         help="(Stub) Pause entries 5 minutes before/after high-impact events")
        cb9, cb10 = st.columns(2)
        with cb9:
            max_option_loss_pct = st.number_input("Max Option Loss %", min_value=5.0, max_value=50.0,
                                                   value=float(profile.get('max_option_loss_pct', 20.0)),
                                                   step=5.0, key="algo_max_opt_loss",
                                                   help="Hard premium-loss floor for option buys")
        with cb10:
            reversal_guard_min_confirmations = st.number_input(
                "Reversal Confirmations", min_value=2, max_value=5,
                value=int(profile.get('reversal_guard_min_confirmations', 3)),
                step=1, key="algo_rev_confirm",
                help="How many opposite confirmations trigger REVERSAL_EXIT")
    st.session_state['algo_step3_done'] = True

    # ── Step 4 group · Advanced settings (Execution / Gate / Schedule) ──
    # Layout adapts to UI mode:
    #   Simple → all collapsed into one expander (defaults sufficient)
    #   Standard → tabs
    #   Pro → all inline
    st.markdown("##### Step 4 · Advanced — Execution, Gate, Schedule, Filters")
    _adv_titles = ["⚡ Execution", "🚦 Gate", "⏰ Auto-Start & Alerts", "🛡️ Strategy Filters"]
    if ui_mode == "Simple":
        _adv_root = st.expander("⚙️ Advanced settings (defaults are sane — open only if needed)",
                                  expanded=False)
        with _adv_root:
            _adv_tabs = st.tabs(_adv_titles)
    elif ui_mode == "Standard":
        _adv_tabs = st.tabs(_adv_titles)
    else:  # Pro
        _adv_tabs = [st.container(), st.container(), st.container(), st.container()]

    with _adv_tabs[0]:
        if ui_mode == "Pro":
            st.markdown("**Execution Configuration**")
        else:
            st.caption("Order plumbing — how the algo places live orders with the broker.")
        ex1, ex2, ex3, ex4 = st.columns(4)
        with ex1:
            order_type = st.selectbox("Entry Order Type", ["MARKET", "LIMIT"],
                                       index=0, key="algo_order_type",
                                       help="MARKET fills fast but slips; LIMIT controls price but may miss fills")
        with ex2:
            # Use profile-driven default
            _slip_default = float(profile.get('max_slippage_pct', 0.25))
            max_slippage_pct = st.number_input("Max Slippage %", min_value=0.0, max_value=2.0,
                                                value=_slip_default, step=0.05, key="algo_max_slip",
                                                help="Reject fills worse than this beyond mid-price")
        with ex3:
            sl_order_type = st.selectbox("SL Order Type", ["SL-M", "SL-L"],
                                          index=0, key="algo_sl_order_type",
                                          help="SL-M (Market on trigger) is safer in fast markets; SL-L caps price but can be skipped")
        with ex4:
            order_retries = st.number_input("Retry on reject", min_value=0, max_value=5,
                                             value=2, step=1, key="algo_order_retries",
                                             help="How many times to retry a rejected order before giving up")

        ex5, ex6, ex7, ex8 = st.columns(4)
        with ex5:
            partial_fill_action = st.selectbox("On Partial Fill",
                                                ["Keep & Manage", "Cancel Remainder", "Cancel & Exit Filled"],
                                                index=1, key="algo_partial_fill",
                                                help="Behavior when an order is only partially filled")
        with ex6:
            order_tag_prefix = st.text_input("Order Tag Prefix", value="UIMP",
                                              key="algo_order_tag",
                                              help="Tags every order so you can reconcile with broker statement")
        with ex7:
            warmup_bars = st.number_input("Warm-up Bars", min_value=0, max_value=120,
                                           value=30, step=5, key="algo_warmup_bars",
                                           help="Bars to collect before first signal is allowed")
        with ex8:
            reconcile_secs = st.number_input("Broker Reconcile (s)", min_value=10, max_value=600,
                                              value=60, step=10, key="algo_reconcile_secs",
                                              help="How often to compare local positions vs broker book")

    # ── Deployment Gate Thresholds (Tab 2 of Advanced) ────────────────
    with _adv_tabs[1]:
        st.caption("Thresholds the Quick Backtest must clear before **Deploy REAL** unlocks.")
        g1, g2, g3, g4 = st.columns(4)
        with g1:
            gate_min_trades = st.number_input("Min Trades", min_value=5, max_value=100, value=10,
                                               key="algo_gate_trades",
                                               help="Minimum trades in backtest to consider it statistically meaningful")
        with g2:
            gate_min_wr = st.number_input("Min Win Rate %", min_value=30.0, max_value=70.0, value=45.0,
                                           step=1.0, key="algo_gate_wr")
        with g3:
            gate_min_pf = st.number_input("Min Profit Factor", min_value=1.0, max_value=3.0, value=1.3,
                                           step=0.05, key="algo_gate_pf",
                                           help="Gross wins / gross losses")
        with g4:
            gate_max_dd = st.number_input("Max DD allowed %", min_value=1.0, max_value=20.0, value=5.0,
                                           step=0.5, key="algo_gate_dd")

    # ── Auto-Start & Notifications (Tab 3 of Advanced) ─────────────────
    with _adv_tabs[2]:
        st.caption("Optional: auto-deploy at open, auto-close at EOD, notification hooks.")
        as1, as2, as3 = st.columns(3)
        with as1:
            auto_start = st.checkbox("Auto-start at market open", value=False, key="algo_auto_start",
                                      help="Deploy automatically at the configured start time")
        with as2:
            auto_start_time = st.time_input("Start time", value=datetime.strptime("09:20", "%H:%M").time(),
                                             key="algo_auto_start_time")
        with as3:
            auto_close_eod = st.checkbox("Auto-close at EOD", value=True, key="algo_auto_close",
                                          help="Force-close all positions at force-close time and stop")

        nt1, nt2 = st.columns(2)
        with nt1:
            notif_channels = st.multiselect("Notify on events",
                                             ["Entry", "Exit", "SL Hit", "Circuit Breaker", "Error", "EOD Summary"],
                                             default=["Circuit Breaker", "Error", "EOD Summary"],
                                             key="algo_notif_events")
        with nt2:
            notif_target = st.text_input("Webhook / Email / Telegram",
                                          value="", placeholder="telegram:chat_id or email@host or https://hook",
                                          key="algo_notif_target",
                                          help="Optional: where to send notifications")

    # ── Strategy Filters (Tab 4 of Advanced) ─────────────────────────
    with _adv_tabs[3]:
        st.caption("Opt-in guardrails on top of the core strategy. All off by default "
                    "— enable only what your backtest shows helps for your timeframe.")

        # Time-of-day filters
        sf1, sf2, sf3 = st.columns(3)
        with sf1:
            tod_open = st.number_input("Block first N min after open", min_value=0, max_value=60,
                                         value=int(st.session_state.get('algo_tod_open', 0)),
                                         step=5, key="algo_tod_open",
                                         help="Skip the opening volatility window (e.g. 15 = no entries 09:15–09:30)")
        with sf2:
            tod_last = st.number_input("Block last N min of session", min_value=0, max_value=60,
                                         value=int(st.session_state.get('algo_tod_last', 0)),
                                         step=5, key="algo_tod_last",
                                         help="Skip the illiquid wind-down — only manage open positions")
        with sf3:
            tod_lunch = st.checkbox("Block lunch lull (11:30–13:30)",
                                      value=bool(st.session_state.get('algo_tod_lunch', False)),
                                      key="algo_tod_lunch",
                                      help="Indian indices are choppy and low-volume mid-day")

        # Loss-streak escalation
        st.markdown("**After consecutive losses — escalate the cooldown:**")
        cd1, cd2, cd3 = st.columns(3)
        with cd1:
            loss_esc = st.checkbox("Enable escalating cooldown",
                                     value=bool(st.session_state.get('algo_loss_esc', False)),
                                     key="algo_loss_esc")
        with cd2:
            loss_base = st.number_input("Base bars (after 1st loss)", min_value=1, max_value=20,
                                          value=int(st.session_state.get('algo_loss_base', 3)),
                                          step=1, key="algo_loss_base",
                                          disabled=not loss_esc)
        with cd3:
            loss_step = st.number_input("Add per additional loss", min_value=1, max_value=10,
                                          value=int(st.session_state.get('algo_loss_step', 3)),
                                          step=1, key="algo_loss_step",
                                          disabled=not loss_esc)

        # Winstreak greed protection
        st.markdown("**After consecutive wins — shrink size (greed protection):**")
        ws1, ws2, ws3 = st.columns(3)
        with ws1:
            ws_on = st.checkbox("Enable winstreak shrink",
                                  value=bool(st.session_state.get('algo_ws_on', False)),
                                  key="algo_ws_on")
        with ws2:
            ws_trig = st.number_input("Trigger after N wins", min_value=2, max_value=10,
                                        value=int(st.session_state.get('algo_ws_trig', 4)),
                                        step=1, key="algo_ws_trig", disabled=not ws_on)
        with ws3:
            ws_pct = st.number_input("Shrink to (×)", min_value=0.1, max_value=1.0,
                                       value=float(st.session_state.get('algo_ws_pct', 0.5)),
                                       step=0.1, key="algo_ws_pct", disabled=not ws_on,
                                       help="0.5 = half size; 0.25 = quarter size")

        # Score-weighted sizing
        st.markdown("**Score-weighted position size:**")
        sw1, sw2, sw3 = st.columns(3)
        with sw1:
            sw_on = st.checkbox("Enable score-weighted sizing",
                                  value=bool(st.session_state.get('algo_sw_on', False)),
                                  key="algo_sw_on",
                                  help="Strong scores get full size; barely-passing scores get shrunk")
        with sw2:
            sw_full = st.number_input("Full size when score ≥", min_value=40, max_value=100,
                                        value=int(st.session_state.get('algo_sw_full', 70)),
                                        step=5, key="algo_sw_full", disabled=not sw_on)
        with sw3:
            sw_floor = st.number_input("Floor multiplier", min_value=0.1, max_value=1.0,
                                         value=float(st.session_state.get('algo_sw_floor', 0.6)),
                                         step=0.1, key="algo_sw_floor", disabled=not sw_on,
                                         help="Multiplier when score equals min_score threshold")

        # Multi-bar confirmation
        mb1, mb2 = st.columns(2)
        with mb1:
            mb_on = st.checkbox("Require multi-bar confirmation",
                                  value=bool(st.session_state.get('algo_mb_on', False)),
                                  key="algo_mb_on",
                                  help="Filter fake-outs: require N consecutive bars agreeing on direction")
        with mb2:
            mb_n = st.number_input("Bars to confirm", min_value=2, max_value=5,
                                     value=int(st.session_state.get('algo_mb_n', 2)),
                                     step=1, key="algo_mb_n", disabled=not mb_on)

    # ── Build params dict from shared store ───────────────────────────
    algo_params = {**store.params}
    algo_params['entry_types_enabled'] = enabled_types
    algo_params['oi_enabled'] = store.oi_enabled
    algo_params['trail_mode'] = trail_mode
    if trail_mode == "V10 Aggressive (Points)":
        algo_params['trail_levels'] = trail_levels
    algo_realistic = store.realistic_mode
    algo_params['inst_lots'] = inst_lots

    # Risk circuit breakers
    algo_params['daily_loss_limit_pct'] = daily_loss_pct
    algo_params['max_drawdown_pct'] = max_dd_pct
    algo_params['max_consecutive_losses'] = max_consec_losses
    algo_params['cooldown_min_after_cb'] = cooldown_min_after_cb
    algo_params['per_instrument_loss_cap_pct'] = per_inst_loss_pct
    algo_params['per_hour_loss_cap_pct'] = per_hour_loss_pct
    algo_params['max_open_positions'] = max_open_positions
    algo_params['max_option_loss_pct'] = max_option_loss_pct
    algo_params['reversal_guard_enabled'] = True
    algo_params['reversal_guard_min_confirmations'] = reversal_guard_min_confirmations
    algo_params['oi_entry_veto_enabled'] = True
    algo_params['block_on_news'] = block_on_news

    # Execution config
    algo_params['order_type'] = order_type
    algo_params['max_slippage_pct'] = max_slippage_pct
    algo_params['sl_order_type'] = sl_order_type
    algo_params['order_retries'] = order_retries
    algo_params['partial_fill_action'] = partial_fill_action
    algo_params['order_tag_prefix'] = order_tag_prefix
    algo_params['warmup_bars'] = warmup_bars
    algo_params['reconcile_secs'] = reconcile_secs

    # Gate thresholds
    algo_params['gate_min_trades'] = gate_min_trades
    algo_params['gate_min_wr'] = gate_min_wr
    algo_params['gate_min_pf'] = gate_min_pf
    algo_params['gate_max_dd_pct'] = gate_max_dd

    # Auto-start + notifications
    algo_params['auto_start'] = auto_start
    algo_params['auto_start_time'] = auto_start_time.strftime("%H:%M") if auto_start else None
    algo_params['auto_close_eod'] = auto_close_eod
    algo_params['notif_events'] = notif_channels
    algo_params['notif_target'] = notif_target

    # Strategy filter knobs — all opt-in; defaults preserve old behavior.
    # See uimp_v7_strategy_filters.py for the full flag spec.
    algo_params['tod_block_opening_min'] = int(tod_open)
    algo_params['tod_block_last_min'] = int(tod_last)
    algo_params['tod_block_lunch'] = bool(tod_lunch)
    algo_params['loss_cooldown_escalation'] = bool(loss_esc)
    algo_params['loss_cooldown_base_bars'] = int(loss_base)
    algo_params['loss_cooldown_step_bars'] = int(loss_step)
    algo_params['winstreak_size_reduction'] = bool(ws_on)
    algo_params['winstreak_trigger'] = int(ws_trig)
    algo_params['winstreak_size_pct'] = float(ws_pct)
    algo_params['score_weighted_sizing'] = bool(sw_on)
    algo_params['score_full_size_at'] = float(sw_full)
    algo_params['score_min_size_pct'] = float(sw_floor)
    algo_params['multibar_confirm'] = bool(mb_on)
    algo_params['multibar_confirm_n'] = int(mb_n)

    # Store for quick backtest and deploy
    st.session_state['algo_params'] = algo_params
    st.session_state['algo_instruments'] = selected_instruments
    st.session_state['algo_strategy_name'] = strategy_name

    # Pre-compute strategy_id so user sees it before deploying
    algo_strategy_id = _algo_compute_strategy_id(algo_params, selected_instruments, strategy_name)
    st.session_state['algo_strategy_id_preview'] = algo_strategy_id

    # Apply pending Save action (button was clicked at top of tab) ─────
    if do_save and save_name.strip():
        ok = _algo_save_strategy(save_name.strip(), {
            'name': save_name.strip(),
            'algo_name': strategy_name,
            'algo_preset': st.session_state.get('algo_preset'),
            'algo_deploy_mode': algo_deploy_mode,
            'risk_profile': picked_risk,
            'instruments': selected_instruments,
            'entry_types': enabled_types,
            'params': algo_params,
            'strategy_id': algo_strategy_id,
        })
        if ok:
            st.success(f"Saved strategy **{save_name.strip()}** (id `{algo_strategy_id}`).")
        else:
            st.error("Could not save strategy — check write permissions on logs directory.")

    # ── Strategy Summary Card ─────────────────────────────────────────
    types_str = ", ".join(enabled_types)
    insts_str = ", ".join(selected_instruments)
    tfs_str = ", ".join([f"{t}min" for t in selected_tfs])
    is_multi = algo_deploy_mode == "Multi-Timeframe Compare"
    mtf_pill = (
        f'<span style="padding:2px 8px;border-radius:8px;font-size:11px;'
        f'background:#7c3aed33;color:#a78bfa;border:1px solid #7c3aed55;">'
        f'MULTI-TF: {tfs_str}</span>'
    ) if is_multi else ''
    guards = (
        ('TRAMA ' if sp.get('trama_filter') else '')
        + ('RSI ' if sp.get('rsi_guard') else '')
        + ('OI ' if store.oi_enabled else '')
        + ('None' if not sp.get('trama_filter') and not sp.get('rsi_guard') and not store.oi_enabled else '')
    )
    st.markdown(
        '<div style="background:linear-gradient(135deg,#0f3460 0%,#16213e 100%);'
        'border-radius:12px;padding:16px 20px;margin:16px 0;border:1px solid #1e3a5f;">'
        '<div style="display:flex;align-items:center;gap:10px;margin-bottom:8px;">'
        f'<span style="font-size:18px;font-weight:700;color:#e0e0e0;">📋 {strategy_name}</span>'
        f'<span style="padding:2px 8px;border-radius:8px;font-size:11px;'
        f'background:#1e3a5f;color:#90caf9;border:1px solid #1e3a5f;">'
        f'ID: <code style="color:#90caf9;">{algo_strategy_id}</code></span>'
        f'{mtf_pill}'
        '</div>'
        '<div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;font-size:13px;color:#aaa;">'
        f'<div><b style="color:#64b5f6;">Entry Types:</b> {types_str}</div>'
        f'<div><b style="color:#64b5f6;">Instruments:</b> {insts_str}</div>'
        f'<div><b style="color:#64b5f6;">Capital:</b> ₹{sp.get("capital",100000):,} · {sp.get("risk_pct",1.0)}% risk</div>'
        f'<div><b style="color:#64b5f6;">Filters:</b> Conf≥{sp.get("min_confluence",5)} · Score≥{sp.get("min_score",25)} · ADX≥{sp.get("min_adx",20)}</div>'
        f'<div><b style="color:#64b5f6;">SL/TP:</b> SL={sp.get("sl_atr_mult",1.5):.1f}×ATR · Max {sp.get("max_daily_losses",3)} losses/day</div>'
        f'<div><b style="color:#64b5f6;">Guards:</b> {guards}</div>'
        f'<div><b style="color:#64b5f6;">Order:</b> {order_type} · slip≤{max_slippage_pct}% · SL={sl_order_type}</div>'
        f'<div><b style="color:#64b5f6;">CB:</b> DL {daily_loss_pct}% · DD {max_dd_pct}% · {max_consec_losses}× consec</div>'
        f'<div><b style="color:#64b5f6;">Concurrency:</b> ≤{max_open_positions} open · {reconcile_secs}s reconcile</div>'
        '</div></div>',
        unsafe_allow_html=True)

    # ── Pre-flight System Readiness (prominent, expanded when not yet run) ─
    _pf_t = st.session_state.get('algo_preflight_time')
    _pf_age = None
    if _pf_t:
        try:
            _pf_age = (datetime.now() - datetime.fromisoformat(_pf_t)).total_seconds()
        except Exception:
            _pf_age = None
    _pf_stale = (_pf_age is None) or (_pf_age > 300)  # >5 min old → stale
    _pf_title = "🚀 System Readiness — checks broker, funds, latency, clock, data"
    if _pf_t:
        _pf_title += f" (last run {int(_pf_age) if _pf_age else '?'}s ago)"
    with st.expander(_pf_title, expanded=_pf_stale):
        col_run, col_info = st.columns([1, 4])
        with col_run:
            if st.button("🔄 Run Checks Now", key="algo_run_preflight", width='stretch',
                          type=("primary" if _pf_stale else "secondary")):
                with st.spinner("Running pre-flight checks..."):
                    checks = _algo_preflight_checks(fyers, selected_instruments,
                                                     algo_params, realistic_mode=algo_realistic)
                    st.session_state['algo_preflight_results'] = checks
                    st.session_state['algo_preflight_time'] = datetime.now().isoformat()
                    st.session_state['algo_preflight_open'] = True
        with col_info:
            if _pf_t:
                fresh = "✅ fresh" if _pf_age is not None and _pf_age < 120 else "⏳ may be stale"
                st.caption(f"{fresh} · re-run before each REAL deploy")
            else:
                st.caption("Not yet run · verifies broker session, latency, funds, time sync, data freshness, risk sanity.")

        pf_results = st.session_state.get('algo_preflight_results')
        if pf_results:
            preflight_ok, preflight_all_green = _algo_render_preflight(pf_results)
        else:
            preflight_ok, preflight_all_green = False, False
    # Auto-pull (silent) values for use in gate
    pf_results = st.session_state.get('algo_preflight_results') or []
    preflight_ok = not any((not c['ok']) and c['severity'] == 'critical' for c in pf_results)

    # ── Step 4 evaluation: gate + insights card ─────────────────────
    qbt_check = st.session_state.get('algo_qbt_results')
    gate_passed, gate_reasons, gate_stats = _algo_evaluate_deployment_gate(qbt_check, algo_params)

    # ── Live Strategy Insights (health score + projections + rationale) ──
    health = _algo_compute_health_score(algo_params, selected_instruments, enabled_types,
                                          qbt_stats=gate_stats if qbt_check else None)
    _algo_render_insights_card(health, algo_params, selected_instruments, inst_lots,
                                 qbt_stats=gate_stats if qbt_check else None)

    # ── Gate readiness card (only after QBT) ────────────────────────
    if qbt_check:
        gate_color = '#22c55e' if gate_passed else '#ef4444'
        gate_label = 'GATE PASSED' if gate_passed else 'GATE BLOCKED'
        reasons_html = "".join([
            f'<div style="padding:2px 8px;font-size:12px;color:#ccc;">'
            f'{"✅" if gate_passed else "❌"} {r}</div>'
            for r in gate_reasons
        ])
        stats_line = (
            f'Trades={gate_stats["trades"]} · WR={gate_stats["wr"]:.0f}% · '
            f'PF={gate_stats["pf"]:.2f} · DD={gate_stats["max_dd_pct"]:.1f}% · '
            f'P&L=₹{gate_stats["net_pnl"]:+,.0f}'
        )
        st.markdown(
            f'<div style="background:linear-gradient(135deg,{gate_color}15 0%,#16213e 100%);'
            f'border-radius:10px;padding:12px 16px;margin:8px 0;'
            f'border:1px solid {gate_color}55;">'
            f'<div style="display:flex;align-items:center;gap:12px;margin-bottom:6px;">'
            f'<span style="font-weight:800;color:{gate_color};">{gate_label}</span>'
            f'<span style="font-size:12px;color:#888;">{stats_line}</span>'
            f'</div>{reasons_html}</div>',
            unsafe_allow_html=True)
    else:
        st.caption("ℹ️ Run **Quick Backtest** below to unlock the deployment gate.")

    # ── Paper-to-Live Migration Wizard (Standard/Pro modes) ─────────
    if not is_multi:
        with st.expander("🎓 Paper → Live Migration Wizard (recommended before going live)",
                          expanded=(gate_passed and not preflight_ok)):
            paper_stats = _algo_load_paper_baseline(days_back=14)
            live_safe = _algo_render_migration_wizard(
                gate_stats if qbt_check else {},
                gate_passed, preflight_ok, paper_stats,
            )
            st.session_state['algo_migration_live_safe'] = live_safe
            grad_col1, grad_col2 = st.columns([1, 2])
            with grad_col1:
                graduated_live = st.checkbox(
                    "Graduated Live mode", value=True, key="algo_graduated_live",
                    help="First live run with safest defaults: 1 lot per instrument and auto-stop after 2 trades.")
            with grad_col2:
                if graduated_live:
                    st.caption("✅ When you go live, the algo will force **1 lot per market** and "
                               "**auto-stop after 2 trades**. Disable only after you've graduated.")
                else:
                    st.warning("Graduated mode OFF — full lots and unlimited trades. Use with caution.")
        # Apply graduated-live to algo_params if enabled
        if st.session_state.get('algo_graduated_live', True):
            algo_params['graduated_live'] = True
            algo_params['max_trades_today'] = 2
        else:
            algo_params['graduated_live'] = False
            algo_params.pop('max_trades_today', None)
    else:
        graduated_live = False

    # ── REAL deploy ack input (rendered before the action bar) ─────
    if not is_multi:
        with st.expander("🔐 REAL deploy confirmation (only needed for live money)",
                          expanded=(gate_passed and preflight_ok and
                                     st.session_state.get('algo_real_ack','').strip().upper() != "DEPLOY REAL")):
            st.warning("**Live orders use real money.** Confirm by typing the phrase below exactly.")
            st.text_input('Type DEPLOY REAL to enable the Deploy REAL button',
                          key="algo_real_ack", placeholder="DEPLOY REAL")
        ack_ok = (st.session_state.get('algo_real_ack','').strip().upper() == "DEPLOY REAL")
    else:
        ack_ok = False

    # ── "What's next?" guidance chip — always shows the single most useful action
    _algo_render_next_step_chip(
        selected_instruments=selected_instruments,
        enabled_types=enabled_types,
        qbt_ready=bool(qbt_check),
        gate_passed=gate_passed,
        preflight_ok=preflight_ok,
        ack_ok=ack_ok,
        is_multi=is_multi,
    )

    # ── Step 5 · Sticky-styled Action Bar ────────────────────────────
    st.markdown("##### Step 5 · Deploy")
    run_quick_bt, deploy_paper, deploy_real = _algo_render_sticky_actions(
        qbt_ready=bool(qbt_check), gate_passed=gate_passed, preflight_ok=preflight_ok,
        is_multi=is_multi, ack_ok=ack_ok, tfs_str=tfs_str,
    )

    # ── Quick Backtest ────────────────────────────────────────────────
    if run_quick_bt:
        _run_algo_quick_backtest(fyers, algo_params, selected_instruments, realistic_mode=algo_realistic)

    # Show cached quick backtest results
    qbt = st.session_state.get('algo_qbt_results')
    if qbt:
        _render_algo_qbt_results(qbt)

    # ── Deploy ────────────────────────────────────────────────────────
    if deploy_paper or deploy_real:
        # Block REAL deploy if gate or preflight failed (defense-in-depth)
        if deploy_real and not (gate_passed and preflight_ok and (st.session_state.get('algo_real_ack','').strip().upper() == "DEPLOY REAL")):
            st.error("REAL deploy blocked — gate, pre-flight, or confirmation incomplete.")
            return
        # Strategy id and initial heartbeat
        st.session_state['algo_strategy_id'] = algo_strategy_id
        st.session_state['algo_last_heartbeat'] = datetime.now().isoformat()
        if is_multi:
            # Multi-timeframe parallel paper deploy
            tf_traders = {}
            cross_tf_group = (
                f"{algo_strategy_id}-"
                f"{datetime.now().strftime('%Y%m%d%H%M%S')}"
            )
            for tf_res in selected_tfs:
                tf_label = f"{tf_res}min"
                tf_params = {
                    **algo_params,
                    'cross_tf_consensus': True,
                    'cross_tf_group': cross_tf_group,
                    'cross_tf_id': tf_label,
                    'cross_tf_signal_ttl_sec': algo_params.get('cross_tf_signal_ttl_sec', 180),
                }
                trader = LiveTrader(fyers, instruments=selected_instruments, params=tf_params,
                                    paper=True, resolution=tf_res, label=tf_label,
                                    session_suffix=f"_algo_{tf_res}min")
                trader.running = True
                tf_traders[tf_res] = trader

                suffix = f"_algo_{tf_res}min"
                t = threading.Thread(target=run_trader_thread,
                                     args=(trader, 'algo_running', suffix),
                                     daemon=True)
                t.start()
                sw = threading.Thread(target=status_writer_loop, args=(trader, 5, suffix), daemon=True)
                sw.start()

            # Use first TF as primary trader for session state compatibility
            primary_tf = selected_tfs[0]
            st.session_state['auto_trader'] = tf_traders[primary_tf]
            st.session_state['algo_running'] = True
            _sync_legacy_trader_slot()
            st.session_state['algo_mode'] = 'MULTI-TF PAPER'
            st.session_state['algo_deploy_time'] = datetime.now().isoformat()
            st.session_state['algo_multi_tf'] = True
            st.session_state['algo_tf_traders'] = tf_traders
            st.session_state['algo_tf_list'] = selected_tfs

            config_log = {
                'started_at': datetime.now().isoformat(),
                'strategy_name': strategy_name,
                'strategy_id': algo_strategy_id,
                'instruments': selected_instruments,
                'params': {k: v for k, v in algo_params.items() if k != 'entry_types_enabled'},
                'entry_types': enabled_types,
                'mode': 'MULTI-TF PAPER',
                'timeframes': selected_tfs,
                'cross_tf_group': cross_tf_group,
                'was_algo': True,   # auto-restore flips algo_running on refresh
            }
            log_file = os.path.join(LOG_DIR, f"session_config_{date.today()}.json")
            atomic_write_json(log_file, config_log, indent=2)
            # Immutable audit record
            _algo_write_audit_record(algo_strategy_id, strategy_name, 'MULTI-TF PAPER',
                                      selected_instruments, algo_params,
                                      gate_stats=gate_stats,
                                      preflight=st.session_state.get('algo_preflight_results'),
                                      extra={'timeframes': selected_tfs})
            st.rerun()
        else:
            # Single TF deploy (paper or real)
            is_paper = deploy_paper
            mode_str = "PAPER" if is_paper else "REAL"

            # Graduated live: when going REAL with the safety toggle on,
            # force 1 lot per instrument and cap trades for the day.
            if not is_paper and algo_params.get('graduated_live'):
                algo_params['inst_lots'] = {inst: 1 for inst in selected_instruments}
                algo_params['max_trades_today'] = algo_params.get('max_trades_today', 2)
                st.info(f"🎓 **Graduated Live** — first session is forced to 1 lot per market "
                        f"and auto-stops after {algo_params['max_trades_today']} trades. "
                        f"Disable in the Migration Wizard once you're comfortable.")

            if deploy_real:
                st.warning("⚠️ **REAL TRADING** — Orders will be placed through Fyers API with real money!")

            trader = LiveTrader(fyers, instruments=selected_instruments, params=algo_params,
                                paper=is_paper, session_suffix=ALGO_STATUS_SUFFIX)
            if 'inst_lots' in algo_params:
                for inst_name, lots_count in algo_params['inst_lots'].items():
                    if inst_name in trader.states:
                        trader.states[inst_name]['lots'] = lots_count
            trader.running = True
            st.session_state['auto_trader'] = trader
            st.session_state['algo_running'] = True
            _sync_legacy_trader_slot()
            st.session_state['algo_mode'] = mode_str
            st.session_state['algo_deploy_time'] = datetime.now().isoformat()
            st.session_state['algo_multi_tf'] = False
            st.session_state['algo_tf_list'] = []

            trader.save_session_state()

            t = threading.Thread(target=run_trader_thread,
                                 args=(trader, 'algo_running', ALGO_STATUS_SUFFIX),
                                 daemon=True)
            t.start()
            sw = threading.Thread(target=status_writer_loop,
                                  args=(trader, 5, ALGO_STATUS_SUFFIX),
                                  daemon=True)
            sw.start()

            config_log = {
                'started_at': datetime.now().isoformat(),
                'strategy_name': strategy_name,
                'strategy_id': algo_strategy_id,
                'instruments': selected_instruments,
                'params': {k: v for k, v in algo_params.items() if k != 'entry_types_enabled'},
                'entry_types': enabled_types,
                'mode': mode_str,
                'was_algo': True,   # auto-restore flips algo_running on refresh
            }
            log_file = os.path.join(LOG_DIR, f"session_config_{date.today()}.json")
            atomic_write_json(log_file, config_log, indent=2)
            # Immutable audit record (critical for REAL deploys, useful for PAPER too)
            _algo_write_audit_record(algo_strategy_id, strategy_name, mode_str,
                                      selected_instruments, algo_params,
                                      gate_stats=gate_stats,
                                      preflight=st.session_state.get('algo_preflight_results'))
            # Clear REAL-deploy ack so next deploy must re-confirm
            # Defer reset to next run to avoid StreamlitAPIException
            st.session_state['reset_algo_real_ack'] = True
            st.rerun()


def _run_algo_quick_backtest(fyers, params, instruments, realistic_mode=True):
    """Run quick 5-day backtest for each selected instrument."""
    results = {}
    progress = st.progress(0, text="Running quick backtest...")
    total = len(instruments)

    # Map index names directly. MCX futures must be resolved dynamically because
    # plain symbols such as MCX:CRUDEOILM are not valid Fyers history symbols.
    inst_to_symbol = {
        'NIFTY': 'NSE:NIFTY50-INDEX',
        'BANKNIFTY': 'NSE:NIFTYBANK-INDEX',
        'SENSEX': 'BSE:SENSEX-INDEX',
    }

    for idx, inst in enumerate(instruments):
        progress.progress(int((idx / total) * 100), text=f"Backtesting {inst}...")
        symbol = inst_to_symbol.get(inst)
        inst_meta = INSTRUMENTS.get(inst, {}) or {}
        if not symbol and inst_meta.get('is_mcx') and inst_meta.get('mcx_base'):
            try:
                from uimp.engine.live_trader import _resolve_mcx_symbol
                symbol = _resolve_mcx_symbol(fyers, inst_meta.get('mcx_base'))
            except Exception:
                symbol = None
            if not symbol:
                results[inst] = {'error': 'Could not resolve MCX futures symbol'}
                continue
        if not symbol:
            symbol = _history_symbol_for_preflight(inst)
        if not symbol:
            results[inst] = {'error': 'Could not resolve broker symbol'}
            continue

        df = fetch_data(fyers, symbol, days_back=5, interval="5")
        if df is None or len(df) < 60:
            results[inst] = {'error': 'Not enough data'}
            continue

        profile_key = get_profile_key(symbol)
        trades, equity, bt_data, _learn_info = run_backtest(
            df, inst_name=profile_key, capital=params['capital'], risk_pct=params['risk_pct'],
            sl_atr_mult=params['sl_atr_mult'], tp1_mult=params['tp1_mult'],
            tp2_mult=params['tp2_mult'], max_mult=params.get('max_mult', 3.0),
            min_confluence=params['min_confluence'], max_daily_losses=params['max_daily_losses'],
            stale_bars=params['stale_bars'], bias_lock_bars=params.get('bias_lock_bars', 10),
            trail_atr_mult=params.get('trail_atr_mult', 2.0),
            min_score=params['min_score'], min_conf_tl=params.get('min_conf_tl', 4),
            min_adx=params.get('min_adx', 20),
            trama_filter=params.get('trama_filter', False),
            rsi_guard=params.get('rsi_guard', False),
            realistic_mode=realistic_mode,
            oi_enabled=params.get('oi_enabled', False),
            high_precision_mode=params.get('high_precision_mode', True),
            precision_entry_types=params.get('precision_entry_types', ['TL BREAK', 'MOM ENTRY', 'VWAP REVERT', 'ZONE PULL']),
            precision_regimes=params.get('precision_regimes', ['TRENDING', 'BREAKOUT']),
            precision_convictions=params.get('precision_convictions', ['HIGH', 'EXTREME']),
            precision_start_hhmm=params.get('precision_start_hhmm', 930),
            precision_end_hhmm=params.get('precision_end_hhmm', 1520),
            precision_mcx_start_hhmm=params.get('precision_mcx_start_hhmm', 900),
            precision_mcx_end_hhmm=params.get('precision_mcx_end_hhmm', 2300),
            precision_min_score=params.get('precision_min_score', 45),
            precision_min_conf=params.get('precision_min_conf', 5),
            precision_oi_proxy_enabled=params.get('backtest_oi_proxy_enabled', False),
            apex_zone_pull_min_confidence=params.get('apex_zone_pull_min_confidence', 72),
            apex_min_confidence=params.get('apex_min_confidence', 68),
            apex_regime_thresholds=params.get('apex_regime_thresholds', DEFAULT_PARAMS.get('apex_regime_thresholds')),
            apex_vwap_reversion_enabled=params.get('apex_vwap_reversion_enabled', True),
            apex_vwap_deviation_pct=params.get('apex_vwap_deviation_pct', 0.5),
            apex_avwap_enabled=params.get('apex_avwap_enabled', True),
            apex_volume_profile_enabled=params.get('apex_volume_profile_enabled', True),
            apex_premium_target_t1_pct=params.get('apex_premium_target_t1_pct', 5.0),
            apex_premium_target_t2_pct=params.get('apex_premium_target_t2_pct', 10.0),
            apex_premium_target_t3_pct=params.get('apex_premium_target_t3_pct', 25.0),
        )
        results[inst] = {
            'trades': trades, 'equity': equity, 'data': bt_data,
            'capital': params['capital'],
        }

    progress.progress(100, text="Done!")
    progress.empty()
    st.session_state['algo_qbt_results'] = results


def _render_algo_qbt_results(results):
    """Render quick backtest results as a compact summary."""
    st.markdown("#### Quick Backtest Results (Last 5 Days)")

    total_trades = 0
    total_wins = 0
    total_losses = 0
    total_pnl = 0
    total_capital = 0
    inst_rows = []

    for inst, r in results.items():
        if 'error' in r:
            inst_rows.append({'Instrument': inst, 'Trades': 0, 'Wins': 0, 'Losses': 0,
                             'Win Rate': '—', 'Net P&L': '—', 'Return': '—', 'Note': r['error']})
            continue

        trades = r['trades']
        equity = np.array(r['equity'])
        cap = r['capital']
        tdf = pd.DataFrame(trades) if trades else pd.DataFrame()
        n_trades = len(tdf)
        n_wins = int((tdf['result'] == 'WIN').sum()) if n_trades > 0 else 0
        n_losses = int((tdf['result'] == 'LOSS').sum()) if n_trades > 0 else 0
        wr = f"{n_wins / n_trades * 100:.0f}%" if n_trades > 0 else "—"
        pnl = equity[-1] - cap if len(equity) > 0 else 0
        ret = f"{(equity[-1] / cap - 1) * 100:+.2f}%" if len(equity) > 0 else "—"

        total_trades += n_trades
        total_wins += n_wins
        total_losses += n_losses
        total_pnl += pnl
        total_capital += cap

        inst_rows.append({
            'Instrument': inst, 'Trades': n_trades, 'Wins': n_wins, 'Losses': n_losses,
            'Win Rate': wr, 'Net P&L': f"₹{pnl:+,.0f}", 'Return': ret, 'Note': '',
        })

    # Check if realistic mode was used (realism_cost field present in trades)
    total_realism_cost = 0
    has_realism = False
    for inst, r in results.items():
        if 'error' not in r and r.get('trades'):
            tdf_rc = pd.DataFrame(r['trades'])
            if 'realism_cost' in tdf_rc.columns:
                has_realism = True
                total_realism_cost += tdf_rc['realism_cost'].sum()

    # Summary metrics
    overall_wr = f"{total_wins / total_trades * 100:.0f}%" if total_trades > 0 else "—"
    if has_realism:
        m1, m2, m3, m4, m5 = st.columns(5)
    else:
        m1, m2, m3, m4 = st.columns(4)
    m1.metric("Total Trades", total_trades)
    m2.metric("Win Rate", overall_wr)
    m3.metric("Net P&L", f"₹{total_pnl:+,.0f}")
    m4.metric("Avg Return", f"{(total_pnl / total_capital * 100):+.2f}%" if total_capital > 0 else "—")
    if has_realism:
        m5.metric("Realism Costs", f"₹{total_realism_cost:,.0f}",
                  help="Simulated slippage + spread + theta decay")

    # Realism notice
    if has_realism and total_trades > 0:
        st.caption(f"📉 Realistic mode: ₹{total_realism_cost:,.0f} in simulated costs "
                   f"(slippage 0.15% + spread 0.10% + theta 0.03%/bar). "
                   f"Avg ₹{total_realism_cost/total_trades:,.0f}/trade.")

    # Per-instrument table
    if inst_rows:
        df_display = pd.DataFrame(inst_rows)
        st.dataframe(df_display, width='stretch', hide_index=True, height=200)

    # Verdict
    if total_trades > 0:
        pnl_color = "#22c55e" if total_pnl >= 0 else "#ef4444"
        verdict = "Profitable" if total_pnl > 0 else ("Breakeven" if total_pnl == 0 else "Unprofitable")
        st.markdown(f"""
        <div style="padding: 10px 16px; border-radius: 8px; border-left: 4px solid {pnl_color};
             background: {'rgba(34,197,94,0.06)' if total_pnl >= 0 else 'rgba(239,68,68,0.06)'};">
            <b style="color:{pnl_color};">Verdict: {verdict}</b> — {total_trades} trades,
            {total_wins}W/{total_losses}L, ₹{total_pnl:+,.0f} over 5 days.
            {'Consider deploying.' if total_pnl > 0 else 'Review strategy parameters before deploying.'}
        </div>
        """, unsafe_allow_html=True)
    st.markdown("")


def _render_algo_monitor():
    """Redesigned live monitoring view — dashboard cards, visual feed, quick actions."""
    algo_mode = st.session_state.get('algo_mode', 'PAPER')
    strategy_name = st.session_state.get('algo_strategy_name', 'Strategy')
    deploy_time = st.session_state.get('algo_deploy_time', '')
    is_multi_tf = st.session_state.get('algo_multi_tf', False)
    tf_list = st.session_state.get('algo_tf_list', [])
    params = get_algo_params()
    instruments = st.session_state.get('algo_instruments', [])
    is_paused = st.session_state.get('algo_paused', False)

    # ── Always-visible Kill Switch + heartbeat banner ───────────────
    # Pull last heartbeat from latest status file (status_writer_loop updates this)
    try:
        _hb_status = _algo_primary_status() or {}
        last_update = _hb_status.get('last_update') or _hb_status.get('timestamp')
        if last_update:
            st.session_state['algo_last_heartbeat'] = last_update
    except Exception:
        pass
    _algo_render_kill_switch()

    # ── "What is the algo doing right now?" — plain-language strip ────
    try:
        _activity_status = _algo_primary_status()
        _render_algo_activity_strip(_activity_status, params)
        # When zero trades have fired, surface the rejection counters so the
        # user can see whether it's the time-of-day filter, multi-bar gate,
        # indicators warming up, or something else stopping entries.
        _render_algo_block_diagnostics(_activity_status, params)
    except Exception:
        pass

    # ── Enhanced Quick Metrics Row (Auto Trade) ──
    try:
        _metrics_status = _algo_primary_status() or {}
        _metrics_instruments = _metrics_status.get('instruments', {}) or {}
        if _metrics_instruments:
            _at_total_pnl = sum(float(d.get('daily_pnl', 0) or 0) for d in _metrics_instruments.values())
            _at_total_trades = sum(int(d.get('trades_today', 0) or 0) for d in _metrics_instruments.values())
            _at_total_wins = sum(int(d.get('daily_wins', 0) or 0) for d in _metrics_instruments.values())
            _at_total_losses = sum(int(d.get('daily_losses', 0) or 0) for d in _metrics_instruments.values())
            _at_wr = (_at_total_wins / max(1, _at_total_trades)) * 100

            _am1, _am2, _am3, _am4, _am5 = st.columns(5)
            with _am1:
                st.metric("💰 Day P&L", f"₹{_at_total_pnl:+,.0f}")
            with _am2:
                st.metric("📊 Trades", f"{_at_total_trades}")
            with _am3:
                st.metric("✅ Wins", f"{_at_total_wins}")
            with _am4:
                st.metric("❌ Losses", f"{_at_total_losses}")
            with _am5:
                st.metric("🎯 Win Rate", f"{_at_wr:.0f}%")

            st.markdown("---")
    except Exception:
        pass

    # ── 3-Loss Auto-Revert Banner (REAL mode only) ────────────────────
    # If running live and the day's losses cross the configured threshold,
    # surface a prominent one-click "Switch to Paper" path.
    if algo_mode == 'REAL':
        try:
            _hb = _algo_primary_status() or {}
            _inst_map = _hb.get('instruments', {}) or {}
            today_losses = sum(int(d.get('daily_losses', 0)) for d in _inst_map.values())
            today_wins = sum(int(d.get('daily_wins', 0)) for d in _inst_map.values())
            today_consec_max = max((int(d.get('consec_losses', 0)) for d in _inst_map.values()),
                                     default=0)
            limit = int(params.get('max_consecutive_losses', 3))
            if today_consec_max >= limit:
                st.markdown(
                    f'<div style="margin:8px 0;padding:14px 18px;border-radius:12px;'
                    f'background:#ef444415;border:2px solid #ef4444aa;">'
                    f'<div style="font-size:15px;font-weight:800;color:#ef4444;margin-bottom:6px;">'
                    f'⚠️ {today_consec_max} consecutive losses today (limit {limit})</div>'
                    f'<div style="font-size:12px;color:#ddd;">'
                    f'Strong recommendation: switch to <b>Paper</b> mode for the rest of the day. '
                    f'Your strategy may not match current market conditions. '
                    f'Today so far: {today_wins}W / {today_losses}L.'
                    f'</div></div>',
                    unsafe_allow_html=True)
                rev_col1, rev_col2 = st.columns([1, 4])
                with rev_col1:
                    if st.button("🛡 Switch to Paper", type="primary", width='stretch',
                                  key="algo_revert_to_paper"):
                        # Close all real positions, stop, redeploy in paper
                        try:
                            trader = _algo_trader()
                            if trader:
                                for inst_name in trader.instruments:
                                    try:
                                        if trader.states[inst_name].get('position') is not None:
                                            trader._execute_exit(inst_name, 'MODE_LOCK')
                                    except Exception:
                                        pass
                                trader.running = False
                            # Redeploy as paper with same instruments+params
                            params2 = {**get_algo_params()}
                            insts2 = st.session_state.get('algo_instruments', [])
                            new_trader = LiveTrader(fyers if False else
                                                      st.session_state.get('fyers_client'),
                                                      instruments=insts2, params=params2,
                                                      paper=True, session_suffix=ALGO_STATUS_SUFFIX)
                            if 'inst_lots' in params2:
                                for n, l in params2['inst_lots'].items():
                                    if n in new_trader.states:
                                        new_trader.states[n]['lots'] = l
                            new_trader.running = True
                            st.session_state['auto_trader'] = new_trader
                            st.session_state['algo_mode'] = 'PAPER'
                            st.session_state['algo_deploy_time'] = datetime.now().isoformat()
                            _sync_legacy_trader_slot()
                            t = threading.Thread(target=run_trader_thread,
                                                  args=(new_trader, 'algo_running', ALGO_STATUS_SUFFIX),
                                                  daemon=True); t.start()
                            sw = threading.Thread(target=status_writer_loop,
                                                   args=(new_trader, 5, ALGO_STATUS_SUFFIX),
                                                   daemon=True); sw.start()
                            st.success("Switched to Paper mode. Positions closed, new paper session started.")
                            time.sleep(0.6); st.rerun()
                        except Exception as e:
                            st.error(f"Could not auto-revert: {e}")
                with rev_col2:
                    st.caption("This will close any open live positions and start a paper session with the same strategy.")
        except Exception:
            pass

    # ── Header Bar ────────────────────────────────────────────────────
    mode_colors = {'PAPER': '#f59e0b', 'REAL': '#ef4444', 'MULTI-TF PAPER': '#7c3aed'}
    mode_color = mode_colors.get(algo_mode, '#f59e0b')
    dot_class = "paper" if 'PAPER' in algo_mode else "running"
    elapsed = ""
    if deploy_time:
        try:
            dt = datetime.fromisoformat(deploy_time)
            mins = int((datetime.now() - dt).total_seconds() / 60)
            elapsed = f"{mins // 60}h {mins % 60}m" if mins >= 60 else f"{mins}m"
        except:
            elapsed = ""

    st.markdown(f"""
    <div style="display:flex; align-items:center; gap:12px; margin-bottom:4px;
         background:linear-gradient(135deg, #0f3460 0%, #16213e 100%);
         border-radius:12px; padding:14px 20px; border:1px solid #1e3a5f;">
        <span class="live-dot {dot_class}"></span>
        <span style="font-size:22px; font-weight:700; color:#e0e0e0;">{strategy_name}</span>
        <span style="padding:4px 14px; border-radius:16px; font-size:12px; font-weight:600;
              background:{mode_color}22; color:{mode_color}; border:1px solid {mode_color}44;">
            {algo_mode} {'⏸ PAUSED' if is_paused else 'ACTIVE'}
        </span>
        {'<span style="padding:3px 10px; border-radius:10px; font-size:11px; background:#7c3aed22; color:#a78bfa; border:1px solid #7c3aed44;">' + ", ".join([f"{t}min" for t in tf_list]) + '</span>' if is_multi_tf else ''}
        <span style="font-size:12px; color:#666; margin-left:auto;">
            {elapsed} elapsed · Started {deploy_time[:16].replace('T',' ') if deploy_time else '—'}
        </span>
    </div>
    """, unsafe_allow_html=True)

    # ── Open Position Ticker ──────────────────────────────────────────
    _ticker_status = _algo_primary_status()
    if _ticker_status:
        _ticker_instruments = _ticker_status.get('instruments', {})
        open_positions = [(name, d['position']) for name, d in _ticker_instruments.items() if d.get('position')]
        if open_positions:
            ticker_html = '<div style="display:flex; gap:8px; margin:8px 0; flex-wrap:wrap;">'
            for inst_name, pos in open_positions:
                dir_str = pos.get('dir_str', 'LONG')
                is_long = dir_str == 'LONG'
                color = "#22c55e" if is_long else "#ef4444"
                unreal = pos.get('unrealized_pnl', 0)
                u_color = "#22c55e" if unreal >= 0 else "#ef4444"
                entry_t = ''
                try:
                    from datetime import datetime as _dt
                    et = pos.get('entry_time', '')
                    if et:
                        entry_t = _dt.fromisoformat(et).strftime('%I:%M %p') if isinstance(et, str) else ''
                except:
                    pass
                lots = pos.get('lots', 1)
                bars = pos.get('bars_held', 0)
                max_b = pos.get('max_bars', 12)
                ticker_html += f"""
            <div style="padding:6px 12px; border-radius:8px; background:{color}11; border:1px solid {color}44; font-size:12px;">
                <b style="color:{color};">{inst_name} {dir_str}</b>
                <span style="color:{u_color}; font-weight:600; margin-left:6px;">₹{unreal:+,.0f}</span>
                <span style="color:#888; margin-left:6px;">{entry_t} · {lots}L · {bars}/{max_b}b</span>
            </div>"""
            ticker_html += '</div>'
            st.markdown(ticker_html, unsafe_allow_html=True)

    # ── Quick Action Buttons ──────────────────────────────────────────
    act1, act2, act3, act4 = st.columns(4)
    with act1:
        if is_paused:
            if st.button("▶ Resume", width='stretch', type="primary", key="algo_resume"):
                trader = _algo_trader()
                if trader:
                    trader.running = True
                if is_multi_tf:
                    for t in st.session_state.get('algo_tf_traders', {}).values():
                        t.running = True
                st.session_state['algo_paused'] = False
                st.rerun()
        else:
            if st.button("⏸ Pause", width='stretch', type="secondary", key="algo_pause"):
                trader = _algo_trader()
                if trader:
                    trader.running = False
                if is_multi_tf:
                    for t in st.session_state.get('algo_tf_traders', {}).values():
                        t.running = False
                st.session_state['algo_paused'] = True
                st.rerun()
    with act2:
        if st.button("⏹ Stop Algo", width='stretch', type="secondary", key="algo_stop"):
            trader = _algo_trader()
            if trader:
                trader.running = False
            if is_multi_tf:
                for t in st.session_state.get('algo_tf_traders', {}).values():
                    t.running = False
            st.session_state['auto_trader'] = None
            st.session_state['algo_running'] = False
            _sync_legacy_trader_slot()
            st.session_state['algo_multi_tf'] = False
            st.session_state['algo_paused'] = False
            LiveTrader.clear_session_state(suffix=ALGO_STATUS_SUFFIX)
            # Clean up multi-TF status files
            for tf_res in tf_list:
                LiveTrader.clear_session_state(suffix=f"_algo_{tf_res}min")
                sf = os.path.join(LOG_DIR, f"live_status_algo_{tf_res}min.json")
                if os.path.exists(sf):
                    try:
                        os.remove(sf)
                    except:
                        pass
            save_session_snapshot()
            generate_eod_report()
            st.rerun()
    with act3:
        if st.button("🚨 Exit All Positions", width='stretch', type="secondary", key="algo_exitall"):
            trader = _algo_trader()
            if trader:
                for inst_name in trader.instruments:
                    if trader.states[inst_name].get('position') is not None:
                        trader._execute_exit(inst_name, 'MANUAL_STOP')
            if is_multi_tf:
                for t in st.session_state.get('algo_tf_traders', {}).values():
                    for inst_name in t.instruments:
                        if t.states[inst_name].get('position') is not None:
                            t._execute_exit(inst_name, 'MANUAL_STOP')
            st.success("Exit orders sent for all open positions.")
    with act4:
        with st.expander("📋 Config", expanded=False):
            entry_types = params.get('entry_types_enabled', ALL_ENTRY_TYPES)
            st.caption(f"**Types:** {', '.join(entry_types)}")
            st.caption(f"**Instruments:** {', '.join(instruments)}")
            st.caption(f"Conf≥{params.get('min_confluence',5)} · Score≥{params.get('min_score',25)} · ADX≥{params.get('min_adx',20)}")
            st.caption(f"SL={params.get('sl_atr_mult',1.5):.1f}×ATR · Max {params.get('max_daily_losses',3)} losses/day")
            st.caption(f"₹{params.get('capital',100000):,} · {params.get('risk_pct',1.0)}% risk · {params.get('lots',1)} lots")

    # ── Route to multi-TF or single-TF monitor ───────────────────────
    if is_multi_tf:
        _render_multi_tf_monitor(tf_list)
    else:
        _render_single_tf_monitor()


def _extract_tf_metrics(status, trades_df=None):
    """Extract aggregated metrics from a status dict."""
    if not status:
        return {'pnl': 0, 'gross': 0, 'charges': 0, 'trades': 0, 'wins': 0,
                'losses': 0, 'active': 0, 'wr': 0, 'max_dd': 0}
    instruments = _sync_instruments_with_trades(status.get('instruments', {}), trades_df) if trades_df is not None else status.get('instruments', {})
    pnl = sum(d.get('daily_pnl', 0) for d in instruments.values())
    gross = sum(d.get('daily_gross_pnl', 0) for d in instruments.values())
    charges = sum(d.get('daily_charges', 0) for d in instruments.values())
    trades = sum(d.get('trades_today', 0) for d in instruments.values())
    wins = sum(d.get('daily_wins', 0) for d in instruments.values())
    losses = sum(d.get('daily_losses', 0) for d in instruments.values())
    active = sum(1 for d in instruments.values() if d.get('position'))
    wr = (wins / trades * 100) if trades > 0 else 0
    capital = get_algo_params().get('capital', 100000)
    max_dd = (pnl / capital * 100) if pnl < 0 else 0
    return {'pnl': pnl, 'gross': gross, 'charges': charges, 'trades': trades,
            'wins': wins, 'losses': losses, 'active': active, 'wr': wr, 'max_dd': max_dd}


def _render_dashboard_cards(metrics, prefix="", unrealized=0):
    """Render the 7 dashboard metric cards with color coding."""
    pnl = metrics['pnl']
    pnl_color = '#4CAF50' if pnl >= 0 else '#F44336'
    dd_color = '#F44336' if metrics['max_dd'] < -2 else ('#FFC107' if metrics['max_dd'] < -1 else '#4CAF50')

    # Health score: simple composite
    health = 100
    if metrics['trades'] > 0:
        if metrics['wr'] < 40:
            health -= 30
        if metrics['max_dd'] < -3:
            health -= 40
        elif metrics['max_dd'] < -1:
            health -= 15
        if metrics['losses'] >= 3:
            health -= 20
    health = max(0, min(100, health))
    h_color = '#4CAF50' if health >= 70 else ('#FFC107' if health >= 40 else '#F44336')
    h_label = 'Healthy' if health >= 70 else ('Warning' if health >= 40 else 'Critical')

    u_color = '#4CAF50' if unrealized >= 0 else '#F44336'
    st.markdown(f"""
    <div style="display:grid; grid-template-columns:repeat(7,1fr); gap:10px; margin:12px 0;">
        <div class="m-card">
            <div class="label">NET P&L</div>
            <div class="val" style="color:{pnl_color};">₹{pnl:+,.0f}</div>
            <div class="sub">Gross ₹{metrics['gross']:+,.0f}</div>
        </div>
        <div class="m-card">
            <div class="label">UNREALIZED</div>
            <div class="val" style="color:{u_color};">₹{unrealized:+,.0f}</div>
            <div class="sub">Open MTM</div>
        </div>
        <div class="m-card">
            <div class="label">TRADES</div>
            <div class="val white">{metrics['trades']}</div>
            <div class="sub">{metrics['wins']}W / {metrics['losses']}L</div>
        </div>
        <div class="m-card">
            <div class="label">WIN RATE</div>
            <div class="val" style="color:{'#4CAF50' if metrics['wr']>=50 else '#FFC107' if metrics['wr']>=35 else '#F44336'};">{metrics['wr']:.0f}%</div>
            <div class="sub">Target: 50%+</div>
        </div>
        <div class="m-card">
            <div class="label">DRAWDOWN</div>
            <div class="val" style="color:{dd_color};">{metrics['max_dd']:.1f}%</div>
            <div class="sub">CB at -5%</div>
        </div>
        <div class="m-card">
            <div class="label">POSITIONS</div>
            <div class="val blue">{metrics['active']}</div>
            <div class="sub">of {len(st.session_state.get('algo_instruments',[]))}</div>
        </div>
        <div class="m-card">
            <div class="label">HEALTH</div>
            <div class="val" style="color:{h_color};">{h_label}</div>
            <div class="sub">{health}/100</div>
        </div>
    </div>
    """, unsafe_allow_html=True)


def _render_visual_feed(feed_entries, max_items=30):
    """Render color-coded scrolling trade feed with icons."""
    if not feed_entries:
        st.info("Feed log appears as signals are detected and trades execute.")
        return

    event_config = {
        'SCAN':   {'icon': '•', 'color': '#38bdf8', 'bg': 'rgba(56,189,248,0.08)'},
        'SIGNAL': {'icon': '🔍', 'color': '#6366f1', 'bg': 'rgba(99,102,241,0.08)'},
        'BLOCKED': {'icon': '×', 'color': '#f59e0b', 'bg': 'rgba(245,158,11,0.08)'},
        'ENTRY':  {'icon': '✅', 'color': '#22c55e', 'bg': 'rgba(34,197,94,0.08)'},
        'EXIT':   {'icon': '🔴', 'color': '#ef4444', 'bg': 'rgba(239,68,68,0.08)'},
        'SL_PLACED': {'icon': 'S', 'color': '#f97316', 'bg': 'rgba(249,115,22,0.08)'},
        'TP_PLACED': {'icon': 'T', 'color': '#eab308', 'bg': 'rgba(234,179,8,0.08)'},
        'TP1_HIT': {'icon': '🎯', 'color': '#eab308', 'bg': 'rgba(234,179,8,0.08)'},
        'TP2_HIT': {'icon': '🏆', 'color': '#eab308', 'bg': 'rgba(234,179,8,0.08)'},
        'TRAIL_SL': {'icon': '📏', 'color': '#f97316', 'bg': 'rgba(249,115,22,0.08)'},
        'STAGED_SL': {'icon': 'S', 'color': '#f97316', 'bg': 'rgba(249,115,22,0.08)'},
        'OI': {'icon': 'O', 'color': '#06b6d4', 'bg': 'rgba(6,182,212,0.08)'},
        'OI_WALL': {'icon': 'O', 'color': '#06b6d4', 'bg': 'rgba(6,182,212,0.08)'},
        'REGIME': {'icon': 'R', 'color': '#a78bfa', 'bg': 'rgba(167,139,250,0.08)'},
        'GREEKS': {'icon': 'G', 'color': '#14b8a6', 'bg': 'rgba(20,184,166,0.08)'},
        'STRATEGY': {'icon': 'S', 'color': '#8b5cf6', 'bg': 'rgba(139,92,246,0.08)'},
        'LEARNING': {'icon': 'L', 'color': '#84cc16', 'bg': 'rgba(132,204,22,0.08)'},
        'LEARNING_BLOCK': {'icon': 'L', 'color': '#f59e0b', 'bg': 'rgba(245,158,11,0.08)'},
        'LEARNING_OK': {'icon': 'L', 'color': '#22c55e', 'bg': 'rgba(34,197,94,0.08)'},
        'RULE_CHANGE': {'icon': 'R', 'color': '#84cc16', 'bg': 'rgba(132,204,22,0.08)'},
        'MISTAKE': {'icon': 'M', 'color': '#f97316', 'bg': 'rgba(249,115,22,0.08)'},
        'CHARGES': {'icon': '₹', 'color': '#94a3b8', 'bg': 'rgba(148,163,184,0.08)'},
        'CANDIDATE': {'icon': 'C', 'color': '#38bdf8', 'bg': 'rgba(56,189,248,0.08)'},
        'CIRCUIT_BREAKER': {'icon': '!', 'color': '#dc2626', 'bg': 'rgba(220,38,38,0.10)'},
        'AGENT': {'icon': 'A', 'color': '#60a5fa', 'bg': 'rgba(96,165,250,0.08)'},
        'RISK': {'icon': 'R', 'color': '#f97316', 'bg': 'rgba(249,115,22,0.08)'},
        'WS_MARKET': {'icon': 'M', 'color': '#22d3ee', 'bg': 'rgba(34,211,238,0.08)'},
        'WS_ORDER': {'icon': 'O', 'color': '#60a5fa', 'bg': 'rgba(96,165,250,0.08)'},
        'WS_TRADE': {'icon': 'T', 'color': '#22c55e', 'bg': 'rgba(34,197,94,0.08)'},
        'WS_POSITION': {'icon': 'P', 'color': '#a78bfa', 'bg': 'rgba(167,139,250,0.08)'},
        'ERROR':  {'icon': '⚠️', 'color': '#dc2626', 'bg': 'rgba(220,38,38,0.08)'},
        'INFO':   {'icon': 'ℹ️', 'color': '#64748b', 'bg': 'rgba(100,116,139,0.06)'},
    }

    feed_html = '<div style="max-height:400px; overflow-y:auto; border-radius:10px; border:1px solid #1e3a5f; padding:8px;">'
    for entry in reversed(feed_entries[-max_items:]):
        ts = entry.get('timestamp', '')
        inst = entry.get('instrument', '')
        event = entry.get('event', '')
        msg = entry.get('message', '')
        cfg = event_config.get(event, event_config['INFO'])
        feed_html += f"""
        <div style="display:flex; align-items:center; gap:8px; padding:6px 10px; margin:2px 0;
             border-radius:6px; background:{cfg['bg']}; border-left:3px solid {cfg['color']};">
            <span style="font-size:16px;">{cfg['icon']}</span>
            <span style="color:#666; min-width:60px; font-size:12px; font-family:monospace;">{ts[-8:]}</span>
            <span style="color:#90caf9; min-width:50px; font-weight:600; font-size:12px;">{inst}</span>
            <span style="color:{cfg['color']}; min-width:65px; font-weight:600; font-size:12px;">{event}</span>
            <span style="color:#ccc; font-size:12px; flex:1;">{msg}</span>
        </div>
        """
    feed_html += '</div>'
    st.markdown(feed_html, unsafe_allow_html=True)


def _render_agents_panel(status):
    """Render the 3 trading agents status panel."""
    agents_data = status.get('agents', {}) if status else {}
    if not agents_data:
        st.info("Trading agents are initializing — status will appear after first market cycle.")
        return

    ag1, ag2, ag3 = st.columns(3)

    # ── Risk Guardian ─────────────────────────────────────────────────
    with ag1:
        rg = agents_data.get('risk_guardian', {})
        tightened = rg.get('tightened', False)
        rg_color = '#F44336' if tightened else '#4CAF50'
        rg_status = 'TIGHTENED' if tightened else 'NORMAL'
        st.markdown(f"""
        <div style="background:linear-gradient(135deg,#1a1a2e 0%,#16213e 100%);
             border-radius:12px; padding:16px; border:1px solid {rg_color}44;">
            <div style="display:flex; align-items:center; gap:8px; margin-bottom:10px;">
                <span style="font-size:20px;">🛡️</span>
                <span style="font-weight:700; color:#e0e0e0;">Risk Guardian</span>
                <span style="padding:2px 8px; border-radius:8px; font-size:10px;
                      background:{rg_color}22; color:{rg_color}; border:1px solid {rg_color}44;">{rg_status}</span>
            </div>
        </div>
        """, unsafe_allow_html=True)

        # Alerts
        alerts = rg.get('recent_alerts', [])
        if alerts:
            for a in alerts[-5:]:
                lvl_color = '#F44336' if a.get('level') == 'CRITICAL' else '#FFC107'
                st.markdown(f"<div style='font-size:12px; padding:3px 8px; margin:2px 0; border-radius:4px; "
                            f"background:{lvl_color}11; border-left:3px solid {lvl_color}; color:#ccc;'>"
                            f"<b>{a.get('time','')}</b> {a.get('message','')}</div>",
                            unsafe_allow_html=True)
        else:
            st.caption("No alerts — all risk metrics within bounds")

        # Interventions
        interventions = rg.get('interventions', [])
        if interventions:
            with st.expander(f"Interventions ({len(interventions)})"):
                for iv in interventions:
                    st.caption(f"🔧 {iv.get('time','')} — {iv.get('detail','')}")

    # ── Signal Quality Scorer ─────────────────────────────────────────
    with ag2:
        sq = agents_data.get('signal_scorer', {})
        disabled_types = sq.get('disabled_types', [])
        sq_color = '#F44336' if disabled_types else '#4CAF50'
        sq_status = f'{len(disabled_types)} DISABLED' if disabled_types else 'ALL ACTIVE'
        st.markdown(f"""
        <div style="background:linear-gradient(135deg,#1a1a2e 0%,#16213e 100%);
             border-radius:12px; padding:16px; border:1px solid {sq_color}44;">
            <div style="display:flex; align-items:center; gap:8px; margin-bottom:10px;">
                <span style="font-size:20px;">📊</span>
                <span style="font-weight:700; color:#e0e0e0;">Signal Quality</span>
                <span style="padding:2px 8px; border-radius:8px; font-size:10px;
                      background:{sq_color}22; color:{sq_color}; border:1px solid {sq_color}44;">{sq_status}</span>
            </div>
        </div>
        """, unsafe_allow_html=True)

        # Entry type scores
        et_scores = sq.get('entry_types', {})
        if et_scores:
            for et_name, stats in et_scores.items():
                wr = stats.get('wr', 0)
                trades = stats.get('trades', 0)
                disabled = stats.get('disabled', False)
                wr_color = '#F44336' if wr < 30 else ('#FFC107' if wr < 50 else '#4CAF50')
                badge = ' 🚫' if disabled else ''
                st.markdown(f"<div style='font-size:12px; padding:3px 8px; margin:2px 0; border-radius:4px; "
                            f"background:rgba(255,255,255,0.03); color:#ccc;'>"
                            f"<b>{et_name}</b>{badge} — <span style='color:{wr_color}'>{wr:.0f}% WR</span> "
                            f"({trades} trades)</div>", unsafe_allow_html=True)
        else:
            st.caption("No trades recorded yet — scores appear after first exits")

        # Instrument flags
        inst_scores = sq.get('instruments', {})
        flagged = [n for n, s in inst_scores.items() if s.get('flagged')]
        if flagged:
            st.warning(f"Flagged instruments: {', '.join(flagged)}")

    # ── Market Regime Detector ────────────────────────────────────────
    with ag3:
        rd = agents_data.get('regime_detector', {})
        dominant = rd.get('dominant', 'RANGING')
        regime_colors = {'TRENDING': '#4CAF50', 'RANGING': '#FFC107', 'VOLATILE': '#F44336'}
        regime_icons = {'TRENDING': '📈', 'RANGING': '↔️', 'VOLATILE': '⚡'}
        rd_color = regime_colors.get(dominant, '#FFC107')
        rd_icon = regime_icons.get(dominant, '↔️')
        st.markdown(f"""
        <div style="background:linear-gradient(135deg,#1a1a2e 0%,#16213e 100%);
             border-radius:12px; padding:16px; border:1px solid {rd_color}44;">
            <div style="display:flex; align-items:center; gap:8px; margin-bottom:10px;">
                <span style="font-size:20px;">{rd_icon}</span>
                <span style="font-weight:700; color:#e0e0e0;">Market Regime</span>
                <span style="padding:2px 8px; border-radius:8px; font-size:10px;
                      background:{rd_color}22; color:{rd_color}; border:1px solid {rd_color}44;">{dominant}</span>
            </div>
        </div>
        """, unsafe_allow_html=True)

        # Per-instrument regimes
        regimes = rd.get('regimes', {})
        if regimes:
            for inst_name, regime in regimes.items():
                r_color = regime_colors.get(regime, '#FFC107')
                r_icon = regime_icons.get(regime, '↔️')
                st.markdown(f"<div style='font-size:12px; padding:3px 8px; margin:2px 0; border-radius:4px; "
                            f"background:rgba(255,255,255,0.03); color:#ccc;'>"
                            f"{r_icon} <b>{inst_name}</b> — <span style='color:{r_color}'>{regime}</span></div>",
                            unsafe_allow_html=True)
        else:
            st.caption("Regime detection starts after first candle data")

        # Adjustments
        adjustments = rd.get('adjustments', [])
        if adjustments:
            with st.expander(f"Param Adjustments ({len(adjustments)})"):
                for adj in adjustments:
                    st.caption(f"🔧 {adj.get('time','')} — {adj.get('detail','')} "
                               f"(SL={adj.get('sl','')}, Trail={adj.get('trail','')}, Stale={adj.get('stale','')})")


def _render_single_tf_monitor():
    """Single timeframe algo monitor — dashboard cards + sub-tabs."""
    status = load_status(ALGO_STATUS_SUFFIX)
    expected_mode = 'PAPER' if (status or {}).get('paper', True) else 'REAL'
    trades_snapshot = _monitor_trades_df(status, expected_mode=expected_mode) if status else load_today_trades()
    metrics = _extract_tf_metrics(status, trades_snapshot)

    # Dashboard cards
    instruments_data = _sync_instruments_with_trades(status.get('instruments', {}), trades_snapshot) if status else {}
    unrealized = sum(d.get('position', {}).get('unrealized_pnl', 0) for d in instruments_data.values() if d.get('position'))
    _render_dashboard_cards(metrics, unrealized=unrealized)

    # ── Risk Thermometer + Circuit Breaker side-by-side ─────────────
    params = get_algo_params()
    rt_col1, rt_col2 = st.columns([1, 1])
    with rt_col1:
        _render_risk_thermometer(
            daily_pnl=metrics.get('pnl', 0),
            capital=params.get('capital', 100000),
            max_dd_limit_pct=params.get('max_drawdown_pct', 5.0),
            entry_block_pct=params.get('daily_loss_limit_pct', 2.0),
        )
    with rt_col2:
        _render_circuit_breaker_card(metrics, params)

    # ── Legacy Risk Controls Bar (kept for compatibility) ──────────
    capital = params.get('capital', 100000)
    daily_loss_limit = capital * params.get('daily_loss_limit_pct', 2.0) / 100
    current_loss = abs(min(0, metrics['pnl']))
    loss_pct_consumed = min(100, current_loss / daily_loss_limit * 100) if daily_loss_limit > 0 else 0
    loss_bar_color = '#4CAF50' if loss_pct_consumed < 60 else ('#FFC107' if loss_pct_consumed < 85 else '#F44336')

    st.markdown(f"""
<div style="margin:8px 0; padding:10px 16px; border-radius:10px; background:rgba(255,255,255,0.02); border:1px solid rgba(255,255,255,0.06);">
    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
        <span style="font-size:12px; color:#888;">Daily Loss Limit</span>
        <span style="font-size:12px; color:{loss_bar_color};">₹{current_loss:,.0f} / ₹{daily_loss_limit:,.0f} ({loss_pct_consumed:.0f}%)</span>
    </div>
    <div style="height:8px; border-radius:4px; background:rgba(255,255,255,0.06); overflow:hidden;">
        <div style="height:100%; width:{loss_pct_consumed}%; background:{loss_bar_color}; border-radius:4px; transition:width 0.5s;"></div>
    </div>
</div>
""", unsafe_allow_html=True)

    # Drawdown gauge
    max_dd_limit = params.get('max_drawdown_pct', 5.0)
    current_dd = abs(metrics.get('max_dd', 0))
    dd_pct_of_limit = min(100, current_dd / max_dd_limit * 100) if max_dd_limit > 0 else 0
    dd_color = '#4CAF50' if dd_pct_of_limit < 50 else ('#FFC107' if dd_pct_of_limit < 80 else '#F44336')
    dd_tripped = current_dd >= max_dd_limit

    st.markdown(f"""
<div style="margin:4px 0 12px 0; padding:10px 16px; border-radius:10px; background:rgba(255,255,255,0.02); border:1px solid {'#F44336' if dd_tripped else 'rgba(255,255,255,0.06)'};">
    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
        <span style="font-size:12px; color:#888;">Drawdown Circuit Breaker</span>
        <span style="font-size:12px; color:{dd_color};">{current_dd:.2f}% / {max_dd_limit:.1f}% {'🚨 TRIPPED' if dd_tripped else ''}</span>
    </div>
    <div style="height:8px; border-radius:4px; background:rgba(255,255,255,0.06); overflow:hidden;">
        <div style="height:100%; width:{dd_pct_of_limit}%; background:{dd_color}; border-radius:4px;"></div>
    </div>
</div>
""", unsafe_allow_html=True)

    # Consecutive losses
    consec = metrics.get('losses', 0)  # Today's consecutive (simplified)
    max_consec = params.get('max_consecutive_losses', 3)
    consec_color = '#4CAF50' if consec == 0 else ('#FFC107' if consec < max_consec else '#F44336')
    st.markdown(f"""
<div style="display:flex; gap:16px; margin-bottom:12px; padding:8px 16px; border-radius:8px; background:rgba(255,255,255,0.02);">
    <div style="font-size:12px; color:#888;">Consecutive Losses: <b style="color:{consec_color}; font-size:16px;">{consec}</b> / {max_consec}</div>
    <div style="font-size:12px; color:#888;">Win Streak: <b style="color:#4CAF50; font-size:16px;">{metrics.get('wins', 0) if metrics.get('losses',0)==0 else 0}</b></div>
    <div style="font-size:12px; color:#888;">Cooldown: <b style="font-size:14px;">{'Active ⏳' if consec >= max_consec else 'Clear ✓'}</b></div>
</div>
""", unsafe_allow_html=True)

    # Auto-refresh (Quick-Win #4) — polls status every 10s while running
    if not st.session_state.get('algo_paused', False):
        try:
            from streamlit_autorefresh import st_autorefresh
            st_autorefresh(interval=10_000, key="algo_monitor_refresh")
        except ImportError:
            # Fallback: lightweight rerun every 10s using a session timestamp
            now_ts = time.time()
            last_ts = st.session_state.get('_algo_monitor_last_ts', 0)
            if now_ts - last_ts > 10:
                st.session_state['_algo_monitor_last_ts'] = now_ts

    # Sub-tabs
    (tab_pos, tab_trigger, tab_feed, tab_oi_algo, tab_log, tab_exec, tab_agents,
     tab_inst, tab_acc, tab_v10, tab_eod) = st.tabs([
        "📍 Positions", "Triggers", "📡 Live Feed", "📊 OI Analysis", "📊 Trade Log",
        "⚡ Execution Quality", "🤖 Agents", "🏢 Instruments", "🎯 Accuracy",
        "🔬 V10 Scalper", "🌙 EOD Summary",
    ])

    with tab_pos:
        if not status:
            st.info("Waiting for first data cycle...")
        else:
            has_pos = False
            _algo_params = get_algo_params()
            _max_hold_default = int(_algo_params.get('max_hold_bars',
                                     _algo_params.get('stale_bars', 12)))
            for inst_name, inst_data in status.get('instruments', {}).items():
                pos = inst_data.get('position')
                if pos is None:
                    continue
                has_pos = True
                _render_position_card_enhanced(inst_name, pos, max_hold_bars=_max_hold_default)
            if not has_pos:
                market_status = get_market_status()
                active_insts = list(status.get('instruments', {}).keys())
                open_mkts = [n for n in active_insts if market_status.get(n, {}).get('open', False)]
                if open_mkts:
                    st.info(f"No active positions. Scanning {', '.join(open_mkts)}...")
                else:
                    st.warning("All selected markets are closed.")

    with tab_trigger:
        _render_live_trigger_diagnostics(status)

    with tab_feed:
        feed_entries = status.get('feed_log', []) if status else []
        if feed_entries:
            # Instrument + event-type filters + audio cue toggle (Section 8)
            known_events = [
                'SCAN', 'SIGNAL', 'BLOCKED', 'ENTRY', 'SL_PLACED', 'TP_PLACED',
                'EXIT', 'TP1_HIT', 'TP2_HIT', 'TRAIL_SL', 'STAGED_SL',
                'OI', 'OI_WALL', 'REGIME', 'GREEKS', 'STRATEGY',
                'LEARNING', 'LEARNING_BLOCK', 'LEARNING_OK', 'RULE_CHANGE',
                'MISTAKE', 'CHARGES', 'CANDIDATE', 'CIRCUIT_BREAKER', 'ERROR', 'INFO',
                'AGENT', 'RISK', 'FUNDS', 'AUTH',
                'WS_MARKET', 'WS_ORDER', 'WS_TRADE', 'WS_POSITION',
            ]
            seen_events = sorted(set(e.get('event', '') for e in feed_entries if e.get('event')))
            all_events = list(known_events)
            for evt in seen_events:
                if evt not in all_events:
                    all_events.append(evt)
            saved_events = st.session_state.get('algo_feed_events_v2', all_events)
            if not isinstance(saved_events, (list, tuple, set)):
                saved_events = all_events
            default_events = [evt for evt in saved_events if evt in all_events]
            if not default_events:
                default_events = all_events
            if list(saved_events) != default_events:
                st.session_state['algo_feed_events_v2'] = default_events
            feed_instruments = sorted(set(e.get('instrument', '') for e in feed_entries))
            f_col1, f_col2, f_col3 = st.columns([1, 3, 1])
            with f_col1:
                feed_filter = st.selectbox("Instrument", ["ALL"] + feed_instruments,
                                           key="algo_feed_filt")
            with f_col2:
                event_filter = st.multiselect(
                    "Event types", all_events,
                    default=default_events,
                    key="algo_feed_events_v2",
                    help="Toggle event types to show in the feed")
            with f_col3:
                audio_cue = st.checkbox("🔔 Audio cue",
                                          value=st.session_state.get('algo_feed_audio', False),
                                          key="algo_feed_audio",
                                          help="Play a soft tone on new ENTRY/EXIT (browser notification)")
            if feed_filter != "ALL":
                feed_entries = [e for e in feed_entries if e.get('instrument') == feed_filter]
            if event_filter:
                feed_entries = [e for e in feed_entries if e.get('event') in event_filter]

            # Export visible feed as JSONL (Section 8)
            try:
                feed_jsonl = "\n".join(json.dumps(e, default=str) for e in feed_entries)
                st.download_button("⬇ Export visible feed (.jsonl)",
                                     data=feed_jsonl,
                                     file_name=f"feed_{date.today().isoformat()}.jsonl",
                                     mime="application/x-ndjson",
                                     key="algo_feed_export")
            except Exception:
                pass

            # Audio cue: fire when the last ENTRY/EXIT timestamp is newer than the previous render
            if audio_cue and feed_entries:
                latest = feed_entries[-1]
                latest_ts = latest.get('timestamp', '')
                last_seen = st.session_state.get('_algo_feed_last_ts', '')
                if (latest.get('event') in ('ENTRY', 'EXIT', 'TP1_HIT', 'TP2_HIT')
                    and latest_ts and latest_ts != last_seen):
                    st.session_state['_algo_feed_last_ts'] = latest_ts
                    # Tiny inline audio (data URI silent click → browsers gate autoplay,
                    # so this is a best-effort visual flash instead)
                    st.markdown(
                        '<div style="padding:6px 10px;border-radius:6px;background:#22c55e22;'
                        'border-left:3px solid #22c55e;font-size:12px;color:#22c55e;'
                        'margin-bottom:6px;">🔔 New trade event</div>',
                        unsafe_allow_html=True)

        _render_visual_feed(feed_entries)

    with tab_oi_algo:
        if status:
            _render_oi_panel(status)
        else:
            st.info("OI data available after first trading cycle.")

    with tab_log:
        trades_df = trades_snapshot
        if len(trades_df) > 0:
            # Summary metrics row
            pnl_col = 'net_pnl' if 'net_pnl' in trades_df.columns else 'pnl'
            total_pnl = trades_df[pnl_col].sum() if pnl_col in trades_df.columns else 0
            wins = int((trades_df[pnl_col] > 0).sum()) if pnl_col in trades_df.columns else 0
            losses_n = int((trades_df[pnl_col] < 0).sum()) if pnl_col in trades_df.columns else 0
            total_charges = trades_df['charges'].sum() if 'charges' in trades_df.columns else 0

            jm1, jm2, jm3, jm4, jm5 = st.columns(5)
            jm1.metric("Trades", len(trades_df))
            jm2.metric("W/L", f"{wins}/{losses_n}")
            jm3.metric("Net P&L", f"₹{total_pnl:+,.0f}")
            jm4.metric("Charges", f"₹{total_charges:,.0f}")
            jm5.metric("Avg P&L", f"₹{total_pnl/len(trades_df):+,.0f}" if len(trades_df) > 0 else "—")

            # Per entry-type WR cards
            if 'entry_type' in trades_df.columns and pnl_col in trades_df.columns:
                et_types = trades_df['entry_type'].unique()
                if len(et_types) > 0:
                    et_cols = st.columns(min(len(et_types), 5))
                    for idx_et, et in enumerate(et_types):
                        with et_cols[idx_et % 5]:
                            sub = trades_df[trades_df['entry_type'] == et]
                            et_wins = int((sub[pnl_col] > 0).sum())
                            et_wr = et_wins / len(sub) * 100 if len(sub) > 0 else 0
                            et_pnl = sub[pnl_col].sum()
                            wr_color = '#22c55e' if et_wr >= 50 else ('#FFC107' if et_wr >= 35 else '#ef4444')
                            st.markdown(f"""
                            <div style="text-align:center; padding:8px; border-radius:8px; background:rgba(255,255,255,0.02); border:1px solid rgba(255,255,255,0.06);">
                                <div style="font-size:11px; color:#888;">{et}</div>
                                <div style="font-size:20px; font-weight:700; color:{wr_color};">{et_wr:.0f}%</div>
                                <div style="font-size:11px; color:#888;">{len(sub)} trades · ₹{et_pnl:+,.0f}</div>
                            </div>
                            """, unsafe_allow_html=True)

            # Trade cards
            for idx, row in trades_df.iterrows():
                net = row.get(pnl_col, 0)
                is_win = float(net) > 0 if net else False
                card_color = "#22c55e" if is_win else "#ef4444"

                # Format times to 12hr
                entry_t = row.get('entry_time', '—')
                exit_t = row.get('exit_time', '—')
                try:
                    entry_t = pd.to_datetime(entry_t).strftime('%I:%M:%S %p')
                except Exception:
                    pass
                try:
                    exit_t = pd.to_datetime(exit_t).strftime('%I:%M:%S %p')
                except Exception:
                    pass

                gross = row.get('gross_pnl', net)
                charges = row.get('charges', 0)
                lots = row.get('lots', 1)
                qty = row.get('qty', lots * 75)
                capital_deployed = get_capital_used(row)
                capital_pct = get_capital_pct(row)
                reason = row.get('exit_reason', '—')
                bars = row.get('bars_held', row.get('bars', '—'))
                sl_init = row.get('sl_initial', row.get('sl_price', 0))
                sl_final = row.get('sl_final', row.get('current_sl', sl_init))
                sl_trail_str = f"{sl_init:.0f} → {sl_final:.0f}" if sl_init else "—"

                # Mode badge — prefer the row's recorded mode; fall back to session mode
                row_mode = str(row.get('mode', row.get('trading_mode',
                                  st.session_state.get('algo_mode', 'PAPER')))).upper()
                if 'REAL' in row_mode:
                    mb_color, mb_label = '#ef4444', 'LIVE'
                elif 'PAPER' in row_mode:
                    mb_color, mb_label = '#f59e0b', 'PAPER'
                else:
                    mb_color, mb_label = '#888', row_mode[:6] or '—'
                mode_badge = (
                    f'<span style="margin-left:8px;padding:1px 8px;border-radius:8px;'
                    f'font-size:10px;font-weight:700;background:{mb_color}22;'
                    f'color:{mb_color};border:1px solid {mb_color}66;">{mb_label}</span>'
                )

                st.markdown(f"""
                <div style="background:rgba(255,255,255,0.02); border-left:3px solid {card_color};
                     border-radius:8px; padding:12px 16px; margin-bottom:8px;">
                    <div style="display:flex; justify-content:space-between; align-items:center;">
                        <div>
                            <span style="font-weight:700; color:{card_color}; font-size:15px;">
                                #{idx+1} {row.get('instrument','—')} {row.get('direction','—')}
                            </span>
                            <span style="color:#888; font-size:12px; margin-left:8px;">{row.get('entry_type','')}</span>
                            {mode_badge}
                        </div>
                        <span style="font-weight:700; color:{card_color}; font-size:18px;">₹{net:+,.0f}</span>
                    </div>
                    <div style="display:grid; grid-template-columns:repeat(6,1fr); gap:6px; margin-top:10px; font-size:12px; color:#aaa;">
                        <div><span style="color:#666;">Entry</span><br><b>{entry_t}</b></div>
                        <div><span style="color:#666;">Exit</span><br><b>{exit_t}</b></div>
                        <div><span style="color:#666;">Reason</span><br><b style="color:#90caf9;">{reason}</b></div>
                        <div><span style="color:#666;">Lots</span><br><b>{lots} ({qty}qty)</b></div>
                        <div><span style="color:#666;">Capital used</span><br>
                            <b>₹{capital_deployed:,.0f}</b>
                            <span style="color:#888;font-size:11px;"> · {capital_pct:.1f}% of cap</span>
                        </div>
                        <div><span style="color:#666;">Bars</span><br><b>{bars}</b></div>
                    </div>
                    <div style="display:grid; grid-template-columns:repeat(4,1fr); gap:6px; margin-top:6px; font-size:12px; color:#aaa;">
                        <div><span style="color:#666;">Gross</span><br>₹{gross:+,.0f}</div>
                        <div><span style="color:#666;">Charges</span><br>₹{charges:.0f}</div>
                        <div><span style="color:#666;">SL Trail</span><br>{sl_trail_str}</div>
                        <div><span style="color:#666;">Score</span><br>{row.get('score','—')}</div>
                    </div>
                </div>
                """, unsafe_allow_html=True)

            # Equity curve
            if pnl_col in trades_df.columns and PLOTLY_OK:
                import plotly.graph_objects as go
                capital_eq = get_algo_params().get('capital', 100000)
                trades_df['equity'] = capital_eq + trades_df[pnl_col].cumsum()
                peak = trades_df['equity'].cummax()

                fig = go.Figure()
                fig.add_trace(go.Scatter(x=list(range(len(trades_df))), y=trades_df['equity'],
                    mode='lines', name='Equity', line=dict(color='#6366f1', width=2)))
                fig.add_trace(go.Scatter(x=list(range(len(trades_df))), y=peak,
                    mode='lines', name='Peak', line=dict(color='#4CAF50', width=1, dash='dot')))
                fig.add_hline(y=capital_eq, line_dash="dash", line_color="gray", opacity=0.5)
                # Drawdown shading
                fig.add_trace(go.Scatter(x=list(range(len(trades_df))), y=trades_df['equity'],
                    fill='tonexty', fillcolor='rgba(239,68,68,0.1)', line=dict(width=0),
                    showlegend=False, yaxis='y'))
                fig.update_layout(title="Equity Curve", height=250, margin=dict(l=40, r=20, t=40, b=30),
                                  template='plotly_dark', paper_bgcolor='rgba(0,0,0,0)',
                                  plot_bgcolor='rgba(0,0,0,0)')
                st.plotly_chart(fig, use_container_width=True)

            # Cumulative PnL chart
            if PLOTLY_OK and pnl_col in trades_df.columns:
                trades_df['cum_pnl'] = trades_df[pnl_col].cumsum()
                fig_cum = go.Figure()
                fig_cum.add_trace(go.Scatter(
                    x=list(range(1, len(trades_df) + 1)), y=trades_df['cum_pnl'],
                    mode='lines+markers', line=dict(color='#6366f1', width=2),
                    fill='tozeroy', fillcolor='rgba(99,102,241,0.08)'))
                fig_cum.update_layout(title="Cumulative Net PnL", xaxis_title="Trade #",
                                  yaxis_title="PnL (₹)", height=280,
                                  margin=dict(l=40, r=20, t=40, b=30))
                st.plotly_chart(fig_cum, use_container_width=True)

            # Daily P&L bars (if multiple days of data)
            all_trades = load_all_history()
            if len(all_trades) > len(trades_df) and PLOTLY_OK:
                pnl_c = 'net_pnl' if 'net_pnl' in all_trades.columns else 'pnl'
                if pnl_c in all_trades.columns and 'timestamp' in all_trades.columns:
                    all_trades['date'] = pd.to_datetime(all_trades['timestamp'], errors='coerce', format='mixed').dt.date
                    daily = all_trades.dropna(subset=['date']).groupby('date')[pnl_c].sum().reset_index()
                    colors = ['#22c55e' if v >= 0 else '#ef4444' for v in daily[pnl_c]]
                    fig2 = go.Figure(go.Bar(x=daily['date'], y=daily[pnl_c], marker_color=colors))
                    fig2.update_layout(title="Daily P&L History", height=200, margin=dict(l=40, r=20, t=40, b=30),
                                      template='plotly_dark', paper_bgcolor='rgba(0,0,0,0)',
                                      plot_bgcolor='rgba(0,0,0,0)')
                    st.plotly_chart(fig2, use_container_width=True)
        else:
            # No closed trades yet — but there may be open positions. Show them
            # so the user knows the algo *is* trading; rows persist to the log
            # only when positions close.
            active = []
            if status:
                for inst_name, inst_data in (status.get('instruments') or {}).items():
                    pos = inst_data.get('position')
                    if pos:
                        active.append((inst_name, pos))
            if active:
                st.info(f"No closed trades yet today — but {len(active)} position(s) are **currently open**. "
                        f"Rows will appear here when positions close.")
                # Compact summary row per open position
                _cap_session = float(get_algo_params().get('capital', 100000) or 0)
                rows_html = '<div style="display:grid;grid-template-columns:1fr;gap:6px;margin-top:6px;">'
                for inst_name, pos in active:
                    dir_str = pos.get('dir_str', 'LONG')
                    is_long = dir_str == 'LONG'
                    color = '#22c55e' if is_long else '#ef4444'
                    pnl = float(pos.get('unrealized_pnl', 0) or 0)
                    pnl_color = '#22c55e' if pnl >= 0 else '#ef4444'
                    cap_dep_o = get_capital_used(pos)
                    cap_pct_o = get_capital_pct(pos)
                    rows_html += (
                        f'<div style="padding:10px 14px;border-radius:8px;'
                        f'background:rgba(255,255,255,0.02);border-left:3px solid {color};">'
                        f'<div style="display:flex;justify-content:space-between;align-items:center;">'
                        f'<span><b style="color:{color};">{inst_name} {dir_str}</b> '
                        f'<span style="color:#888;font-size:11px;margin-left:8px;">'
                        f'{pos.get("entry_type","")} · {int(pos.get("lots",1) or 1)} lot · '
                        f'Capital Used ₹{cap_dep_o:,.0f} ({cap_pct_o:.1f}%)</span></span>'
                        f'<span style="color:{pnl_color};font-weight:700;">₹{pnl:+,.0f} unrealised</span>'
                        f'</div></div>'
                    )
                rows_html += '</div>'
                st.markdown(rows_html, unsafe_allow_html=True)
            else:
                st.info("Trade log appears after first completed trade. "
                        "If a paper session is running, positions will show here once they close.")

    with tab_agents:
        _render_agents_panel(status)

    with tab_inst:
        if status:
            market_status = get_market_status()
            inst_data_map = _sync_instruments_with_trades(status.get('instruments', {}), trades_snapshot)
            num_cols = min(len(inst_data_map), 4) if inst_data_map else 1
            cols = st.columns(max(num_cols, 1))
            for idx, (inst_name, inst_data) in enumerate(inst_data_map.items()):
                with cols[idx % num_cols]:
                    net_pnl = inst_data.get('daily_pnl', 0)
                    gross_pnl = inst_data.get('daily_gross_pnl', 0)
                    charges = inst_data.get('daily_charges', 0)
                    mkt = market_status.get(inst_name, {})
                    mkt_dot = "🟢" if mkt.get('open') else "🔴"
                    pnl_color = "#22c55e" if net_pnl >= 0 else "#ef4444"
                    st.markdown(f"""
                    <div style="background:rgba(255,255,255,0.03); border-radius:12px; padding:16px;
                         border:1px solid rgba(255,255,255,0.06);">
                        <div style="font-size:18px; font-weight:600;">{mkt_dot} {inst_name}</div>
                        <div style="font-size:12px; color:#888; margin-bottom:8px;">{mkt.get('exchange','')} · {mkt.get('hours','')}</div>
                        <div style="color:{pnl_color}; font-size:24px; font-weight:700;">₹{net_pnl:+,.0f}</div>
                        <div style="font-size:12px; color:#888;">Gross ₹{gross_pnl:+,.0f} · Charges ₹{charges:,.0f}</div>
                        <div style="display:grid; grid-template-columns:1fr 1fr; gap:4px; margin-top:10px; font-size:13px; color:#aaa;">
                            <div>Trades: {inst_data.get('trades_today', 0)}</div>
                            <div>W/L: {inst_data.get('daily_wins',0)}/{inst_data.get('daily_losses',0)}</div>
                            <div>Streak: {inst_data.get('consec_losses', 0)}</div>
                            <div>Candle: {str(inst_data.get('last_candle_time','—'))[-8:]}</div>
                        </div>
                    </div>
                    """, unsafe_allow_html=True)
        else:
            st.info("Waiting for first data cycle...")

    with tab_acc:
        _render_accuracy_report()

    # ── Execution Quality (Section 3) ────────────────────────────────
    with tab_exec:
        _render_execution_quality_tab(status)

    # ── V10 Scalper (Section 5) ──────────────────────────────────────
    with tab_v10:
        _render_v10_monitor_tab()

    # ── EOD Summary (Section 10) ─────────────────────────────────────
    with tab_eod:
        _render_eod_summary_tab(status, params)


def _render_execution_quality_tab(status):
    """Execution Quality panel — slippage gauge, fill scatter, spread table, order timeline."""
    st.markdown("##### Execution Quality")
    st.caption("How well are orders actually being filled vs. expected? "
                "Slippage is invisible until you measure it.")

    trades_df = load_today_trades()
    history_df = load_all_history()

    # Combine to give >0 sample size when today is empty
    src = trades_df if len(trades_df) > 0 else history_df
    if len(src) == 0:
        st.info("No trade data yet — execution metrics appear after the first filled order.")
        return

    # Compute slippage proxy: difference between signal_price (or entry_price) and fill_price
    fill_col = 'fill_price' if 'fill_price' in src.columns else None
    sig_col = 'signal_price' if 'signal_price' in src.columns else (
        'expected_price' if 'expected_price' in src.columns else None)
    entry_col = 'entry_price' if 'entry_price' in src.columns else None

    # Synthesize if columns missing — show what we have, mark as ESTIMATED
    estimated = False
    if not fill_col or not sig_col:
        estimated = True
        # Estimate slippage as a small fraction of entry price (data not captured yet)
        if entry_col and entry_col in src.columns:
            src = src.copy()
            src['_slip_pts'] = src[entry_col].astype(float) * 0.0005  # 5 bps proxy
        else:
            src = src.copy()
            src['_slip_pts'] = 0.0
    else:
        src = src.copy()
        src['_slip_pts'] = (src[fill_col].astype(float) - src[sig_col].astype(float)).abs()

    avg_slip = float(src['_slip_pts'].mean()) if len(src) > 0 else 0
    p95_slip = float(src['_slip_pts'].quantile(0.95)) if len(src) > 0 else 0
    n_orders = len(src)

    # Top metric row: gauge + stats
    g_col, s_col = st.columns([1, 1])
    with g_col:
        # Slippage gauge — values relative to a 5-pt acceptable threshold
        threshold = 5.0
        pct_used = min(100, avg_slip / threshold * 100) if threshold else 0
        gauge_color = ('#22c55e' if pct_used < 50
                        else '#f59e0b' if pct_used < 100 else '#ef4444')
        if estimated:
            gauge_color = '#888'  # muted because synthetic
        st.markdown(
            f'<div style="background:rgba(255,255,255,0.02);border-radius:10px;'
            f'padding:14px 18px;border:1px solid #1e3a5f;">'
            f'<div style="font-size:11px;color:#888;text-transform:uppercase;letter-spacing:0;">'
            f'Avg Slippage {"(est.)" if estimated else ""}</div>'
            f'<div style="font-size:32px;font-weight:800;color:{gauge_color};margin-top:6px;">'
            f'{avg_slip:.2f} pts</div>'
            f'<div style="height:8px;background:rgba(255,255,255,0.06);border-radius:4px;'
            f'margin-top:8px;overflow:hidden;">'
            f'<div style="height:100%;width:{pct_used:.0f}%;background:{gauge_color};'
            f'border-radius:4px;"></div></div>'
            f'<div style="font-size:11px;color:#888;margin-top:6px;">'
            f'p95: {p95_slip:.2f} pts · threshold: {threshold:.1f} pts · '
            f'n={n_orders}</div></div>',
            unsafe_allow_html=True)
        if estimated:
            st.caption("⚠️ Slippage is **estimated** (5 bps proxy). To get real numbers, "
                       "wire `expected_price` / `fill_price` into trade rows from OrderManager.")
    with s_col:
        # Quality summary card
        if estimated:
            quality, q_color = 'ESTIMATED', '#888'
            note = 'Real fills need OrderManager instrumentation.'
        elif avg_slip < threshold * 0.5:
            quality, q_color = 'EXCELLENT', '#22c55e'
            note = 'Fills are tight — broker / liquidity is good.'
        elif avg_slip < threshold:
            quality, q_color = 'ACCEPTABLE', '#f59e0b'
            note = 'Slippage within bounds but watch trends.'
        else:
            quality, q_color = 'POOR', '#ef4444'
            note = 'Significant slippage — consider LIMIT orders or different times.'
        st.markdown(
            f'<div style="background:linear-gradient(135deg,{q_color}11 0%,#16213e 100%);'
            f'border-radius:10px;padding:14px 18px;border:1px solid {q_color}66;height:100%;">'
            f'<div style="font-size:11px;color:#888;text-transform:uppercase;letter-spacing:0;">'
            f'Quality Grade</div>'
            f'<div style="font-size:24px;font-weight:800;color:{q_color};margin-top:6px;">'
            f'{quality}</div>'
            f'<div style="font-size:12px;color:#bbb;margin-top:8px;line-height:1.5;">{note}</div>'
            f'</div>',
            unsafe_allow_html=True)

    # Scatter: expected vs actual fill (only if real data)
    if (not estimated) and PLOTLY_OK and sig_col and fill_col:
        import plotly.graph_objects as go
        fig = go.Figure()
        fig.add_trace(go.Scatter(
            x=src[sig_col].astype(float), y=src[fill_col].astype(float),
            mode='markers', name='Fills',
            marker=dict(size=8, color=src['_slip_pts'], colorscale='RdYlGn_r',
                         showscale=True, colorbar=dict(title='Slip (pts)'))))
        # Diagonal y=x
        lo = float(min(src[sig_col].min(), src[fill_col].min()))
        hi = float(max(src[sig_col].max(), src[fill_col].max()))
        fig.add_trace(go.Scatter(x=[lo, hi], y=[lo, hi], mode='lines',
                                  line=dict(dash='dot', color='#888'),
                                  showlegend=False))
        fig.update_layout(title="Expected vs actual fill",
                           xaxis_title="Expected", yaxis_title="Actual",
                           height=320, template='plotly_dark',
                           paper_bgcolor='rgba(0,0,0,0)', plot_bgcolor='rgba(0,0,0,0)')
        st.plotly_chart(fig, use_container_width=True)

    # Per-instrument summary table
    if 'instrument' in src.columns:
        agg = src.groupby('instrument').agg(
            trades=('_slip_pts', 'size'),
            avg_slip=('_slip_pts', 'mean'),
            p95_slip=('_slip_pts', lambda x: x.quantile(0.95) if len(x) else 0),
        ).reset_index()
        agg['avg_slip'] = agg['avg_slip'].round(2)
        agg['p95_slip'] = agg['p95_slip'].round(2)
        st.markdown("**Per-instrument slippage**")
        st.dataframe(agg, width='stretch', hide_index=True, height=200)

    # Order lifecycle timeline (when status has order events)
    order_events = (status or {}).get('order_events') or []
    if order_events:
        st.markdown("**Order lifecycle (last 30)**")
        # Render as compact stream
        rows_html = ""
        for ev in order_events[-30:]:
            etype = ev.get('type', '—')
            t = ev.get('timestamp', '')[-8:]
            inst = ev.get('instrument', '—')
            detail = ev.get('detail', '')
            type_colors = {'PLACED': '#3b82f6', 'FILLED': '#22c55e',
                            'MODIFIED': '#f59e0b', 'REJECTED': '#ef4444',
                            'CANCELLED': '#888', 'WS_ORDER': '#60a5fa'}
            tc = type_colors.get(etype, '#888')
            rows_html += (
                f'<div style="display:flex;gap:8px;padding:4px 8px;font-size:12px;'
                f'border-left:3px solid {tc};margin:2px 0;background:rgba(255,255,255,0.02);">'
                f'<span style="color:#666;font-family:monospace;">{t}</span>'
                f'<span style="color:#90caf9;min-width:80px;">{inst}</span>'
                f'<span style="color:{tc};font-weight:700;min-width:80px;">{etype}</span>'
                f'<span style="color:#ccc;">{detail}</span>'
                f'</div>'
            )
        st.markdown(
            f'<div style="max-height:240px;overflow-y:auto;border-radius:8px;'
            f'border:1px solid rgba(255,255,255,0.06);padding:6px;">{rows_html}</div>',
            unsafe_allow_html=True)
    else:
        st.caption("Order lifecycle events appear once OrderManager populates `status[\"order_events\"]`.")


def _render_v10_monitor_tab():
    """V10 Scalper monitor — reads ~/uimp_live_logs/v10_live_status.json if present."""
    st.markdown("##### V10 Scalper Monitor")
    v10_path = os.path.join(LOG_DIR, 'v10_live_status.json')
    # Also try legacy home directory location
    alt_path = os.path.expanduser('~/uimp_live_logs/v10_live_status.json')
    path = v10_path if os.path.exists(v10_path) else (alt_path if os.path.exists(alt_path) else None)

    if not path:
        st.info("V10 Scalper status file not found. Start the V10 CLI (`python uimp_v10_live.py --paper`) "
                "to begin writing `v10_live_status.json`.")
        st.caption(f"Looked in: {v10_path} and {alt_path}")
        return

    try:
        with open(path) as f:
            v10 = json.load(f)
    except Exception as e:
        st.error(f"Could not read V10 status: {e}")
        return

    # Header
    mode = v10.get('mode', 'PAPER')
    running = v10.get('running', False)
    last_update = v10.get('last_update') or v10.get('timestamp', '')
    elapsed = '—'
    try:
        if last_update:
            elapsed = f"{int((datetime.now() - datetime.fromisoformat(last_update)).total_seconds())}s ago"
    except Exception:
        pass

    h_color = '#22c55e' if running else '#888'
    st.markdown(
        f'<div style="background:linear-gradient(135deg,{h_color}11 0%,#16213e 100%);'
        f'border-radius:10px;padding:12px 16px;border:1px solid {h_color}55;margin-bottom:10px;">'
        f'<span style="font-weight:800;color:{h_color};">V10 SCALPER</span> '
        f'<span style="font-size:12px;color:#888;">· {mode} · '
        f'{"running" if running else "idle"} · update {elapsed}</span>'
        f'</div>',
        unsafe_allow_html=True)

    # Score + signal gauge
    score = float(v10.get('current_score', 0) or 0)
    sm_col1, sm_col2, sm_col3 = st.columns([1, 1, 1])
    with sm_col1:
        gauge_color = ('#22c55e' if score >= 20 else
                        '#f59e0b' if score >= 10 else '#ef4444')
        st.markdown(
            f'<div style="background:rgba(255,255,255,0.02);border-radius:10px;'
            f'padding:14px 16px;border:1px solid #1e3a5f;">'
            f'<div style="font-size:11px;color:#888;text-transform:uppercase;letter-spacing:0;">'
            f'Current Score</div>'
            f'<div style="font-size:32px;font-weight:800;color:{gauge_color};margin-top:4px;">'
            f'{score:.1f}</div>'
            f'<div style="font-size:11px;color:#666;">Green zone: ≥ 20 · Take-trade threshold</div>'
            f'</div>',
            unsafe_allow_html=True)
    with sm_col2:
        eq = float(v10.get('current_equity', v10.get('equity', 0) or 0))
        starting = float(v10.get('starting_equity', eq) or eq)
        eq_pnl = eq - starting if starting else 0
        eq_color = '#22c55e' if eq_pnl >= 0 else '#ef4444'
        st.markdown(
            f'<div style="background:rgba(255,255,255,0.02);border-radius:10px;'
            f'padding:14px 16px;border:1px solid #1e3a5f;">'
            f'<div style="font-size:11px;color:#888;text-transform:uppercase;letter-spacing:0;">'
            f'Equity</div>'
            f'<div style="font-size:24px;font-weight:800;color:{eq_color};margin-top:4px;">'
            f'₹{eq:,.0f}</div>'
            f'<div style="font-size:11px;color:{eq_color};">{eq_pnl:+,.0f} today</div>'
            f'</div>',
            unsafe_allow_html=True)
    with sm_col3:
        # Session countdown to 15:10 IST
        now = datetime.now()
        force_close = now.replace(hour=15, minute=10, second=0, microsecond=0)
        if now > force_close:
            countdown_txt, cd_color = 'Session ended', '#888'
        else:
            mins = int((force_close - now).total_seconds() / 60)
            countdown_txt = f"{mins // 60}h {mins % 60}m"
            cd_color = '#ef4444' if mins < 10 else ('#f59e0b' if mins < 30 else '#22c55e')
        st.markdown(
            f'<div style="background:rgba(255,255,255,0.02);border-radius:10px;'
            f'padding:14px 16px;border:1px solid #1e3a5f;">'
            f'<div style="font-size:11px;color:#888;text-transform:uppercase;letter-spacing:0;">'
            f'Force-close in</div>'
            f'<div style="font-size:24px;font-weight:800;color:{cd_color};margin-top:4px;">'
            f'{countdown_txt}</div>'
            f'<div style="font-size:11px;color:#666;">@ 15:10 IST</div>'
            f'</div>',
            unsafe_allow_html=True)

    # Trail SL ladder
    trail_levels = v10.get('trail_levels', [[1,0],[3,1],[5,3],[7,5],[10,8],[15,12],[20,17],[30,26]])
    current_lock = float(v10.get('current_locked_pts', 0) or 0)
    ladder_html = '<div style="display:grid;grid-template-columns:repeat(8,1fr);gap:6px;margin-top:8px;">'
    for trig, lock in trail_levels:
        active = current_lock >= lock
        bg = '#22c55e22' if active else 'rgba(255,255,255,0.04)'
        border = '2px solid #22c55e' if active else '1px solid #1e3a5f'
        ladder_html += (
            f'<div style="padding:8px;border-radius:8px;background:{bg};border:{border};'
            f'text-align:center;font-size:11px;">'
            f'<div style="color:#888;">+{trig}</div>'
            f'<div style="color:{"#22c55e" if active else "#aaa"};font-weight:700;'
            f'font-size:14px;">{lock}</div>'
            f'<div style="color:#666;font-size:10px;">lock</div>'
            f'</div>'
        )
    ladder_html += '</div>'
    st.markdown("**Trail SL Ladder** — trigger pts → lock pts")
    st.markdown(ladder_html, unsafe_allow_html=True)
    st.caption(f"Currently locked at +{current_lock:.0f} pts beyond entry.")

    # Equity sparkline if history available
    eq_hist = v10.get('equity_history') or []
    if eq_hist and PLOTLY_OK and len(eq_hist) > 1:
        import plotly.graph_objects as go
        fig = go.Figure()
        fig.add_trace(go.Scatter(y=eq_hist, mode='lines',
                                  line=dict(color='#6366f1', width=2),
                                  fill='tozeroy', fillcolor='rgba(99,102,241,0.08)'))
        fig.update_layout(height=160, margin=dict(l=20, r=20, t=10, b=20),
                           template='plotly_dark', paper_bgcolor='rgba(0,0,0,0)',
                           plot_bgcolor='rgba(0,0,0,0)',
                           xaxis_visible=False, showlegend=False)
        st.plotly_chart(fig, use_container_width=True)

    # Recent trades
    recent = v10.get('recent_trades', [])
    if recent:
        st.markdown("**Recent V10 trades**")
        try:
            st.dataframe(pd.DataFrame(recent).tail(20),
                          width='stretch', hide_index=True, height=200)
        except Exception:
            pass


def _render_eod_summary_tab(status, params):
    """EOD summary auto-card — surfaces today's metrics in a single glance card."""
    st.markdown("##### EOD Summary")
    now = datetime.now()
    market_end = now.replace(hour=15, minute=30, second=0, microsecond=0)
    is_post_close = now > market_end

    trades_df = load_today_trades()
    if len(trades_df) == 0:
        st.info("No trades yet today. The EOD card auto-fills after the first trade closes.")
        return

    pcol = 'net_pnl' if 'net_pnl' in trades_df.columns else 'pnl'
    if pcol not in trades_df.columns:
        st.warning("Trade log missing P&L column.")
        return

    n_trades = len(trades_df)
    wins = int((trades_df[pcol] > 0).sum())
    losses = int((trades_df[pcol] < 0).sum())
    wr = wins / n_trades * 100 if n_trades else 0
    net_pnl = float(trades_df[pcol].sum())
    best = trades_df.loc[trades_df[pcol].idxmax()] if n_trades else None
    worst = trades_df.loc[trades_df[pcol].idxmin()] if n_trades else None
    capital = params.get('capital', 100000)
    ret_pct = net_pnl / capital * 100 if capital else 0

    pnl_color = '#22c55e' if net_pnl >= 0 else '#ef4444'
    status_label = 'CLOSED' if is_post_close else 'IN-PROGRESS'
    status_color = '#22c55e' if is_post_close else '#f59e0b'

    # Big summary card
    st.markdown(
        f'<div style="background:linear-gradient(135deg,{pnl_color}11 0%,#16213e 100%);'
        f'border-radius:14px;padding:18px 22px;border:1px solid {pnl_color}55;margin:8px 0;">'
        f'<div style="display:flex;justify-content:space-between;align-items:center;">'
        f'<div>'
        f'<div style="font-size:11px;color:#888;text-transform:uppercase;letter-spacing:0;">'
        f'Today · {date.today().isoformat()}</div>'
        f'<div style="font-size:36px;font-weight:800;color:{pnl_color};">₹{net_pnl:+,.0f}</div>'
        f'<div style="font-size:13px;color:#aaa;">{ret_pct:+.2f}% on ₹{capital:,} capital</div>'
        f'</div>'
        f'<span style="padding:4px 12px;border-radius:14px;font-size:12px;font-weight:700;'
        f'background:{status_color}22;color:{status_color};border:1px solid {status_color}55;">'
        f'{status_label}</span>'
        f'</div>'
        f'<div style="display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin-top:16px;">'
        f'<div><div style="font-size:11px;color:#888;text-transform:uppercase;letter-spacing:0;">Trades</div>'
        f'<div style="font-size:22px;font-weight:700;color:#e0e0e0;">{n_trades}</div></div>'
        f'<div><div style="font-size:11px;color:#888;text-transform:uppercase;letter-spacing:0;">Win Rate</div>'
        f'<div style="font-size:22px;font-weight:700;color:{"#22c55e" if wr>=50 else "#f59e0b" if wr>=35 else "#ef4444"};">{wr:.0f}%</div>'
        f'<div style="font-size:11px;color:#888;">{wins}W / {losses}L</div></div>'
        f'<div><div style="font-size:11px;color:#888;text-transform:uppercase;letter-spacing:0;">Best trade</div>'
        f'<div style="font-size:18px;font-weight:700;color:#22c55e;">₹{float(best[pcol]):+,.0f}</div>'
        f'<div style="font-size:11px;color:#888;">{best.get("instrument","—")} {best.get("entry_type","")}</div></div>'
        f'<div><div style="font-size:11px;color:#888;text-transform:uppercase;letter-spacing:0;">Worst trade</div>'
        f'<div style="font-size:18px;font-weight:700;color:#ef4444;">₹{float(worst[pcol]):+,.0f}</div>'
        f'<div style="font-size:11px;color:#888;">{worst.get("instrument","—")} {worst.get("entry_type","")}</div></div>'
        f'</div></div>',
        unsafe_allow_html=True)

    # Day-over-day comparison (last 5 days)
    history = load_all_history()
    if len(history) > n_trades and 'timestamp' in history.columns:
        try:
            history = history.copy()
            history['date'] = pd.to_datetime(history['timestamp'], errors='coerce', format='mixed').dt.date
            history = history.dropna(subset=['date'])
            pc = 'net_pnl' if 'net_pnl' in history.columns else 'pnl'
            daily = history.groupby('date')[pc].agg(['sum','count']).reset_index()
            daily = daily.tail(5).sort_values('date', ascending=False)
            st.markdown("**Last 5 sessions**")
            cells = ""
            for _, r in daily.iterrows():
                v = float(r['sum']); n = int(r['count'])
                color = '#22c55e' if v >= 0 else '#ef4444'
                cells += (
                    f'<div style="background:rgba(255,255,255,0.02);border:1px solid #1e3a5f;'
                    f'border-radius:8px;padding:10px 12px;text-align:center;">'
                    f'<div style="font-size:11px;color:#888;">{r["date"]}</div>'
                    f'<div style="font-size:18px;font-weight:700;color:{color};">₹{v:+,.0f}</div>'
                    f'<div style="font-size:10px;color:#666;">{n} trades</div></div>'
                )
            st.markdown(
                f'<div style="display:grid;grid-template-columns:repeat(5,1fr);gap:8px;'
                f'margin-top:6px;">{cells}</div>',
                unsafe_allow_html=True)
        except Exception:
            pass

    # Export EOD as Markdown
    md_lines = [
        f"# UIMP EOD — {date.today().isoformat()}",
        "",
        f"**Net P&L:** ₹{net_pnl:+,.0f} ({ret_pct:+.2f}%)",
        f"**Trades:** {n_trades} · WR {wr:.0f}% ({wins}W / {losses}L)",
        f"**Best:** ₹{float(best[pcol]):+,.0f}  ({best.get('instrument','')})",
        f"**Worst:** ₹{float(worst[pcol]):+,.0f}  ({worst.get('instrument','')})",
        "",
    ]
    st.download_button("⬇ Download EOD report (.md)",
                         data="\n".join(md_lines),
                         file_name=f"eod_{date.today().isoformat()}.md",
                         mime="text/markdown", key="algo_eod_dl")


def _render_aggregate_equity_overlay(tf_list, tf_statuses, tf_metrics):
    """Combined all-TF cumulative PnL curve — the 'portfolio equity' view.

    Merges completed_trades across all active TFs, sorts by exit_time, and
    plots the running cumulative net PnL. Falls back to a single-bar summary
    when per-trade exit_time data is unavailable.
    """
    if not PLOTLY_OK:
        return
    import plotly.graph_objects as go

    # Gather all completed trades tagged with their TF label
    all_trades = []
    for tf_res in tf_list:
        status = tf_statuses.get(tf_res) or {}
        trades = status.get('completed_trades', [])
        for t in trades:
            exit_t = t.get('exit_time') or t.get('entry_time') or ''
            pnl_val = float(t.get('pnl', t.get('net_pnl', 0)) or 0)
            all_trades.append({
                'tf': f"{tf_res}m",
                'exit_time': str(exit_t),
                'pnl': pnl_val,
                'instrument': t.get('instrument', '—'),
            })

    st.markdown("**Aggregate Portfolio Equity Curve** — all TFs combined")

    if not all_trades:
        # Fallback: simple total bar when no trade-level data
        total_pnl = sum(m['pnl'] for m in tf_metrics.values())
        color = '#22c55e' if total_pnl >= 0 else '#ef4444'
        st.markdown(
            f'<div style="padding:12px 18px;border-radius:10px;'
            f'background:rgba(255,255,255,0.02);border:1px solid rgba(255,255,255,0.06);'
            f'font-size:13px;color:#888;">No completed trades yet. '
            f'Aggregate net P&L: <b style="color:{color};">₹{total_pnl:+,.0f}</b></div>',
            unsafe_allow_html=True)
        return

    # Sort by exit_time string (ISO sorts correctly)
    all_trades.sort(key=lambda x: x['exit_time'])

    # Build per-TF traces + combined trace
    fig = go.Figure()
    tf_colors = ['#6366f1', '#22c55e', '#f59e0b', '#ef4444', '#8b5cf6', '#06b6d4']
    combined_pnl = 0.0
    combined_x, combined_y = [], []

    # Per-TF equity
    tf_trade_map = {}
    for t in all_trades:
        tf_trade_map.setdefault(t['tf'], []).append(t)

    for idx, tf_res in enumerate(tf_list):
        label = f"{tf_res}m"
        tf_trades = tf_trade_map.get(label, [])
        if not tf_trades:
            continue
        c_pnl = 0.0
        xs, ys = [], []
        for t in tf_trades:
            c_pnl += t['pnl']
            xs.append(t['exit_time'][-8:] or f"T{len(xs)}")  # time only (HH:MM:SS)
            ys.append(round(c_pnl, 2))
        fig.add_trace(go.Scatter(
            x=xs, y=ys, mode='lines',
            name=label,
            line=dict(color=tf_colors[idx % len(tf_colors)], width=1.5, dash='dot'),
            opacity=0.7,
        ))

    # Combined (sum all TFs chronologically)
    c_pnl = 0.0
    for t in all_trades:
        c_pnl += t['pnl']
        combined_x.append(t['exit_time'][-8:] or f"T{len(combined_x)}")
        combined_y.append(round(c_pnl, 2))

    final_pnl = combined_y[-1] if combined_y else 0
    fill_color = 'rgba(34,197,94,0.08)' if final_pnl >= 0 else 'rgba(239,68,68,0.08)'
    line_color = '#22c55e' if final_pnl >= 0 else '#ef4444'
    fig.add_trace(go.Scatter(
        x=combined_x, y=combined_y,
        mode='lines', name='Combined',
        line=dict(color=line_color, width=2.5),
        fill='tozeroy', fillcolor=fill_color,
    ))

    # Zero line
    if combined_x:
        fig.add_hline(y=0, line_dash='dot', line_color='rgba(255,255,255,0.15)', line_width=1)

    fig.update_layout(
        height=200,
        margin=dict(l=40, r=20, t=10, b=30),
        template='plotly_dark',
        paper_bgcolor='rgba(0,0,0,0)',
        plot_bgcolor='rgba(0,0,0,0)',
        legend=dict(orientation='h', yanchor='bottom', y=1.02, xanchor='left', x=0),
        yaxis_title='Net P&L (₹)',
        xaxis=dict(showgrid=False),
        yaxis=dict(gridcolor='rgba(255,255,255,0.05)'),
    )
    st.plotly_chart(fig, use_container_width=True)
    st.caption(
        f"Combined: ₹{final_pnl:+,.0f} · "
        + " · ".join(f"{t}m: ₹{tf_metrics[t]['pnl']:+,.0f}" for t in tf_list)
    )


def _render_tf_correlogram(tf_list, tf_metrics):

    """Render a signal agreement heatmap across all active timeframes.

    Agreement is derived from the sign of each TF's net PnL:
      +1.0  → both TFs profitable (strong agreement, bullish)
      +0.5  → both TFs negative (both losing — directional agreement, bearish)
       0.0  → one TF is flat (neutral / insufficient data)
      -1.0  → opposing directions (disagreement — treat signals with caution)
    """
    if not PLOTLY_OK or len(tf_list) < 2:
        if len(tf_list) < 2:
            st.caption("📊 Correlogram requires 2+ active timeframes.")
        return

    import plotly.graph_objects as go

    labels = [f"{t}m" for t in tf_list]
    n = len(tf_list)
    matrix = []
    text_matrix = []

    for i, tfi in enumerate(tf_list):
        row_vals = []
        row_text = []
        for j, tfj in enumerate(tf_list):
            if i == j:
                row_vals.append(1.0)
                row_text.append("SELF")
            else:
                pi = tf_metrics[tfi].get('pnl', 0)
                pj = tf_metrics[tfj].get('pnl', 0)
                if pi > 0 and pj > 0:
                    val, label = 1.0, "AGREE ↑"
                elif pi < 0 and pj < 0:
                    val, label = 0.5, "AGREE ↓"
                elif pi == 0 or pj == 0:
                    val, label = 0.0, "NEUTRAL"
                else:
                    val, label = -1.0, "OPPOSE"
                row_vals.append(val)
                row_text.append(label)
        matrix.append(row_vals)
        text_matrix.append(row_text)

    fig = go.Figure(go.Heatmap(
        z=matrix,
        x=labels,
        y=labels,
        colorscale=[
            [0.0, '#ef444466'],    # -1  opposing  red
            [0.5, '#f59e0b66'],    # 0   neutral   amber
            [0.75, '#6366f166'],   # 0.5 both neg  purple
            [1.0, '#22c55e66'],    # 1   agree up  green
        ],
        zmin=-1, zmax=1,
        text=text_matrix,
        texttemplate='%{text}',
        textfont=dict(size=11),
        showscale=True,
        colorbar=dict(
            title=dict(text='Agreement', side='right'),
            tickvals=[-1, 0, 0.5, 1],
            ticktext=['Oppose', 'Neutral', 'Both ↓', 'Both ↑'],
            len=0.8,
        ),
        hovertemplate='%{y} vs %{x}: %{text}<extra></extra>',
    ))
    fig.update_layout(
        title=dict(text='Signal Agreement Correlogram', font=dict(size=13)),
        height=160 + 40 * n,
        margin=dict(l=60, r=80, t=40, b=40),
        template='plotly_dark',
        paper_bgcolor='rgba(0,0,0,0)',
        plot_bgcolor='rgba(0,0,0,0)',
        xaxis=dict(side='bottom'),
    )
    st.markdown("**Signal Agreement Correlogram** — do timeframes agree on direction?")
    st.plotly_chart(fig, use_container_width=True)
    st.caption(
        "🟢 AGREE ↑ = both TFs profitable · 🟣 AGREE ↓ = both losing · "
        "🔴 OPPOSE = opposing directions (reduce size) · ⬜ NEUTRAL = insufficient data"
    )


def _render_multi_tf_monitor(tf_list):
    """Multi-timeframe side-by-side comparison monitor."""
    # Load status for each TF
    tf_statuses = {}
    tf_metrics = {}
    for tf_res in tf_list:
        suffix = f"_algo_{tf_res}min"
        s = load_status(suffix=suffix)
        tf_statuses[tf_res] = s
        tf_metrics[tf_res] = _extract_tf_metrics(s)

    # ── Comparison Header Cards ───────────────────────────────────────
    # Build a comparison row: one card per TF showing key metrics
    card_html = '<div style="display:grid; grid-template-columns:' + ' '.join(['1fr'] * len(tf_list)) + '; gap:12px; margin:12px 0;">'
    best_pnl = max((m['pnl'] for m in tf_metrics.values()), default=0)
    for tf_res in tf_list:
        m = tf_metrics[tf_res]
        pnl_c = '#4CAF50' if m['pnl'] >= 0 else '#F44336'
        is_best = m['pnl'] == best_pnl and m['pnl'] != 0
        border = '2px solid #4CAF50' if is_best else '1px solid #1e3a5f'
        badge = '<span style="position:absolute; top:-8px; right:10px; padding:1px 8px; border-radius:8px; font-size:10px; background:#4CAF50; color:#fff;">BEST</span>' if is_best else ''
        card_html += f"""
        <div style="position:relative; background:linear-gradient(135deg,#16213e 0%,#1a2744 100%);
             border-radius:14px; padding:18px 14px; text-align:center; border:{border};">
            {badge}
            <div style="font-size:16px; font-weight:700; color:#90caf9; margin-bottom:8px;">{tf_res} MIN</div>
            <div style="color:{pnl_c}; font-size:28px; font-weight:700;">₹{m['pnl']:+,.0f}</div>
            <div style="display:grid; grid-template-columns:1fr 1fr; gap:4px; margin-top:10px; font-size:12px; color:#aaa;">
                <div>Trades: {m['trades']}</div>
                <div>WR: {m['wr']:.0f}%</div>
                <div>W/L: {m['wins']}/{m['losses']}</div>
                <div>DD: {m['max_dd']:.1f}%</div>
                <div>Open: {m['active']}</div>
                <div>Charges: ₹{m['charges']:,.0f}</div>
            </div>
        </div>
        """
    card_html += '</div>'
    st.markdown(card_html, unsafe_allow_html=True)

    # ── Risk Controls Bar (aggregate across TFs) ─────────────────────
    agg_pnl = sum(m['pnl'] for m in tf_metrics.values())
    agg_dd = max((abs(m.get('max_dd', 0)) for m in tf_metrics.values()), default=0)
    agg_losses = max((m.get('losses', 0) for m in tf_metrics.values()), default=0)
    agg_wins = max((m.get('wins', 0) for m in tf_metrics.values()), default=0)
    _metrics_agg = {'pnl': agg_pnl, 'max_dd': -agg_dd, 'losses': agg_losses, 'wins': agg_wins}

    params = get_algo_params()
    capital = params.get('capital', 100000)
    daily_loss_limit = capital * params.get('daily_loss_limit_pct', 2.0) / 100
    current_loss = abs(min(0, _metrics_agg['pnl']))
    loss_pct_consumed = min(100, current_loss / daily_loss_limit * 100) if daily_loss_limit > 0 else 0
    loss_bar_color = '#4CAF50' if loss_pct_consumed < 60 else ('#FFC107' if loss_pct_consumed < 85 else '#F44336')

    st.markdown(f"""
<div style="margin:8px 0; padding:10px 16px; border-radius:10px; background:rgba(255,255,255,0.02); border:1px solid rgba(255,255,255,0.06);">
    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
        <span style="font-size:12px; color:#888;">Daily Loss Limit</span>
        <span style="font-size:12px; color:{loss_bar_color};">₹{current_loss:,.0f} / ₹{daily_loss_limit:,.0f} ({loss_pct_consumed:.0f}%)</span>
    </div>
    <div style="height:8px; border-radius:4px; background:rgba(255,255,255,0.06); overflow:hidden;">
        <div style="height:100%; width:{loss_pct_consumed}%; background:{loss_bar_color}; border-radius:4px; transition:width 0.5s;"></div>
    </div>
</div>
""", unsafe_allow_html=True)

    max_dd_limit = params.get('max_drawdown_pct', 5.0)
    current_dd = agg_dd
    dd_pct_of_limit = min(100, current_dd / max_dd_limit * 100) if max_dd_limit > 0 else 0
    dd_color = '#4CAF50' if dd_pct_of_limit < 50 else ('#FFC107' if dd_pct_of_limit < 80 else '#F44336')
    dd_tripped = current_dd >= max_dd_limit

    st.markdown(f"""
<div style="margin:4px 0 12px 0; padding:10px 16px; border-radius:10px; background:rgba(255,255,255,0.02); border:1px solid {'#F44336' if dd_tripped else 'rgba(255,255,255,0.06)'};">
    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
        <span style="font-size:12px; color:#888;">Drawdown Circuit Breaker</span>
        <span style="font-size:12px; color:{dd_color};">{current_dd:.2f}% / {max_dd_limit:.1f}% {'🚨 TRIPPED' if dd_tripped else ''}</span>
    </div>
    <div style="height:8px; border-radius:4px; background:rgba(255,255,255,0.06); overflow:hidden;">
        <div style="height:100%; width:{dd_pct_of_limit}%; background:{dd_color}; border-radius:4px;"></div>
    </div>
</div>
""", unsafe_allow_html=True)

    consec = agg_losses
    max_consec = params.get('max_consecutive_losses', 3)
    consec_color = '#4CAF50' if consec == 0 else ('#FFC107' if consec < max_consec else '#F44336')
    st.markdown(f"""
<div style="display:flex; gap:16px; margin-bottom:12px; padding:8px 16px; border-radius:8px; background:rgba(255,255,255,0.02);">
    <div style="font-size:12px; color:#888;">Consecutive Losses: <b style="color:{consec_color}; font-size:16px;">{consec}</b> / {max_consec}</div>
    <div style="font-size:12px; color:#888;">Win Streak: <b style="color:#4CAF50; font-size:16px;">{agg_wins if agg_losses==0 else 0}</b></div>
    <div style="font-size:12px; color:#888;">Cooldown: <b style="font-size:14px;">{'Active ⏳' if consec >= max_consec else 'Clear ✓'}</b></div>
</div>
""", unsafe_allow_html=True)

    # ── TF Comparison Table ───────────────────────────────────────────
    comp_rows = []
    for tf_res in tf_list:
        m = tf_metrics[tf_res]
        comp_rows.append({
            'Timeframe': f"{tf_res} min",
            'Net P&L': f"₹{m['pnl']:+,.0f}",
            'Trades': m['trades'],
            'Win Rate': f"{m['wr']:.0f}%",
            'Wins': m['wins'],
            'Losses': m['losses'],
            'Drawdown': f"{m['max_dd']:.1f}%",
            'Charges': f"₹{m['charges']:,.0f}",
            'Active Pos': m['active'],
        })
    if comp_rows:
        st.dataframe(pd.DataFrame(comp_rows), width='stretch', hide_index=True, height=160)

    # ── Signal Agreement Correlogram ──────────────────────────────────
    _render_tf_correlogram(tf_list, tf_metrics)

    # ── Aggregate Portfolio Equity Curve ──────────────────────────────
    _render_aggregate_equity_overlay(tf_list, tf_statuses, tf_metrics)

    # ── Cross-TF Active Positions Panel ──────────────────────────────
    # Collect every open position across all TFs and render with the
    # enhanced card (SL stages, theta-burn, time-in-trade).
    cross_tf_positions = []
    for tf_res in tf_list:
        status = tf_statuses.get(tf_res)
        if not status:
            continue
        for inst_name, inst_data in status.get('instruments', {}).items():
            pos = inst_data.get('position')
            if pos is None:
                continue
            cross_tf_positions.append((tf_res, inst_name, pos))

    if cross_tf_positions:
        total_unreal = sum(p.get('unrealized_pnl', 0) or 0 for _, _, p in cross_tf_positions)
        unreal_color = '#22c55e' if total_unreal >= 0 else '#ef4444'
        st.markdown(
            f'<div style="display:flex;justify-content:space-between;align-items:center;'
            f'margin:16px 0 8px 0;">'
            f'<span style="font-size:14px;font-weight:700;color:#90caf9;">'
            f'⚡ Open Positions ({len(cross_tf_positions)})</span>'
            f'<span style="font-size:18px;font-weight:800;color:{unreal_color};">'
            f'₹{total_unreal:+,.0f} unrealized</span>'
            f'</div>',
            unsafe_allow_html=True,
        )
        _algo_params = get_algo_params()
        _max_hold_default = int(_algo_params.get(
            'max_hold_bars', _algo_params.get('stale_bars', 12)))

        # Render in 2-column grid (or 1 col if only one position)
        n_cols = min(2, len(cross_tf_positions))
        cols = st.columns(n_cols) if n_cols > 1 else [st.container()]
        for idx, (tf_res, inst_name, pos) in enumerate(cross_tf_positions):
            with cols[idx % n_cols]:
                # TF badge above the card
                st.markdown(
                    f'<div style="font-size:10px;color:#888;text-transform:uppercase;'
                    f'letter-spacing:0;margin-bottom:2px;">'
                    f'⏱ {tf_res}min timeframe</div>',
                    unsafe_allow_html=True,
                )
                _render_position_card_enhanced(inst_name, pos, max_hold_bars=_max_hold_default)
    else:
        st.markdown(
            '<div style="text-align:center;color:#555;font-size:13px;padding:14px 0;">'
            '— No active positions across any timeframe —</div>',
            unsafe_allow_html=True,
        )

    # ── Per-TF Detail Tabs ────────────────────────────────────────────
    tf_tabs = st.tabs([f"📊 {tf}min Detail" for tf in tf_list])
    for idx, tf_res in enumerate(tf_list):
        with tf_tabs[idx]:
            status = tf_statuses[tf_res]
            if not status:
                st.info(f"Waiting for {tf_res}min data cycle...")
                continue

            # Positions
            has_pos = False
            _algo_params = get_algo_params()
            _max_hold_default = int(_algo_params.get('max_hold_bars',
                                     _algo_params.get('stale_bars', 12)))
            for inst_name, inst_data in status.get('instruments', {}).items():
                pos = inst_data.get('position')
                if pos is None:
                    continue
                has_pos = True
                _render_position_card_enhanced(inst_name, pos, max_hold_bars=_max_hold_default)
            if not has_pos:
                st.caption("No active positions")

            # Feed
            feed = status.get('feed_log', [])
            if feed:
                with st.expander(f"📡 Live Feed ({len(feed)} events)", expanded=False):
                    _render_visual_feed(feed, max_items=20)

            # Instruments
            inst_data_map = status.get('instruments', {})
            if inst_data_map:
                icols = st.columns(min(len(inst_data_map), 5))
                for i, (iname, idata) in enumerate(inst_data_map.items()):
                    with icols[i % len(icols)]:
                        net_p = idata.get('daily_pnl', 0)
                        pc = "#22c55e" if net_p >= 0 else "#ef4444"
                        st.markdown(f"""
                        <div style="text-align:center; padding:8px; border-radius:8px;
                             background:rgba(255,255,255,0.03); border:1px solid rgba(255,255,255,0.06);">
                            <div style="font-weight:600; color:#90caf9;">{iname}</div>
                            <div style="color:{pc}; font-size:18px; font-weight:700;">₹{net_p:+,.0f}</div>
                            <div style="font-size:11px; color:#888;">{idata.get('trades_today',0)} trades · {idata.get('daily_wins',0)}W/{idata.get('daily_losses',0)}L</div>
                        </div>
                        """, unsafe_allow_html=True)


# ============================================================================
# OPTIMIZE & COMPARE TAB
# ============================================================================

def render_optimize():
    """Optimize & Compare tab — strategy comparison, auto-optimizer, and trade report."""
    from itertools import product as iter_product

    connected = st.session_state.get('authenticated', False)
    if not connected:
        st.info("Connect to Fyers first (use the auth section above).")
        return

    fyers = st.session_state.get('fyers_client')
    store = get_strategy_store()

    sub_compare, sub_optimizer, sub_report = st.tabs([
        "Compare", "Optimize", "Report & Improve"
    ])

    # ------------------------------------------------------------------
    # SUB-TAB 1: Strategy Comparison
    # ------------------------------------------------------------------
    with sub_compare:
        st.markdown('<div class="section-title">Compare Strategy Variants</div>', unsafe_allow_html=True)
        st.caption("Run the same data with different params to find what works best.")

        # Presets
        p = store.params
        PRESETS = {
            "Current (from store)": {
                'sl_atr_mult': p.get('sl_atr_mult', 1.5),
                'tp1_mult': p.get('tp1_mult', 1.0),
                'tp2_mult': p.get('tp2_mult', 2.0),
                'min_confluence': p.get('min_confluence', 5),
                'min_score': p.get('min_score', 25),
                'min_adx': p.get('min_adx', 20),
            },
            "Tight SL": {
                'sl_atr_mult': 1.0, 'tp1_mult': 1.0, 'tp2_mult': 2.0,
                'min_confluence': 5, 'min_score': 25, 'min_adx': 20,
            },
            "Wide SL": {
                'sl_atr_mult': 2.5, 'tp1_mult': 1.5, 'tp2_mult': 3.0,
                'min_confluence': 5, 'min_score': 25, 'min_adx': 20,
            },
            "High Confluence": {
                'sl_atr_mult': 1.5, 'tp1_mult': 1.0, 'tp2_mult': 2.0,
                'min_confluence': 7, 'min_score': 40, 'min_adx': 25,
            },
            "Aggressive": {
                'sl_atr_mult': 1.2, 'tp1_mult': 1.5, 'tp2_mult': 3.0,
                'min_confluence': 3, 'min_score': 15, 'min_adx': 15,
            },
        }

        num_variants = st.slider("Number of variants to compare", 2, 4, 2, key="opt_num_variants")

        # Instrument / TF / Period selectors
        ic1, ic2, ic3 = st.columns(3)
        with ic1:
            selectable_cmp = {k: v for k, v in PRESET_INSTRUMENTS.items() if v is not None}
            sel_inst_cmp = st.selectbox("Instrument", list(PRESET_INSTRUMENTS.keys()), index=1, key="opt_cmp_inst")
        with ic2:
            sel_tf_cmp = st.selectbox("Timeframe", list(TIMEFRAMES.keys()), index=2, key="opt_cmp_tf")
        with ic3:
            sel_period_cmp = st.selectbox("Period", list(PERIODS.keys()), index=5, key="opt_cmp_period")

        cmp_symbol = selectable_cmp.get(sel_inst_cmp)
        cmp_tf_val = TIMEFRAMES[sel_tf_cmp]
        cmp_period_days = PERIODS[sel_period_cmp]

        # Variant editors
        variants = []
        cols = st.columns(num_variants)
        preset_names = list(PRESETS.keys())
        for vi in range(num_variants):
            with cols[vi]:
                st.markdown(f"**Variant {vi+1}**")
                preset_sel = st.selectbox("Preset", preset_names,
                                          index=min(vi, len(preset_names)-1),
                                          key=f"opt_cmp_preset_{vi}")
                defaults = PRESETS[preset_sel]
                vname = st.text_input("Name", value=preset_sel, key=f"opt_cmp_name_{vi}")
                v_sl = st.number_input("SL ATR Mult", 0.5, 5.0, float(defaults['sl_atr_mult']),
                                       0.1, key=f"opt_cmp_sl_{vi}")
                v_tp1 = st.number_input("TP1 Mult", 0.5, 5.0, float(defaults['tp1_mult']),
                                        0.1, key=f"opt_cmp_tp1_{vi}")
                v_tp2 = st.number_input("TP2 Mult", 1.0, 10.0, float(defaults['tp2_mult']),
                                        0.5, key=f"opt_cmp_tp2_{vi}")
                v_conf = st.number_input("Min Confluence", 1, 10, int(defaults['min_confluence']),
                                         1, key=f"opt_cmp_conf_{vi}")
                v_score = st.number_input("Min Score", 5, 60, int(defaults['min_score']),
                                          5, key=f"opt_cmp_score_{vi}")
                v_adx = st.number_input("Min ADX", 5, 40, int(defaults['min_adx']),
                                        5, key=f"opt_cmp_adx_{vi}")
                variants.append({
                    'name': vname,
                    'sl_atr_mult': v_sl, 'tp1_mult': v_tp1, 'tp2_mult': v_tp2,
                    'min_confluence': v_conf, 'min_score': v_score, 'min_adx': v_adx,
                })

        _, run_col_cmp, _ = st.columns([1, 2, 1])
        with run_col_cmp:
            run_cmp = st.button("🚀  Run Comparison", width='stretch', type="primary", key="opt_run_cmp")

        if run_cmp and cmp_symbol:
            progress_cmp = st.progress(0, text="Fetching data...")
            df_cmp = fetch_data(fyers, cmp_symbol, cmp_period_days, cmp_tf_val)
            if df_cmp is None or len(df_cmp) < 100:
                progress_cmp.empty()
                st.error("Not enough data. Check Fyers subscription or try shorter period.")
            else:
                results_cmp = []
                base_kwargs = store.get_backtest_kwargs()
                profile_key = get_profile_key(cmp_symbol)
                for idx, v in enumerate(variants):
                    progress_cmp.progress(int((idx / len(variants)) * 100),
                                          text=f"Running variant {idx+1}/{len(variants)}: {v['name']}...")
                    kw = dict(base_kwargs)
                    kw.update({
                        'sl_atr_mult': v['sl_atr_mult'], 'tp1_mult': v['tp1_mult'],
                        'tp2_mult': v['tp2_mult'], 'min_confluence': v['min_confluence'],
                        'min_score': v['min_score'], 'min_adx': v['min_adx'],
                    })
                    trades_v, equity_v, _, _li = run_backtest(df_cmp, inst_name=profile_key, **kw)
                    cap = kw.get('capital', 100000)
                    eq = np.array(equity_v) if len(equity_v) > 0 else np.array([cap])
                    total_t = len(trades_v)
                    wins_t = sum(1 for t in trades_v if t.get('result') == 'WIN')
                    wr_t = (wins_t / total_t * 100) if total_t > 0 else 0
                    net_pct = (eq[-1] / cap - 1) * 100
                    gp = sum(t['pnl_pct'] for t in trades_v if t.get('pnl_pct', 0) > 0)
                    gl = abs(sum(t['pnl_pct'] for t in trades_v if t.get('pnl_pct', 0) < 0))
                    pf_v = gp / gl if gl > 0 else 0
                    peak = np.maximum.accumulate(eq)
                    dd_v = ((eq - peak) / peak * 100).min() if len(eq) > 1 else 0
                    avg_pnl = np.mean([t['pnl_pct'] for t in trades_v]) if trades_v else 0
                    results_cmp.append({
                        'Variant': v['name'], 'Net P&L%': round(net_pct, 2),
                        'Win Rate%': round(wr_t, 1), 'Profit Factor': round(pf_v, 2),
                        'Max DD%': round(dd_v, 2), 'Trades': total_t,
                        'Avg P&L/Trade%': round(avg_pnl, 4),
                        '_params': v,
                    })
                progress_cmp.progress(100, text="Done!")
                progress_cmp.empty()
                st.session_state['opt_comparison_results'] = results_cmp

        # Display results
        cmp_res = st.session_state.get('opt_comparison_results')
        if cmp_res:
            st.markdown("")
            st.markdown('<div class="section-title">Results</div>', unsafe_allow_html=True)
            display_rows = [{k: v for k, v in r.items() if k != '_params'} for r in cmp_res]
            df_cmp_res = pd.DataFrame(display_rows)
            best_idx = df_cmp_res['Net P&L%'].idxmax()

            def _highlight_best(row):
                if row.name == best_idx:
                    return ['background-color: rgba(34,197,94,0.15)'] * len(row)
                return [''] * len(row)

            st.dataframe(
                df_cmp_res.style.apply(_highlight_best, axis=1)
                .format({'Net P&L%': '{:+.2f}', 'Win Rate%': '{:.1f}', 'Profit Factor': '{:.2f}',
                         'Max DD%': '{:.2f}', 'Avg P&L/Trade%': '{:+.4f}'}),
                hide_index=True, width='stretch',
            )
            best_name = cmp_res[best_idx]['Variant']
            st.success(f"Best variant: **{best_name}** with Net P&L {cmp_res[best_idx]['Net P&L%']:+.2f}%")

            if st.button("Apply Winner to Strategy Store", type="primary", key="opt_apply_winner"):
                best_params = cmp_res[best_idx]['_params']
                store.update_params(
                    sl_atr_mult=best_params['sl_atr_mult'],
                    tp1_mult=best_params['tp1_mult'],
                    tp2_mult=best_params['tp2_mult'],
                    min_confluence=best_params['min_confluence'],
                    min_score=best_params['min_score'],
                    min_adx=best_params['min_adx'],
                )
                st.success(f"Applied **{best_name}** params to Strategy Store!")

    # ------------------------------------------------------------------
    # SUB-TAB 2: Auto Optimizer
    # ------------------------------------------------------------------
    with sub_optimizer:
        st.markdown('<div class="section-title">Grid Search Optimizer</div>', unsafe_allow_html=True)
        st.caption("Select params to sweep, set ranges, and find the best combination.")

        # Param selection
        opt_params_cfg = {}
        param_defs = {
            'sl_atr_mult': ('SL ATR Mult', 0.5, 3.0, 0.5, p.get('sl_atr_mult', 1.5)),
            'tp1_mult': ('TP1 Mult', 0.5, 3.0, 0.5, p.get('tp1_mult', 1.0)),
            'tp2_mult': ('TP2 Mult', 1.0, 5.0, 0.5, p.get('tp2_mult', 2.0)),
            'min_confluence': ('Min Confluence', 3, 8, 1, p.get('min_confluence', 5)),
            'min_score': ('Min Score', 10, 50, 5, p.get('min_score', 25)),
        }

        st.markdown("**Select params to optimize:**")
        opt_cols = st.columns(len(param_defs))
        for i, (pkey, (plabel, pmin_d, pmax_d, pstep_d, pcur)) in enumerate(param_defs.items()):
            with opt_cols[i]:
                enabled = st.checkbox(plabel, value=(i < 2), key=f"opt_en_{pkey}")
                if enabled:
                    is_int = isinstance(pcur, int)
                    mn = st.number_input("Min", value=float(pmin_d), step=float(pstep_d),
                                         key=f"opt_min_{pkey}")
                    mx = st.number_input("Max", value=float(pmax_d), step=float(pstep_d),
                                         key=f"opt_max_{pkey}")
                    stp = st.number_input("Step", value=float(pstep_d), min_value=0.01,
                                          key=f"opt_step_{pkey}")
                    if stp > 0:
                        vals = []
                        v = mn
                        while v <= mx + 1e-9:
                            vals.append(int(round(v)) if is_int else round(v, 4))
                            v += stp
                        opt_params_cfg[pkey] = vals

        # Instrument / TF / Period selectors
        oc1, oc2, oc3 = st.columns(3)
        with oc1:
            selectable_opt = {k: v for k, v in PRESET_INSTRUMENTS.items() if v is not None}
            sel_inst_opt = st.selectbox("Instrument", list(PRESET_INSTRUMENTS.keys()), index=1, key="opt_opt_inst")
        with oc2:
            sel_tf_opt = st.selectbox("Timeframe", list(TIMEFRAMES.keys()), index=2, key="opt_opt_tf")
        with oc3:
            sel_period_opt = st.selectbox("Period", list(PERIODS.keys()), index=5, key="opt_opt_period")

        opt_symbol = selectable_opt.get(sel_inst_opt)
        opt_tf_val = TIMEFRAMES[sel_tf_opt]
        opt_period_days = PERIODS[sel_period_opt]

        # Combo count
        if opt_params_cfg:
            total_combos = 1
            for vals in opt_params_cfg.values():
                total_combos *= len(vals)
            st.caption(f"Total combinations: **{total_combos}**")
            if total_combos > 200:
                st.warning(f"Too many combinations ({total_combos}). Max allowed is 200. "
                           "Reduce ranges or increase step size.")
        else:
            total_combos = 0

        _, run_col_opt, _ = st.columns([1, 2, 1])
        with run_col_opt:
            run_opt = st.button("🔬  Optimize", width='stretch', type="primary",
                                key="opt_run_optimizer",
                                disabled=(total_combos == 0 or total_combos > 200))

        if run_opt and opt_symbol and opt_params_cfg:
            progress_opt = st.progress(0, text="Fetching data...")
            df_opt = fetch_data(fyers, opt_symbol, opt_period_days, opt_tf_val)
            if df_opt is None or len(df_opt) < 100:
                progress_opt.empty()
                st.error("Not enough data. Check Fyers subscription or try shorter period.")
            else:
                base_kw = store.get_backtest_kwargs()
                profile_key = get_profile_key(opt_symbol)
                param_keys = list(opt_params_cfg.keys())
                param_values = list(opt_params_cfg.values())
                all_combos = list(iter_product(*param_values))

                opt_results = []
                for ci, combo in enumerate(all_combos):
                    pct = int((ci / len(all_combos)) * 100)
                    progress_opt.progress(pct, text=f"Testing combo {ci+1}/{len(all_combos)}...")
                    kw = dict(base_kw)
                    combo_dict = {}
                    for ki, pk in enumerate(param_keys):
                        kw[pk] = combo[ki]
                        combo_dict[pk] = combo[ki]
                    trades_o, equity_o, _, _li = run_backtest(df_opt, inst_name=profile_key, **kw)
                    cap = kw.get('capital', 100000)
                    eq = np.array(equity_o) if len(equity_o) > 0 else np.array([cap])
                    total_t = len(trades_o)
                    wins_t = sum(1 for t in trades_o if t.get('result') == 'WIN')
                    wr_t = (wins_t / total_t * 100) if total_t > 0 else 0
                    net_pct = (eq[-1] / cap - 1) * 100
                    gp = sum(t['pnl_pct'] for t in trades_o if t.get('pnl_pct', 0) > 0)
                    gl = abs(sum(t['pnl_pct'] for t in trades_o if t.get('pnl_pct', 0) < 0))
                    pf_o = gp / gl if gl > 0 else 0
                    peak = np.maximum.accumulate(eq)
                    dd_o = ((eq - peak) / peak * 100).min() if len(eq) > 1 else 0
                    row = dict(combo_dict)
                    row.update({
                        'Net P&L%': round(net_pct, 2), 'Win Rate%': round(wr_t, 1),
                        'Profit Factor': round(pf_o, 2), 'Max DD%': round(dd_o, 2),
                        'Trades': total_t,
                    })
                    opt_results.append(row)
                progress_opt.progress(100, text="Done!")
                progress_opt.empty()
                st.session_state['opt_optimizer_results'] = {
                    'results': opt_results, 'param_keys': param_keys,
                    'total_combos': len(all_combos),
                }

        # Display optimizer results
        opt_res = st.session_state.get('opt_optimizer_results')
        if opt_res:
            st.markdown("---")
            results_list = opt_res['results']
            param_keys_r = opt_res['param_keys']
            df_opt_res = pd.DataFrame(results_list)
            df_opt_res = df_opt_res.sort_values('Net P&L%', ascending=False)

            # Summary
            all_pnl = df_opt_res['Net P&L%'].values
            sm1, sm2, sm3 = st.columns(3)
            sm1.metric("Total Combos Tested", opt_res['total_combos'])
            sm2.metric("Best P&L", f"{all_pnl[0]:+.2f}%" if len(all_pnl) > 0 else "N/A")
            sm3.metric("Worst / Median P&L",
                        f"{all_pnl[-1]:+.2f}% / {np.median(all_pnl):+.2f}%" if len(all_pnl) > 0 else "N/A")

            st.markdown('<div class="section-title">Top 20 Combinations</div>', unsafe_allow_html=True)
            top20 = df_opt_res.head(20).reset_index(drop=True)

            def _highlight_top(row):
                if row.name == 0:
                    return ['background-color: rgba(34,197,94,0.15)'] * len(row)
                return [''] * len(row)

            fmt_dict = {'Net P&L%': '{:+.2f}', 'Win Rate%': '{:.1f}',
                        'Profit Factor': '{:.2f}', 'Max DD%': '{:.2f}'}
            for pk in param_keys_r:
                if isinstance(df_opt_res[pk].iloc[0] if len(df_opt_res) > 0 else 0, float):
                    fmt_dict[pk] = '{:.2f}'
            st.dataframe(
                top20.style.apply(_highlight_top, axis=1).format(fmt_dict),
                hide_index=True, width='stretch',
            )

            if st.button("Apply Best Combo to Strategy Store", type="primary", key="opt_apply_best"):
                best_row = df_opt_res.iloc[0]
                update_kw = {pk: best_row[pk] for pk in param_keys_r}
                # Ensure int params stay int
                for pk in ['min_confluence', 'min_score']:
                    if pk in update_kw:
                        update_kw[pk] = int(update_kw[pk])
                store.update_params(**update_kw)
                st.success(f"Applied best combo to Strategy Store! Net P&L: {best_row['Net P&L%']:+.2f}%")

    # ------------------------------------------------------------------
    # SUB-TAB 3: Trade Report & Improve
    # ------------------------------------------------------------------
    with sub_report:
        st.markdown('<div class="section-title">Trade Report & Improve</div>', unsafe_allow_html=True)
        st.caption("Analyze your trades, find weaknesses, and get actionable suggestions.")

        # Load trade data from backtest results or the same synced paper-trade
        # snapshot used by dashboards and reports.
        trades_source = None
        source_label = ""

        bt_r = st.session_state.get('bt_results')
        today_trades_df = load_today_trades()
        history_trades_df = load_all_history()

        source_options = []
        if bt_r and bt_r.get('trades'):
            source_options.append("Last Backtest")
        if len(today_trades_df) > 0:
            source_options.append("Paper Trading (Today)")
        if len(history_trades_df) > len(today_trades_df):
            source_options.append("Paper Trading (All Logs)")

        if not source_options:
            st.info("No trade data available. Run a backtest or paper trade session first.")
        else:
            sel_source = st.radio("Data Source", source_options, horizontal=True, key="opt_report_source")

            trades_list = []
            if sel_source == "Last Backtest" and bt_r:
                trades_list = bt_r['trades']
                source_label = f"Backtest — {bt_r.get('display_name', '')} · {bt_r.get('tf', '')} · {bt_r.get('period', '')}"
            elif sel_source == "Paper Trading (Today)":
                trades_list = today_trades_df.to_dict('records')
                source_label = "Paper Trading — Today"
            elif sel_source == "Paper Trading (All Logs)":
                trades_list = history_trades_df.to_dict('records')
                source_label = "Paper Trading — All synced logs"

            if not trades_list:
                st.warning("Selected source has no trades.")
            else:
                tdf = pd.DataFrame(trades_list)
                total = len(tdf)
                st.caption(f"Source: **{source_label}** · {total} trades")
                st.session_state['opt_report_data'] = trades_list

                # ── P&L Summary ──
                wins = int((tdf['result'] == 'WIN').sum()) if 'result' in tdf.columns else 0
                losses = int((tdf['result'] == 'LOSS').sum()) if 'result' in tdf.columns else 0
                be = int((tdf['result'] == 'BE').sum()) if 'result' in tdf.columns else 0
                wr = (wins / total * 100) if total > 0 else 0
                net_pnl = tdf['pnl_pct'].sum() if 'pnl_pct' in tdf.columns else 0
                avg_pnl = tdf['pnl_pct'].mean() if 'pnl_pct' in tdf.columns else 0

                sm1, sm2, sm3, sm4 = st.columns(4)
                sm1.metric("Net P&L%", f"{net_pnl:+.2f}%")
                sm2.metric("Win Rate", f"{wr:.1f}%", f"{wins}W / {losses}L / {be}BE")
                sm3.metric("Total Trades", total)
                sm4.metric("Avg P&L/Trade", f"{avg_pnl:+.4f}%")

                st.markdown("")
                st.markdown('<div class="section-title">Diagnostics</div>', unsafe_allow_html=True)

                diag1, diag2 = st.columns(2)

                # ── Entry Type Analysis ──
                with diag1:
                    if 'type' in tdf.columns:
                        st.markdown("**Entry Type Performance**")
                        type_rows = []
                        for et in tdf['type'].unique():
                            sub = tdf[tdf['type'] == et]
                            w = (sub['result'] == 'WIN').sum() if 'result' in sub.columns else 0
                            type_wr = (w / len(sub) * 100) if len(sub) > 0 else 0
                            type_rows.append({
                                'Type': et, 'Trades': len(sub),
                                'Win Rate%': round(type_wr, 1),
                                'Total P&L%': round(sub['pnl_pct'].sum(), 3) if 'pnl_pct' in sub.columns else 0,
                            })
                        st.dataframe(pd.DataFrame(type_rows), hide_index=True, width='stretch')
                    else:
                        st.caption("No entry type data available.")

                # ── Direction Analysis ──
                with diag2:
                    if 'dir' in tdf.columns:
                        st.markdown("**LONG vs SHORT Performance**")
                        dir_rows = []
                        for d in tdf['dir'].unique():
                            sub = tdf[tdf['dir'] == d]
                            w = (sub['result'] == 'WIN').sum() if 'result' in sub.columns else 0
                            d_wr = (w / len(sub) * 100) if len(sub) > 0 else 0
                            dir_rows.append({
                                'Direction': d, 'Trades': len(sub),
                                'Win Rate%': round(d_wr, 1),
                                'Total P&L%': round(sub['pnl_pct'].sum(), 3) if 'pnl_pct' in sub.columns else 0,
                            })
                        st.dataframe(pd.DataFrame(dir_rows), hide_index=True, width='stretch')
                    else:
                        st.caption("No direction data available.")

                diag3, diag4 = st.columns(2)

                # ── Exit Reason Analysis ──
                with diag3:
                    if 'exit_reason' in tdf.columns:
                        st.markdown("**Exit Reasons for Losses**")
                        loss_df = tdf[tdf['result'] == 'LOSS'] if 'result' in tdf.columns else tdf[tdf['pnl_pct'] < 0]
                        if len(loss_df) > 0:
                            ex_rows = []
                            for er in loss_df['exit_reason'].unique():
                                sub = loss_df[loss_df['exit_reason'] == er]
                                ex_rows.append({
                                    'Exit Reason': er, 'Count': len(sub),
                                    'Pct of Losses': f"{len(sub)/len(loss_df)*100:.0f}%",
                                    'Avg Loss%': round(sub['pnl_pct'].mean(), 4) if 'pnl_pct' in sub.columns else 0,
                                })
                            st.dataframe(pd.DataFrame(ex_rows), hide_index=True, width='stretch')
                        else:
                            st.caption("No losses to analyze.")
                    else:
                        st.caption("No exit reason data available.")

                # ── Time of Day Analysis ──
                with diag4:
                    st.markdown("**Hourly P&L Distribution**")
                    hour_col = None
                    if 'entry_time' in tdf.columns:
                        hour_col = 'entry_time'
                    elif 'date' in tdf.columns:
                        hour_col = 'date'
                    if hour_col:
                        try:
                            hours = pd.to_datetime(tdf[hour_col]).dt.hour
                            tdf_h = tdf.copy()
                            tdf_h['hour'] = hours
                            hour_rows = []
                            for h in sorted(tdf_h['hour'].unique()):
                                sub = tdf_h[tdf_h['hour'] == h]
                                w = (sub['result'] == 'WIN').sum() if 'result' in sub.columns else 0
                                h_wr = (w / len(sub) * 100) if len(sub) > 0 else 0
                                hour_rows.append({
                                    'Hour': f"{h:02d}:00", 'Trades': len(sub),
                                    'Win Rate%': round(h_wr, 1),
                                    'Total P&L%': round(sub['pnl_pct'].sum(), 3) if 'pnl_pct' in sub.columns else 0,
                                })
                            st.dataframe(pd.DataFrame(hour_rows), hide_index=True, width='stretch')
                        except Exception:
                            st.caption("Could not parse time data.")
                    else:
                        st.caption("No time data available for hourly analysis.")

                # ── Winner/Loser Size & Streaks ──
                diag5, diag6 = st.columns(2)
                with diag5:
                    st.markdown("**Reward:Risk Ratio**")
                    if 'pnl_pct' in tdf.columns:
                        winners = tdf[tdf['pnl_pct'] > 0]['pnl_pct']
                        losers = tdf[tdf['pnl_pct'] < 0]['pnl_pct']
                        avg_win = winners.mean() if len(winners) > 0 else 0
                        avg_loss = abs(losers.mean()) if len(losers) > 0 else 0
                        rr = (avg_win / avg_loss) if avg_loss > 0 else 0
                        st.metric("Avg Winner", f"{avg_win:+.4f}%")
                        st.metric("Avg Loser", f"{-avg_loss:-.4f}%")
                        st.metric("Reward:Risk", f"{rr:.2f}")

                with diag6:
                    st.markdown("**Streak Analysis**")
                    if 'result' in tdf.columns:
                        results_seq = tdf['result'].tolist()
                        max_win_streak = max_loss_streak = 0
                        cur_win = cur_loss = 0
                        for r in results_seq:
                            if r == 'WIN':
                                cur_win += 1
                                cur_loss = 0
                                max_win_streak = max(max_win_streak, cur_win)
                            elif r == 'LOSS':
                                cur_loss += 1
                                cur_win = 0
                                max_loss_streak = max(max_loss_streak, cur_loss)
                            else:
                                cur_win = 0
                                cur_loss = 0
                        st.metric("Longest Win Streak", max_win_streak)
                        st.metric("Longest Loss Streak", max_loss_streak)

                # ── Improvement Suggestions ──
                st.markdown("")
                st.markdown('<div class="section-title">Improvement Suggestions</div>', unsafe_allow_html=True)

                suggestions = []
                suggested_params = {}

                # Check win rate
                if wr < 45:
                    new_conf = min(p.get('min_confluence', 5) + 1, 8)
                    suggestions.append(
                        f"Win rate is low ({wr:.1f}%). Consider raising min_confluence "
                        f"from {p.get('min_confluence', 5)} to {new_conf}."
                    )
                    suggested_params['min_confluence'] = new_conf

                # Check avg loss vs avg win
                if 'pnl_pct' in tdf.columns:
                    avg_w = tdf[tdf['pnl_pct'] > 0]['pnl_pct'].mean() if (tdf['pnl_pct'] > 0).any() else 0
                    avg_l = abs(tdf[tdf['pnl_pct'] < 0]['pnl_pct'].mean()) if (tdf['pnl_pct'] < 0).any() else 0
                    if avg_l > avg_w and avg_l > 0:
                        new_sl = max(round(p.get('sl_atr_mult', 1.5) - 0.3, 1), 0.5)
                        new_tp2 = round(p.get('tp2_mult', 2.0) + 0.5, 1)
                        suggestions.append(
                            f"Average loss ({avg_l:.4f}%) exceeds average win ({avg_w:.4f}%). "
                            f"Consider tightening SL from {p.get('sl_atr_mult', 1.5)} to {new_sl} "
                            f"or widening TP2 from {p.get('tp2_mult', 2.0)} to {new_tp2}."
                        )
                        suggested_params['sl_atr_mult'] = new_sl
                        suggested_params['tp2_mult'] = new_tp2

                # Check entry types with < 30% win rate
                if 'type' in tdf.columns and 'result' in tdf.columns:
                    for et in tdf['type'].unique():
                        sub = tdf[tdf['type'] == et]
                        w = (sub['result'] == 'WIN').sum()
                        et_wr = (w / len(sub) * 100) if len(sub) > 0 else 0
                        if et_wr < 30 and len(sub) >= 3:
                            suggestions.append(
                                f"Entry type '{et}' has only {et_wr:.0f}% win rate "
                                f"({len(sub)} trades). Consider disabling it."
                            )

                # Check hourly losses
                if hour_col and 'pnl_pct' in tdf.columns:
                    try:
                        hours_s = pd.to_datetime(tdf[hour_col]).dt.hour
                        tdf_hc = tdf.copy()
                        tdf_hc['hour'] = hours_s
                        for h in tdf_hc['hour'].unique():
                            sub = tdf_hc[tdf_hc['hour'] == h]
                            h_pnl = sub['pnl_pct'].sum()
                            if h_pnl < -0.5 and len(sub) >= 3:
                                suggestions.append(
                                    f"Hour {h:02d}:00 shows consistent losses "
                                    f"(P&L: {h_pnl:+.3f}%, {len(sub)} trades). "
                                    f"Consider adding no-trade window for this hour."
                                )
                    except Exception:
                        pass

                # Check profit factor
                if 'pnl_pct' in tdf.columns:
                    gp_s = tdf[tdf['pnl_pct'] > 0]['pnl_pct'].sum()
                    gl_s = abs(tdf[tdf['pnl_pct'] < 0]['pnl_pct'].sum())
                    pf_s = gp_s / gl_s if gl_s > 0 else 0
                    if pf_s < 1:
                        new_score = min(p.get('min_score', 25) + 10, 50)
                        suggestions.append(
                            f"Profit factor is below 1 ({pf_s:.2f}). Strategy is net negative. "
                            f"Consider raising min_score from {p.get('min_score', 25)} to {new_score} "
                            f"or switching to a more conservative preset."
                        )
                        suggested_params['min_score'] = new_score

                if suggestions:
                    for si, sug in enumerate(suggestions):
                        st.markdown(f'<div class="suggestion warn">{sug}</div>', unsafe_allow_html=True)

                    if suggested_params:
                        ac1, ac2 = st.columns(2)
                        with ac1:
                            if st.button("Apply Suggestions to Strategy Store", type="primary",
                                         key="opt_apply_suggestions"):
                                for sk, sv in suggested_params.items():
                                    if isinstance(sv, float):
                                        suggested_params[sk] = round(sv, 2)
                                store.update_params(**suggested_params)
                                st.success(f"Applied suggested params: {suggested_params}")
                        with ac2:
                            if st.button("Re-run Backtest with Improvements", key="opt_rerun_bt"):
                                # Apply suggestions first, then trigger backtest
                                store.update_params(**suggested_params)
                                bt_r_cur = st.session_state.get('bt_results')
                                if bt_r_cur and fyers:
                                    sym = bt_r_cur.get('symbol')
                                    tf_v = TIMEFRAMES.get(bt_r_cur.get('tf', '5 min'), '5')
                                    pd_v = PERIODS.get(bt_r_cur.get('period', '1 Year'), 365)
                                    cap_v = bt_r_cur.get('capital', 100000)
                                    prog_re = st.progress(0, text="Fetching data...")
                                    df_re = fetch_data(fyers, sym, pd_v, tf_v)
                                    if df_re is not None and len(df_re) >= 100:
                                        prog_re.progress(40, text="Running improved backtest...")
                                        pk_re = get_profile_key(sym)
                                        kw_re = store.get_backtest_kwargs()
                                        kw_re['capital'] = cap_v
                                        trades_re, eq_re, data_re, _li_re = run_backtest(
                                            df_re, inst_name=pk_re, **kw_re
                                        )
                                        prog_re.progress(100, text="Done!")
                                        prog_re.empty()
                                        st.session_state.bt_results = {
                                            'trades': trades_re, 'equity': eq_re, 'data': data_re,
                                            'capital': cap_v,
                                            'display_name': bt_r_cur.get('display_name', ''),
                                            'symbol': sym, 'tf': bt_r_cur.get('tf', '5 min'),
                                            'period': bt_r_cur.get('period', '1 Year'),
                                            'timestamp': datetime.now().isoformat(),
                                        }
                                        st.success("Backtest re-run complete with improved params! "
                                                   "Check the Backtest tab for results.")
                                    else:
                                        prog_re.empty()
                                        st.error("Could not fetch data for re-run.")
                                else:
                                    st.warning("No previous backtest to re-run. Run a backtest first.")
                else:
                    st.markdown('<div class="suggestion good">No obvious issues found. Strategy params look good.</div>',
                                unsafe_allow_html=True)


# ============================================================================
# INSTITUTIONAL TAB
# ============================================================================

def render_institutional():
    """Institutional-grade orchestration dashboard."""
    connected = st.session_state.get('authenticated', False)
    if not connected:
        st.info("Connect to Fyers first (use the auth section above).")
        return

    orch = get_orchestrator()
    status = orch.get_full_status()

    # ── Header ─────────────────────────────────────────────────────────
    orch_active = status['active']
    mode = status.get('mode', 'PAPER')
    mode_color = '#22c55e' if orch_active else '#666'

    st.markdown(f"""
    <div style="display:flex; align-items:center; gap:12px; margin-bottom:16px;
         background:linear-gradient(135deg, #0a1628 0%, #1a1a2e 100%);
         border-radius:12px; padding:16px 20px; border:1px solid #1e3a5f;">
        <span style="width:12px; height:12px; border-radius:50%; background:{mode_color};
              box-shadow:0 0 8px {mode_color};"></span>
        <span style="font-size:22px; font-weight:700; color:#e0e0e0;">Institutional Orchestrator</span>
        <span style="padding:4px 14px; border-radius:16px; font-size:12px; font-weight:600;
              background:{mode_color}22; color:{mode_color}; border:1px solid {mode_color}44;">
            {'ACTIVE — ' + mode if orch_active else 'INACTIVE'}
        </span>
        <span style="font-size:12px; color:#666; margin-left:auto;">
            Cycles: {status.get('cycle_count', 0)} · Events: {status.get('event_bus', {}).get('total_events', 0)}
        </span>
    </div>
    """, unsafe_allow_html=True)

    # ── Control Buttons ────────────────────────────────────────────────
    btn1, btn2, btn3, btn4 = st.columns(4)
    with btn1:
        if not orch_active:
            if st.button("▶ Start Orchestrator", width='stretch', type="primary", key="orch_start"):
                store = get_strategy_store()
                orch.portfolio.total_capital = store.params.get('capital', 100000)
                orch.start(mode='PAPER')
                st.rerun()
        else:
            if st.button("⏹ Stop Orchestrator", width='stretch', type="secondary", key="orch_stop"):
                orch.stop()
                st.rerun()
    with btn2:
        if st.button("🔄 Health Check", width='stretch', key="orch_health"):
            fyers = st.session_state.get('fyers_client')
            orch.run_health_check(fyers)
            st.rerun()
    with btn3:
        if st.button("📸 Take Snapshot", width='stretch', key="orch_snap"):
            orch.fault_tolerance.take_snapshot({'status': status})
            st.toast("Snapshot saved", icon="📸")
    with btn4:
        alloc_mode = st.selectbox("Allocation", ["sharpe_weighted", "equal", "kelly"],
                                   index=0, key="orch_alloc")
        if alloc_mode != orch.portfolio.allocation_mode:
            orch.portfolio.allocation_mode = alloc_mode

    # ── Sub-tabs ───────────────────────────────────────────────────────
    itab_port, itab_strat, itab_comply, itab_exec, itab_perf, itab_health = st.tabs([
        "📊 Portfolio", "🎯 Strategies", "🛡️ Compliance",
        "⚡ Execution", "📈 Performance", "💓 System Health"
    ])

    with itab_port:
        _render_portfolio_tab(status)

    with itab_strat:
        _render_strategies_tab(orch)

    with itab_comply:
        _render_compliance_tab(status)

    with itab_exec:
        _render_execution_tab(status)

    with itab_perf:
        _render_performance_tab(status)

    with itab_health:
        _render_health_tab(status)


def _render_portfolio_tab(status):
    """Portfolio overview with key metrics."""
    port = status.get('portfolio', {})

    # Top metrics
    m1, m2, m3, m4, m5, m6 = st.columns(6)
    total_cap = port.get('total_capital', 0)
    equity = port.get('portfolio_equity', total_cap)
    pnl = port.get('portfolio_pnl', 0)
    dd = port.get('portfolio_dd', 0)
    var95 = port.get('var_95', 0)
    strat_count = port.get('active_strategies', 0)

    pnl_color = "green" if pnl >= 0 else "red"
    m1.metric("Portfolio Equity", f"₹{equity:,.0f}", f"{pnl:+,.0f}")
    m2.metric("Total Capital", f"₹{total_cap:,.0f}")
    m3.metric("Net P&L", f"₹{pnl:+,.0f}")
    m4.metric("Max Drawdown", f"{dd:.2f}%")
    m5.metric("VaR (95%)", f"{var95:.2f}%")
    m6.metric("Active Strategies", strat_count)

    # Strategy allocation chart
    strategies = port.get('strategies', {})
    if strategies:
        st.markdown("#### Capital Allocation")
        alloc_data = []
        for name, s in strategies.items():
            alloc_data.append({
                'Strategy': name,
                'Capital': s.get('capital_allocated', 0),
                'P&L': s.get('total_pnl', 0),
                'Sharpe': s.get('sharpe', 0),
                'Win Rate': f"{s.get('win_rate', 0):.0f}%",
                'Trades': s.get('total_trades', 0),
                'Status': '🟢 Active' if s.get('active') else '🔴 Paused',
            })
        st.dataframe(pd.DataFrame(alloc_data), width='stretch', hide_index=True)

    # Correlation matrix
    corr = port.get('correlation_matrix', {})
    if corr:
        st.markdown("#### Strategy Correlation")
        for pair, val in corr.items():
            s1, s2 = pair.split('|')
            color = '#ef4444' if abs(val) > 0.7 else '#f59e0b' if abs(val) > 0.4 else '#22c55e'
            st.markdown(f"**{s1}** ↔ **{s2}**: "
                        f"<span style='color:{color}; font-weight:700;'>{val:.3f}</span>",
                        unsafe_allow_html=True)


def _render_strategies_tab(orch):
    """Multi-strategy management."""
    st.markdown("#### Strategy Portfolio")
    st.caption("Add institutional-grade strategies that run simultaneously with dynamic capital allocation.")

    # Add strategy
    with st.expander("➕ Add Strategy", expanded=False):
        preset_names = list(INSTITUTIONAL_STRATEGIES.keys())
        sel_preset = st.selectbox("Strategy Template", preset_names, key="inst_preset")
        preset = INSTITUTIONAL_STRATEGIES[sel_preset]

        st.caption(preset.get('description', ''))
        st.json(preset['params'])

        custom_name = st.text_input("Strategy Name", value=sel_preset, key="inst_strat_name")
        if st.button("Add to Portfolio", type="primary", key="inst_add_strat"):
            store = get_strategy_store()
            merged_params = {**store.params, **preset['params']}
            orch.portfolio.add_strategy(
                custom_name, merged_params,
                entry_types=preset.get('entry_types'),
                instruments=preset.get('instruments')
            )
            st.toast(f"Added strategy: {custom_name}", icon="✅")
            st.rerun()

    # Show existing strategies
    strategies = orch.portfolio.strategies
    if not strategies:
        st.info("No strategies added yet. Add one above to start multi-strategy trading.")
        return

    for name, strat in strategies.items():
        sd = strat.to_dict()
        pnl_color = '#22c55e' if sd['total_pnl'] >= 0 else '#ef4444'
        sharpe_color = '#22c55e' if sd['sharpe'] > 1 else '#f59e0b' if sd['sharpe'] > 0 else '#ef4444'

        st.markdown(f"""
        <div style="background:rgba(255,255,255,0.03); border-radius:12px; padding:16px;
             border:1px solid rgba(255,255,255,0.06); margin-bottom:12px;">
            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:10px;">
                <span style="font-size:16px; font-weight:700; color:#e0e0e0;">{name}</span>
                <span style="font-size:11px; color:#888;">
                    {'🟢 Active' if sd['active'] else '🔴 Paused'} ·
                    Capital: ₹{sd['capital_allocated']:,.0f}
                </span>
            </div>
            <div style="display:grid; grid-template-columns:repeat(6,1fr); gap:8px; font-size:13px;">
                <div style="text-align:center;">
                    <div style="color:#888; font-size:11px;">P&L</div>
                    <div style="font-size:18px; font-weight:700; color:{pnl_color};">₹{sd['total_pnl']:+,.0f}</div>
                </div>
                <div style="text-align:center;">
                    <div style="color:#888; font-size:11px;">TRADES</div>
                    <div style="font-size:18px; font-weight:700; color:#64b5f6;">{sd['total_trades']}</div>
                    <div style="color:#888; font-size:11px;">{sd['wins']}W / {sd['losses']}L</div>
                </div>
                <div style="text-align:center;">
                    <div style="color:#888; font-size:11px;">WIN RATE</div>
                    <div style="font-size:18px; font-weight:700;">{sd['win_rate']:.0f}%</div>
                </div>
                <div style="text-align:center;">
                    <div style="color:#888; font-size:11px;">SHARPE</div>
                    <div style="font-size:18px; font-weight:700; color:{sharpe_color};">{sd['sharpe']:.2f}</div>
                </div>
                <div style="text-align:center;">
                    <div style="color:#888; font-size:11px;">SORTINO</div>
                    <div style="font-size:18px; font-weight:700;">{sd['sortino']:.2f}</div>
                </div>
                <div style="text-align:center;">
                    <div style="color:#888; font-size:11px;">MAX DD</div>
                    <div style="font-size:18px; font-weight:700; color:#ef4444;">{sd['max_drawdown']:.1f}%</div>
                </div>
            </div>
            <div style="margin-top:8px; font-size:12px; color:#888;">
                Entry Types: {', '.join(sd.get('instruments', []))} ·
                {', '.join(sd.get('entry_types', []))}
            </div>
        </div>
        """, unsafe_allow_html=True)

        # Remove button
        col1, col2, _ = st.columns([1, 1, 4])
        with col1:
            if st.button(f"Remove", key=f"rm_{name}", type="secondary"):
                orch.portfolio.remove_strategy(name)
                st.rerun()
        with col2:
            if st.button("Pause" if strat.active else "Resume", key=f"pause_{name}"):
                strat.active = not strat.active
                st.rerun()


def _render_compliance_tab(status):
    """Compliance dashboard."""
    comp = status.get('compliance', {})

    # Circuit breaker status
    if comp.get('circuit_broken'):
        st.error(f"🚨 CIRCUIT BREAKER ACTIVE: {comp.get('circuit_reason', '')}")
    else:
        st.success("✅ All compliance checks passing")

    # Limits display
    limits = comp.get('limits', {})
    l1, l2, l3, l4 = st.columns(4)
    l1.metric("Max Positions", limits.get('max_positions', 6))
    l2.metric("Daily Loss Limit", limits.get('daily_loss_limit', '5%'))
    l3.metric("Drawdown Circuit", limits.get('drawdown_circuit', '7%'))
    l4.metric("Trading Hours", limits.get('trading_hours', '915-1510'))

    # Daily stats
    stats = comp.get('daily_stats', {})
    s1, s2, s3 = st.columns(3)
    s1.metric("Trades Approved", stats.get('trades_approved', 0))
    s2.metric("Trades Rejected", stats.get('trades_rejected', 0))
    s3.metric("Violations", stats.get('violations', 0))

    # Violations log
    violations = comp.get('violations', [])
    if violations:
        st.markdown("#### Recent Violations")
        for v in violations[-10:]:
            st.markdown(f"🔴 **{v.get('type', '')}** — {v.get('message', '')} "
                        f"<span style='color:#888; font-size:12px;'>{v.get('time', '')[:19]}</span>",
                        unsafe_allow_html=True)

    # Warnings
    warnings = comp.get('warnings', [])
    if warnings:
        st.markdown("#### Warnings")
        for w in warnings[-10:]:
            st.markdown(f"🟡 **{w.get('type', '')}** — {w.get('message', '')}",
                        unsafe_allow_html=True)

    # Audit trail summary
    audit = status.get('audit', {})
    if audit:
        st.markdown("#### Audit Trail")
        st.caption(f"Total records today: {audit.get('total_records', 0)}")
        by_type = audit.get('by_type', {})
        if by_type:
            at_cols = st.columns(len(by_type))
            for idx, (atype, count) in enumerate(by_type.items()):
                at_cols[idx].metric(atype, count)


def _render_execution_tab(status):
    """Execution quality analytics."""
    exec_data = status.get('execution', {})
    quality = exec_data.get('execution_quality', {})

    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Total Orders", quality.get('total_orders', 0))
    m2.metric("Avg Slippage", f"{quality.get('avg_slippage_bps', 0):.1f} bps")
    m3.metric("Median Slippage", f"{quality.get('median_slippage_bps', 0):.1f} bps")
    m4.metric("Best Execution", f"{quality.get('best_execution_pct', 0):.0f}%")
    m5.metric("Total Slip Cost", f"{quality.get('total_slippage_cost_bps', 0):.0f} bps")

    # Recent executions
    recent = exec_data.get('recent_executions', [])
    if recent:
        st.markdown("#### Recent Executions")
        edf = pd.DataFrame(recent[-20:])
        if len(edf) > 0:
            display_cols = [c for c in ['timestamp', 'instrument', 'direction',
                                         'planned_price', 'executed_price',
                                         'slippage_bps', 'order_type'] if c in edf.columns]
            if display_cols:
                st.dataframe(edf[display_cols], width='stretch', hide_index=True)
    else:
        st.info("Execution data appears after first trade.")


def _render_performance_tab(status):
    """Performance analytics dashboard."""
    analytics = status.get('analytics', {})

    # Key ratios
    m1, m2, m3, m4, m5, m6 = st.columns(6)
    sharpe = analytics.get('sharpe_ratio', 0)
    sortino = analytics.get('sortino_ratio', 0)
    calmar = analytics.get('calmar_ratio', 0)
    sharpe_color = "green" if sharpe > 1 else ("red" if sharpe < 0 else "orange")

    m1.metric("Sharpe Ratio", f"{sharpe:.2f}")
    m2.metric("Sortino Ratio", f"{sortino:.2f}")
    m3.metric("Calmar Ratio", f"{calmar:.2f}")
    m4.metric("Profit Factor", f"{analytics.get('profit_factor', 0):.2f}")
    m5.metric("VaR 95%", f"{analytics.get('var_95', 0):.2f}%")
    m6.metric("VaR 99%", f"{analytics.get('var_99', 0):.2f}%")

    # Win/Loss metrics
    st.markdown("#### Trade Analysis")
    a1, a2, a3, a4 = st.columns(4)
    a1.metric("Win Rate", f"{analytics.get('win_rate', 0):.1f}%")
    a2.metric("Avg Win", f"{analytics.get('avg_win', 0):.2f}%")
    a3.metric("Avg Loss", f"{analytics.get('avg_loss', 0):.2f}%")
    a4.metric("Expectancy", f"{analytics.get('expectancy', 0):.3f}%")

    # Streaks
    streaks = analytics.get('streaks', {})
    if streaks:
        st.markdown("#### Streak Analysis")
        sk1, sk2, sk3 = st.columns(3)
        sk1.metric("Max Win Streak", streaks.get('max_win_streak', 0))
        sk2.metric("Max Loss Streak", streaks.get('max_loss_streak', 0))
        current = streaks.get('current_streak', 0)
        ctype = streaks.get('current_streak_type', '')
        sk3.metric("Current Streak", f"{current} {ctype}")

    # Monte Carlo button
    if st.button("🎲 Run Monte Carlo Simulation (1000 paths)", key="mc_run"):
        orch = get_orchestrator()
        mc_result = orch.analytics.monte_carlo_simulation(
            capital=orch.portfolio.total_capital
        )
        if mc_result:
            st.markdown("#### Monte Carlo Results (252 trading days)")
            mc1, mc2, mc3, mc4 = st.columns(4)
            mc1.metric("Median Equity", f"₹{mc_result['median_equity']:,.0f}")
            mc2.metric("Prob of Profit", f"{mc_result['prob_profit']:.0f}%")
            mc3.metric("5th Percentile", f"₹{mc_result['p5_equity']:,.0f}")
            mc4.metric("95th Percentile", f"₹{mc_result['p95_equity']:,.0f}")

            st.caption(
                f"Based on {mc_result['simulations']} simulations over {mc_result['days']} days. "
                f"Risk of 20%+ loss: {mc_result['prob_20pct_loss']:.1f}%"
            )
        else:
            st.warning("Need at least 10 trades for Monte Carlo simulation.")


def _render_health_tab(status):
    """System health monitoring."""
    health = status.get('health', {})
    overall = health.get('overall', 'unknown')

    # Overall status
    health_colors = {'healthy': '#22c55e', 'degraded': '#f59e0b', 'down': '#ef4444', 'unknown': '#888'}
    hc = health_colors.get(overall, '#888')
    st.markdown(f"""
    <div style="text-align:center; padding:16px; background:{hc}11; border:1px solid {hc}44;
         border-radius:12px; margin-bottom:16px;">
        <span style="font-size:24px; font-weight:700; color:{hc};">SYSTEM {overall.upper()}</span>
    </div>
    """, unsafe_allow_html=True)

    # Component health
    components = health.get('components', {})
    if components:
        st.markdown("#### Component Health")
        comp_cols = st.columns(min(len(components), 5)) if components else []
        for idx, (comp, comp_status) in enumerate(components.items()):
            cc = health_colors.get(comp_status, '#888')
            with comp_cols[idx % len(comp_cols)]:
                st.markdown(f"""
                <div style="text-align:center; padding:12px; background:rgba(255,255,255,0.03);
                     border-radius:8px; border:1px solid {cc}44;">
                    <div style="font-size:13px; font-weight:600; color:#ccc;">{comp}</div>
                    <div style="font-size:16px; font-weight:700; color:{cc};">{comp_status.upper()}</div>
                </div>
                """, unsafe_allow_html=True)

    # API health
    api = health.get('api_health', {})
    if api:
        st.markdown("#### API Health")
        api_cols = st.columns(len(api))
        for idx, (endpoint, info) in enumerate(api.items()):
            ac = health_colors.get(info.get('status', 'unknown'), '#888')
            with api_cols[idx]:
                st.metric(endpoint.replace('fyers_', '').title(),
                          info.get('status', 'unknown').upper(),
                          f"{info.get('latency_ms', 0):.0f}ms")

    # Orphan orders & snapshots
    o1, o2 = st.columns(2)
    with o1:
        st.metric("Orphan Orders", health.get('orphan_orders', 0))
    with o2:
        st.metric("Snapshots", health.get('snapshots', 0))

    # Recovery log
    recovery = health.get('recovery_log', [])
    if recovery:
        st.markdown("#### Recovery Log")
        for r in recovery[-5:]:
            st.caption(f"🔧 {r.get('time', '')[:19]} — {r.get('action', '')} "
                       f"({r.get('discrepancies', 0)} discrepancies)")


# ============================================================================
# WIN RATE LAB — Dedicated tab for improving strategy win percentage
# ============================================================================

def render_wr_lab():
    """
    Win Rate Lab — Diagnose, analyze, and iteratively improve win rate.
    Features:
      1. Score-WR Correlation chart
      2. Loss Autopsy (deep analysis of losing trades)
      3. Auto-Fix Engine (iterative parameter tightening)
      4. Regime & Entry Type Filter (block losing combos)
      5. What-If Simulator (test param changes without full backtest)
    """
    connected = st.session_state.get('authenticated', False)
    if not connected:
        st.info("Connect to Fyers first (use the auth section above).")
        return

    fyers = st.session_state.get('fyers_client')
    store = get_strategy_store()

    st.markdown("### Win Rate Improvement Lab")
    st.caption("Analyze what's causing losses and iteratively improve until target WR is reached.")

    # ── Data Source Selection ──
    st.markdown("---")
    data_src = st.radio("Data Source", [
        "Run Fresh Backtest", "Last Backtest Results", "Upload CSV"
    ], horizontal=True, key="wrlab_src")

    df_data = None
    trades_data = None

    if data_src == "Last Backtest Results":
        bt_r = st.session_state.get('bt_results')
        if bt_r and bt_r.get('trades'):
            trades_data = bt_r['trades']
            st.success(f"Loaded {len(trades_data)} trades from last backtest")
        else:
            st.warning("No backtest results available. Run a backtest first or select another source.")
            return

    elif data_src == "Upload CSV":
        uploaded = st.file_uploader("Upload OHLC CSV (5-min data with date/open/high/low/close/volume)",
                                     type=['csv'], key="wrlab_csv")
        if uploaded:
            try:
                df_data = pd.read_csv(uploaded, parse_dates=True)
                # Normalize column names
                col_map = {}
                for c in df_data.columns:
                    cl = c.lower().strip()
                    if cl in ('datetime', 'timestamp', 'time'):
                        col_map[c] = 'date'
                    elif cl in ('open', 'high', 'low', 'close', 'volume'):
                        col_map[c] = cl
                df_data.rename(columns=col_map, inplace=True)
                if 'date' in df_data.columns:
                    df_data['date'] = pd.to_datetime(df_data['date'])
                st.success(f"Loaded {len(df_data)} bars from CSV")
            except Exception as e:
                st.error(f"Error reading CSV: {e}")
                return
        else:
            st.info("Upload a CSV file to proceed.")
            return

    elif data_src == "Run Fresh Backtest":
        wc1, wc2, wc3 = st.columns(3)
        with wc1:
            selectable = {k: v for k, v in PRESET_INSTRUMENTS.items() if v is not None}
            sel_inst = st.selectbox("Instrument", list(PRESET_INSTRUMENTS.keys()),
                                    index=1, key="wrlab_inst")
        with wc2:
            sel_tf = st.selectbox("Timeframe", list(TIMEFRAMES.keys()), index=2, key="wrlab_tf")
        with wc3:
            sel_period = st.selectbox("Period", list(PERIODS.keys()), index=5, key="wrlab_period")

        wrlab_symbol = selectable.get(sel_inst)
        wrlab_tf_val = TIMEFRAMES[sel_tf]
        wrlab_period_days = PERIODS[sel_period]

        if st.button("Fetch & Run Initial Backtest", type="primary", key="wrlab_fetch"):
            if wrlab_symbol and fyers:
                prog = st.progress(0, text="Fetching data...")
                df_data = fetch_data(fyers, wrlab_symbol, wrlab_period_days, wrlab_tf_val)
                if df_data is not None and len(df_data) >= 100:
                    prog.progress(30, text="Running backtest...")
                    profile_key = get_profile_key(wrlab_symbol)
                    kw = store.get_backtest_kwargs()
                    trades_r, equity_r, _, _ = run_backtest(df_data, inst_name=profile_key, **kw)
                    trades_data = trades_r
                    st.session_state['wrlab_df'] = df_data
                    st.session_state['wrlab_trades'] = trades_data
                    st.session_state['wrlab_symbol'] = wrlab_symbol
                    prog.progress(100, text="Done!")
                    prog.empty()
                else:
                    prog.empty()
                    st.error("Not enough data fetched. Try shorter period.")
                    return

        # Check session state for previously fetched data
        if trades_data is None:
            trades_data = st.session_state.get('wrlab_trades')
            df_data = st.session_state.get('wrlab_df')

    if trades_data is None or len(trades_data) == 0:
        if data_src == "Run Fresh Backtest":
            st.info("Click 'Fetch & Run' to start analysis.")
        return

    # ══════════════════════════════════════════════════════════════════
    # ANALYSIS SECTION
    # ══════════════════════════════════════════════════════════════════
    tdf = pd.DataFrame(trades_data)
    total = len(tdf)
    wins = int((tdf['result'] == 'WIN').sum()) if 'result' in tdf.columns else 0
    losses = int((tdf['result'] == 'LOSS').sum()) if 'result' in tdf.columns else 0
    wr = (wins / total * 100) if total > 0 else 0

    # ── Current WR Summary ──
    st.markdown("---")
    target_wr = st.slider("Target Win Rate %", 50, 95, 85, 5, key="wrlab_target")

    m1, m2, m3, m4, m5 = st.columns(5)
    wr_delta = wr - target_wr
    m1.metric("Current WR", f"{wr:.1f}%", f"{wr_delta:+.1f}% vs target")
    m2.metric("Trades", total)
    m3.metric("Wins / Losses", f"{wins} / {losses}")
    net_pnl = tdf['pnl_pct'].sum() if 'pnl_pct' in tdf.columns else 0
    m4.metric("Net P&L", f"{net_pnl:+.2f}%")
    pf = 0
    if 'pnl_pct' in tdf.columns:
        gp = tdf[tdf['pnl_pct'] > 0]['pnl_pct'].sum()
        gl = abs(tdf[tdf['pnl_pct'] < 0]['pnl_pct'].sum())
        pf = gp / gl if gl > 0 else 0
    m5.metric("Profit Factor", f"{pf:.2f}")

    if wr >= target_wr:
        st.success(f"Target reached! Current WR {wr:.1f}% >= {target_wr}%")

    # ── Sub-tabs for analysis ──
    wrlab_t1, wrlab_t2, wrlab_t3, wrlab_t4, wrlab_t5 = st.tabs([
        "Score Analysis", "Loss Autopsy", "Regime & Entry Filter",
        "Auto-Fix Engine", "Parameter Sensitivity"
    ])

    # ──────────────────────────────────────────────────────────────────
    # TAB 1: Score-WR Correlation
    # ──────────────────────────────────────────────────────────────────
    with wrlab_t1:
        st.markdown("#### Score vs Win Rate Correlation")
        st.caption("Shows which confidence score ranges produce winners vs losers. "
                   "Use this to set the optimal min_score threshold.")

        if 'score' in tdf.columns:
            # Create score buckets
            tdf_s = tdf.copy()
            tdf_s['score_bucket'] = pd.cut(tdf_s['score'], bins=range(0, 105, 5),
                                            labels=[f"{i}-{i+5}" for i in range(0, 100, 5)])

            bucket_stats = []
            for bucket in tdf_s['score_bucket'].dropna().unique():
                sub = tdf_s[tdf_s['score_bucket'] == bucket]
                if len(sub) == 0:
                    continue
                w = (sub['result'] == 'WIN').sum() if 'result' in sub.columns else 0
                b_wr = (w / len(sub) * 100) if len(sub) > 0 else 0
                avg_pnl = sub['pnl_pct'].mean() if 'pnl_pct' in sub.columns else 0
                bucket_stats.append({
                    'Score Range': str(bucket),
                    'Trades': len(sub),
                    'Win Rate%': round(b_wr, 1),
                    'Avg P&L%': round(avg_pnl, 4),
                    'sort_key': int(str(bucket).split('-')[0]) if '-' in str(bucket) else 0,
                })

            if bucket_stats:
                bdf = pd.DataFrame(bucket_stats).sort_values('sort_key')

                # Chart
                if PLOTLY_OK:
                    fig = go.Figure()
                    fig.add_trace(go.Bar(
                        x=bdf['Score Range'], y=bdf['Win Rate%'],
                        name='Win Rate %',
                        marker_color=[
                            'rgba(34,197,94,0.7)' if wr >= target_wr else
                            'rgba(234,179,8,0.7)' if wr >= 50 else
                            'rgba(239,68,68,0.7)'
                            for wr in bdf['Win Rate%']
                        ],
                    ))
                    fig.add_trace(go.Scatter(
                        x=bdf['Score Range'], y=bdf['Trades'],
                        name='Trade Count', yaxis='y2',
                        mode='lines+markers', line=dict(color='rgba(99,102,241,0.8)', width=2),
                    ))
                    fig.add_hline(y=target_wr, line_dash="dash",
                                  line_color="rgba(239,68,68,0.6)",
                                  annotation_text=f"Target {target_wr}%")
                    fig.update_layout(
                        yaxis=dict(title="Win Rate %", range=[0, 100]),
                        yaxis2=dict(title="Trade Count", overlaying='y', side='right'),
                        height=350, margin=dict(t=30, b=30),
                        legend=dict(orientation="h", yanchor="bottom", y=1.02),
                    )
                    st.plotly_chart(fig, use_container_width=True)

                # Table
                st.dataframe(bdf.drop(columns=['sort_key']), hide_index=True, width='stretch')

                # Recommendation
                high_wr_buckets = bdf[bdf['Win Rate%'] >= target_wr]
                if len(high_wr_buckets) > 0:
                    min_good_score = high_wr_buckets['sort_key'].min()
                    good_trades = int(high_wr_buckets['Trades'].sum())
                    st.info(f"Scores >= {min_good_score} achieve {target_wr}%+ WR "
                            f"({good_trades} trades). Consider setting min_score = {min_good_score}.")

                    if st.button(f"Apply min_score = {min_good_score}", key="wrlab_apply_score"):
                        store.update_params(min_score=int(min_good_score))
                        st.success(f"Updated min_score to {min_good_score} in Strategy Store!")
                else:
                    st.warning("No score bucket reaches target WR. "
                               "Strategy logic needs deeper improvement beyond score filtering.")
            else:
                st.info("No score bucket data available.")
        else:
            st.warning("Trade data does not contain 'score' column. Run a backtest to get scored trades.")

    # ──────────────────────────────────────────────────────────────────
    # TAB 2: Loss Autopsy
    # ──────────────────────────────────────────────────────────────────
    with wrlab_t2:
        st.markdown("#### Loss Autopsy — Why Trades Fail")
        st.caption("Deep breakdown of every losing trade to find patterns.")

        loss_df = tdf[tdf['result'] == 'LOSS'] if 'result' in tdf.columns else tdf[tdf.get('pnl_pct', pd.Series()) < 0]

        if len(loss_df) == 0:
            st.success("No losses to analyze!")
        else:
            la1, la2 = st.columns(2)

            # Exit Reason breakdown
            with la1:
                st.markdown("**Exit Reason Distribution (Losses)**")
                if 'exit_reason' in loss_df.columns:
                    exit_counts = loss_df['exit_reason'].value_counts()
                    exit_rows = []
                    for reason, count in exit_counts.items():
                        # Also check WR for this exit reason across ALL trades
                        all_with_reason = tdf[tdf['exit_reason'] == reason] if 'exit_reason' in tdf.columns else pd.DataFrame()
                        reason_wr = 0
                        if len(all_with_reason) > 0:
                            rw = (all_with_reason['result'] == 'WIN').sum()
                            reason_wr = rw / len(all_with_reason) * 100
                        exit_rows.append({
                            'Exit Reason': reason,
                            'Loss Count': count,
                            '% of Losses': f"{count/len(loss_df)*100:.0f}%",
                            'Overall WR%': f"{reason_wr:.0f}%",
                            'Action': 'BLOCK' if reason_wr < 30 else 'REVIEW' if reason_wr < 50 else 'OK',
                        })
                    st.dataframe(pd.DataFrame(exit_rows), hide_index=True, width='stretch')

            # Regime breakdown
            with la2:
                st.markdown("**Regime Distribution (Losses)**")
                if 'regime' in loss_df.columns:
                    regime_counts = loss_df['regime'].value_counts()
                    regime_rows = []
                    for regime, count in regime_counts.items():
                        all_with_regime = tdf[tdf['regime'] == regime] if 'regime' in tdf.columns else pd.DataFrame()
                        regime_wr = 0
                        if len(all_with_regime) > 0:
                            rw = (all_with_regime['result'] == 'WIN').sum()
                            regime_wr = rw / len(all_with_regime) * 100
                        regime_rows.append({
                            'Regime': regime,
                            'Loss Count': count,
                            '% of Losses': f"{count/len(loss_df)*100:.0f}%",
                            'Regime WR%': f"{regime_wr:.0f}%",
                            'Action': 'BLOCK' if regime_wr < 35 else 'CAUTION' if regime_wr < 50 else 'OK',
                        })
                    st.dataframe(pd.DataFrame(regime_rows), hide_index=True, width='stretch')
                else:
                    st.caption("No regime data in trades.")

            # Score distribution of losses vs wins
            st.markdown("---")
            st.markdown("**Score Distribution: Wins vs Losses**")
            if 'score' in tdf.columns:
                lc1, lc2 = st.columns(2)
                with lc1:
                    win_df = tdf[tdf['result'] == 'WIN']
                    avg_win_score = win_df['score'].mean() if len(win_df) > 0 else 0
                    avg_loss_score = loss_df['score'].mean() if len(loss_df) > 0 else 0
                    st.metric("Avg Winner Score", f"{avg_win_score:.1f}")
                    st.metric("Avg Loser Score", f"{avg_loss_score:.1f}")
                    score_gap = avg_win_score - avg_loss_score
                    st.metric("Score Gap", f"{score_gap:+.1f}",
                              "Good separation" if score_gap > 10 else "Weak — scoring needs work")

                with lc2:
                    if PLOTLY_OK:
                        fig2 = go.Figure()
                        if len(win_df) > 0:
                            fig2.add_trace(go.Histogram(
                                x=win_df['score'], name='Winners',
                                marker_color='rgba(34,197,94,0.6)', nbinsx=20,
                            ))
                        if len(loss_df) > 0:
                            fig2.add_trace(go.Histogram(
                                x=loss_df['score'], name='Losers',
                                marker_color='rgba(239,68,68,0.6)', nbinsx=20,
                            ))
                        fig2.update_layout(
                            barmode='overlay', height=250,
                            margin=dict(t=20, b=20),
                            xaxis_title="Score", yaxis_title="Count",
                        )
                        st.plotly_chart(fig2, use_container_width=True)

            # Time-of-day for losses
            st.markdown("**Time-of-Day Loss Heatmap**")
            time_col = 'entry_time' if 'entry_time' in loss_df.columns else ('date' if 'date' in loss_df.columns else None)
            if time_col:
                try:
                    loss_hours = pd.to_datetime(loss_df[time_col]).dt.hour
                    hour_loss_count = loss_hours.value_counts().sort_index()
                    all_hours = pd.to_datetime(tdf[time_col]).dt.hour
                    hour_total = all_hours.value_counts().sort_index()

                    hour_wr_data = []
                    for h in sorted(set(all_hours)):
                        h_total = int(hour_total.get(h, 0))
                        h_losses = int(hour_loss_count.get(h, 0))
                        h_wins = h_total - h_losses
                        h_wr = (h_wins / h_total * 100) if h_total > 0 else 0
                        hour_wr_data.append({
                            'Hour': f"{h:02d}:00",
                            'Total': h_total,
                            'Losses': h_losses,
                            'WR%': round(h_wr, 1),
                        })
                    hdf = pd.DataFrame(hour_wr_data)
                    if PLOTLY_OK and len(hdf) > 0:
                        fig3 = go.Figure(go.Bar(
                            x=hdf['Hour'], y=hdf['WR%'],
                            marker_color=[
                                'rgba(34,197,94,0.7)' if w >= 60 else
                                'rgba(234,179,8,0.7)' if w >= 40 else
                                'rgba(239,68,68,0.7)'
                                for w in hdf['WR%']
                            ],
                        ))
                        fig3.add_hline(y=target_wr, line_dash="dash", line_color="red",
                                       annotation_text=f"Target {target_wr}%")
                        fig3.update_layout(height=250, margin=dict(t=20, b=20),
                                           yaxis=dict(title="WR%", range=[0, 100]),
                                           xaxis_title="Hour (IST)")
                        st.plotly_chart(fig3, use_container_width=True)
                    st.dataframe(hdf, hide_index=True, width='stretch')
                except Exception:
                    st.caption("Could not parse time data for hourly analysis.")

    # ──────────────────────────────────────────────────────────────────
    # TAB 3: Regime & Entry Type Filter
    # ──────────────────────────────────────────────────────────────────
    with wrlab_t3:
        st.markdown("#### Regime & Entry Type Performance Matrix")
        st.caption("Identify which regime × entry type combinations to keep vs block.")

        if 'regime' in tdf.columns and 'type' in tdf.columns:
            # Build matrix
            regimes = sorted(tdf['regime'].dropna().unique())
            entry_types = sorted(tdf['type'].dropna().unique())

            matrix_rows = []
            for regime in regimes:
                for etype in entry_types:
                    sub = tdf[(tdf['regime'] == regime) & (tdf['type'] == etype)]
                    if len(sub) == 0:
                        continue
                    w = (sub['result'] == 'WIN').sum() if 'result' in sub.columns else 0
                    combo_wr = (w / len(sub) * 100) if len(sub) > 0 else 0
                    avg_pnl = sub['pnl_pct'].mean() if 'pnl_pct' in sub.columns else 0
                    matrix_rows.append({
                        'Regime': regime,
                        'Entry Type': etype,
                        'Trades': len(sub),
                        'Win Rate%': round(combo_wr, 1),
                        'Avg P&L%': round(avg_pnl, 4),
                        'Status': 'BLOCK' if combo_wr < 35 and len(sub) >= 3 else
                                  'WEAK' if combo_wr < 50 else
                                  'GOOD' if combo_wr >= target_wr else 'OK',
                    })

            if matrix_rows:
                mdf = pd.DataFrame(matrix_rows).sort_values('Win Rate%', ascending=True)

                # Highlight bad combos
                def _color_status(val):
                    if val == 'BLOCK':
                        return 'background-color: rgba(239,68,68,0.2); color: red; font-weight: bold'
                    elif val == 'WEAK':
                        return 'background-color: rgba(234,179,8,0.15); color: orange'
                    elif val == 'GOOD':
                        return 'background-color: rgba(34,197,94,0.15); color: green'
                    return ''

                try:
                    styled = mdf.style.map(_color_status, subset=['Status'])
                except AttributeError:
                    styled = mdf.style.applymap(_color_status, subset=['Status'])
                st.dataframe(styled, hide_index=True, width='stretch', height=400)

                # Show impact of blocking bad combos
                blocked = mdf[mdf['Status'] == 'BLOCK']
                if len(blocked) > 0:
                    blocked_trades = int(blocked['Trades'].sum())
                    # Simulate WR without blocked trades
                    remaining = total - blocked_trades
                    blocked_losses = 0
                    for _, row in blocked.iterrows():
                        sub = tdf[(tdf['regime'] == row['Regime']) & (tdf['type'] == row['Entry Type'])]
                        blocked_losses += (sub['result'] == 'LOSS').sum() if 'result' in sub.columns else 0
                    new_losses = losses - blocked_losses
                    new_wins = wins  # wins stay (we only removed predominantly losing combos)
                    new_total = remaining
                    new_wr = (new_wins / new_total * 100) if new_total > 0 else 0

                    st.markdown("---")
                    st.markdown(f"**Projected Impact of Blocking {len(blocked)} Bad Combos:**")
                    ip1, ip2, ip3 = st.columns(3)
                    ip1.metric("Trades Removed", blocked_trades)
                    ip2.metric("New WR (projected)", f"{new_wr:.1f}%", f"{new_wr - wr:+.1f}%")
                    ip3.metric("Trades Remaining", new_total)

                    if st.button("Block These Combos (add to rules)", type="primary", key="wrlab_block_combos"):
                        # Save blocked combos to a config file
                        blocked_file = os.path.join(str(project_root()), 'blocked_combos.json')
                        existing_blocks = []
                        if os.path.exists(blocked_file):
                            with open(blocked_file) as f:
                                existing_blocks = json.load(f)
                        for _, row in blocked.iterrows():
                            block_entry = {'regime': row['Regime'], 'entry_type': row['Entry Type'],
                                           'wr': row['Win Rate%'], 'trades': int(row['Trades'])}
                            if block_entry not in existing_blocks:
                                existing_blocks.append(block_entry)
                        atomic_write_json(blocked_file, existing_blocks, indent=2)
                        st.success(f"Saved {len(blocked)} blocked combos to blocked_combos.json")
            else:
                st.info("Not enough data for regime × entry type matrix.")
        else:
            cols_avail = list(tdf.columns)
            st.warning(f"Need 'regime' and 'type' columns. Available: {cols_avail}")

    # ──────────────────────────────────────────────────────────────────
    # TAB 4: Auto-Fix Engine
    # ──────────────────────────────────────────────────────────────────
    with wrlab_t4:
        st.markdown("#### Auto-Fix Engine — Iterative WR Improvement")
        st.caption("Runs multiple backtest iterations, tightening parameters each round "
                   "until target WR is reached. Uses the same logic as run_optimize_85.py.")

        if df_data is None:
            df_data = st.session_state.get('wrlab_df')

        if df_data is None:
            st.warning("Need raw OHLC data for Auto-Fix. Use 'Run Fresh Backtest' or 'Upload CSV' as data source.")
        else:
            af1, af2 = st.columns(2)
            with af1:
                max_iters = st.slider("Max Iterations", 3, 15, 10, key="wrlab_max_iter")
            with af2:
                min_trades = st.slider("Min Trades Required", 10, 50, 20, key="wrlab_min_trades")

            if st.button("Run Auto-Fix Loop", type="primary", key="wrlab_autofix"):
                profile_key = get_profile_key(
                    st.session_state.get('wrlab_symbol', 'NSE:NIFTY50-INDEX'))

                # Starting params from store
                params = {
                    'sl_atr_mult': store.params.get('sl_atr_mult', 2.0),
                    'tp1_mult': store.params.get('tp1_mult', 2.0),
                    'tp2_mult': store.params.get('tp2_mult', 3.0),
                    'max_mult': store.params.get('max_mult', 4.5),
                    'min_confluence': store.params.get('min_confluence', 3),
                    'max_daily_losses': store.params.get('max_daily_losses', 3),
                    'stale_bars': store.params.get('stale_bars', 45),
                    'bias_lock_bars': store.params.get('bias_lock_bars', 6),
                    'trail_atr_mult': store.params.get('trail_atr_mult', 1.2),
                    'trail_grace': store.params.get('trail_grace', 3),
                    'min_score': store.params.get('min_score', 50),
                    'min_conf_tl': store.params.get('min_conf_tl', 3),
                    'min_adx': store.params.get('min_adx', 12),
                    'trama_filter': False,
                    'rsi_guard': True,
                    'realistic_mode': True,
                    'learning_enabled': False,
                }

                progress = st.progress(0, text="Starting optimization...")
                iteration_log = []
                best_wr = 0
                best_params = params.copy()

                for iteration in range(1, max_iters + 1):
                    pct = int((iteration / max_iters) * 100)
                    progress.progress(pct, text=f"Iteration {iteration}/{max_iters}...")

                    trades_i, equity_i, _, _ = run_backtest(
                        df_data, inst_name=profile_key, capital=100000, risk_pct=1.5, **params)

                    if not trades_i:
                        params['min_score'] = max(params['min_score'] - 5, 30)
                        params['min_adx'] = max(params['min_adx'] - 3, 8)
                        iteration_log.append({
                            'Iter': iteration, 'Trades': 0, 'WR%': 0,
                            'Action': 'Relaxed filters (no trades)',
                        })
                        continue

                    wins_i = sum(1 for t in trades_i if t.get('result') == 'WIN')
                    losses_i = sum(1 for t in trades_i if t.get('result') == 'LOSS')
                    wr_i = (wins_i / len(trades_i) * 100) if trades_i else 0

                    # Track best
                    if wr_i > best_wr and len(trades_i) >= min_trades:
                        best_wr = wr_i
                        best_params = params.copy()

                    # Check target
                    if wr_i >= target_wr and len(trades_i) >= min_trades:
                        iteration_log.append({
                            'Iter': iteration, 'Trades': len(trades_i),
                            'WR%': round(wr_i, 1), 'Action': f'TARGET REACHED!',
                        })
                        break

                    # ── Analyze and adjust ──
                    actions = []

                    # Score analysis
                    loss_scores = [t.get('score', 0) for t in trades_i if t.get('result') == 'LOSS']
                    win_scores = [t.get('score', 0) for t in trades_i if t.get('result') == 'WIN']
                    if loss_scores and win_scores:
                        avg_ls = sum(loss_scores) / len(loss_scores)
                        avg_ws = sum(win_scores) / len(win_scores)
                        if avg_ls < avg_ws - 5:
                            new_min = int(avg_ls + (avg_ws - avg_ls) * 0.4)
                            params['min_score'] = max(params['min_score'], new_min)
                            actions.append(f"min_score→{params['min_score']}")

                    # SL analysis
                    sl_exits = [t for t in trades_i if t.get('exit_reason') == 'SL']
                    if len(sl_exits) > len(trades_i) * 0.3:
                        params['sl_atr_mult'] = min(params['sl_atr_mult'] + 0.5, 4.0)
                        actions.append(f"sl_atr→{params['sl_atr_mult']}")

                    # Time-SL analysis
                    tsl_exits = [t for t in trades_i if t.get('exit_reason') == 'TIME_SL']
                    tsl_losses = [t for t in tsl_exits if t.get('result') == 'LOSS']
                    if tsl_losses and len(tsl_losses) > len(tsl_exits) * 0.6:
                        params['stale_bars'] = min(params['stale_bars'] + 5, 60)
                        actions.append(f"stale_bars→{params['stale_bars']}")

                    # Progressive score raise
                    gap = target_wr - wr_i
                    score_bump = min(int(gap / 10), 5)
                    if score_bump > 0:
                        params['min_score'] = min(params['min_score'] + score_bump, 75)
                        actions.append(f"score+{score_bump}→{params['min_score']}")

                    # Confluence raise if WR very low
                    if wr_i < 50:
                        params['min_confluence'] = min(params['min_confluence'] + 1, 7)
                        actions.append(f"confluence→{params['min_confluence']}")

                    # Aggressive after iter 5
                    if iteration >= 5 and wr_i < 60:
                        params['min_score'] = min(params['min_score'] + 3, 80)
                        params['min_confluence'] = min(params['min_confluence'] + 1, 8)
                        actions.append("AGGRESSIVE tighten")

                    iteration_log.append({
                        'Iter': iteration, 'Trades': len(trades_i),
                        'WR%': round(wr_i, 1),
                        'Action': ', '.join(actions) if actions else 'No change',
                    })

                progress.progress(100, text="Complete!")
                progress.empty()

                # Display results
                st.markdown("---")
                st.markdown("**Optimization Progress:**")
                log_df = pd.DataFrame(iteration_log)
                st.dataframe(log_df, hide_index=True, width='stretch')

                # Summary
                r1, r2 = st.columns(2)
                with r1:
                    st.metric("Best WR Achieved", f"{best_wr:.1f}%",
                              f"{best_wr - wr:+.1f}% improvement")
                with r2:
                    reached = best_wr >= target_wr
                    st.metric("Target Status",
                              "REACHED" if reached else "NOT REACHED",
                              f"Target was {target_wr}%")

                # Show best params
                st.markdown("**Best Parameters Found:**")
                param_display = {k: v for k, v in best_params.items()
                                 if k not in ('trama_filter', 'rsi_guard', 'realistic_mode', 'learning_enabled')}
                st.json(param_display)

                # Apply button — applies AND re-runs backtest with new params
                if st.button("Apply & Re-Run with New Params", type="primary", key="wrlab_apply_best"):
                    store.update_params(**best_params)
                    # Re-run backtest immediately with new params to update all tabs
                    rerun_kw = {k: v for k, v in best_params.items()
                                if k not in ('realistic_mode', 'learning_enabled')}
                    rerun_kw['realistic_mode'] = True
                    trades_new, eq_new, _, _ = run_backtest(
                        df_data, inst_name=profile_key, capital=100000, risk_pct=1.5,
                        **rerun_kw)
                    # Update session state so all analysis tabs refresh
                    st.session_state['wrlab_trades'] = trades_new
                    new_wins = sum(1 for t in trades_new if t.get('result') == 'WIN')
                    new_wr_val = (new_wins / len(trades_new) * 100) if trades_new else 0
                    st.success(f"Applied & re-ran! New result: {len(trades_new)} trades, "
                               f"{new_wr_val:.1f}% WR")
                    st.rerun()

                # Store for re-use
                st.session_state['wrlab_best_params'] = best_params
                st.session_state['wrlab_best_wr'] = best_wr

    # ──────────────────────────────────────────────────────────────────
    # TAB 5: Parameter Sensitivity
    # ──────────────────────────────────────────────────────────────────
    with wrlab_t5:
        st.markdown("#### Parameter Sensitivity Analysis")
        st.caption("See how individual parameters affect win rate. "
                   "Pick two params to generate a WR heatmap.")

        if df_data is None:
            df_data = st.session_state.get('wrlab_df')

        if df_data is None:
            st.warning("Need raw OHLC data. Use 'Run Fresh Backtest' or 'Upload CSV'.")
        else:
            ps1, ps2 = st.columns(2)
            param_options = {
                'min_score': ('Min Score', 30, 75, 5),
                'min_confluence': ('Min Confluence', 2, 7, 1),
                'sl_atr_mult': ('SL ATR Mult', 1.0, 4.0, 0.5),
                'tp1_mult': ('TP1 Mult', 1.0, 3.0, 0.5),
                'tp2_mult': ('TP2 Mult', 2.0, 5.0, 0.5),
                'min_adx': ('Min ADX', 8, 25, 3),
                'stale_bars': ('Stale Bars', 20, 60, 10),
            }

            with ps1:
                param_x = st.selectbox("X-axis Parameter",
                                        list(param_options.keys()),
                                        index=0, key="wrlab_px")
            with ps2:
                param_y = st.selectbox("Y-axis Parameter",
                                        [k for k in param_options.keys() if k != param_x],
                                        index=0, key="wrlab_py")

            px_label, px_min, px_max, px_step = param_options[param_x]
            py_label, py_min, py_max, py_step = param_options[param_y]

            # Generate ranges
            px_vals = []
            v = px_min
            while v <= px_max:
                px_vals.append(round(v, 2) if isinstance(v, float) else v)
                v += px_step
            py_vals = []
            v = py_min
            while v <= py_max:
                py_vals.append(round(v, 2) if isinstance(v, float) else v)
                v += py_step

            total_combos = len(px_vals) * len(py_vals)
            st.caption(f"Grid: {len(px_vals)} x {len(py_vals)} = {total_combos} combinations")

            if total_combos > 100:
                st.warning("Too many combinations. Reduce range or increase step.")
            elif st.button("Generate Heatmap", type="primary", key="wrlab_heatmap"):
                profile_key = get_profile_key(
                    st.session_state.get('wrlab_symbol', 'NSE:NIFTY50-INDEX'))
                base_kw = store.get_backtest_kwargs()

                heatmap_data = np.zeros((len(py_vals), len(px_vals)))
                trades_data_hm = np.zeros((len(py_vals), len(px_vals)))

                prog_hm = st.progress(0, text="Computing heatmap...")
                combo_idx = 0

                for yi, yv in enumerate(py_vals):
                    for xi, xv in enumerate(px_vals):
                        combo_idx += 1
                        prog_hm.progress(int(combo_idx / total_combos * 100),
                                          text=f"Testing {combo_idx}/{total_combos}...")
                        kw = dict(base_kw)
                        kw[param_x] = xv
                        kw[param_y] = yv
                        trades_hm, _, _, _ = run_backtest(df_data, inst_name=profile_key, **kw)
                        if trades_hm:
                            w_hm = sum(1 for t in trades_hm if t.get('result') == 'WIN')
                            heatmap_data[yi, xi] = (w_hm / len(trades_hm) * 100)
                            trades_data_hm[yi, xi] = len(trades_hm)
                        else:
                            heatmap_data[yi, xi] = 0

                prog_hm.progress(100, text="Done!")
                prog_hm.empty()

                # Display heatmap
                if PLOTLY_OK:
                    fig_hm = go.Figure(data=go.Heatmap(
                        z=heatmap_data,
                        x=[str(v) for v in px_vals],
                        y=[str(v) for v in py_vals],
                        colorscale='RdYlGn',
                        zmin=0, zmax=100,
                        text=np.round(heatmap_data, 1),
                        texttemplate="%{text}%",
                        colorbar=dict(title="WR%"),
                    ))
                    fig_hm.update_layout(
                        xaxis_title=px_label,
                        yaxis_title=py_label,
                        height=400,
                        margin=dict(t=30, b=30),
                    )
                    st.plotly_chart(fig_hm, use_container_width=True)

                    # Find best cell
                    best_idx = np.unravel_index(np.argmax(heatmap_data), heatmap_data.shape)
                    best_wr_hm = heatmap_data[best_idx]
                    best_x = px_vals[best_idx[1]]
                    best_y = py_vals[best_idx[0]]
                    best_trades_hm = int(trades_data_hm[best_idx])

                    st.success(f"Best: {px_label}={best_x}, {py_label}={best_y} "
                               f"→ WR={best_wr_hm:.1f}% ({best_trades_hm} trades)")

                    if st.button(f"Apply ({px_label}={best_x}, {py_label}={best_y})",
                                 type="primary", key="wrlab_apply_hm"):
                        store.update_params(**{param_x: best_x, param_y: best_y})
                        st.success("Applied heatmap-optimal params to Strategy Store!")


# ============================================================================
# LEARNING DASHBOARD (V9.0)
# ============================================================================

def render_learning_dashboard():
    """Render the V9.0 Self-Learning Engine dashboard tab."""
    st.markdown("### Self-Learning Engine")

    if not _HAS_LEARNING:
        st.warning("Self-learning engine not available. Ensure `uimp_v9_learning_engine.py` is in the same directory.")
        return

    # ════════════════════════════════════════════════════════════════════════
    # UNIFIED INGESTION & STRATEGY IMPROVEMENT
    # ════════════════════════════════════════════════════════════════════════

    from uimp.strategy.learning_orchestrator import LearningOrchestrator

    if 'learning_orch' not in st.session_state:
        st.session_state['learning_orch'] = LearningOrchestrator()

    orch = st.session_state['learning_orch']
    summary = orch.get_summary()

    # ── Header & Status Cards ──
    st.markdown(
        "The learning engine ingests trade data from **Backtest, Paper Trade, and Auto Trade**, "
        "detects patterns in winners and losers, and automatically improves the strategy parameters."
    )

    sc1, sc2, sc3, sc4 = st.columns(4)
    sc1.metric("Total Trades", summary['overall']['total'])
    sc2.metric("Win Rate", f"{summary['overall']['win_rate']:.1f}%")
    sc3.metric("Strategies Tracked", summary['total_strategies'])
    sc4.metric("Rule Adaptations", summary['adaptation_count'])

    # ── Ingestion Section ──
    st.markdown("---")
    st.markdown("#### 🔄 Trade Data Ingestion")

    ic1, ic2 = st.columns([1, 3])
    with ic1:
        if st.button("🔄 Sync All Trade Data", type="primary", key="learn_sync_all",
                     help="Ingest trades from Backtest CSVs, Paper Trade, Auto Trade, and trade DB"):
            with st.spinner("Ingesting trade data from all sources..."):
                stats = orch.ingest_all_sources()
                st.success(
                    f"✅ Ingested {stats['total_new']} new trades:\n"
                    f"- Backtest: {stats['backtest_trades']}\n"
                    f"- Paper: {stats['paper_trades']}\n"
                    f"- Auto: {stats['auto_trades']}\n"
                    f"- TradeDB: {stats['tradedb_trades']}\n"
                    f"- Skipped (duplicates): {stats['total_skipped']}"
                )
                st.rerun()

    with ic2:
        sources = summary['sources']
        st.markdown(
            "**Trades by source:**  \n"
            f"📊 Backtest: **{sources.get('backtest', 0)}** · "
            f"🟡 Paper: **{sources.get('paper', 0)}** · "
            f"🟢 Auto: **{sources.get('auto', 0)}** · "
            f"💾 TradeDB: **{sources.get('tradedb', 0)}**"
        )
        if summary['last_ingest']:
            st.caption(f"Last sync: {summary['last_ingest'][:19]}")

    # ── Auto-Apply Rules Section ──
    st.markdown("---")
    st.markdown("#### 🎯 Strategy Auto-Improvement")

    rules = summary['rules']
    rc1, rc2, rc3 = st.columns(3)
    rc1.metric("Blocked Strategies", len(rules.get('blocked_strategies', [])))
    rc2.metric("Boosted Strategies", len(rules.get('boosted_strategies', [])))
    rc3.metric("Blocked Times", len(rules.get('blocked_times', [])))

    if summary['overall']['total'] >= 10:
        if st.button("🚀 Apply Learned Rules to Strategy", type="primary", key="learn_apply_rules",
                     help="Auto-update strategy parameters based on what the engine has learned"):
            store = get_strategy_store()
            result = orch.auto_apply_learned_rules(store.params)
            if result['changes']:
                store.update_params(**result['params'])
                st.success("✅ Strategy improved with learned rules:")
                for change in result['changes']:
                    st.markdown(f"- {change}")
            else:
                st.info("No new rule changes to apply (system is already optimized).")
    else:
        st.info(
            f"Need at least 10 trades to apply learned rules. "
            f"Currently have {summary['overall']['total']}."
        )

    # ══════════════════════════════════════════════════════════════════════
    # SMART SCAN & AUTO PAPER TRADE
    # ══════════════════════════════════════════════════════════════════════
    st.markdown("---")
    st.markdown("#### 🧠 Auto-Learn Mode")
    st.caption(
        "One click: scans ALL instruments, picks the best setups, starts paper trading, "
        "and learns from every trade to improve the strategy automatically."
    )

    learn_col1, learn_col2 = st.columns([2, 1])
    with learn_col1:
        scan_capital = st.number_input("Capital ₹", value=100000, step=25000, key="learn_scan_cap")
    with learn_col2:
        st.markdown("")  # spacer
        st.markdown("")

    # The main button — fully automatic
    if st.button("🚀 Auto-Scan & Start Learning", type="primary", key="learn_auto_btn",
                 help="Automatically scans all instruments, picks those with active markets, "
                      "and starts paper trading with learning enabled. No manual selection needed."):
        fyers = st.session_state.get('fyers_client')
        if not fyers:
            st.error("Connect to Fyers first (use the auth section in sidebar).")
        else:
            with st.spinner("🔍 Scanning all instruments for best setups..."):
                import time as _time
                ready_insts = []
                scan_log = []

                for inst_name, inst_data in INSTRUMENTS.items():
                    symbol = inst_data.get('spot_symbol')
                    exchange = inst_data.get('exchange', 'NSE')

                    # Check if market is open for this instrument
                    now_hhmm = int(datetime.now().strftime('%H%M'))
                    session = SESSION_TIMES.get(exchange, SESSION_TIMES['NSE'])
                    mkt_open = session.get('market_open', 915)
                    mkt_close = session.get('market_close', 1530)
                    is_open = mkt_open <= now_hhmm <= mkt_close

                    if not is_open:
                        scan_log.append(f"⚪ {inst_name} — market closed ({exchange} {mkt_open}-{mkt_close})")
                        continue

                    if not symbol:
                        # MCX instruments — still tradeable
                        if inst_data.get('is_mcx'):
                            ready_insts.append(inst_name)
                            scan_log.append(f"🟢 {inst_name} — MCX active, lot={inst_data['lot_size']}")
                        else:
                            scan_log.append(f"⚪ {inst_name} — no spot symbol")
                        continue

                    # Try to get a live quote to confirm data availability
                    try:
                        quote = fetch_live_quote(fyers, symbol)
                        if quote and float(quote.get('lp', 0) or 0) > 0:
                            spot = float(quote['lp'])
                            ready_insts.append(inst_name)
                            scan_log.append(f"🟢 {inst_name} — spot ₹{spot:,.0f}, lot={inst_data['lot_size']}")
                        else:
                            scan_log.append(f"🟡 {inst_name} — no quote available")
                    except Exception as e:
                        scan_log.append(f"🔴 {inst_name} — {str(e)[:40]}")

                # Display scan results
                st.markdown("##### Scan Results")
                for line in scan_log:
                    st.markdown(f"- {line}")

                if ready_insts:
                    # Auto-configure and start — store flags in helper keys
                    # to avoid conflicting with already-rendered widget keys
                    st.session_state['selected_instruments'] = ready_insts
                    st.session_state['learn_auto_started'] = True
                    st.session_state['learn_auto_instruments'] = ready_insts
                    st.session_state['learn_auto_capital'] = scan_capital

                    # These get applied on next rerun before Paper Trade widgets render
                    st.session_state['_learn_auto_check_insts'] = ready_insts
                    st.session_state['_learn_auto_enable_learning'] = True
                    st.session_state['_learn_auto_skip_gate'] = True

                    st.success(
                        f"✅ **{len(ready_insts)} instruments selected automatically:** "
                        f"{', '.join(ready_insts)}\n\n"
                        f"Go to **Paper Trade** tab → click **▶ Start Paper Trading**.\n"
                        f"Learning engine will analyze every trade and adapt the strategy."
                    )
                else:
                    st.warning(
                        "No instruments available right now. This could mean:\n"
                        "- Markets are closed (NSE: 09:15-15:30, MCX: 09:00-23:30)\n"
                        "- Fyers connection issue — try refreshing\n\n"
                        "Try again during market hours."
                    )

    # Show active learning status
    if st.session_state.get('learn_auto_started'):
        insts = st.session_state.get('learn_auto_instruments', [])
        st.markdown("---")
        st.markdown(f"**🧠 Learning active** on: {', '.join(insts)}")
        st.caption("The engine is collecting trade data and adapting rules. Check back after 5+ trades.")
        if st.button("⏹ Stop Learning Mode", key="learn_stop"):
            st.session_state['learn_auto_started'] = False
            st.session_state['_learn_auto_enable_learning'] = False
            st.info("Learning mode stopped. Review results below.")

    st.markdown("---")

    # Load trade memory
    memory = TradeMemory()
    overall = memory.get_overall_stats()

    if overall['total'] == 0:
        st.info("No trade data yet. The learning engine will start collecting data once trades are executed in Paper Trade or Auto Trade mode. "
                "You can also run a backtest with learning enabled to see simulated learning results.")

        # Show last backtest learning results if available
        if 'last_learning_info' in st.session_state:
            li = st.session_state['last_learning_info']
            st.markdown("#### Last Backtest Learning Results")
            c1, c2, c3, c4 = st.columns(4)
            ls = li.get('learning_stats', {})
            c1.metric("Trades Analyzed", ls.get('total', 0))
            c2.metric("Win Rate", f"{ls.get('win_rate', 0):.1f}%")
            c3.metric("Signals Blocked", li.get('learning_blocks', 0))
            c4.metric("Signals Approved", li.get('learning_approvals', 0))

            rules = li.get('adapted_rules', {})
            if rules:
                st.markdown("**Adapted Rules from Backtest:**")
                blocked = rules.get('blocked_strategies', [])
                boosted = rules.get('boosted_strategies', [])
                blocked_times = rules.get('blocked_times', [])
                if blocked:
                    st.error(f"Blocked strategies: {', '.join(blocked)}")
                if boosted:
                    st.success(f"Boosted strategies: {', '.join(boosted)}")
                if blocked_times:
                    st.warning(f"Blocked time slots: {', '.join(blocked_times)}")
                pref = rules.get('preferred_direction')
                if pref:
                    st.info(f"Preferred direction: {pref}")
        return

    # ── Overall Performance Summary ─────────────────────────────
    st.markdown("#### Overall Performance")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Total Trades", overall['total'])
    c2.metric("Win Rate", f"{overall['win_rate']:.1f}%",
              delta=f"{overall['win_rate'] - 50:+.1f}% vs 50%")
    c3.metric("Avg PnL/Trade", f"{overall['avg_pnl']:+.3f}%")
    c4.metric("Total PnL", f"{overall['total_pnl']:+.2f}%")

    # ── Learning Engine Rules ───────────────────────────────────
    learning = LearningEngine(memory)
    rules = learning.get_adapted_rules()

    st.markdown("#### Active Adapted Rules")
    col_a, col_b = st.columns(2)

    with col_a:
        blocked = rules.get('blocked_strategies', [])
        if blocked:
            st.error(f"**Blocked Strategies:** {', '.join(blocked)}")
        else:
            st.success("No strategies currently blocked")

        boosted = rules.get('boosted_strategies', [])
        if boosted:
            st.success(f"**Boosted Strategies:** {', '.join(boosted)}")

        blocked_times = rules.get('blocked_times', [])
        if blocked_times:
            st.warning(f"**Blocked Time Slots:** {', '.join(blocked_times)}")

    with col_b:
        pref = rules.get('preferred_direction')
        st.metric("Preferred Direction", pref or "None (balanced)")
        st.metric("Min Win Rate", f"{rules.get('min_win_rate', 55)}%")
        st.metric("Min Confidence", rules.get('min_confidence', 75))
        st.metric("Max Consecutive Losses", rules.get('max_consecutive_losses', 3))

    # ── Per-Strategy Performance ────────────────────────────────
    st.markdown("#### Strategy Performance")
    if memory.strategy_stats:
        strat_rows = []
        for strat, stats in memory.strategy_stats.items():
            total = stats.get('total', 0)
            if total == 0:
                continue
            wins = stats.get('wins', 0)
            wr = wins / total * 100
            status = "BLOCKED" if strat in rules.get('blocked_strategies', []) else \
                     "BOOSTED" if strat in rules.get('boosted_strategies', []) else "Active"
            strat_rows.append({
                'Strategy': strat,
                'Trades': total,
                'Wins': wins,
                'Losses': stats.get('losses', 0),
                'Win Rate': f"{wr:.1f}%",
                'Avg RR': f"{stats.get('avg_rr', 0):.2f}",
                'Total PnL': f"{stats.get('total_pnl', 0):+.2f}%",
                'Avg Bars': f"{stats.get('avg_bars', 0):.0f}",
                'Consec Losses': memory.get_strategy_consecutive_losses(strat),
                'Status': status,
            })
        if strat_rows:
            import pandas as pd
            strat_df = pd.DataFrame(strat_rows)
            st.dataframe(strat_df, width='stretch', hide_index=True)
    else:
        st.caption("No strategy data available yet.")

    # ── Per-Condition Performance ───────────────────────────────
    st.markdown("#### Market Condition Performance")
    if memory.condition_stats:
        cond_rows = []
        for cond_key, stats in memory.condition_stats.items():
            total = stats.get('total', 0)
            if total < 2:
                continue
            wins = stats.get('wins', 0)
            wr = wins / total * 100
            parts = cond_key.split('_')
            cond_rows.append({
                'Trend': parts[0] if len(parts) > 0 else '?',
                'VIX': parts[1] if len(parts) > 1 else '?',
                'Regime': parts[2] if len(parts) > 2 else '?',
                'Trades': total,
                'Win Rate': f"{wr:.1f}%",
                'PnL': f"{stats.get('total_pnl', 0):+.2f}%",
            })
        if cond_rows:
            import pandas as pd
            cond_df = pd.DataFrame(cond_rows).sort_values('Trades', ascending=False)
            st.dataframe(cond_df, width='stretch', hide_index=True)
    else:
        st.caption("No condition data available yet.")

    # ── Time-of-Day Performance ─────────────────────────────────
    st.markdown("#### Time-of-Day Performance")
    if memory.time_stats:
        time_rows = []
        for tb, stats in sorted(memory.time_stats.items()):
            total = stats.get('total', 0)
            if total < 2:
                continue
            wins = stats.get('wins', 0)
            wr = wins / total * 100
            status = "BLOCKED" if tb in rules.get('blocked_times', []) else "Active"
            time_rows.append({
                'Time': f"{tb[:2]}:{tb[2:]}" if len(tb) == 4 else tb,
                'Trades': total,
                'Win Rate': f"{wr:.1f}%",
                'PnL': f"{stats.get('total_pnl', 0):+.2f}%",
                'Status': status,
            })
        if time_rows:
            import pandas as pd
            time_df = pd.DataFrame(time_rows)
            st.dataframe(time_df, width='stretch', hide_index=True)
    else:
        st.caption("No time data available yet.")

    # ── Recent Adaptation Log ───────────────────────────────────
    st.markdown("#### Recent Rule Adaptations")
    if memory.adaptation_log:
        for entry in reversed(memory.adaptation_log[-15:]):
            ts = entry.get('timestamp', '')[:19]
            changes = entry.get('changes', [])
            for ch in changes:
                if 'BLOCKED' in ch:
                    st.markdown(f"- `{ts}` — :red[{ch}]")
                elif 'BOOSTED' in ch or 'UNBLOCKED' in ch:
                    st.markdown(f"- `{ts}` — :green[{ch}]")
                else:
                    st.markdown(f"- `{ts}` — {ch}")
    else:
        st.caption("No rule adaptations yet.")

    # ── Recent Trade Log with Mistakes/Learnings ────────────────
    st.markdown("#### Recent Trades (with Learning)")
    if memory.trades:
        recent = memory.trades[-20:]
        trade_rows = []
        for t in reversed(recent):
            trade_rows.append({
                'ID': t.get('trade_id', ''),
                'Date': str(t.get('date', ''))[:10],
                'Strategy': t.get('strategy', ''),
                'Dir': t.get('direction', ''),
                'Result': t.get('outcome', ''),
                'PnL%': f"{t.get('pnl_pct', 0):+.2f}",
                'RR': f"{t.get('rr_achieved', 0):.2f}",
                'Score': t.get('score', ''),
                'Conf': t.get('confluence', ''),
                'Mistake': t.get('mistake', '')[:50],
                'Learning': t.get('learning', '')[:50],
            })
        if trade_rows:
            import pandas as pd
            trades_df = pd.DataFrame(trade_rows)
            st.dataframe(trades_df, width='stretch', hide_index=True)
    else:
        st.caption("No trade history yet.")

    # ── Reset Button ────────────────────────────────────────────
    st.markdown("---")
    col_reset, col_space = st.columns([1, 3])
    with col_reset:
        if st.button("Reset Learning Memory", type="secondary"):
            memory.reset()
            memory.save()
            st.success("Learning memory has been reset. All trade history and adapted rules cleared.")
            st.rerun()


# ============================================================================
# DASHBOARD OVERVIEW
# ============================================================================


def render_dashboard_overview():
    """Main dashboard overview with key metrics, equity curve, and quick actions."""

    st.markdown("## 📊 Trading Dashboard")

    # ── Status Row ──
    col1, col2, col3, col4 = st.columns(4)

    # Read live status
    paper_status = {}
    algo_status = {}
    try:
        paper_st = load_status(PAPER_STATUS_SUFFIX)
        if paper_st:
            paper_status = paper_st
    except Exception:
        pass
    try:
        algo_st = _algo_primary_status()
        if algo_st:
            algo_status = algo_st
    except Exception:
        pass

    # Calculate totals from the canonical closed-trade snapshot, then overlay
    # active/open-position state from whichever lane is running.
    active_status = algo_status if algo_status.get('running') else paper_status
    active_mode = 'PAPER' if (active_status or {}).get('paper', True) else 'REAL'
    trades_snapshot = _monitor_trades_df(active_status, expected_mode=active_mode) if active_status else load_today_trades()
    total_pnl = 0
    total_trades = 0
    total_wins = 0
    total_losses = 0
    total_capital = 0
    instruments_data = _sync_instruments_with_trades(active_status.get('instruments', {}), trades_snapshot) if active_status else _sync_instruments_with_trades({}, trades_snapshot)
    for inst, data in instruments_data.items():
        total_pnl += float(data.get('daily_pnl', 0) or 0)
        total_trades += int(data.get('trades_today', 0) or 0)
        total_wins += int(data.get('daily_wins', 0) or 0)
        total_losses += int(data.get('daily_losses', 0) or 0)
        total_capital = max(total_capital, float(data.get('capital_total', 0) or 0))

    wr = (total_wins / total_trades * 100) if total_trades > 0 else 0
    mode = "🟢 LIVE" if active_status.get('running') and not active_status.get('paper') else \
           "🟡 PAPER" if active_status.get('running') else "⚪ IDLE"

    with col1:
        st.metric("Status", mode)
    with col2:
        st.metric("Today's P&L", f"₹{total_pnl:+,.0f}",
                  delta=f"{total_pnl/max(total_capital,1)*100:+.1f}%" if total_capital > 0 else None)
    with col3:
        st.metric("Trades Today", f"{total_trades}",
                  delta=f"{wr:.0f}% WR" if total_trades > 0 else None)
    with col4:
        st.metric("Capital", f"₹{total_capital:,.0f}" if total_capital > 0 else "Not set")

    st.markdown("---")

    # ── Instrument Cards ──
    if instruments_data:
        st.markdown("### Instrument Status")
        cols = st.columns(min(len(instruments_data), 4))
        for idx, (inst, data) in enumerate(instruments_data.items()):
            with cols[idx % len(cols)]:
                pnl = float(data.get('daily_pnl', 0) or 0)
                pos = data.get('position')
                trades_t = int(data.get('trades_today', 0) or 0)
                color = "🟢" if pnl > 0 else "🔴" if pnl < 0 else "⚪"

                st.markdown(f"""
                **{color} {inst}**
                P&L: ₹{pnl:+,.0f}
                Trades: {trades_t}
                Position: {'OPEN' if pos else 'FLAT'}
                """)

    st.markdown("---")

    # ── Quick Actions ──
    st.markdown("### Quick Actions")
    qa1, qa2, qa3, qa4 = st.columns(4)
    with qa1:
        if st.button("▶️ Start Paper Trade", key="dash_paper"):
            st.info("Go to Paper Trade tab to configure and start")
    with qa2:
        if st.button("🤖 Start Auto Trade", key="dash_algo"):
            st.info("Go to Auto Trade tab to configure and start")
    with qa3:
        if st.button("📈 Run Backtest", key="dash_bt"):
            st.info("Go to Backtest tab to run analysis")
    with qa4:
        if st.button("📋 View Reports", key="dash_reports"):
            st.info("Go to Reports tab for daily summaries")

    # ── Recent Trades Table ──
    completed = trades_snapshot.tail(10) if len(trades_snapshot) > 0 else pd.DataFrame()
    if len(completed) > 0:
        st.markdown("---")
        st.markdown("### Recent Trades")
        trade_rows = []
        for _, t in completed.iterrows():
            trade_rows.append({
                'Time': t.get('exit_time', t.get('entry_time', '')),
                'Instrument': t.get('instrument', ''),
                'Type': t.get('entry_type', ''),
                'Direction': t.get('direction', ''),
                'P&L': f"₹{float(t.get('net_pnl', t.get('pnl', 0)) or 0):+,.0f}",
                'Result': t.get('result', ''),
            })
        if trade_rows:
            st.dataframe(pd.DataFrame(trade_rows), use_container_width=True, hide_index=True)
    else:
        st.caption("No trades yet today. Start a paper or auto trade session.")


# ============================================================================
# SMART BRAIN
# ============================================================================

def _init_smart_brain():
    """Initialize Smart Brain components in session state on first access."""
    if 'smart_brain' in st.session_state:
        return st.session_state['smart_brain']
    from uimp.intelligence import (
        ContinuousLearningLoop, StrategyEvolution,
        DecisionExplainer, PerInstrumentTuner, MLTradeFilter,
    )
    store = get_strategy_store()
    st.session_state['smart_brain'] = {
        'loop': ContinuousLearningLoop(store, interval_minutes=30),
        'evolution': StrategyEvolution(store.params),
        'explainer': DecisionExplainer(),
        'tuner': PerInstrumentTuner(),
        'ml': MLTradeFilter(),
    }
    return st.session_state['smart_brain']


def render_smart_brain():
    """Render the Smart Brain tab — autonomous trading intelligence layer."""
    brain = _init_smart_brain()
    loop = brain['loop']
    evolution = brain['evolution']
    explainer = brain['explainer']
    tuner = brain['tuner']
    ml = brain['ml']

    st.markdown("### 🧠 Smart Brain")
    st.caption(
        "Autonomous strategy improvement layer — continuous learning, parameter "
        "evolution, ML filtering, and decision explanations all in one place."
    )
    st.warning(
        "⚠️ **No profit guarantees.** The Smart Brain helps adapt strategy parameters "
        "based on past trades. Past performance does not predict future results. "
        "Always validate changes in paper mode before going live."
    )

    # ── Status cards ────────────────────────────────────────────────────
    loop_status = loop.get_status()
    ev_summary = evolution.get_summary()
    ml_summary = ml.get_summary()

    total_changes = sum(len(c.get('changes', []) or []) for c in loop.cycle_log)

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        running_label = "🟢 Running" if loop_status['running'] else "⚪ Stopped"
        st.metric("Continuous Loop", running_label,
                  f"{loop_status['cycle_count']} cycles")
    with c2:
        gens = 0
        if ev_summary.get('last_evolution'):
            gens = sum(1 for v in ev_summary['variants']
                       if v.get('name', '').startswith('evolved_'))
        st.metric("Evolution Variants", str(ev_summary['n_variants']),
                  f"+{gens} evolved")
    with c3:
        ml_count = ml_summary.get('training_count', 0)
        st.metric("ML Training Samples", str(ml_count),
                  ml_summary.get('last_trained', 'never')[:10] if ml_summary.get('last_trained') else 'never')
    with c4:
        st.metric("Improvements Applied", str(total_changes),
                  "by continuous loop")

    st.markdown("---")

    # ── Continuous Learning ─────────────────────────────────────────────
    st.markdown("#### 🔄 Continuous Learning Loop")
    st.caption(
        "Every 30 minutes during market hours, ingests new trades from all "
        "sources and applies learned rule changes to your strategy."
    )

    col_a, col_b, col_c = st.columns([1, 1, 2])
    with col_a:
        if not loop_status['running']:
            if st.button("▶️ Start Loop", key="brain_loop_start", type="primary"):
                loop.start()
                st.rerun()
        else:
            if st.button("⏹ Stop Loop", key="brain_loop_stop"):
                loop.stop()
                st.rerun()
    with col_b:
        if st.button("⚡ Run Once", key="brain_loop_once"):
            with st.spinner("Running learning cycle…"):
                result = loop.run_cycle()
            if result.get('error'):
                st.error(f"Cycle failed: {result['error']}")
            else:
                st.success(
                    f"Cycle complete — {result['ingest_stats'].get('total_new', 0)} "
                    f"new trades, {len(result['changes'])} changes"
                )
    with col_c:
        market_state = "🟢 OPEN" if loop_status['is_market_open'] else "🔴 CLOSED"
        last = loop_status.get('last_run') or 'never'
        st.markdown(f"**Market:** {market_state}  |  **Last run:** `{last[:19] if last != 'never' else last}`")

    if loop_status.get('recent_cycles'):
        with st.expander(f"Recent cycles ({len(loop_status['recent_cycles'])})", expanded=False):
            for cycle in reversed(loop_status['recent_cycles']):
                ts = cycle.get('timestamp', '')[:19]
                ingest = cycle.get('ingest_stats', {})
                changes = cycle.get('changes', []) or []
                err = cycle.get('error')
                if err:
                    st.error(f"`{ts}` — {err}")
                elif changes:
                    st.markdown(f"`{ts}` — **{len(changes)} change(s):**")
                    for ch in changes:
                        st.markdown(f"  - {ch}")
                else:
                    st.caption(
                        f"`{ts}` — synced "
                        f"{ingest.get('total_new', 0)} new trades, no rule changes"
                    )

    st.markdown("---")

    # ── Strategy Evolution ──────────────────────────────────────────────
    st.markdown("#### 🧬 Strategy Evolution")
    st.caption(
        "Multi-armed-bandit population. Each variant logs its own trades. "
        "Bottom 50% gets replaced with mutations of top 50% on demand."
    )

    variants_data = ev_summary['variants']
    if variants_data:
        rows = []
        for v in variants_data:
            rows.append({
                'Variant': v['name'],
                'Trades': v['trades'],
                'Wins': v['wins'],
                'Losses': v['losses'],
                'Win Rate %': round(v['win_rate'], 1),
                'Avg PnL': round(v['avg_pnl'], 3),
                'Total PnL': round(v['total_pnl'], 2),
            })
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    best = ev_summary.get('best_variant')
    if best:
        st.success(
            f"🏆 Current best variant: **{best['name']}** "
            f"({best['wins']}/{best['trades_count']} wins, "
            f"avg PnL {best['total_pnl'] / max(1, best['trades_count']):.3f})"
        )
    else:
        st.caption("No variant has 5+ recorded trades yet — best cannot be selected.")

    col_e1, col_e2 = st.columns([1, 3])
    with col_e1:
        if st.button("🧬 Evolve Now", key="brain_evolve"):
            result = evolution.evolve(min_trades_per_variant=10)
            if result.get('evolved'):
                st.success(
                    f"Evolved! Survivors: {', '.join(result['survivors'])}. "
                    f"Eliminated: {', '.join(result['eliminated'])}."
                )
                st.rerun()
            else:
                st.warning(result.get('reason', 'Evolution declined'))
    with col_e2:
        last_ev = ev_summary.get('last_evolution')
        if last_ev:
            st.caption(f"Last evolution: `{last_ev[:19]}`")
        else:
            st.caption("No evolution yet — runs need 10+ trades per variant.")

    st.markdown("---")

    # ── ML Trade Filter ─────────────────────────────────────────────────
    st.markdown("#### 🤖 ML Trade Filter")
    st.caption(
        "Logistic-regression model that estimates win probability from signal "
        "features. Use as an extra filter on top of rule-based gating."
    )

    ml_threshold = st.slider(
        "Take-trade threshold (predicted win prob)",
        min_value=0.30, max_value=0.85, value=0.55, step=0.01,
        key="brain_ml_threshold",
        help="Trades below this predicted probability are filtered out.",
    )
    # Slider value is already in session_state via its key — no need to set it again

    top_weights = ml_summary.get('top_weights', [])
    if top_weights:
        wrows = [{'Feature': k, 'Weight': round(v, 4)} for k, v in top_weights]
        st.dataframe(pd.DataFrame(wrows), use_container_width=True, hide_index=True)
    st.caption(
        f"Bias: `{ml_summary.get('bias', 0):.3f}` | "
        f"Trained on `{ml_summary.get('training_count', 0)}` samples | "
        f"Last trained: `{ml_summary.get('last_trained', 'never')}`"
    )

    if st.button("🎓 Train Model", key="brain_ml_train"):
        from uimp.strategy.learning_orchestrator import LearningOrchestrator
        orch = LearningOrchestrator()
        with st.spinner("Ingesting trades & training…"):
            orch.ingest_all_sources()
            result = ml.train_from_memory(orch.memory)
        if result.get('trained'):
            st.success(
                f"Trained on {result['trades_used']} trades, "
                f"{result['epochs']} epochs."
            )
            st.rerun()
        else:
            st.warning(result.get('reason', 'Training declined'))

    st.markdown("---")

    # ── Per-Instrument Tuning ───────────────────────────────────────────
    st.markdown("#### 🎯 Per-Instrument Tuning")
    st.caption(
        "Each instrument keeps its own adaptive params. Auto-tunes when an "
        "instrument has 20+ recorded trades."
    )

    inst_summary = tuner.get_summary()
    if inst_summary:
        rows = []
        for inst, data in inst_summary.items():
            rows.append({
                'Instrument': inst,
                'Trades': data['trades'],
                'Win Rate %': round(data['win_rate'], 1),
                'Avg PnL': round(data['avg_pnl'], 3),
                'min_score': data['params'].get('min_score', '—'),
                'sl_atr_mult': data['params'].get('sl_atr_mult', '—'),
            })
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    else:
        st.caption(
            "No per-instrument trade history yet. Defaults are loaded for "
            f"{', '.join(tuner.INSTRUMENT_DEFAULTS.keys())}."
        )

    if st.button("🎯 Tune All Instruments", key="brain_tune_all"):
        from uimp.strategy.learning_orchestrator import LearningOrchestrator
        orch = LearningOrchestrator()
        orch.ingest_all_sources()
        # Replay trades into the tuner so it has data to work with
        for trade in orch.memory.trades:
            inst = trade.get('instrument') or trade.get('inst')
            outcome = trade.get('outcome', 'LOSS')
            pnl = float(trade.get('pnl_pct', 0) or 0)
            if inst:
                tuner.record_trade(inst, outcome, pnl)
        all_changes = []
        for inst in list(tuner.instrument_stats.keys()):
            result = tuner.auto_tune(inst, min_trades=20)
            if result.get('tuned'):
                all_changes.append((inst, result['changes']))
        if all_changes:
            for inst, changes in all_changes:
                st.success(f"**{inst}:** " + "; ".join(changes))
        else:
            st.info("No instruments have 20+ trades yet — tuning skipped.")

    st.markdown("---")

    # ── Decision Explainer demo ─────────────────────────────────────────
    st.markdown("#### 💬 Decision Explainer")
    st.caption("Plain-English reasoning for the most recent trade.")

    try:
        from uimp.strategy.learning_orchestrator import LearningOrchestrator
        orch = LearningOrchestrator()
        recent = orch.memory.trades[-1] if orch.memory.trades else None
    except Exception:
        recent = None

    if recent:
        signal_like = {
            'direction': recent.get('direction', 'LONG'),
            'type': recent.get('strategy', 'UNKNOWN'),
            'score': recent.get('score', 0),
            'conf': recent.get('confluence', 0),
            'entry': recent.get('entry_price', 0),
            'sl': recent.get('sl_price', 0),
            'tp1': recent.get('tp_price', 0),
            'tp2': 0,
        }
        try:
            tb = int(recent.get('time_bucket', '1000'))
        except (TypeError, ValueError):
            tb = 1000
        ctx = {
            'regime': (recent.get('market_condition') or {}).get('regime', 'UNKNOWN'),
            'vix': 14,
            'time_hhmm': tb,
        }
        explanation = explainer.explain_signal(signal_like, ctx)
        st.markdown(explanation)
        st.caption(
            f"Outcome: **{recent.get('outcome', '—')}** | "
            f"PnL %: **{recent.get('pnl_pct', 0):.2f}** | "
            f"Instrument: **{recent.get('instrument', recent.get('inst', '—'))}**"
        )
    else:
        st.info(
            "No trades recorded yet. Run a backtest, paper trade, or auto trade "
            "session to populate trade history."
        )


# ============================================================================
# MAIN
# ============================================================================

def main():
    _sync_legacy_trader_slot()
    if not st.session_state.get('authenticated', False):
        _try_auto_connect_saved_token()
    is_running = _any_trading_running()
    is_auth = st.session_state.get('authenticated', False)
    paper_active = _paper_running()
    algo_active = _algo_running()

    dot_class = "paper" if is_running else "stopped"
    mode_label = "LIVE" if is_running else ("READY" if is_auth else "OFFLINE")
    mode_bg = "rgba(245,158,11,0.15)" if is_running else ("rgba(16,185,129,0.15)" if is_auth else "rgba(255,255,255,0.06)")
    mode_fg = "#f59e0b" if is_running else ("#10b981" if is_auth else "#5c6b7f")
    mode_border = "#f59e0b" if is_running else ("#10b981" if is_auth else "#1e2a3a")

    user_html = ""
    if is_auth:
        name = st.session_state.get("fyers_name", "")
        user_html = f'<span class="app-user">{name}</span>'

    st.markdown(f"""
    <div class="app-header">
        <span class="live-dot {dot_class}"></span>
        <h1>UIMP</h1>
        <span class="status-badge" style="background:{mode_bg}; color:{mode_fg};
              border: 1px solid {mode_border};">{mode_label}</span>
        {user_html}
    </div>
    """, unsafe_allow_html=True)

    # Auth
    if not is_auth:
        render_auth()
        return

    # ── Auto-restore live/paper sessions after browser refresh ─────────────
    # Paper and Auto are independent lanes, so each restores from its own state
    # file and keeps its own status writer.
    fyers_for_restore = st.session_state.get('fyers_client')
    _restore_saved_trader_lane(
        fyers_for_restore, PAPER_STATUS_SUFFIX, 'paper_trader', 'paper_running', is_algo=False)
    _restore_saved_trader_lane(
        fyers_for_restore, ALGO_STATUS_SUFFIX, 'auto_trader', 'algo_running', is_algo=True)

    # Watchdog tick — every 30s, restart dead trader/status-writer threads
    try:
        _algo_watchdog_tick()
    except Exception:
        pass

    # Shared strategy editor (sidebar)
    _render_strategy_editor()

    # Main tabs
    paper_active = _paper_running()
    algo_active = _algo_running()
    main_dash, main_brain, main_bt, main_live, main_algo, main_opt, main_wrlab, main_learn, main_logs = st.tabs([
        "📊 Dashboard",
        "🧠 Smart Brain",
        "Backtest",
        "Paper Trade",
        f"Auto Trade {'  ' if algo_active else ''}",
        "Optimize",
        "WR Lab",
        "Learning",
        "Reports",
    ])

    with main_dash:
        render_dashboard_overview()

    with main_brain:
        render_smart_brain()

    with main_bt:
        render_backtest()

    with main_live:
        if paper_active:
            with st.expander("⚙️ Paper setup & controls (active session)", expanded=True):
                render_live_setup()
            render_live_monitor(PAPER_STATUS_SUFFIX)
        elif algo_active:
            st.info("Auto Trade is running in parallel. You can still start a separate Paper Trade session here.")
            render_live_setup()
        else:
            render_live_setup()
            trades_df = load_today_trades()
            if len(trades_df) > 0:
                st.markdown("---")
                st.markdown("### Today's completed trades")
                st.dataframe(trades_df, width='stretch', height=300)

    with main_algo:
        render_auto_trade()

    with main_opt:
        render_optimize()

    with main_wrlab:
        render_wr_lab()

    with main_learn:
        render_learning_dashboard()

    with main_logs:
        render_logs_reports()

    # Auto-refresh when live/algo trading active
    if _any_trading_running():
        time.sleep(10)
        st.rerun()


if __name__ == "__main__":
    main()
