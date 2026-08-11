"""Application configuration and constants"""
import os
import sys

def get_root():
    """Returns the project root directory."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

ROOT_DIR = get_root()

# =============================================================================
# WINDOW SIZES (width x height)
# =============================================================================

# Main application window
MAIN_WINDOW_SIZE = '1200x700'

# Legacy chart size settings (unused)
CHART_WINDOW_WIDTH = 500
CHART_WINDOW_HEIGHT = 350
CHART_WINDOW_SIZE = '500x350'

# PyQtGraph chart windows (external charts)
PYQT_CHART_WINDOW_WIDTH = 700  # Width in pixels
PYQT_CHART_WINDOW_HEIGHT = 400  # Height in pixels

# PyQtGraph chart behavior
PYQT_CHART_FPS = 30  # Chart refresh rate (frames per second)
PYQT_CHART_WINDOW_SECONDS = 300  # Default history viewport (60 seconds)
PYQT_CHART_MAX_POINTS = 10000  # Maximum historical points per exchange
PYQT_CHART_ENABLE_CROSSHAIR = True  # Enable crosshair cursor for precise readings
PYQT_CHART_SPREAD_FONT_SIZE = 7  # Font size for spread labels (left)
PYQT_CHART_PRICE_FONT_SIZE = 7  # Font size for price labels (center/right)
PYQT_CHART_DOUBLE_CLICK_SPREADS = True  # Open spread history window on double-click
PYQT_CHART_ENABLE_LABEL_STACKING = False  # Enable price label stacking to prevent overlap
PYQT_CHART_AUTO_CLOSE_ENABLED = True  # Automatically close charts after inactivity
PYQT_CHART_AUTO_CLOSE_SECONDS = 10  # Seconds of inactivity before closing

# Dialog windows
TOKEN_DIALOG_SIZE = '400x300'
BLACKLIST_DIALOG_SIZE = '800x750'
MONITOR_SETTINGS_DIALOG_SIZE = '450x450'
COLOR_SETTINGS_DIALOG_SIZE = '600x700'
SETTINGS_DIALOG_SIZE = '800x600'

# Spread chart windows
SPREAD_CHART_WINDOW_SIZE = '800x600'

# =============================================================================
# DEFAULT EXCHANGE VISIBILITY
# =============================================================================

# Default exchange visibility settings
DEFAULT_EXCHANGE_VISIBILITY = {'binance': True, 'binance_fair': False, 'binance_spot': False, 'bingx': False, 'bingx_fair': False, 'bingx_spot': False, 'bitget': True, 'bitget_fair': False, 'bitget_spot': False, 'bybit': True, 'bybit_fair': False, 'bybit_spot': False, 'dex': True, 'gate': True, 'gate_fair': True, 'gate_spot': False, 'mexc': True, 'mexc_fair': True, 'mexc_spot': False, 'okx': True, 'okx_fair': False, 'okx_spot': False, 'aster': False, 'aster_fair': False, 'aster_spot': False, 'kucoin': False, 'kucoin_fair': False, 'kucoin_spot': False}

# On-demand chart connections (exchanges that connect only when a chart is opened)
CHART_ON_DEMAND_EXCHANGES = ['mexc', 'mexc_spot', 'binance', 'binance_spot', 'bybit', 'bybit_spot', 'okx', 'okx_spot', 'gate', 'gate_spot', 'bitget', 'bitget_spot', 'dex', 'bingx', 'bingx_spot', 'aster', 'aster_spot', 'kucoin', 'kucoin_spot']

# Auto-connect exchange settings (connect automatically on workspace startup)
AUTO_CONNECT_EXCHANGES = {'MEXC': True, 'BINANCE': True, 'OKX': True, 'BYBIT': True, 'GATE': True, 'BITGET': True, 'MEXC_SPOT': True, 'BINANCE_SPOT': True, 'OKX_SPOT': True, 'BYBIT_SPOT': True, 'GATE_SPOT': True, 'BITGET_SPOT': True, 'BINGX': True, 'BINGX_SPOT': True, 'ASTER': True, 'ASTER_SPOT': True, 'KUCOIN': True, 'KUCOIN_SPOT': True}  # Format: {'BINANCE': True, 'MEXC_SPOT': False, ...}

# View Only mode (connect without API keys, public market data only — no trading)
VIEW_ONLY_EXCHANGES = {'MEXC': False, 'BINANCE': False, 'OKX': False, 'BYBIT': False, 'GATE': False, 'BITGET': False, 'MEXC_SPOT': False, 'BINANCE_SPOT': False, 'OKX_SPOT': False, 'BYBIT_SPOT': False, 'GATE_SPOT': False, 'BITGET_SPOT': False, 'BINGX': True, 'BINGX_SPOT': True, 'ASTER': True, 'ASTER_SPOT': True, 'KUCOIN': True, 'KUCOIN_SPOT': True}

# =============================================================================
# MONITORING SETTINGS
# =============================================================================

# Spread monitoring
MONITOR_SPREAD_THRESHOLD = 5.0  # Minimum spread percentage to trigger alert
MONITOR_ALERT_RESET_THRESHOLD = 3.0  # Spread percentage to reset alert state
MONITOR_INTERVAL = 2.0  # Monitoring check interval in seconds
MONITOR_MAX_TOKENS = 1000  # Maximum number of tokens to monitor

# Alert mode
ALERT_MODE = 'sigma'  # "absolute", "change" or "sigma"
# - "absolute": alert when spread >= MONITOR_SPREAD_THRESHOLD
# - "change": alert when spread increases by >= SPREAD_CHANGE_THRESHOLD over SPREAD_CHANGE_WINDOW
# - "sigma": alert when spread deviates by >= MONITOR_SIGMA_THRESHOLD standard deviations

# Spread change alert settings (for "change" mode)
SPREAD_CHANGE_THRESHOLD = 5  # Minimum spread increase (%) to trigger alert
SPREAD_CHANGE_WINDOW = 60  # Time window in seconds (60 = 1 minute)
SPREAD_CHANGE_COOLDOWN = 300  # Cooldown between alerts for same token pair (seconds)

# Sigma alert settings (for "sigma" mode)
MONITOR_SIGMA_THRESHOLD = 5.0  # Alert when Z-score > this
MONITOR_SIGMA_HISTORY_WINDOW = 300  # Window in seconds for statistics (e.g. 300s = 5m)
MONITOR_SIGMA_MIN_CHANGE = 1.0  # Minimum absolute spread change (%) to trigger alert
MONITOR_SIGMA_NOISE_FLOOR = 0.2  # Minimum std to avoid alerts on micro-fluctuations

# ✅ Multi-alert Support
# List of alert conditions: {"threshold": %, "window": seconds, "cooldown": seconds, "set1": [exchanges], "set2": [exchanges]}
# set1 and set2 are optional. If set, alert only fires if (ex1 in set1 and ex2 in set2) or vice versa.
CUSTOM_ALERTS = [{'threshold': 1.0, 'window': 5, 'cooldown': 60, 'set1': ['mexc', 'mexc_fair'], 'set2': ['dex'], '_s1': {'mexc_fair', 'mexc'}, '_s2': {'dex'}}]

# Alert settings
DISABLE_ALERTS_DEFAULT = False  # Enable alerts by default
ENABLE_ALERT_SOUND = False  # Enable/disable sound for alerts
AUTO_OPEN_CHARTS = True  # Automatically open charts for high spread alerts

# Distributed Monitoring (Sharding)
USE_MASTER_NODES = True  # If True, GUI uses external server nodes for monitoring
MASTER_DATA_NODES = ['http://127.0.0.1:8000']

MONITOR_HISTORY_DURATION = 7200  # History duration in seconds (7200 = 2 hours)
MONITOR_MAX_POINTS_PER_EXCHANGE = 100000  # Max points per exchange (100k points is safe for 2GB RAM nodes)
HISTORY_FETCH_SECONDS = 60  # How many seconds of history to fetch from node (Initial load)
HISTORY_LAZY_FETCH_SECONDS = 2000  # How many seconds of history to fetch during lazy loading (scrolling back)
OPTIMIZE_HISTORY = False  # Optimize history storage (True = save RAM/diagonal lines, False = accurate steps)

# =============================================================================
# UI PREFERENCES
# =============================================================================

# Window behavior
CHARTS_ALWAYS_ON_TOP_DEFAULT = True  # Price charts always on top by default
SPREAD_CHARTS_ALWAYS_ON_TOP_DEFAULT = True  # Spread charts always on top by default

# External chart rendering
USE_EXTERNAL_CHART = True  # Use PyQtGraph charts for all token views
ENABLE_WARM_CHART_PROCESS = True  # Keep one persistent chart process in background for instant opening

# Table settings
SHOW_ONLY_WITH_SPREAD_DEFAULT = True  # Show only tokens with spread by default
MIN_SPREAD_FILTER_DEFAULT = 2  # Minimum spread filter percentage
MAX_ROWS_DISPLAY_DEFAULT = 200  # Maximum rows to display in spread table

# Exchange exclusion filter defaults
# List exchanges that should be excluded by default (tokens trading on these exchanges will be hidden)
# Available exchanges: 'mexc', 'mexc_fair', 'mexc_spot', 'binance', 'bybit', 'okx', 'bitget', 'bitget_spot', 'gate', 'gate_fair', 'gate_spot', 'bingx', 'dex'
DEFAULT_EXCLUDED_EXCHANGES = []  # Empty list = no exchanges excluded by default
# Example: DEFAULT_EXCLUDED_EXCHANGES = ['binance', 'gate']  # Exclude Binance and Gate by default

# Update intervals
QUEUE_POLL_INTERVAL = 30  # Queue polling interval in milliseconds
TABLE_REFRESH_INTERVAL = 0.0  # Table refresh interval (0 = immediate)
TABLE_REFRESH_LOOP_INTERVAL = 500  # 500ms = 2 FPS (Stable)
TABLE_RENDER_CHUNK_DELAY = 1  # 1ms = Instant
TABLE_SORT_INTERVAL = 5000  # 5s = Less jitter

# =============================================================================
# FILE PATHS
# =============================================================================

# Data files
# Data files
TOKENS_FILE_DEFAULT = os.path.join(ROOT_DIR, 'config', 'all_futures_new_format.json')
KEYS_FILE = os.path.join(ROOT_DIR, 'config', 'keys.json')
BLACKLIST_FILE = os.path.join(ROOT_DIR, 'config', 'blacklist.json')
UI_COLORS_FILE = os.path.join(ROOT_DIR, 'config', 'ui_colors.json')
CHART_SETTINGS_FILE = os.path.join(ROOT_DIR, 'config', 'chart_settings.json')

# Snapshot files
SNAPSHOTS_DIR = 'snapshots'  # Directory for price snapshots
LAST_SNAPSHOT_FILE = 'snapshots/last_snapshot.json'
ONLINE_SNAPSHOT_FILE = 'snapshots/online_snapshot.json'

# =============================================================================
# MEXC TRADING SETTINGS
# =============================================================================

# MEXC Trading Window
ENABLE_MEXC_TRADING_WINDOW = False  # Show MEXC trading window when opening charts
MEXC_TRADING_DEFAULT_VOLUME = 10  # Default trading volume in USDT
MEXC_TRADING_VOLUME_PRESETS = [10, 30, 50, 100]  # Quick volume presets (4 values, 1st will be MAX)
MEXC_TRADING_WINDOW_WIDTH = 300
MEXC_TRADING_WINDOW_HEIGHT = 250
MEXC_TRADING_WINDOW_SIZE = '300x250'
MEXC_TRADING_ALWAYS_ON_TOP_DEFAULT = True  # Trading windows always on top by default
SHOW_MEXC_BROWSER = False  # Show MEXC browser window (False = headless)

# Tiling Layout Settings
# Tiling Layout Settings
WINDOW_H_PADDING = 10  # Горизонтальный отступ между колонками
WINDOW_V_PADDING = -38  # Вертикальный отступ (отрицательный для компенсации заголовков)
WINDOW_TOP_MARGIN = 40  # Отступ сверху для заголовков окон
WINDOW_LEFT_MARGIN = 0  # Отступ слева для окон
TILING_MAX_COLUMNS = 4  # Максимальное количество колонок (0 = авто)
TILING_MAX_ROWS = 0  # Максимальное количество строк (0 = авто)
MONITOR_WINDOW_WIDTH = 100
MONITOR_WINDOW_HEIGHT = 100

# =============================================================================
# COOLDOWN & THROTTLING
# =============================================================================

# Alert cooldowns
TOKEN_ALERT_COOLDOWN = 0.5  # Minimum seconds between alerts for same token
ALERT_DUPLICATE_WINDOW = 0.3  # Seconds to prevent duplicate alerts in GUI

# Quick Trade Hotkey
QUICK_TRADE_HOTKEY = 't'
POSITION_MONITOR_HOTKEY = 'r'
TRADING_WINDOW_VERTICAL_OFFSET = 0  # Vertical offset for trading window (negative moves up)

# Volume Analysis (Smart Density) defaults
# Percentile (0-100) for noise detection. 95 is recommended for illiquid markets.
NOISE_PERCENTILE_DEFAULT = 95
# Multiplier for absolute noise. Significant threshold = max(Avg, Noise * Multiplier)
NOISE_MULTIPLIER_DEFAULT = 2.0

# =============================================================================
# DYNAMIC RELOAD (for compiled distribution)
# =============================================================================

# Этот блок позволяет пользователю изменять настройки прямо в папке config/settings.py
        # 1. DISABLE PAUSE ON SCROLL (LAG CAUSE)
        # We want updates even when scrolling, similar to old version
        # if (time.perf_counter() - getattr(self, 'last_scroll_time', 0)) < 0.2:
        #      self.root.after(50, lambda: self._apply_table_rows_chunk(batch_size))
        #      return
try:
    if __name__ != "__reload__":
        from utils.helpers import apply_external_settings
        apply_external_settings(globals())
except Exception:
    pass

# Master Data Node Integration
# MASTER_DATA_NODES is now defined above to avoid duplication

# =============================================================================
# HYBRID DEX MONITORING
# =============================================================================
SHARDING_INCLUDE_DEX = False  # If True, forward DEX data received from sharded nodes to charts
