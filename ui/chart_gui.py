import websocket
import json
import threading
import time
from datetime import datetime
import numpy as np
import logging
import requests
from bs4 import BeautifulSoup
import re
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog, filedialog
import os
import queue
import pyperclip
import sys
import subprocess
import math
import itertools
import ctypes
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Optional

from utils.helpers import enable_dark_title_bar, get_project_root, get_python_executable
from monitors.background_monitor_enhanced import EnhancedBackgroundMonitor as BackgroundMonitor
from ui.dialogs import TokenDialog, BlacklistDialog, ExchangeManagerDialog
from ui.settings_dialog import SettingsDialog
from ui.position_monitor_widget import PositionMonitorWidget
from ui.styles import apply_dark_theme, ColorSettingsDialog
from ui.utils import compute_visibility_signature, filters_to_tuple, load_json_data, save_json_data
from config.settings import (
    DEFAULT_EXCHANGE_VISIBILITY,
    DEFAULT_EXCLUDED_EXCHANGES,
    MAIN_WINDOW_SIZE,
    CHART_WINDOW_SIZE,
    CHARTS_ALWAYS_ON_TOP_DEFAULT,
    SPREAD_CHARTS_ALWAYS_ON_TOP_DEFAULT,
    USE_EXTERNAL_CHART,
    PYQT_CHART_MAX_POINTS,
    SHOW_ONLY_WITH_SPREAD_DEFAULT,
    MIN_SPREAD_FILTER_DEFAULT,
    MAX_ROWS_DISPLAY_DEFAULT,
    QUEUE_POLL_INTERVAL,
    TOKENS_FILE_DEFAULT,
    UI_COLORS_FILE,
    CHART_SETTINGS_FILE,
    ENABLE_MEXC_TRADING_WINDOW,
    MEXC_TRADING_DEFAULT_VOLUME,
    MEXC_TRADING_ALWAYS_ON_TOP_DEFAULT,
    CHART_WINDOW_WIDTH,
    CHART_WINDOW_HEIGHT,
    PYQT_CHART_WINDOW_WIDTH,
    PYQT_CHART_WINDOW_HEIGHT,
    MEXC_TRADING_WINDOW_WIDTH,
    MEXC_TRADING_WINDOW_HEIGHT,
    WINDOW_H_PADDING,
    WINDOW_V_PADDING,
    WINDOW_TOP_MARGIN,
    WINDOW_LEFT_MARGIN,
    TILING_MAX_COLUMNS,
    TILING_MAX_ROWS,
    MONITOR_WINDOW_WIDTH,
    ENABLE_ALERT_SOUND,
    AUTO_OPEN_CHARTS,
    ALERT_DUPLICATE_WINDOW,
    QUICK_TRADE_HOTKEY,
    POSITION_MONITOR_HOTKEY,
    TRADING_WINDOW_VERTICAL_OFFSET,
    TABLE_REFRESH_LOOP_INTERVAL,
    TABLE_RENDER_CHUNK_DELAY,
    TABLE_SORT_INTERVAL,
    CHART_ON_DEMAND_EXCHANGES,
    PYQT_CHART_DOUBLE_CLICK_SPREADS,
    PYQT_CHART_ENABLE_LABEL_STACKING,
    PYQT_CHART_AUTO_CLOSE_ENABLED,
    PYQT_CHART_AUTO_CLOSE_SECONDS,
    USE_MASTER_NODES,
    MASTER_DATA_NODES,
    SHARDING_INCLUDE_DEX
)

logger = logging.getLogger(__name__)

# Toggleable logger for click debugging
CLICK_LOGGER_ENABLED = os.environ.get("CLICK_LOG_DEBUG", "0") == "1"
click_logger = logging.getLogger('click_debug')

if CLICK_LOGGER_ENABLED:
    def _configure_click_logger() -> None:
        click_handler = logging.FileHandler('logs/click_debug.log', mode='w', encoding='utf-8')
        click_handler.setLevel(logging.DEBUG)
        click_formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
        click_handler.setFormatter(click_formatter)
        # Очищаем существующие обработчики чтобы не добавлять дубликаты
        click_logger.handlers.clear()
        click_logger.addHandler(click_handler)
        click_logger.setLevel(logging.DEBUG)
        click_logger.propagate = False

    _configure_click_logger()
else:
    click_logger.handlers.clear()
    click_logger.addHandler(logging.NullHandler())
    click_logger.setLevel(logging.WARNING)
    click_logger.propagate = False

PERF_LOG_ENABLED = os.environ.get("PERF_LOG_ENABLED", "0") == "1"
PERF_LOG_THRESHOLD = float(os.environ.get("PERF_LOG_THRESHOLD", "0.25"))
perf_logger = logging.getLogger('perf_monitor')

if PERF_LOG_ENABLED:
    os.makedirs('logs', exist_ok=True)
    perf_logger.handlers.clear()
    file_handler = logging.FileHandler('logs/perf.log', mode='w', encoding='utf-8')
    file_handler.setLevel(logging.INFO)
    stream_handler = logging.StreamHandler()
    stream_handler.setLevel(logging.INFO)
    formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
    file_handler.setFormatter(formatter)
    stream_handler.setFormatter(formatter)
    perf_logger.addHandler(file_handler)
    perf_logger.addHandler(stream_handler)
    perf_logger.setLevel(logging.INFO)
    perf_logger.propagate = False
else:
    perf_logger.handlers.clear()
    perf_logger.addHandler(logging.NullHandler())
    perf_logger.setLevel(logging.CRITICAL)
    perf_logger.propagate = False


def log_perf_event(event_name, duration, threshold=None, **kwargs):
    if not PERF_LOG_ENABLED:
        return
    if threshold is None:
        threshold = PERF_LOG_THRESHOLD
    if duration < threshold:
        return

    parts = []
    for key, value in kwargs.items():
        if value is None:
            continue
        if isinstance(value, float):
            parts.append(f"{key}={value:.3f}")
        else:
            parts.append(f"{key}={value}")

    extras = " | " + ", ".join(parts) if parts else ""
    perf_logger.warning(f"{event_name}: {duration:.3f}s{extras}")



# --- CUSTOM TITLE BAR COMPONENTS (Mirroring PyQt5 structure) ---

class WindowControlButton(tk.Canvas):
    def __init__(self, master, type_="close", command=None, **kwargs):
        super().__init__(master, width=45, height=22, bg="#000000", highlightthickness=0, cursor="hand2", **kwargs)
        self.type = type_
        self.command = command
        self.is_hover = False
        
        self.bind("<Enter>", self.on_enter)
        self.bind("<Leave>", self.on_leave)
        self.bind("<Button-1>", lambda e: self.command() if self.command else None)
        
        self.draw()

    def on_enter(self, event):
        self.is_hover = True
        self.draw()

    def on_leave(self, event):
        self.is_hover = False
        self.draw()

    def draw(self):
        self.delete("all")
        w, h = 45, 22
        cx, cy = w // 2, h // 2
        
        # Background on hover
        if self.is_hover:
            if self.type == "close":
                self.create_rectangle(0, 0, w, h, fill="#cc0000", outline="")
            else:
                self.create_rectangle(0, 0, w, h, fill="#333333", outline="")
        
        # Icon color
        color = "#ffffff" if self.is_hover else "#888888"
        
        if self.type == "min":
            self.create_line(cx - 5, cy, cx + 5, cy, fill=color, width=1.25)
        elif self.type == "max":
            self.create_rectangle(cx - 5, cy - 5, cx + 5, cy + 5, outline=color, width=1.25)
        elif self.type == "close":
            self.create_line(cx - 5, cy - 5, cx + 5, cy + 5, fill=color, width=1.25)
            self.create_line(cx + 5, cy - 5, cx - 5, cy + 5, fill=color, width=1.25)

class PinButton(tk.Canvas):
    def __init__(self, master, command=None, **kwargs):
        super().__init__(master, width=45, height=22, bg="#000000", highlightthickness=0, cursor="hand2", **kwargs)
        self.command = command
        self.is_checked = False
        self.is_hover = False
        
        self.bind("<Enter>", self.on_enter)
        self.bind("<Leave>", self.on_leave)
        self.bind("<Button-1>", self.toggle)
        
        self.draw()

    def toggle(self, event=None):
        self.is_checked = not self.is_checked
        if self.command:
            self.command(self.is_checked)
        self.draw()

    def on_enter(self, event):
        self.is_hover = True
        self.draw()

    def on_leave(self, event):
        self.is_hover = False
        self.draw()

    def draw(self):
        self.delete("all")
        w, h = 45, 22
        cx, cy = 22, 11
        
        if self.is_hover:
            self.create_rectangle(0, 0, w, h, fill="#333333", outline="")
            
        color = "#ffffff"
        fill_color = color if self.is_checked else ""
        
        # Pin head
        self.create_rectangle(cx - 4, cy - 6, cx + 4, cy - 2, outline=color, fill=fill_color, width=1.5)
        # Pin body (simplified as polygon for tkinter)
        points = [cx - 5, cy - 2, cx + 5, cy - 2, cx + 3, cy + 2, cx - 3, cy + 2]
        self.create_polygon(points, outline=color, fill=fill_color, width=1.5)
        # Pin needle
        self.create_line(cx, cy + 2, cx, cy + 8, fill=color, width=1.5)

class LinkGroupButton(tk.Button):
    def __init__(self, master, **kwargs):
        self.groups = ['---'] + [f'{i:03}' for i in range(1, 21)]
        base_colors = ['#ff4444', '#44ff44', '#44aaff', '#ffff44', '#ff44ff', 
                       '#ff8844', '#44ff88', '#8844ff', '#ff4488', '#88ff44']
        self.colors = ['#555555'] + (base_colors * 2)[:20]
        self.current_idx = 0
        
        super().__init__(master, text=self.groups[0], command=self.cycle_group, 
                         width=4, height=1, font=("Arial", 8, "bold"),
                         relief="flat", bd=0, cursor="hand2", **kwargs)
        
        self.bind("<Button-3>", self.show_menu)
        self.update_style()

    def cycle_group(self):
        self.current_idx = (self.current_idx + 1) % len(self.groups)
        self.update_style()
        group = self.groups[self.current_idx]
        self.on_group_changed(group)
        # Notify ChartGUI if it's the parent
        if hasattr(self.master, 'parent_win') and hasattr(self.master.parent_win, 'current_link_group'):
             self.master.parent_win.current_link_group = group
        elif hasattr(self.master, 'current_link_group'):
             self.master.current_link_group = group

    def set_group(self, group_name):
        if group_name in self.groups:
            self.current_idx = self.groups.index(group_name)
            self.update_style()
            self.on_group_changed(group_name)
            # Notify ChartGUI if it's the parent
            if hasattr(self.master, 'parent_win') and hasattr(self.master.parent_win, 'current_link_group'):
                self.master.parent_win.current_link_group = group_name
            elif hasattr(self.master, 'current_link_group'):
                self.master.current_link_group = group_name

    def update_style(self):
        text = self.groups[self.current_idx]
        color = self.colors[self.current_idx]
        self.config(text=text, fg=color)
        # Tkinter buttons don't support RGBA bg easily without images, so we use hex approximation
        if text == '---':
            self.config(bg="#000000", activebackground="#222222")
        else:
            # Simple approximation of 33% alpha on black
            self.config(bg="#1a1a1a", activebackground="#333333")

    def show_menu(self, event):
        menu = tk.Menu(self, tearoff=0, bg="#0c0c0c", fg="#ffffff", 
                       activebackground="#1a1a1a", activeforeground="#00ff88",
                       font=("Arial", 9, "bold"))
        
        menu.add_command(label="Cancel link", command=lambda: self.set_group('---'))
        menu.add_separator()
        
        for g in self.groups[1:]:
            # Closure check
            def make_handler(grp): return lambda: self.set_group(grp)
            menu.add_command(label=g, command=make_handler(g))
            
        menu.post(event.x_root, event.y_root)

    def on_group_changed(self, group):
        print(f"[IPC] LINK_GROUP:{group}", flush=True)

class CustomTitleBar(tk.Frame):
    def __init__(self, master, parent_win, **kwargs):
        super().__init__(master, height=22, bg="#000000", **kwargs)
        self.parent_win = parent_win
        self.pack_propagate(False)
        
        # Border bottom
        self.bottom_border = tk.Frame(self, height=1, bg="#333333")
        self.bottom_border.pack(side=tk.BOTTOM, fill=tk.X)
        
        # Settings Button (as Label for easier styling)
        self.btn_settings = tk.Label(self, text="SETTINGS", bg="#000000", fg="#eee",
                                    font=("Arial", 9, "bold"), cursor="hand2")
        self.btn_settings.pack(side=tk.LEFT, padx=(10, 5))
        self.btn_settings.bind("<Button-1>", lambda e: self.on_settings_clicked())
        self.btn_settings.bind("<Enter>", lambda e: self.btn_settings.config(fg="#00ff88"))
        self.btn_settings.bind("<Leave>", lambda e: self.btn_settings.config(fg="#eee"))
        
        # Window Controls (Right to Left)
        self.btn_close = WindowControlButton(self, "close", command=self.parent_win.root.destroy)
        self.btn_close.pack(side=tk.RIGHT)
        
        self.btn_max = WindowControlButton(self, "max", command=self.toggle_max)
        self.btn_max.pack(side=tk.RIGHT)
        
        self.btn_min = WindowControlButton(self, "min", command=self.minimize_window)
        self.btn_min.pack(side=tk.RIGHT)
        
        self.btn_pin = PinButton(self, command=self.toggle_pin)
        self.btn_pin.pack(side=tk.RIGHT)
        
        self.btn_link = LinkGroupButton(self)
        self.btn_link.pack(side=tk.RIGHT, padx=5, pady=1)
        
        # Dragging logic
        self.bind("<Button-1>", self.on_drag_start)
        self.bind("<B1-Motion>", self.on_drag_motion)
        self._drag_data = {"x": 0, "y": 0}

    def on_settings_clicked(self):
        if hasattr(self.parent_win, 'open_settings_dialog'):
            self.parent_win.open_settings_dialog()
        elif hasattr(self.master, 'open_settings_dialog'):
            self.master.open_settings_dialog()

    def toggle_pin(self, is_pinned):
        self.parent_win.root.attributes("-topmost", is_pinned)

    def minimize_window(self):
        """Robust minimize for overrideredirect window"""
        root = self.parent_win.root
        root.update_idletasks()
        
        if sys.platform == 'win32':
            try:
                # Re-ensure WS_EX_APPWINDOW style just in case
                hwnd = root.winfo_id()
                parent_hwnd = ctypes.windll.user32.GetParent(hwnd)
                target_hwnd = parent_hwnd if parent_hwnd else hwnd
                
                GWL_EXSTYLE = -20
                WS_EX_APPWINDOW = 0x00040000
                style = ctypes.windll.user32.GetWindowLongW(target_hwnd, GWL_EXSTYLE)
                ctypes.windll.user32.SetWindowLongW(target_hwnd, GWL_EXSTYLE, style | WS_EX_APPWINDOW)
                
                # 6 = SW_MINIMIZE
                ctypes.windll.user32.ShowWindow(target_hwnd, 6)
                return
            except Exception as e:
                logger.error(f"Win32 minimize failed: {e}")
        
        # Fallback for other platforms or if win32 fails
        root.overrideredirect(False)
        root.state('iconic')
        
        def on_map(event):
            if root.state() == 'normal':
                root.overrideredirect(True)
                root.bind("<Map>", lambda e: None)
            
        root.bind("<Map>", on_map)

    def toggle_max(self):
        # Tkinter simple maximize toggle
        if self.parent_win.root.state() == 'zoomed':
            self.parent_win.root.state('normal')
        else:
            self.parent_win.root.state('zoomed')

    def on_drag_start(self, event):
        self._drag_data["x"] = event.x
        self._drag_data["y"] = event.y

    def on_drag_motion(self, event):
        deltax = event.x - self._drag_data["x"]
        deltay = event.y - self._drag_data["y"]
        x = self.parent_win.root.winfo_x() + deltax
        y = self.parent_win.root.winfo_y() + deltay
        self.parent_win.root.geometry(f"+{x}+{y}")

class ChartGUI:

    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Grinder")
        
        # Detect if running in Workspace mode
        self.is_workspace_child = "--workspace" in sys.argv
        self.current_link_group = "---"
        
        # --- FRAMELESS WINDOW SETUP ---
        self.root.overrideredirect(True)
        self.root.geometry(f"{MAIN_WINDOW_SIZE}+250+150") # Center-ish
        
        # Windows-specific Taskbar Hack
        try:
            GWL_EXSTYLE = -20
            WS_EX_APPWINDOW = 0x00040000
            
            self.root.update_idletasks()
            hwnd = self.root.winfo_id()
            
            # Get the wrapper window (which is actually what needs the style)
            parent_hwnd = ctypes.windll.user32.GetParent(hwnd)
            target_hwnd = parent_hwnd if parent_hwnd else hwnd
            
            style = ctypes.windll.user32.GetWindowLongW(target_hwnd, GWL_EXSTYLE)
            ctypes.windll.user32.SetWindowLongW(target_hwnd, GWL_EXSTYLE, style | WS_EX_APPWINDOW)
            
            # Withdrawal/Deiconify sequence sometimes triggers Taskbar refresh
            # Withdrawal/Deiconify sequence sometimes triggers Taskbar refresh
            self.root.withdraw()
            self.root.after(10, self.root.deiconify)
        except Exception as e:
            logger.error(f"Taskbar visibility hack failed: {e}")
            self.root.deiconify()
        
        # Список активных графиков
        self.charts = []
        self.spread_charts = []  # Список активных Spread History Charts
        self._double_click_handled = False  # Флаг для обработки двойного клика
        self.open_chart_count = 0  # Счетчик открытых окон графиков


        self.charts_always_on_top = CHARTS_ALWAYS_ON_TOP_DEFAULT  # Флаг для окон поверх всех (из config/settings.py)
        self.spread_charts_always_on_top = SPREAD_CHARTS_ALWAYS_ON_TOP_DEFAULT  # Флаг для Spread Charts поверх всех (из config/settings.py)
        self.double_click_spreads = PYQT_CHART_DOUBLE_CLICK_SPREADS  # Открывать окно спредов по двойному клику
        self.enable_label_stacking = PYQT_CHART_ENABLE_LABEL_STACKING  # Включить стекинг меток цен
        self.auto_close_enabled = PYQT_CHART_AUTO_CLOSE_ENABLED       # Авто-закрытие графиков
        self.auto_close_seconds = PYQT_CHART_AUTO_CLOSE_SECONDS       # Таймаут закрытия
        
        # MEXC Trading Window
        self.enable_mexc_trading = ENABLE_MEXC_TRADING_WINDOW  # Включить окно торговли MEXC
        self.mexc_trading_always_on_top = MEXC_TRADING_ALWAYS_ON_TOP_DEFAULT  # Окна трейдинга поверх всех
        self.mexc_trader_windows = {}  # Словарь активных окон трейдера {token_name: MexcTraderWindow}
        self.position_monitor = None   # Синглтон окно мониторинга позиций
        
        # Window Slot Management
        self.occupied_slots = {}  # {slot_index: token_name}
        self.token_to_slot = {}   # {token_name: slot_index}

        # Dynamic Performance Settings (initialized from constants, updatable at runtime)
        self.table_refresh_loop_interval = TABLE_REFRESH_LOOP_INTERVAL
        self.table_render_chunk_delay = TABLE_RENDER_CHUNK_DELAY
        self.table_sort_interval = TABLE_SORT_INTERVAL
        self.alert_duplicate_window = ALERT_DUPLICATE_WINDOW

        
        # Browser Pool Manager для MEXC торговли
        self.browser_pool = None
        if self.enable_mexc_trading:
            try:
                from browser_pool_manager import BrowserPoolManager
                
                # Получаем путь к config.json
                project_dir = get_project_root()
                config_path = os.path.normpath(os.path.join(project_dir, 'mexc trader', 'config.json'))
                
                # Создаем и запускаем менеджер пула
                self.browser_pool = BrowserPoolManager(config_path)
                self.browser_pool.start()  # Создает первый браузер "про запас"
                logger.info("Browser pool manager initialized")
            except Exception as e:
                logger.error(f"Failed to initialize browser pool: {e}", exc_info=True)
                self.browser_pool = None



        # Комбобокс выбора токена больше не используется в основном окне
        self.token_combobox = None
        
        # Таймер для отложенного автосохранения (debounce)
        self.auto_save_timer = None
        
        # Кеши и метаданные для быстрого обновления таблицы
        self._token_lookup = {}
        self._token_row_cache = {}
        self._visibility_signature = None
        self._current_filters = None
        self._exchange_pairs = []
        
        # Interaction Throttle State
        self.last_window_interaction = 0.0
        self.last_scroll_time = 0.0  # Time of last scroll event
        self.interaction_pause_threshold = 0.15  # 150ms pause after last move


        # Коды для отображения бирж и предрасчёт комбинаций
        self._exchange_code_map = {
            'mexc': 'M',
            'mexc_fair': 'MF',
            'binance': 'B',
            'binance_fair': 'BF',
            'bybit': 'By',
            'bybit_fair': 'ByF',
            'okx': 'O',
            'okx_fair': 'OF',
            'bitget': 'Bg',
            'bitget_fair': 'BgF',
            'gate': 'G',
            'gate_fair': 'GF',
            'bingx': 'Bx',
            'bingx_fair': 'BxF',
            'mexc_spot': 'MS',
            'bitget_spot': 'BgS',
            'gate_spot': 'GS',
            'aster': 'As',
            'aster_fair': 'AsF',
            'aster_spot': 'AsS',
            'kucoin': 'Kc',
            'kucoin_fair': 'KcF',
            'kucoin_spot': 'KcS',
            'dex': 'D'
        }
        self._exchange_display_names = {
            'mexc': 'MEXC',
            'mexc_fair': 'MEXC Fair',
            'binance': 'Binance',
            'binance_fair': 'Binance Fair',
            'bybit': 'Bybit',
            'bybit_fair': 'Bybit Fair',
            'okx': 'OKX',
            'okx_fair': 'OKX Fair',
            'bitget': 'Bitget',
            'bitget_fair': 'Bitget Fair',
            'gate': 'Gate',
            'gate_fair': 'Gate Fair',
            'bingx': 'BingX',
            'bingx_fair': 'BingX Fair',
            'mexc_spot': 'MEXC Spot',
            'bitget_spot': 'Bitget Spot',
            'gate_spot': 'Gate Spot',
            'aster': 'Aster',
            'aster_fair': 'Aster Fair',
            'aster_spot': 'Aster Spot',
            'kucoin': 'KuCoin',
            'kucoin_fair': 'KuCoin Fair',
            'kucoin_spot': 'KuCoin Spot',
            'dex': 'DEX'
        }
        self._base_exchange_pairs = [
            ('mexc', 'dex'),
            ('mexc_fair', 'dex'),
            ('binance', 'dex'),
            ('binance_fair', 'dex'),
            ('bybit', 'dex'),
            ('bybit_fair', 'dex'),
            ('okx', 'dex'),
            ('okx_fair', 'dex'),
            ('bitget', 'dex'),
            ('bitget_fair', 'dex'),
            ('gate', 'dex'),
            ('gate_fair', 'dex'),
            ('bingx', 'dex'),
            ('bingx_fair', 'dex'),
            ('mexc', 'binance'),
            ('mexc', 'bybit'),
            ('binance', 'bybit'),
            ('mexc', 'okx'),
            ('binance', 'okx'),
            ('bybit', 'okx'),
            ('mexc', 'bitget'),
            ('mexc', 'gate'),
            ('mexc', 'bingx'),
            ('binance', 'bitget'),
            ('binance', 'gate'),
            ('binance', 'bingx'),
            ('bybit', 'bitget'),
            ('bybit', 'gate'),
            ('bybit', 'bingx'),
            ('okx', 'bitget'),
            ('okx', 'gate'),
            ('okx', 'bingx'),
            ('bitget', 'gate'),
            ('gate', 'bingx'),
            # Fair vs Fair
            ('mexc_fair', 'binance_fair'),
            ('mexc_fair', 'bybit_fair'),
            ('mexc_fair', 'okx_fair'),
            ('mexc_fair', 'bitget_fair'),
            ('mexc_fair', 'gate_fair'),
            ('mexc_fair', 'bingx_fair'),
            # MEXC vs MEXC Fair (spot/futures vs fair price)
            ('mexc', 'mexc_fair'),
            # MEXC Fair pairs with other exchanges
            ('mexc_fair', 'binance'),
            ('mexc_fair', 'bybit'),
            ('mexc_fair', 'okx'),
            ('mexc_fair', 'bitget'),
            ('mexc_fair', 'gate'),
            ('mexc_fair', 'gate_fair'),
            ('mexc_fair', 'bingx'),
            # Gate vs Gate Fair
            ('gate', 'gate_fair'),
            # Gate Fair pairs with other exchanges
            ('gate_fair', 'binance'),
            ('gate_fair', 'bybit'),
            ('gate_fair', 'okx'),
            ('gate_fair', 'bitget'),
            ('gate_fair', 'bingx'),
            ('gate_fair', 'dex')
        ]
        
        # Путь к текущему JSON файлу с токенами
        # По умолчанию используем файл из config/settings.py, делаем его абсолютным
        if os.path.isabs(TOKENS_FILE_DEFAULT):
            self.current_json_file = TOKENS_FILE_DEFAULT
        else:
            self.current_json_file = os.path.join(get_project_root(), TOKENS_FILE_DEFAULT)
        
        # Загружаем токены из JSON
        self.tokens_data = self.load_tokens()
        self._rebuild_token_lookup()
        
        # Инициализируем фоновый мониторинг (Локальный)
        self.background_monitor = BackgroundMonitor(self)
        
        # --- Distributed Monitoring (Sharding) ---
        self.use_master_nodes = tk.BooleanVar(value=USE_MASTER_NODES)
        self.master_aggregator = None
        
        # Привязываем обработчик переключения шардинга
        self.use_master_nodes.trace_add('write', lambda *args: self._on_sharding_toggle())
        
        # Отслеживание отправленных алертов для предотвращения спама
        self.sent_alerts = set()  # Множество уже отправленных алертов
        
        # Обработчик закрытия окна
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)
        
        # Применяем тёмную тему для ttk
        self.setup_theme()
        
        # Состояние видимости бирж (из config/settings.py)
        self.exchange_visibility = {
            'mexc': tk.BooleanVar(value=DEFAULT_EXCHANGE_VISIBILITY.get('mexc', True)),
            'mexc_fair': tk.BooleanVar(value=DEFAULT_EXCHANGE_VISIBILITY.get('mexc_fair', True)),
            'binance': tk.BooleanVar(value=DEFAULT_EXCHANGE_VISIBILITY.get('binance', True)),
            'binance_fair': tk.BooleanVar(value=DEFAULT_EXCHANGE_VISIBILITY.get('binance_fair', True)),
            'bybit': tk.BooleanVar(value=DEFAULT_EXCHANGE_VISIBILITY.get('bybit', True)),
            'bybit_fair': tk.BooleanVar(value=DEFAULT_EXCHANGE_VISIBILITY.get('bybit_fair', True)),
            'okx': tk.BooleanVar(value=DEFAULT_EXCHANGE_VISIBILITY.get('okx', True)),
            'okx_fair': tk.BooleanVar(value=DEFAULT_EXCHANGE_VISIBILITY.get('okx_fair', True)),
            'bitget': tk.BooleanVar(value=DEFAULT_EXCHANGE_VISIBILITY.get('bitget', True)),
            'bitget_fair': tk.BooleanVar(value=DEFAULT_EXCHANGE_VISIBILITY.get('bitget_fair', True)),
            'gate': tk.BooleanVar(value=DEFAULT_EXCHANGE_VISIBILITY.get('gate', True)),
            'gate_fair': tk.BooleanVar(value=DEFAULT_EXCHANGE_VISIBILITY.get('gate_fair', True)),
            'bingx': tk.BooleanVar(value=DEFAULT_EXCHANGE_VISIBILITY.get('bingx', True)),
            'bingx_fair': tk.BooleanVar(value=DEFAULT_EXCHANGE_VISIBILITY.get('bingx_fair', True)),
            'bingx_spot': tk.BooleanVar(value=DEFAULT_EXCHANGE_VISIBILITY.get('bingx_spot', True)),
            'mexc_spot': tk.BooleanVar(value=DEFAULT_EXCHANGE_VISIBILITY.get('mexc_spot', False)),
            'bitget_spot': tk.BooleanVar(value=DEFAULT_EXCHANGE_VISIBILITY.get('bitget_spot', True)),
            'gate_spot': tk.BooleanVar(value=DEFAULT_EXCHANGE_VISIBILITY.get('gate_spot', True)),
            'aster': tk.BooleanVar(value=DEFAULT_EXCHANGE_VISIBILITY.get('aster', False)),
            'aster_fair': tk.BooleanVar(value=DEFAULT_EXCHANGE_VISIBILITY.get('aster_fair', False)),
            'aster_spot': tk.BooleanVar(value=DEFAULT_EXCHANGE_VISIBILITY.get('aster_spot', False)),
            'kucoin': tk.BooleanVar(value=DEFAULT_EXCHANGE_VISIBILITY.get('kucoin', False)),
            'kucoin_fair': tk.BooleanVar(value=DEFAULT_EXCHANGE_VISIBILITY.get('kucoin_fair', False)),
            'kucoin_spot': tk.BooleanVar(value=DEFAULT_EXCHANGE_VISIBILITY.get('kucoin_spot', False)),
            'dex': tk.BooleanVar(value=DEFAULT_EXCHANGE_VISIBILITY.get('dex', True))
        }
        
        # Привязываем обработчики изменения состояния
        for exchange, var in self.exchange_visibility.items():
            var.trace_add('write', lambda *args: self.on_exchange_visibility_changed())

        # Предрасчёт пар бирж для текущей видимости
        self._update_exchange_pairs(self.get_exchange_visibility())
        
        # Фильтры для таблицы спредов (из config/settings.py)
        self.show_only_with_spread = tk.BooleanVar(value=SHOW_ONLY_WITH_SPREAD_DEFAULT)
        self.min_spread_filter = tk.DoubleVar(value=MIN_SPREAD_FILTER_DEFAULT)
        self.max_rows_display = tk.IntVar(value=MAX_ROWS_DISPLAY_DEFAULT)  # Максимум строк в таблице
        self.search_filter = tk.StringVar(value="")  # Фильтр поиска по имени токена
        self.hide_table = tk.BooleanVar(value=False)  # Скрыть таблицу для устранения лагов
        
        # Фильтр исключения бирж - показывать только токены, которые НЕ торгуются на выбранных биржах
        # Используем DEFAULT_EXCLUDED_EXCHANGES из settings.py для начальных значений
        default_excluded = DEFAULT_EXCLUDED_EXCHANGES if DEFAULT_EXCLUDED_EXCHANGES else []
        self.exchange_exclusion = {
            'mexc': tk.BooleanVar(value='mexc' in default_excluded),
            'mexc_fair': tk.BooleanVar(value='mexc_fair' in default_excluded),
            'binance': tk.BooleanVar(value='binance' in default_excluded),
            'binance_fair': tk.BooleanVar(value='binance_fair' in default_excluded),
            'bybit': tk.BooleanVar(value='bybit' in default_excluded),
            'bybit_fair': tk.BooleanVar(value='bybit_fair' in default_excluded),
            'okx': tk.BooleanVar(value='okx' in default_excluded),
            'okx_fair': tk.BooleanVar(value='okx_fair' in default_excluded),
            'bitget': tk.BooleanVar(value='bitget' in default_excluded),
            'bitget_fair': tk.BooleanVar(value='bitget_fair' in default_excluded),
            'gate': tk.BooleanVar(value='gate' in default_excluded),
            'gate_fair': tk.BooleanVar(value='gate_fair' in default_excluded),
            'bingx': tk.BooleanVar(value='bingx' in default_excluded),
            'bingx_fair': tk.BooleanVar(value='bingx_fair' in default_excluded),
            'bingx_spot': tk.BooleanVar(value='bingx_spot' in default_excluded),
            'mexc_spot': tk.BooleanVar(value='mexc_spot' in default_excluded),
            'bitget_spot': tk.BooleanVar(value='bitget_spot' in default_excluded),
            'gate_spot': tk.BooleanVar(value='gate_spot' in default_excluded),
            'aster': tk.BooleanVar(value='aster' in default_excluded),
            'aster_fair': tk.BooleanVar(value='aster_fair' in default_excluded),
            'aster_spot': tk.BooleanVar(value='aster_spot' in default_excluded),
            'kucoin': tk.BooleanVar(value='kucoin' in default_excluded),
            'kucoin_fair': tk.BooleanVar(value='kucoin_fair' in default_excluded),
            'kucoin_spot': tk.BooleanVar(value='kucoin_spot' in default_excluded),
            'dex': tk.BooleanVar(value='dex' in default_excluded)
        }
        
        # Привязываем обработчики изменения состояния исключения бирж
        self._last_excluded_set = None
        for exchange, var in self.exchange_exclusion.items():
            var.trace_add('write', lambda *args: self._on_exchange_exclusion_changed())
        
        # Параметры обновлений таблицы/очереди

        self.last_table_update = 0
        self.pending_updates = set()  # Токены, ожидающие обновления
        self.table_refresh_loop_interval = TABLE_REFRESH_LOOP_INTERVAL  # Из config/settings.py
        self.table_executor = ThreadPoolExecutor(max_workers=1)
        self.table_update_in_progress = False
        self._table_update_start_time = 0
        self.last_full_refresh_time = time.perf_counter()
        self.table_refresh_interval = 0.0  # обновляем таблицу сразу при получении данных
        self.table_executor = ThreadPoolExecutor(max_workers=1)
        self.table_update_in_progress = False
        self._latest_table_state = None
        self.rendered_rows = {}
        self.current_row_order = []
        self.spread_colors_loaded = False
        self._table_pending_ops = None
        self._table_pending_index = 0
        self._table_pending_alerts = []
        self._table_pending_total_tokens = 0
        self._table_pending_selected_token = None
        self._table_pending_state = None
        self._table_pending_rows_count = 0
        self._table_desired_order = []
        self._table_apply_start = 0.0
        
        # Настройки и состояния внешних PyQtGraph графиков
        self.use_external_chart = USE_EXTERNAL_CHART  # Использовать PyQtGraph графики (из config/settings.py)
        self.chart_processes = {}
        self._chart_update_queue = queue.Queue()
        self.chart_live_prices: Dict[str, Dict[str, float]] = {}
        self._chart_stream_locks: Dict[str, threading.Lock] = {}
        self.chart_direct_streams: Dict[str, "DirectMexcStream"] = {}
        self._chart_exchange_order = ['mexc', 'mexc_fair', 'mexc_spot', 'binance', 'binance_fair', 'bybit', 'bybit_fair', 'okx', 'okx_fair', 'bitget', 'bitget_fair', 'bitget_spot', 'gate', 'gate_fair', 'gate_spot', 'bingx', 'bingx_fair', 'bingx_spot', 'aster', 'aster_fair', 'aster_spot', 'kucoin', 'kucoin_fair', 'kucoin_spot', 'dex']
        self._chart_history_limit = PYQT_CHART_MAX_POINTS
        self.root.after(10, self._flush_chart_updates)
        
        # Cache worker paths to optimize chart opening
        self._cached_python_exec = get_python_executable()
        
        # Resolve worker path once
        project_root = get_project_root()
        base_dir = os.path.dirname(os.path.abspath(__file__))
        potential_paths = [
            os.path.normpath(os.path.join(project_root, 'charts', 'chart_worker.py')),
            os.path.normpath(os.path.join(project_root, 'chart_worker.py')),
            os.path.normpath(os.path.join(base_dir, '..', 'charts', 'chart_worker.py')),
            os.path.normpath(os.path.join(base_dir, '..', 'chart_worker.py')),
            os.path.normpath(os.path.join(os.getcwd(), 'charts', 'chart_worker.py')),
            os.path.normpath(os.path.join(os.getcwd(), 'chart_worker.py'))
        ]
        self._cached_worker_path = None
        for path in potential_paths:
            if os.path.exists(path):
                self._cached_worker_path = path
                break
        
        if not self._cached_worker_path:
             logger.error(f"chart_worker.py not found in {potential_paths}")

        self.setup_ui()
        
        # Ensure visibility at the end of init
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.attributes("-topmost", True)
            # We'll pulse topmost so it doesn't stay stuck if not desired, 
            # but for now we keep it to ensure it appears.
            self.root.after(100, lambda: self.root.attributes("-topmost", False))
            self.root.focus_force()
            self.root.update()
            logger.info("[ChartGUI] Initialization complete, window should be visible")
        except Exception as e:
            logger.error(f"Final display sequence failed: {e}")
        
        # Warm Chart Process
        self.warm_chart_process = None
        self.warm_chart_ready = False
        self._ensure_warm_chart_process()
        
        # Bind Quick Trade Hotkey
        try:
            from config.settings import QUICK_TRADE_HOTKEY
            hotkey = QUICK_TRADE_HOTKEY if QUICK_TRADE_HOTKEY else 'F1'
            # Bind to root to catch events globally within the app
            self.root.bind(f"<{hotkey}>", self.trigger_quick_trade)
            self.root.bind(f"<{hotkey.lower()}>", self.trigger_quick_trade)
            logger.info(f"Bound Quick Trade hotkey: {hotkey}")
        except Exception as e:
            logger.error(f"Failed to bind Quick Trade hotkey: {e}")
        
        # Всегда запускаем фоновый мониторинг, но в пассивном режиме если шардинг включен
        if self.use_master_nodes.get():
            self.background_monitor.sharding_passive_mode = True
            logger.info("Background monitoring started in PASSIVE mode (Sharding active)")
        else:
            self.background_monitor.sharding_passive_mode = False
            logger.info("Background monitoring started in ACTIVE mode")
            
        self.background_monitor.start_monitoring()
        
        # Инициализируем монитор с текущим состоянием исключенных бирж
        excluded = set()
        for exchange, var in self.exchange_exclusion.items():
            if var.get():
                excluded.add(exchange)
        if excluded:
            self.background_monitor.update_excluded_exchanges(excluded)
            logger.info(f"Initialized monitor with excluded exchanges: {excluded}")
        
        # Запускаем обработку очереди мониторинга
        self.process_monitor_queue()

        # Если шардинг включен изначально - запускаем агрегатор
        if self.use_master_nodes.get():
            # Мы вызываем сразу старт агрегатора, т.к. монитор мы пропустили выше
            self._on_sharding_toggle()

    def _on_sharding_toggle(self):
        """Переключение между локальным и распределенным мониторингом"""
        use_sharding = self.use_master_nodes.get()
        logger.info(f"Sharding toggle: {use_sharding}")
        
        if use_sharding:
            # 1. Переводим локальный мониторинг в пассивный режим (только на-лету соединения)
            logger.info("Switching local background monitor to PASSIVE mode")
            self.background_monitor.sharding_passive_mode = True
            
            # ✅ ОПТИМИЗАЦИЯ ТРАФИКА: Физически закрываем все фоновые соединения
            self.background_monitor.stop_all_connections()
            
            # 2. Запускаем агрегатор мастер-нод
            if not self.master_aggregator:
                from monitors.master_node_aggregator import MasterNodeAggregator
                self.master_aggregator = MasterNodeAggregator(self, MASTER_DATA_NODES)
            
            self.master_aggregator.start()
            if hasattr(self, 'status_label'):
                self.status_label.config(text="Status: Sharding Mode (Active)", foreground="#00ff00")
        else:
            # 1. Останавливаем агрегатор
            if self.master_aggregator:
                self.master_aggregator.stop()
            
            # 2. Возвращаемся к полному локальному мониторингу
            logger.info("Switching local background monitor to ACTIVE mode")
            self.background_monitor.sharding_passive_mode = False
            
            # ✅ ВОССТАНОВЛЕНИЕ ТРАФИКА: Запускаем фоновые соединения обратно
            self.background_monitor.restart_all_connections()
            
            if hasattr(self, 'status_label'):
                self.status_label.config(text="Status: Local Monitoring", foreground="#aaaaaa")

    def handle_remote_spread_update(self, token_name, data):
        """Обработка готовых спредов от серверной ноды"""
        # data: {'spreads': {...}, 'prices': {...}, 'timestamp': ...}
        
        # 1. Обновляем локальный кеш цен (для графиков и прочего)
        if token_name not in self.background_monitor.price_data:
            self.background_monitor.price_data[token_name] = {}
        
        self.background_monitor.price_data[token_name].update(data.get('prices', {}))
        self.background_monitor.price_data[token_name]['last_update'] = data.get('timestamp')

        # 1.1 ✅ ВАЖНО: Обновляем NumPy матрицу (используется для отрисовки таблицы)
        if hasattr(self.background_monitor, 'price_matrix') and token_name in self.background_monitor.token_to_idx:
            t_idx = self.background_monitor.token_to_idx[token_name]
            prices = data.get('prices', {})
            for ex, price in prices.items():
                if ex in self.background_monitor.ex_to_idx and price is not None:
                     e_idx = self.background_monitor.ex_to_idx[ex]
                     self.background_monitor.price_matrix[t_idx, e_idx] = price

        
        # 2. Проверка алертов (Локальная логика на серверных данных)
        # Мы используем локальную систему алертов, чтобы пользователь мог менять пороги без сервера
        # 2. ✅ ПРОДВИНУТАЯ ПРОВЕРКА АЛЕРТОВ (Локальная логика)
        # Вместо доверия спредам от сервера, мы пересчитываем их локально на основе свежих цен.
        # Это гарантирует работу "Change Alert", гистерезиса и локальных порогов пользователя.
        self.background_monitor._check_spreads_for_token(token_name)
        
        # 3. Синхронизация истории
        prices = data.get('prices', {})
        if prices:
            history_kwargs = {f"{ex}_price": price for ex, price in prices.items()}
            self.background_monitor.update_history(token_name, timestamp=data.get('timestamp'), **history_kwargs)
        
        # 4. Помечаем токен как требующий обновления в таблице
        self.notify_table_update(token_name)
    
    def handle_remote_batch_update(self, updates_dict):
        """ПАКЕТНАЯ обработка данных от мастер-нод для минимизации нагрузки на GUI"""
        # updates_dict: {token_name: {spreads: {...}, prices: {...}, timestamp: ...}}
        
        start_time = time.perf_counter()
        count = 0
        
        for token_name, data in updates_dict.items():
            prices = data.get('prices', {})
            if not prices: continue
            
            # 1. Обновляем локальный кеш цен
            if token_name not in self.background_monitor.price_data:
                self.background_monitor.price_data[token_name] = {}
            
            self.background_monitor.price_data[token_name].update(prices)
            self.background_monitor.price_data[token_name]['last_update'] = data.get('timestamp')

            # 1.1 Обновляем NumPy матрицу и проверяем прострелы
            if hasattr(self.background_monitor, 'price_matrix') and token_name in self.background_monitor.token_to_idx:
                t_idx = self.background_monitor.token_to_idx[token_name]
                extremes = data.get('_extremes', {})
                
                # Сначала проверяем экстремумы (если были прострелы)
                has_spikes = False
                for ex, stats in extremes.items():
                    current_final = prices.get(ex)
                    if current_final is None: continue
                    
                    # Проверяем Max Spike
                    if stats['max'] > current_final * 1.005: # > 0.5% spike
                         e_idx = self.background_monitor.ex_to_idx.get(ex)
                         if e_idx is not None:
                             # Времено ставим Max цену
                             self.background_monitor.price_matrix[t_idx, e_idx] = stats['max']
                             has_spikes = True
                
                if has_spikes:
                     # Проверяем алерты для Max значений
                     self.background_monitor._check_spreads_for_token(token_name)
                
                # Теперь ставим финальные (актуальные) цены
                for ex, price in prices.items():
                    if ex in self.background_monitor.ex_to_idx and price is not None:
                         e_idx = self.background_monitor.ex_to_idx[ex]
                         self.background_monitor.price_matrix[t_idx, e_idx] = price
            
            # 2. Проверка алертов для финальных цен
            self.background_monitor._check_spreads_for_token(token_name)

            # 3. Синхронизация истории (только в локальном режиме)
            if not USE_MASTER_NODES:
                history_kwargs = {f"{ex}_price": price for ex, price in prices.items()}
                self.background_monitor.update_history(token_name, timestamp=data.get('timestamp'), **history_kwargs)
            else:
                # В режиме шардинга историю шлем только если открыто окно графика
                # И это делает сам MasterNodeAggregator или chart_worker напрямую.
                pass
                
            # 3.1 TUNNELING: Пересылка данных в открытые графики (если есть)
            if self.chart_processes and token_name in self.chart_processes:
                dex_price = prices.get('dex')
                dex_liq = prices.get('dex_liquidity')
                dex_vol = prices.get('dex_volume')
                if dex_price is not None or dex_liq is not None:
                    self.forward_chart_tick(token_name, dex_price, 'dex', dex_liq, dex_vol)
            
            # 4. Помечаем для обновления в таблице
            self.notify_table_update(token_name)
            count += 1

        duration = time.perf_counter() - start_time
        if count > 10:
             log_perf_event("handle_remote_batch_update", duration, threshold=0.05, tokens=count)

    def _on_window_interaction(self, event):
        """Track window movement/resize to pause updates"""
        # Only track root window events to avoid spam from every widget
        if event.widget == self.root:
            self.last_window_interaction = time.perf_counter()

    def forward_chart_tick(self, token_name, price, exchange, liquidity=None, volume=None):
        """
        Пересылает тик цены в отдельный процесс графика (chart_worker).
        Используется для туннелирования данных от мастер-нод (DEX) или других источников.
        """
        proc_info = self.chart_processes.get(token_name)
        if not proc_info:
            return

        stdin = proc_info.get("stdin")
        if not stdin:
            return

        try:
            payload = {}
            if price is not None:
                payload[exchange] = price
            
            if liquidity is not None:
                payload[f"{exchange}_liquidity"] = liquidity
                
            if volume is not None:
                payload[f"{exchange}_volume"] = volume
                
            if payload:
                stdin.write(json.dumps(payload) + "\n")
        except Exception as e:
            logger.debug(f"Failed to forward tick to {token_name}: {e}")
    
    def reload_accounts(self):
        """Reload accounts in BrowserPoolManager"""
        if hasattr(self, 'browser_pool'):
            logger.info("Reloading accounts in BrowserPoolManager...")
            self.browser_pool.reload_config()
            # Update position monitor accounts list if needed
            if hasattr(self, 'position_monitor'):
                # We might need to refresh the position monitor's internal list too
                # But for now, just reloading the browser manager is the critical part for trading
                pass

    def load_tokens(self):
        """Загрузка токенов из JSON файла"""
        tokens = load_json_data(self.current_json_file)
        if tokens is None: return []
        if isinstance(tokens, dict) and 'tokens' in tokens:
            return tokens['tokens']
        return tokens
    
    def save_tokens(self):
        """Сохранение токенов в JSON файл"""
        if not save_json_data(self.current_json_file, {"tokens": self.tokens_data}):
            messagebox.showerror("Error", "Failed to save tokens")
    
    def select_json_file(self):
        """Выбор JSON файла с токенами"""
        try:
            # Открываем диалог выбора файла
            file_path = filedialog.askopenfilename(
                title="Выберите JSON файл с токенами",
                filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
                initialdir=os.getcwd()
            )
            
            if file_path:
                # Проверяем, что файл можно прочитать
                try:
                    with open(file_path, 'r', encoding='utf-8') as f:
                        data = json.load(f)
                        if 'tokens' not in data:
                            messagebox.showerror("Ошибка", "Выбранный файл не содержит поле 'tokens'!")
                            return
                except json.JSONDecodeError:
                    messagebox.showerror("Ошибка", "Выбранный файл не является корректным JSON!")
                    return
                except Exception as e:
                    messagebox.showerror("Ошибка", f"Не удалось прочитать файл: {str(e)}")
                    return
                
                # Сохраняем путь и перезагружаем токены
                self.current_json_file = file_path
                self.tokens_data = self.load_tokens()
                self._rebuild_token_lookup()
                self._token_row_cache.clear()
                self.update_token_combobox()
                
                # Перезапускаем мониторинг с новым списком токенов
                if self.background_monitor.running:
                    logger.info("Restarting background monitor with new token file...")
                    self.background_monitor.stop_monitoring()
                    time.sleep(0.5)  # Даем время на остановку
                    self.background_monitor.start_monitoring()
                    logger.info("Background monitor restarted with new tokens")
                
                # Обновляем таблицу спредов
                if hasattr(self, 'spread_tree'):
                    self.refresh_spread_table()
                
                filename_only = os.path.basename(file_path)
                messagebox.showinfo("Успешно", f"Загружено {len(self.tokens_data)} токенов из файла:\n{filename_only}")
                if hasattr(self, 'status_label'):
                    self.status_label.config(text=f"Loaded tokens from {filename_only}")
                logger.info(f"Loaded tokens from: {file_path}")
        except Exception as e:
            logger.error(f"Error selecting JSON file: {e}")
            messagebox.showerror("Ошибка", f"Не удалось выбрать файл: {str(e)}")

    def setup_theme(self):
        """Настроить тёмную тему для ttk-виджетов"""
        apply_dark_theme(self.root)
        
        # BIND WINDOW INTERACTION EVENTS
        self.root.bind('<Configure>', self._on_window_interaction, add='+')
    
    def _on_window_interaction(self, event):
        """Track window movement/resize to pause updates"""
        # Only track root window events to avoid spam from every widget
        if event.widget == self.root:
            self.last_window_interaction = time.perf_counter()

    
    
    def process_monitor_queue(self):
        """Обработка очереди сообщений от фонового мониторинга.
        Теперь обрабатывает только важные события (алерты, открытие графиков),
        игнорируя массовые обновления цен (они идут через Pull Mode).
        """
        messages_processed = 0
        
        try:
            # ВЫГРЕБАЕМ ВСЮ ОЧЕРЕДЬ
            while True:
                try:
                    message = self.background_monitor.gui_queue.get_nowait()
                    messages_processed += 1
                    
                    msg_type = message.get('type')
                    
                    if msg_type == 'high_spread':
                        self.handle_high_spread_alert(message)
                        
                    elif msg_type == 'open_chart':
                        token_name = message.get('token')
                        if token_name:
                            # Копируем тикер и открываем график
                            ticker = f"{token_name}USDT"
                            try:
                                pyperclip.copy(ticker)
                            except Exception: pass
                            
                            token_data = self._token_lookup.get(token_name)
                            if token_data:
                                self.open_chart_for_token(token_data)
                                logger.info(f"Auto-opened chart for {token_name}")
                        
                    elif msg_type == 'price_update':
                        # Обработка обновления цены (если монитор все же шлет их в очередь)
                        self.notify_table_update(message.get('token_name'))
                except queue.Empty:
                    break
            
        except Exception as e:
            logger.error(f"Error in process_monitor_queue: {e}")
        finally:
            # ✅ SCHEDULE NEXT RUN (Critical for alerts)
            # Уменьшили до 30мс для максимальной скорости алертов
            self.root.after(30, self.process_monitor_queue)
        


    def notify_table_update(self, token_name):
        """Регистрирует токен для следующего цикла обновления таблицы"""
        if token_name:
            self.pending_updates.add(token_name)

    def _table_refresh_loop(self):
        """Цикл обновления таблицы (Pull Model). 
        Запускается периодически для применения накопленных изменений.
        """
        try:
            # Если обновление уже идет, просто выходим.
            if self.table_update_in_progress:
                return

            # PAUSE ON DRAG: If window moved recently, skip update
            if (time.perf_counter() - self.last_window_interaction) < self.interaction_pause_threshold:
                return

            # Проверяем, нужно ли обновление
            now = time.perf_counter()
            do_full_refresh = (now - self.last_full_refresh_time) > 10.0 # Раз в 10 секунд полный рефреш
            
            if self.pending_updates or do_full_refresh:
                if hasattr(self, 'spread_tree') and not (hasattr(self, 'hide_table') and self.hide_table.get()):
                    # Если накопилось слишком много обновлений (например, при запуске), 
                    # делаем полный рефреш (None), иначе частичный
                    if len(self.pending_updates) > 500 or do_full_refresh:
                        self.update_spread_table(None)
                        self.last_full_refresh_time = now
                    else:
                        self.update_spread_table(list(self.pending_updates))
                    
                    self.pending_updates.clear()
        except Exception as e:
            logger.error(f"Error in _table_refresh_loop: {e}")
        finally:
            self.root.after(self.table_refresh_loop_interval, self._table_refresh_loop)

    def execute_pending_update(self):
        """Совместимость со старым кодом: форсирует обновление из pending_updates"""
        if self.pending_updates:
            self.update_spread_table(list(self.pending_updates))
            self.pending_updates.clear()
        
        self.update_scheduled = False
        duration = time.perf_counter() - start_time
        log_perf_event(
            "execute_pending_update",
            duration,
            threshold=0.2,
            updates=updates_to_apply
        )
    
    def handle_high_spread_alert(self, message):
        """Обработка уведомления о высоком спреде"""
        token_name = message['token']
        spread = message['spread']
        price1 = message.get('price1', message.get('cex_price'))
        price2 = message.get('price2', message.get('dex_price'))
        exchange1 = message.get('exchange1', 'CEX')
        exchange2 = message.get('exchange2', 'DEX')
        message_timestamp = message.get('timestamp', time.time())
        
        # Проверяем, не отключены ли алерты
        if self.background_monitor.disable_alerts:
            return
        
        # Дополнительная проверка: не показываем дублирующиеся алерты
        # Создаем ключ для этого конкретного алерта
        alert_key = f"{token_name}_{exchange1}_{exchange2}_{message_timestamp}"
        
        # Проверяем, не был ли уже показан алерт для этого токена недавно (cooldown)
        current_time = time.time()
        # Из настроек или 0.3с по умолчанию
        gui_cooldown = getattr(self, 'alert_duplicate_window', 0.3)
        
        if hasattr(self, '_last_alert_time'):
            time_since_last = current_time - self._last_alert_time.get(token_name, 0)
            if time_since_last < gui_cooldown:  # Минимальный интервал между алертами для одного токена в GUI
                logger.debug(f"Skipping duplicate alert in GUI for {token_name} - cooldown active ({time_since_last:.2f}s)")
                return
        else:
            self._last_alert_time = {}
        
        # Запоминаем время последнего алерта для этого токена
        self._last_alert_time[token_name] = current_time
        
        # Логика гистерезиса уже обработана в background_monitor
        # Здесь просто показываем алерт, который был отправлен из монитора
        # Состояние уже установлено в мониторе, так что не нужно проверять повторно
        
        logger.info(f"High spread alert ({exchange1} vs {exchange2}): {token_name} - {spread:.2f}%")
        
        # Показываем уведомление с указанием бирж
        alert_msg = f"🚨 High spread detected!\n\nToken: {token_name}\nSpread: {spread:.2f}%\n{exchange1} Price: {price1:.6f}\n{exchange2} Price: {price2:.6f}\n\nOpen chart?"
        
        # Звуковой сигнал
        if getattr(self.background_monitor, 'enable_alert_sound', ENABLE_ALERT_SOUND):
            try:
                import winsound
                winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
            except ImportError:
                try:
                    import os
                    os.system('echo \a')
                except:
                    pass
        
        # ✅ ОПТИМИЗАЦИЯ: Убрали БЛОКИРУЮЩИЙ messagebox, который вешал GUI.
        # Вместо этого просто открываем график если включено в настройках, 
        # или выводим немодальное окно (в будущем можно добавить тост).
        
        if AUTO_OPEN_CHARTS:
            # Находим токен в данных для открытия
            token_data = self._token_lookup.get(token_name)
            if token_data:
                self.open_chart_for_token(token_data)
                logger.info(f"Auto-opened chart for {token_name} due to high spread")
        else:
            # Если автооткрытие выключено, можно показать неблокирующее окно
            # Но пока ограничимся логом и звуком, чтобы не спамить и не лагать.
            pass

    def trigger_quick_trade(self, event=None):
        """
        Обработчик горячей клавиши быстрой торговли (F1).
        Открывает окно торговли для текущего активного токена и переключает все браузеры.
        """
        if event:
            logger.info(f"Hotkey event: keysym={event.keysym}, widget={event.widget}")

        # Ignore if typing in an input field
        if event and event.widget:
            try:
                import tkinter as tk
                from tkinter import ttk
                if isinstance(event.widget, (tk.Entry, tk.Text, ttk.Entry)):
                    return
                # Also check for class name string
                if "entry" in str(event.widget).lower() or "text" in str(event.widget).lower():
                    return
            except Exception: pass

        try:
            # Определяем токен. 
            # 1. Если есть активный (последний открытый или кликнутый) токен
            token_name = getattr(self, 'current_active_token', None)
            
            # 2. Если нет, берем последний из списка открытых окон трейдинга
            if not token_name and self.mexc_trader_windows:
                token_name = list(self.mexc_trader_windows.keys())[-1]
            
            if not token_name:
                logger.warning("Quick Trade: No active token found")
                return

            logger.info(f"⚡ Quick Trade triggered for {token_name}")
            
            # 1. Открываем/показываем окно торговли
            if self.enable_mexc_trading and self.browser_pool:
                # Находим данные токена
                token_data = self._token_lookup.get(token_name)
                if not token_data:
                    # Пытаемся найти в списке токенов
                    for t in self.tokens_data:
                        if t['name'] == token_name:
                            token_data = t
                            break
                
                if token_data:
                    # Используем существующую логику открытия окна
                    # Это создаст окно если нет, или покажет существующее
                    # И самое главное - это инициализирует браузеры если нужно
                    self.open_chart_for_token(token_data, open_trader=True)
                    
                    # 2. Принудительно переключаем все браузеры на этот тикер
                    # Получаем окно трейдера
                    trader_window = self.mexc_trader_windows.get(token_name)
                    if trader_window and trader_window.browser:
                        # Отправляем команду переключения
                        # switch_ticker в MultiAccountBrowserWrapper переключит ВСЕ браузеры
                        trader_window.browser.switch_to_ticker(token_name)
                        
                        # Фокусируем окно трейдинга
                        trader_window.window.deiconify()
                        trader_window.window.lift()
                        trader_window.window.focus_force()
                        
                        # Опционально: Воспроизводим звук
                        # try:
                        #     import winsound
                        #     winsound.Beep(1500, 100)
                        # except: pass
                else:
                    logger.error(f"Quick Trade: Token data not found for {token_name}")

        except Exception as e:
            logger.error(f"Error in trigger_quick_trade: {e}", exc_info=True)

    def reload_hotkey(self):
        """Reload Quick Trade hotkey from settings"""
        try:
            # Re-import settings to get the latest value
            import importlib
            import config.settings
            importlib.reload(config.settings)
            from config.settings import QUICK_TRADE_HOTKEY
            
            hotkey = QUICK_TRADE_HOTKEY if QUICK_TRADE_HOTKEY else 'F1'
            
            # Bind new hotkey
            self.root.bind(f"<{hotkey}>", self.trigger_quick_trade)
            self.root.bind(f"<{hotkey.lower()}>", self.trigger_quick_trade)
            logger.info(f"Reloaded Quick Trade hotkey: {hotkey}")
            
        except Exception as e:
            logger.error(f"Failed to reload Quick Trade hotkey: {e}")

    def _handle_external_hotkey(self, key, token_name):
        """Handle hotkey event from external chart process"""
        logger.info(f"Handling external hotkey for {token_name}")
        
        # Set as active token
        self.current_active_token = token_name
        
        if key == QUICK_TRADE_HOTKEY.upper():
            self.trigger_quick_trade()
        elif key == POSITION_MONITOR_HOTKEY.upper():
            self.toggle_position_monitor()

    def open_chart_for_token(self, token, open_trader=False):
        """Открытие графика для конкретного токена"""
        symbol = token.get('name')
        if not symbol: return
        
        # --- LINKING LOGIC (IPC) ---
        if self.current_link_group != "---":
            # Formatting symbol: BTC -> BTC_USDT
            ipc_symbol = symbol
            if "_" not in ipc_symbol:
                ipc_symbol = f"{ipc_symbol}_USDT"
                
            # If linked, we emit IPC message instead of opening new window
            print(f"[IPC] SYMBOL_CHANGED:{ipc_symbol}:GROUP:{self.current_link_group}", flush=True)
            # We skip window opening ONLY if we are actually a workspace child
            # Otherwise, we might be linked to nothing in standalone mode.
            if self.is_workspace_child:
                logger.info(f"[Linking] Emitted IPC for {symbol} to group {self.current_link_group}")
                return
        
        # Если чарт уже открыт, просто выходим
        if self.use_external_chart:
            existing = self.chart_processes.get(symbol)
            if existing:
                proc = existing.get('proc')
                if proc and proc.poll() is None:
                    # Если нужно открыть трейдер для уже открытого чарта
                    if open_trader:
                        pass # Продолжаем к блоку открытия трейдера
                    else:
                        logger.debug(f"Chart for {symbol} already running")
                        return
                        
        # ✅ НОВОЕ: Запрашиваем подключения "по требованию" для этой монеты
        if hasattr(self, 'background_monitor'):
            self.background_monitor.ensure_token_monitored(
                symbol, 
                on_demand_exchanges=CHART_ON_DEMAND_EXCHANGES
            )

        # Запоминаем активный токен для быстрой торговли
        self.current_active_token = symbol
        # Размеры окон из настроек
        chart_w = PYQT_CHART_WINDOW_WIDTH if self.use_external_chart else CHART_WINDOW_WIDTH
        chart_h = PYQT_CHART_WINDOW_HEIGHT if self.use_external_chart else CHART_WINDOW_HEIGHT


        # Calculate slot and coordinates
        slot = self._get_next_available_slot(token.get('name'))
        
        # Screen width for wrapping
        screen_w = self.root.winfo_screenwidth()
        cols = TILING_MAX_COLUMNS if TILING_MAX_COLUMNS > 0 else max(1, screen_w // (chart_w + WINDOW_H_PADDING))
        
        col = slot % cols
        row = 0 # slot // cols - Force all charts to the top row (overlap if > cols)
        
        chart_x = WINDOW_LEFT_MARGIN + col * (chart_w + WINDOW_H_PADDING)
        chart_y = WINDOW_TOP_MARGIN 
        
        trade_x = chart_x
        # Окно трейдинга прямо на графике (использует его координаты)
        trade_y = chart_y + TRADING_WINDOW_VERTICAL_OFFSET
        
        logger.debug(f"POSITION DEBUG: {token.get('name')} | Chart: {chart_x},{chart_y} | Trade: {trade_x},{trade_y}")
        logger.debug(f"CONSTANTS DEBUG: chart_h={chart_h}, chart_w={chart_w}, trader_h={MEXC_TRADING_WINDOW_HEIGHT}, V_PADDING={WINDOW_V_PADDING}")

        # Получаем расширенную видимость для графика (с учетом on-demand)
        chart_visibility = self.get_chart_visibility()
        self._open_external_chart_process(token, x=chart_x, y=chart_y, initial_visibility=chart_visibility)

        # ✅ MEXC Trading Window - открываем для внешних графиков тоже
        if open_trader and self.enable_mexc_trading and self.browser_pool:
            try:
                from ui.mexc_trader_window import MexcTraderWindow
                
                symbol = token.get('name')
                
                # Проверяем, нет ли уже открытого окна для этого токена
                if symbol not in self.mexc_trader_windows:
                    # Получаем браузер из пула
                    browser = self.browser_pool.get_browser_for_token(symbol)
                    
                    # Коллбэк для освобождения браузера при закрытии окна
                    def on_trader_close():
                        # Освобождаем браузер
                        self.browser_pool.release_browser(symbol)
                        if symbol in self.mexc_trader_windows:
                            del self.mexc_trader_windows[symbol]
                        
                        # Освобождаем слот
                        self._release_slot(symbol)
                        
                        logger.info(f"MEXC Trading Window for {symbol} released browser (external chart)")
                    
                    trader_window = MexcTraderWindow(
                        parent=self.root,
                        token_data=token,
                        browser=browser,
                        always_on_top=self.mexc_trading_always_on_top,
                        on_close_callback=on_trader_close,
                        x=trade_x,
                        y=trade_y
                    )

                    self.mexc_trader_windows[symbol] = trader_window
                    
                    # Log actual geometry of trader window
                    self.root.after(1000, lambda w=trader_window, s=symbol: logger.debug(f"TRADER DEBUG: {s} | Geometry: {w.window.geometry()}"))

                    logger.info(f"MEXC Trading Window for {symbol} created (external chart)")
                else:
                    # Если окно уже открыто, просто показываем его
                    self.mexc_trader_windows[symbol].show()
                    logger.info(f"MEXC Trading Window already open for {symbol}, bringing to front")
                    
            except Exception as e:
                logger.error(f"Error opening MEXC trading window: {e}", exc_info=True)
        
        # Увеличиваем счетчик открытых окон для внешних графиков
        self.open_chart_count += 1
        return
    
    def close_chart_window(self, chart, chart_window):
        """Закрытие окна графика с уменьшением счетчика"""
        # Уменьшаем счетчик открытых окон
        if self.open_chart_count > 0:
            self.open_chart_count -= 1
        
        # Освобождаем слот
        symbol = getattr(chart, 'current_symbol', None)
        if symbol:
            self._release_slot(symbol)

        # Останавливаем график и закрываем окно
        self.stop_chart(chart, chart_window)

    def _get_next_available_slot(self, token_name):
        """Находит следующий свободный слот для окна"""
        if token_name in self.token_to_slot:
            return self.token_to_slot[token_name]
            
        slot = 0
        while slot in self.occupied_slots:
            slot += 1
            
        self.occupied_slots[slot] = token_name
        self.token_to_slot[token_name] = slot
        return slot

    def _release_slot(self, token_name):
        """Освобождает слот при закрытии окна"""
        slot = self.token_to_slot.pop(token_name, None)
        if slot is not None:
            self.occupied_slots.pop(slot, None)
            logger.info(f"Released window slot {slot} for {token_name}")

    def show_position_monitor(self, trader_window=None):
        """Показать или создать синглтон окно мониторинга позиций"""
        if not self.enable_mexc_trading:
            return

        try:
            # Если окно уже существует и не закрыто
            if self.position_monitor and self.position_monitor.window.winfo_exists():
                self.position_monitor.show()
                return

            # Создаем новое окно
            import json
            import os
            
            # Получаем путь к config.json
            if self.browser_pool and hasattr(self.browser_pool, 'config_path'):
                config_path = self.browser_pool.config_path
            else:
                project_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                config_path = os.path.join(project_dir, 'mexc trader', 'config.json')
            
            if not os.path.exists(config_path):
                logger.warning(f"Config file not found: {config_path}")
                return

            with open(config_path, 'r', encoding='utf-8') as f:
                config = json.load(f)
            
            accounts = []
            if isinstance(config, list):
                accounts = [acc for acc in config if acc.get('enabled', True)]
            elif isinstance(config, dict):
                accounts = [config]
            
            if accounts:
                from ui.position_monitor_widget import PositionMonitorWidget
                self.position_monitor = PositionMonitorWidget(
                    self.root,
                    accounts,
                    trader_window=trader_window,
                    always_on_top=self.mexc_trading_always_on_top,
                    on_config_change=self.reload_accounts
                )
                logger.info(f"Singleton Position monitor widget created for {len(accounts)} accounts")
            else:
                logger.warning("No enabled accounts found, position monitor disabled")
                
        except Exception as e:
            logger.error(f"Failed to show position monitor: {e}", exc_info=True)

    def toggle_position_monitor(self):
        """Переключить видимость окна мониторинга позиций"""
        if not self.enable_mexc_trading:
            return
            
        try:
            if self.position_monitor and self.position_monitor.window.winfo_exists():
                if self.position_monitor.window.winfo_viewable():
                    self.position_monitor.window.withdraw()
                    logger.info("Position monitor hidden via hotkey")
                else:
                    self.position_monitor.show()
                    logger.info("Position monitor shown via hotkey")
            else:
                self.show_position_monitor()
        except Exception as e:
            logger.error(f"Failed to toggle position monitor: {e}")
    
    def toggle_charts_always_on_top(self, value=None):
        """Переключение режима 'поверх всех окон' для всех графиков"""
        if value is not None:
            self.charts_always_on_top = value
        else:
            self.charts_always_on_top = not self.charts_always_on_top
        
        # Применяем настройку ко всем открытым графикам
        for chart, chart_window in self.charts:
            try:
                chart_window.attributes('-topmost', self.charts_always_on_top)
            except Exception as e:
                logger.error(f"Error setting topmost attribute: {e}")
        
        # Применяем настройку к PyQtGraph графикам через Win32 API
        self._apply_always_on_top_to_pyqt_charts(self.charts_always_on_top)
        
        # Обновляем текст кнопки если она существует
        if hasattr(self, 'always_on_top_button') and self.always_on_top_button.winfo_exists():
            if self.charts_always_on_top:
                self.always_on_top_button.config(text="📌 Charts: Always On Top ✓")
            else:
                self.always_on_top_button.config(text="📌 Charts: Always On Top")
        
        logger.info(f"Charts always on top: {self.charts_always_on_top}")
    
    def toggle_spread_charts_always_on_top(self, value=None):
        """Переключение режима 'поверх всех окон' для всех Spread History Charts"""
        if value is not None:
            self.spread_charts_always_on_top = value
        else:
            self.spread_charts_always_on_top = not self.spread_charts_always_on_top
        
        # Применяем настройку ко всем открытым Spread Charts
        for spread_chart in self.spread_charts:
            try:
                if hasattr(spread_chart, 'window'):
                    spread_chart.window.attributes('-topmost', self.spread_charts_always_on_top)
                    # Обновляем внутренний флаг spread chart
                    spread_chart.always_on_top = self.spread_charts_always_on_top
            except Exception as e:
                logger.error(f"Error setting topmost attribute for spread chart: {e}")
        
        # Применяем настройку к PyQtGraph спредовым графикам через Win32 API
        self._apply_always_on_top_to_pyqt_spread_charts(self.spread_charts_always_on_top)
        
        # Обновляем текст кнопки если она существует
        if hasattr(self, 'spread_always_on_top_button') and self.spread_always_on_top_button.winfo_exists():
            if self.spread_charts_always_on_top:
                self.spread_always_on_top_button.config(text="📊 Spread Charts: Always On Top ✓")
            else:
                self.spread_always_on_top_button.config(text="📊 Spread Charts: Always On Top")
        
        logger.info(f"Spread charts always on top: {self.spread_charts_always_on_top}")
    
    def toggle_mexc_trading_always_on_top(self, value=None):
        """Переключение режима 'поверх всех окон' для всех окон трейдинга MEXC"""
        if value is not None:
            self.mexc_trading_always_on_top = value
        else:
            self.mexc_trading_always_on_top = not self.mexc_trading_always_on_top
        
        # Применяем настройку ко всем открытым окнам трейдера
        for symbol, trader_window in self.mexc_trader_windows.items():
            try:
                trader_window.window.attributes('-topmost', self.mexc_trading_always_on_top)
                # Обновляем внутренний флаг окна трейдера
                trader_window.always_on_top = self.mexc_trading_always_on_top
                # Обновляем виджет позиций если он есть
                if hasattr(trader_window, 'position_monitor') and trader_window.position_monitor:
                    trader_window.position_monitor.window.attributes('-topmost', self.mexc_trading_always_on_top)
                    trader_window.position_monitor.always_on_top = self.mexc_trading_always_on_top
            except Exception as e:
                logger.error(f"Error setting topmost attribute for trader window {symbol}: {e}")
        
        # Обновляем текст кнопки если она существует
        if hasattr(self, 'trading_always_on_top_button') and self.trading_always_on_top_button.winfo_exists():
            if self.mexc_trading_always_on_top:
                self.trading_always_on_top_button.config(text="💰 Trading: Always On Top ✓")
            else:
                self.trading_always_on_top_button.config(text="💰 Trading: Always On Top")
        
        logger.info(f"MEXC Trading always on top: {self.mexc_trading_always_on_top}")
    
    def _apply_always_on_top_to_pyqt_charts(self, always_on_top: bool):
        """Применение флага 'поверх всех окон' к PyQtGraph графикам через Win32 API"""
        try:
            import win32gui
            import win32con
        except ImportError:
            # Если win32gui не доступен, пытаемся использовать альтернативный метод
            logger.warning("win32gui not available, cannot set always-on-top for PyQtGraph charts")
            return
        
        # Ищем все окна с заголовком "PyQtGraph Hybrid Chart"
        def enum_windows_callback(hwnd, windows):
            if win32gui.IsWindowVisible(hwnd):
                window_title = win32gui.GetWindowText(hwnd)
                if "PyQtGraph Hybrid Chart" in window_title:
                    windows.append((hwnd, window_title))
        
        windows = []
        try:
            win32gui.EnumWindows(enum_windows_callback, windows)
        except Exception as e:
            logger.error(f"Error enumerating windows: {e}")
            return
        
        # Применяем флаг к найденным окнам
        for hwnd, title in windows:
            try:
                # Используем SetWindowPos напрямую для установки флага "поверх всех окон"
                # Это более надежный способ, чем изменение стилей окна
                win32gui.SetWindowPos(
                    hwnd,
                    win32con.HWND_TOPMOST if always_on_top else win32con.HWND_NOTOPMOST,
                    0, 0, 0, 0,
                    win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_SHOWWINDOW
                )
                
                logger.info(f"Set always-on-top={always_on_top} for window: {title}")
            except Exception as e:
                logger.error(f"Error setting always-on-top for window {title}: {e}")
    
    def _apply_always_on_top_to_pyqt_spread_charts(self, always_on_top: bool):
        """Применение флага 'поверх всех окон' к PyQtGraph спредовым графикам через Win32 API"""
        try:
            import win32gui
            import win32con
        except ImportError:
            # Если win32gui не доступен, пытаемся использовать альтернативный метод
            logger.warning("win32gui not available, cannot set always-on-top for PyQtGraph spread charts")
            return
        
        # Ищем все окна с заголовком "Spread History"
        def enum_windows_callback(hwnd, windows):
            if win32gui.IsWindowVisible(hwnd):
                window_title = win32gui.GetWindowText(hwnd)
                if "Spread History" in window_title:
                    windows.append((hwnd, window_title))
        
        windows = []
        try:
            win32gui.EnumWindows(enum_windows_callback, windows)
        except Exception as e:
            logger.error(f"Error enumerating windows: {e}")
            return
        
        # Применяем флаг к найденным окнам
        for hwnd, title in windows:
            try:
                # Используем SetWindowPos напрямую для установки флага "поверх всех окон"
                # Это более надежный способ, чем изменение стилей окна
                win32gui.SetWindowPos(
                    hwnd,
                    win32con.HWND_TOPMOST if always_on_top else win32con.HWND_NOTOPMOST,
                    0, 0, 0, 0,
                    win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_SHOWWINDOW
                )
                
                logger.info(f"Set always-on-top={always_on_top} for spread chart window: {title}")
            except Exception as e:
                logger.error(f"Error setting always-on-top for spread chart window {title}: {e}")
    
    def start_background_monitoring(self):
        """Запуск фонового мониторинга"""
        if self.background_monitor.running:
            messagebox.showinfo("Инфо", "Фоновый мониторинг уже запущен")
            return
        
        self.background_monitor.start_monitoring()
        self.start_monitor_button.config(text="Запустить мониторинг ✓")
        self.status_label.config(text="⚡ Режим по событиям | Обновление по данным WebSocket (50мс задержка)")
        logger.info("Background monitoring started from GUI - EVENT DRIVEN MODE")
        
        # Запускаем периодическое обновление статистики в консоль
        # УБРАНО: автоматическое обновление статистики по таймеру
        # Статистика теперь обновляется event-driven при изменении данных
        # self.schedule_stats_update()
    
    def stop_background_monitoring(self):
        """Остановка фонового мониторинга"""
        if not self.background_monitor.running:
            messagebox.showinfo("Инфо", "Фоновый мониторинг не запущен")
            return
        
        self.background_monitor.stop_monitoring()
        self.start_monitor_button.config(text="Запустить мониторинг")
        self.status_label.config(text="Фоновый мониторинг остановлен")
        logger.info("Background monitoring stopped from GUI")
    
    def show_connection_stats(self):
        """Показывает статистику оптимизированных подключений"""
        try:
            stats = self.background_monitor.get_connection_stats()
            
            old_approach = stats['monitored_tokens'] * stats['total_exchanges']
            new_approach = stats.get('total_connections', stats['active_connections'])
            savings = ((old_approach - new_approach) / old_approach * 100) if old_approach > 0 else 0
            
            # Подсчитываем токены с ценами и без цен
            price_stats = self.get_price_statistics()
            
            message = f"""📊 Статистика оптимизированных подключений:

🔗 Активных подключений: {stats['active_connections']}
🏢 Всего бирж: {stats['total_exchanges']}
🔌 Всего WebSocket подключений: {stats.get('total_connections', stats['active_connections'])}
📈 Подписанных символов: {stats['total_symbols']}
🪙 Мониторимых токенов: {stats['monitored_tokens']}

⚡ ОПТИМИЗАЦИЯ:
• Старый подход: {old_approach} подключений (по 1 на токен)
• Новый подход: {new_approach} подключений (батчи)
• Экономия: {savings:.1f}%

🎨 СТАТУС ТОКЕНОВ:
• 🟢 Цветные (с ценами): {price_stats['tokens_with_prices']} из {price_stats['total_tokens']}
• ⚪ Серые (без цен): {price_stats['tokens_without_prices']} из {price_stats['total_tokens']}
• 📊 Процент покрытия: {price_stats['coverage_percent']:.1f}%

📋 ПО БИРЖАМ:
• MEXC: {price_stats['mexc_count']} токенов
• Binance: {price_stats['binance_count']} токенов
• Bybit: {price_stats['bybit_count']} токенов
• OKX: {price_stats['okx_count']} токенов
• Bitget: {price_stats['bitget_count']} токенов
• DEX: {price_stats['dex_count']} токенов

✅ Результат: Стабильная работа с минимальным количеством подключений!"""
            
            messagebox.showinfo("Статистика подключений", message)
        except Exception as e:
            messagebox.showerror("Ошибка", f"Не удалось получить статистику: {e}")
    
    def get_price_statistics(self):
        """Подсчитывает статистику по ценам токенов"""
        total_tokens = len(self.tokens_data)
        tokens_with_prices = 0
        tokens_without_prices = 0
        
        # Счетчики по биржам
        exchange_counts = {
            'mexc': 0,
            'binance': 0,
            'bybit': 0,
            'okx': 0,
            'bitget': 0,
            'dex': 0
        }
        
        for token in self.tokens_data:
            token_name = token['name']
            
            # Пропускаем токены из черного списка
            if self.background_monitor.is_blacklisted(token_name):
                total_tokens -= 1
                continue
            
            price_data = self.background_monitor.price_data.get(token_name, {})
            
            # Проверяем есть ли хоть одна цена
            has_price = False
            for exchange in ['mexc', 'binance', 'bybit', 'okx', 'bitget', 'dex']:
                if price_data.get(exchange) is not None:
                    has_price = True
                    exchange_counts[exchange] += 1
            
            if has_price:
                tokens_with_prices += 1
            else:
                tokens_without_prices += 1
        
        coverage_percent = (tokens_with_prices / total_tokens * 100) if total_tokens > 0 else 0
        
        return {
            'total_tokens': total_tokens,
            'tokens_with_prices': tokens_with_prices,
            'tokens_without_prices': tokens_without_prices,
            'coverage_percent': coverage_percent,
            'mexc_count': exchange_counts['mexc'],
            'binance_count': exchange_counts['binance'],
            'bybit_count': exchange_counts['bybit'],
            'okx_count': exchange_counts['okx'],
            'bitget_count': exchange_counts['bitget'],
            'dex_count': exchange_counts['dex']
        }
    
    def schedule_stats_update(self):
        """Периодически выводит статистику в консоль"""
        if self.background_monitor.running:
            stats = self.get_price_statistics()
            
            print("\n" + "="*80)
            print("📊 СТАТИСТИКА ТОКЕНОВ:")
            print("="*80)
            print(f"🟢 Цветные (с ценами):  {stats['tokens_with_prices']:3d} / {stats['total_tokens']} ({stats['coverage_percent']:.1f}%)")
            print(f"⚪ Серые (без цен):     {stats['tokens_without_prices']:3d} / {stats['total_tokens']}")
            print()
            print("📋 ПО БИРЖАМ:")
            print(f"  • MEXC:    {stats['mexc_count']:3d} токенов")
            print(f"  • Binance: {stats['binance_count']:3d} токенов")
            print(f"  • Bybit:   {stats['bybit_count']:3d} токенов  {'⚠️ НЕ РАБОТАЕТ!' if stats['bybit_count'] == 0 else '✅'}")
            print(f"  • OKX:     {stats['okx_count']:3d} токенов")
            print(f"  • Bitget:  {stats['bitget_count']:3d} токенов  {'⚠️ НЕ РАБОТАЕТ!' if stats['bitget_count'] == 0 else '✅'}")
            print(f"  • DEX:     {stats['dex_count']:3d} токенов")
            print("="*80 + "\n")
            
            # Обновление каждые 5 секунд
            self.root.after(5000, self.schedule_stats_update)
    
    def open_monitor_settings(self):
        """Открытие диалога настроек мониторинга - теперь открывает общие настройки"""
        # Перенаправляем на общие настройки, так как Monitor Settings объединен с ними
        self.open_settings_dialog()
    
    def open_settings_dialog(self):
        """Открытие диалога настроек приложения"""
        try:
            dialog = SettingsDialog(self.root, self)
            # SettingsDialog наследуется от tk.Toplevel, поэтому grab_set() работает напрямую
            # Но wait_window должен ждать сам dialog, а не dialog.dialog
        except Exception as e:
            logger.error(f"Error opening settings dialog: {e}")
            messagebox.showerror("Error", f"Failed to open settings dialog: {str(e)}")
    
    def open_color_settings(self):
        """Открытие окна настройки цветов интерфейса"""
        try:
            from ui.styles import ColorSettingsDialog
            ColorSettingsDialog(self.root, self)
        except Exception as e:
            logger.error(f"Error opening color settings: {e}")
            messagebox.showerror("Error", f"Failed to open color settings: {str(e)}")
    
    def toggle_alerts(self):
        """Переключение состояния алертов"""
        self.background_monitor.disable_alerts = not self.background_monitor.disable_alerts
        
        if self.background_monitor.disable_alerts:
            self.toggle_alerts_button.config(text="🔔 Включить алерты")
            self.status_label.config(text="Алерты высокого спреда выключены")
            logger.info("High spread alerts disabled")
        else:
            self.toggle_alerts_button.config(text="🔕 Выключить алерты")
            self.status_label.config(text="Алерты высокого спреда включены")
            logger.info("High spread alerts enabled")
            
    
    def open_blacklist_dialog(self):
        """Открытие диалога управления черным списком"""
        BlacklistDialog(self.root, self.background_monitor, self)
    
    
    def on_exchange_visibility_changed(self, *args):
        """Обработка изменения видимости бирж"""
        visibility = self.get_exchange_visibility()
        chart_visibility = self.get_chart_visibility()
        
        # 1. Обновляем видимость в мониторе (для управления WebSocket)
        if hasattr(self, 'background_monitor'):
            self.background_monitor.update_exchange_visibility(visibility)
            
        # 2. Обновляем главную таблицу (используем только галочки)
        self.update_spread_table()
        
        # 3. Обновляем все открытые графики (используем галочки + on-demand)
        
        # Внешние графики (PyQt5) - через очередь
        from charts.chart_engine import VisibilityUpdate
        for symbol, entry in self.chart_processes.items():
            queue_item = entry.get('queue')
            if queue_item:
                update = VisibilityUpdate(visibility=chart_visibility)
                queue_item.put(update)
                
        # Внешние графики (PyQtGraph) - через stdin
        if self.chart_processes:
            payload = {
                "type": "visibility",
                "visibility": chart_visibility
            }
            try:
                json_payload = json.dumps(payload) + "\n"
                for symbol, info in self.chart_processes.items():
                    writer = info.get("stdin")
                    proc = info.get("proc")
                    if writer and proc and proc.poll() is None:
                        try:
                            writer.write(json_payload)
                            writer.flush()
                        except Exception as e:
                            logger.error(f"Failed to send visibility update to {symbol}: {e}")
            except Exception as e:
                logger.error(f"Error preparing visibility payload: {e}")

        # Внутренние графики (HybridChart)
        for chart_item in self.charts:
            # self.charts может содержать кортежи (chart, window) или просто chart
            chart = chart_item[0] if isinstance(chart_item, tuple) else chart_item
            if hasattr(chart, 'update_visibility'):
                chart.update_visibility(chart_visibility)
        
        # Спредовые графики (Spread History Charts)
        for spread_chart in self.spread_charts:
            if hasattr(spread_chart, 'update_visibility'):
                spread_chart.update_visibility(chart_visibility)
    
    def get_exchange_visibility(self):
        """Получить словарь видимости бирж из чекбоксов (для таблицы)"""
        return {key: var.get() for key, var in self.exchange_visibility.items()}

    def get_chart_visibility(self):
        """Получить словарь видимости для графиков (строго по списку on-demand)"""
        # Инициализируем словарь со всеми False
        visibility = {key: False for key in self.exchange_visibility.keys()}
        
        # Включаем ТОЛЬКО те, что выбраны в "On-demand chart connections"
        for exchange in CHART_ON_DEMAND_EXCHANGES:
            visibility[exchange] = True
            
        return visibility
    
    def _on_exchange_exclusion_changed(self):
        """Обработчик изменения состояния исключения бирж"""
        # Собираем список исключенных бирж
        excluded = set()
        for exchange, var in self.exchange_exclusion.items():
            if var.get():
                excluded.add(exchange)
        
        # Debounce: не обновляем если список не изменился
        if excluded == getattr(self, '_last_excluded_set', None):
            return
        self._last_excluded_set = excluded
        
        # Обновляем монитор
        self.background_monitor.update_excluded_exchanges(excluded)
        logger.info(f"Exchange exclusion updated: {excluded}")
        
        # Обновляем таблицу
        if hasattr(self, 'spread_tree'):
            self.update_spread_table()
    
    def _rebuild_token_lookup(self):
        """Перестроить быстрый словарь токенов и очистить устаревший кеш."""
        try:
            self._token_lookup = {
                token['name']: token
                for token in self.tokens_data
                if isinstance(token, dict) and token.get('name')
            }
        except Exception as exc:
            logger.error(f"Failed to rebuild token lookup: {exc}")
            self._token_lookup = {}
        
        logger.info(f"Rebuilt token lookup: {len(self._token_lookup)} tokens")

        if self._token_row_cache:
            self._token_row_cache = {
                name: row
                for name, row in self._token_row_cache.items()
                if name in self._token_lookup
            }

    def _compute_visibility_signature(self, visibility):
        return compute_visibility_signature(visibility)

    def _update_exchange_pairs(self, visibility):
        """
        Динамически формирует список пар для сравнения на основе видимых бирж.
        Теперь сравнивается 'всё со всем', что включено галочками.
        """
        visible_exchanges = [ex for ex, value in visibility.items() if value]
        
        # Генерируем все возможные уникальные комбинации пар из видимых бирж
        import itertools
        self._exchange_pairs = list(itertools.combinations(visible_exchanges, 2))
        
        logger.info(f"Dynamic exchange pairs updated: {len(self._exchange_pairs)} pairs from {len(visible_exchanges)} visible exchanges")

    def _get_current_filters(self):
        filters = {}
        try:
            filters['show_only'] = bool(self.show_only_with_spread.get())
        except Exception:
            filters['show_only'] = False
        # Собираем список бирж, которые нужно исключить
        excluded = set()
        for exchange, var in self.exchange_exclusion.items():
            if var.get():
                excluded.add(exchange)
        filters['excluded_exchanges'] = excluded
        try:
            filters['min_spread'] = float(self.min_spread_filter.get())
        except Exception:
            filters['min_spread'] = 0.0
        try:
            filters['max_rows'] = int(self.max_rows_display.get())
        except Exception:
            filters['max_rows'] = 200
        try:
            search_text = self.search_filter.get()
        except Exception:
            search_text = ""
        filters['search_text'] = (search_text or "").strip().upper()
        return filters

    def _filters_to_tuple(self, filters):
        return filters_to_tuple(filters)

    def _build_visible_columns(self, visibility):
        columns = ['Token', 'Chain']
        if visibility.get('mexc'):
            columns.append('MEXC')
        if visibility.get('mexc_fair'):
            columns.append('MEXC Fair')
        if visibility.get('mexc_spot'):
            columns.append('MEXC Spot')
        if visibility.get('binance'):
            columns.append('Binance')
        if visibility.get('binance_fair'):
            columns.append('Binance Fair')
        if visibility.get('bybit'):
            columns.append('Bybit')
        if visibility.get('bybit_fair'):
            columns.append('Bybit Fair')
        if visibility.get('okx'):
            columns.append('OKX')
        if visibility.get('okx_fair'):
            columns.append('OKX Fair')
        if visibility.get('bitget'):
            columns.append('Bitget')
        if visibility.get('bitget_fair'):
            columns.append('Bitget Fair')
        if visibility.get('bitget_spot'):
            columns.append('Bitget Spot')
        if visibility.get('gate'):
            columns.append('Gate')
        if visibility.get('gate_fair'):
            columns.append('Gate Fair')
        if visibility.get('gate_spot'):
            columns.append('Gate Spot')
        if visibility.get('bingx'):
            columns.append('BingX')
        if visibility.get('bingx_fair'):
            columns.append('BingX Fair')
        if visibility.get('bingx_spot'):
            columns.append('BingX Spot')
        if visibility.get('aster'):
            columns.append('Aster')
        if visibility.get('aster_fair'):
            columns.append('Aster Fair')
        if visibility.get('aster_spot'):
            columns.append('Aster Spot')
        if visibility.get('kucoin'):
            columns.append('KuCoin')
        if visibility.get('kucoin_fair'):
            columns.append('KuCoin Fair')
        if visibility.get('kucoin_spot'):
            columns.append('KuCoin Spot')
        if visibility.get('dex'):
            columns.append('DEX Price')
        columns.append('Spread %')
        return columns

    def _compute_token_row(self, token, visibility, visibility_signature, token_prices=None):
        token_name = token.get('name') if isinstance(token, dict) else None
        if not token_name:
            return None

        # ✅ ОПТИМИЗАЦИЯ: Используем переданный NumPy массив цен вместо словаря
        # Если массив не передан, берем из монитора (fallback)
        if token_prices is None:
            price_data = self.background_monitor.price_data.get(token_name, {})
        else:
            # (Это все равно быстрее, чем копирование 2000 словарей в главном потоке)
            price_data = {ex: token_prices[idx] for ex, idx in self.background_monitor.ex_to_idx.items() 
                         if not np.isnan(token_prices[idx])}

        def safe_float(value):
            try:
                return float(value)
            except (TypeError, ValueError):
                return None

        has_real_address = False
        address = token.get('address') if isinstance(token, dict) else None
        if address:
            address_str = str(address).strip()
            has_real_address = bool(address_str) and address_str.upper() != 'FUTURES'

        # Собираем цены только для видимых бирж
        prices = {}
        available_exchanges = set()
        visible_exchanges = [ex for ex, val in visibility.items() if val]
        
        # Сначала определяем ВСЕ доступные биржи для токена (для фильтрации)
        all_possible_exchanges = (
            'mexc', 'mexc_fair', 'mexc_spot', 'binance', 'binance_fair', 'bybit', 'bybit_fair', 
            'okx', 'okx_fair', 'bitget', 'bitget_fair', 'bitget_spot', 'gate', 'gate_fair', 'gate_spot', 
            'bingx', 'bingx_fair', 'bingx_spot', 'aster', 'aster_fair', 'aster_spot', 'kucoin', 'kucoin_fair', 'kucoin_spot', 'dex'
        )
        
        def is_available(ex_key):
            val = token.get(ex_key)
            if val is None: return False
            val_str = str(val).strip().upper()
            return val_str and val_str != "NONE" and val_str != "FALSE" and val_str != "0"

        for exchange in all_possible_exchanges:
            if exchange.endswith('_fair'):
                base_ex = exchange.replace('_fair', '')
                if is_available(base_ex):
                    available_exchanges.add(exchange)
            elif exchange == 'dex':
                if has_real_address:
                    available_exchanges.add(exchange)
            elif exchange == 'bitget' or exchange == 'bitget_spot':
                if is_available('bitget') or is_available('bitget_spot'):
                    available_exchanges.add(exchange)
            elif exchange == 'mexc' or exchange == 'mexc_spot':
                if is_available('mexc') or is_available('mexc_spot'):
                    available_exchanges.add(exchange)
            elif exchange == 'gate' or exchange == 'gate_spot' or exchange == 'gate_fair':
                if is_available('gate') or is_available('gate_spot') or is_available('gate_fair'):
                    available_exchanges.add(exchange)
            elif exchange == 'bingx' or exchange == 'bingx_spot':
                 if is_available('bingx') or is_available('bingx_spot'):
                     available_exchanges.add(exchange)
            elif exchange == 'aster' or exchange == 'aster_fair' or exchange == 'aster_spot':
                if is_available('aster') or is_available('aster_spot'):
                    available_exchanges.add(exchange)
            elif exchange == 'kucoin' or exchange == 'kucoin_fair' or exchange == 'kucoin_spot':
                if is_available('kucoin') or is_available('kucoin_spot'):
                    available_exchanges.add(exchange)
            else:
                if is_available(exchange):
                    available_exchanges.add(exchange)

        # Теперь собираем цены только для видимых
        for exchange in visible_exchanges:
            price = safe_float(price_data.get(exchange))
            # Специальная обработка для DEX
            if exchange == 'dex' and not has_real_address:
                price = None
            prices[exchange] = price

        spread_results = []
        max_spread = 0.0
        best_pair = None

        # Считаем спреды для всех динамически сформированных пар
        for exchange1, exchange2 in self._exchange_pairs:
            price1 = prices.get(exchange1)
            price2 = prices.get(exchange2)
            
            if price1 is None or price2 is None or price1 <= 0:
                continue

            spread = ((price2 - price1) / price1) * 100
            spread_abs = abs(spread)
            
            spread_results.append({
                'pair': (exchange1, exchange2),
                'spread': spread,
                'abs_spread': spread_abs,
                'price1': price1,
                'price2': price2
            })

            if spread_abs > max_spread:
                max_spread = spread_abs
                best_pair = (spread, price1, price2, exchange1, exchange2)

        # Сортируем по абсолютному значению спреда и берем топ-3 для отображения
        spread_results.sort(key=lambda x: x['abs_spread'], reverse=True)
        top_spreads = spread_results[:3]
        
        spread_parts = []
        for res in top_spreads:
            ex1, ex2 = res['pair']
            label1 = self._exchange_code_map.get(ex1, ex1.upper()[:2])
            label2 = self._exchange_code_map.get(ex2, ex2.upper()[:2])
            spread_parts.append(f"{label1}-{label2}:{res['spread']:.2f}%")

        has_any_price = any(v is not None for v in prices.values())
        spread_str = " | ".join(spread_parts) if spread_parts else "N/A"

        # Определяем теги (цвета) на основе максимального спреда
        threshold = getattr(self.background_monitor, 'spread_threshold', 5.0)
        if max_spread >= threshold:
            tags = ('high_spread',)
        elif max_spread >= 2.0:
            tags = ('medium_spread',)
        elif has_any_price:
            tags = ('low_spread',)
        else:
            tags = ('no_data',)

        # Формируем данные для алертов
        alerts = []
        if best_pair and max_spread >= threshold:
            spread_value, p1, p2, e1, e2 = best_pair
            alerts.append({
                'token': token,
                'spread': spread_value,
                'price1': p1,
                'price2': p2,
                'exchange1': self._exchange_display_names.get(e1, e1.upper()),
                'exchange2': self._exchange_display_names.get(e2, e2.upper()),
                'timestamp': time.time()
            })

        # Формируем итоговый список значений для строки Treeview
        # КРИТИЧНО: values должен ВСЕГДА содержать все колонки, определенные в setup_ui,
        # даже если они скрыты через displaycolumns. Порядок должен соответствовать:
        # [Token, Chain, MEXC, MEXC Fair, Binance, Binance Fair, Bybit, Bybit Fair, OKX, OKX Fair, Bitget, Bitget Fair, Gate, Gate Fair, BingX, BingX Fair, DEX Price, Spread %]
        values = [token_name, token.get('chain', 'N/A')]
        
        for ex in ('mexc', 'mexc_fair', 'mexc_spot', 'binance', 'binance_fair', 'bybit', 'bybit_fair', 
                   'okx', 'okx_fair', 'bitget', 'bitget_fair', 'bitget_spot', 'gate', 'gate_fair', 'gate_spot', 
                   'bingx', 'bingx_fair', 'bingx_spot', 'aster', 'aster_fair', 'aster_spot', 'kucoin', 'kucoin_fair', 'kucoin_spot', 'dex'):
            p = prices.get(ex)
            values.append(f"{p:.8f}" if p is not None else "")
            
        values.append(spread_str)

        return {
            'token_name': token_name,
            'token': token,
            'chain': token.get('chain', 'N/A'),
            'values': values,
            'tags': tags,
            'abs_spread': max_spread,
            'spread_str': spread_str,
            'has_any_price': has_any_price,
            'alerts': alerts,
            'blacklisted': self.background_monitor.is_blacklisted(token_name),
            'visibility_signature': visibility_signature,
            'available_exchanges': available_exchanges,
            'has_real_address': has_real_address
        }

    def _passes_filters(self, row, filters):
        if row.get('blacklisted'):
            return False

        search_text = filters.get('search_text', '')
        if search_text:
            token_match = search_text in row['token_name'].upper()
            chain_match = search_text in str(row.get('chain') or '').upper()
            if not (token_match or chain_match):
                return False

        if filters.get('show_only') and row.get('abs_spread', 0.0) < filters.get('min_spread', 0.0):
            return False

        # Новая логика исключения бирж: если токен торгуется на любой из исключенных бирж, фильтруем его
        excluded = filters.get('excluded_exchanges', set())
        if excluded:
            available = row.get('available_exchanges') or set()
            # Если есть пересечение между исключенными биржами и доступными биржами токена, скрываем токен
            if excluded & available:
                return False

        return True

    def _prepare_display_rows(self, filters, visibility, visibility_signature, do_sort=True, prev_order=None):
        rows = []
        total_tokens = len(self._token_lookup) if hasattr(self, '_token_lookup') else 0
        if total_tokens == 0:
            # DEBUG REMOVE LATER
            logger.warning(f"DEBUG: total_tokens is 0 in _prepare_display_rows. Object ID: {id(self)}")
        alerts = []

        search_text = filters.get('search_text', '').upper()
        show_only_with_spread = filters.get('show_only', True)
        min_spread_filter = filters.get('min_spread', 2.0)

        # ... (код цикла по кешу остается без изменений) ...

        # Это быстрее, так как в кеше только актуальные данные
        for token_name, row in self._token_row_cache.items():
            if row.get('visibility_signature') != visibility_signature:
                continue
            
            if row.get('blacklisted'):
                continue


            # ОПТИМИЗАЦИЯ ФИЛЬТРАЦИИ: Прямые проверки вместо вызова функции
            if search_text and search_text not in token_name.upper():
                continue
                
            abs_spread = row.get('abs_spread', 0.0)
            if show_only_with_spread and abs_spread < min_spread_filter:
                continue
                
            # Исключение бирж
            excluded = filters.get('excluded_exchanges', set())
            if excluded:
                available = row.get('available_exchanges') or set()
                if excluded & available:
                    continue

            rows.append(row)

        # 1. Сортировка или Стабильный порядок
        if do_sort or not prev_order:
            rows.sort(key=lambda item: item.get('abs_spread', 0.0), reverse=True)
            executed_sort = True
        else:
            # Стабильный режим: используем порядок с предыдущего кадра
            # Создаем словарь индексов для O(1) доступа
            # Используем token_name как уникальный ключ
            order_map = {name: i for i, name in enumerate(prev_order)}
            
            # Функция ключа: если токен был в списке, берем его индекс.
            # Если новый - ставим в конец (бесконечность)
            rows.sort(key=lambda x: order_map.get(x['token_name'], float('inf')))
            executed_sort = False

        max_rows = max(int(filters.get('max_rows', 200)), 0)
        if max_rows:
            rows = rows[:max_rows]

        formatted_rows = []
        for row in rows:
            formatted_rows.append({
                'token_name': row['token_name'],
                'token': row['token'],
                'chain': row['chain'],
                'values': row['values'],
                'tags': row['tags'],
                'abs_spread': row['abs_spread'],
                'alerts': row.get('alerts', [])
            })
            alerts.extend(row.get('alerts', []))

        return formatted_rows, total_tokens, alerts, executed_sort


    def update_spread_table(self, token_names=None):
        """Обновление таблицы спредов с переиспользованием кеша."""
        if not hasattr(self, 'spread_tree'):
            return
        
        # Пропускаем обновление если таблица скрыта (экономия CPU)
        if hasattr(self, 'hide_table') and self.hide_table.get():
            return

        visibility = self.get_exchange_visibility()
        visibility_signature = self._compute_visibility_signature(visibility)
        filters = self._get_current_filters()
        filters_signature = self._filters_to_tuple(filters)

        visible_set = {ex for ex, flag in visibility.items() if flag}
        hidden_set = {ex for ex, flag in visibility.items() if not flag}
        filters['visible_exchanges'] = visible_set
        filters['hidden_exchanges'] = hidden_set

        # КРИТИЧНО: Обновляем displaycolumns ТОЛЬКО когда visibility изменился
        if getattr(self, '_last_visibility_signature', None) != visibility_signature:
            visible_columns = self._build_visible_columns(visibility)
            self.spread_tree['displaycolumns'] = visible_columns
            self._last_visibility_signature = visibility_signature
        
        selected_items = self.spread_tree.selection()
        selected_token = None
        if selected_items:
            values = self.spread_tree.item(selected_items[0], 'values')
            if values:
                selected_token = values[0]

        if isinstance(token_names, str):
            token_names = [token_names]

        # ✅ ОПТИМИЗАЦИЯ: Снимаем "снимок" цен через NumPy матрицу
        # Это в 100 раз быстрее, чем копирование 2000 словарей
        price_snapshot = None
        if self.background_monitor.price_matrix is not None:
            price_snapshot = self.background_monitor.price_matrix.copy()

        # STABLE SORT LOGIC
        now = time.perf_counter()
        last_sort = getattr(self, 'last_full_sort_time', 0)
        do_sort = (now - last_sort) > (self.table_sort_interval / 1000.0)
        
        state = {
            'visibility': visibility,
            'visibility_signature': visibility_signature,
            'filters': filters,
            'filters_signature': filters_signature,
            'selected_token': selected_token,
            'token_names': list(token_names) if token_names else None,
            'price_snapshot': price_snapshot,
            'scheduled_at': time.perf_counter(),
            'do_sort': do_sort,
            'prev_order': list(getattr(self, 'current_row_order', []))
        }
    
        # Check for stuck update lock
        if self.table_update_in_progress:
            stuck_duration = time.perf_counter() - getattr(self, '_table_update_start_time', 0)
            if stuck_duration > 5.0:  # If stuck for 5 seconds
                logger.warning(f"DEBUG: Resetting stuck table_update_in_progress (stuck {stuck_duration:.1f}s)")
                self.table_update_in_progress = False
            else:
                return

        self.table_update_in_progress = True
        self._table_update_start_time = time.perf_counter()
        
        try:
            self.table_executor.submit(self._compute_table_rows_worker, state)
        except Exception as e:
            logger.error(f"Failed to submit table update task: {e}")
            self.table_update_in_progress = False


    def _compute_table_rows_worker(self, state):
        compute_start = time.perf_counter()
        try:
            visibility = state['visibility']
            visibility_signature = state['visibility_signature']
            filters = state['filters']
            token_names = state['token_names']
            price_snapshot = state['price_snapshot']

            # 1. Обновляем кеш для изменившихся токенов
            # Используем снимок цен для безопасности
            tokens_to_recalc = token_names if token_names else self._token_lookup.keys()
            
            # Если видимость изменилась, очищаем кеш (спреды будут другими)
            if getattr(self, '_last_worker_visibility', None) != visibility_signature:
                self._token_row_cache.clear()
                self._last_worker_visibility = visibility_signature
                tokens_to_recalc = self._token_lookup.keys()

            for name in tokens_to_recalc:
                token = self._token_lookup.get(name)
                if not token: continue
                
                # Получаем строку цен для этого токена из снимка
                t_idx = self.background_monitor.token_to_idx.get(name)
                token_prices = None
                if t_idx is not None and price_snapshot is not None:
                    token_prices = price_snapshot[t_idx]
                
                row = self._compute_token_row(token, visibility, visibility_signature, token_prices)
                if row:
                    self._token_row_cache[name] = row

            # 2. Фильтрация и сортировка (Оптимизированный цикл)
            # Передаем параметры сортировки в _prepare_display_rows
            rows, total_tokens, alerts, executed_sort = self._prepare_display_rows(
                filters, visibility, visibility_signature, 
                do_sort=state.get('do_sort', True),
                prev_order=state.get('prev_order', [])
            )

            end_compute = time.perf_counter()
            result = {
                'rows': rows,
                'total_tokens': total_tokens,
                'alerts': alerts,
                'state': state,
                'duration': end_compute - compute_start, # Changed from start_compute to compute_start
                'executed_sort': executed_sort
            }
        except Exception as exc:
            logger.exception("Error computing spread table rows")
            result = {'rows': [], 'total_tokens': 0, 'alerts': [], 'error': str(exc)}
            
        compute_duration = time.perf_counter() - compute_start
        result['compute_duration'] = compute_duration
        
        self.root.after(0, lambda: self._apply_table_rows(state, result))


    def _build_table_rows(self, state):
        visibility = state['visibility']
        spread_threshold = state['spread_threshold']
        filters = state['filters']

        show_only = filters['show_only']
        min_spread_filter = filters['min_spread']
        max_rows = filters['max_rows']
        search_text = filters['search_text']

        token_data_list = []
        alerts = []

        def safe_float(value):
            try:
                return float(value)
            except (TypeError, ValueError):
                return None

        for snapshot in state['token_snapshots']:
            if snapshot['blacklisted']:
                continue
                
            token = snapshot['token']
            token_name = snapshot['token_name']
            chain = snapshot['chain']
            prices = snapshot['prices']

            mexc_price = safe_float(prices.get('mexc'))
            mexc_fair_price = safe_float(prices.get('mexc_fair'))
            binance_price = safe_float(prices.get('binance'))
            bybit_price = safe_float(prices.get('bybit'))
            okx_price = safe_float(prices.get('okx'))
            bitget_price = safe_float(prices.get('bitget'))
            gate_price = safe_float(prices.get('gate'))
            gate_fair_price = safe_float(prices.get('gate_fair'))
            bingx_price = safe_float(prices.get('bingx'))
            dex_price = safe_float(prices.get('dex'))

            has_dex_address = token.get('address') and str(token.get('address')).upper() != 'FUTURES'
            # ОПТИМИЗАЦИЯ: Не форматируем цены здесь для всех 2000 токенов.
            # Мы сделаем это позже только для тех, кто попадет в таблицу.

            
            mexc_dex_spread = None
            binance_dex_spread = None
            bybit_dex_spread = None
            okx_dex_spread = None
            bitget_dex_spread = None
            gate_dex_spread = None
            gate_fair_dex_spread = None
            bingx_dex_spread = None
            mexc_binance_spread = None
            mexc_bybit_spread = None
            mexc_okx_spread = None
            mexc_bitget_spread = None
            mexc_gate_spread = None
            mexc_gate_fair_spread = None
            mexc_fair_gate_fair_spread = None
            gate_gate_fair_spread = None
            binance_bybit_spread = None
            binance_okx_spread = None
            binance_bitget_spread = None
            binance_gate_spread = None
            binance_bingx_spread = None
            bybit_okx_spread = None
            bybit_bitget_spread = None
            bybit_gate_spread = None
            bybit_bingx_spread = None
            okx_bitget_spread = None
            okx_bingx_spread = None
            okx_gate_spread = None
            bitget_gate_spread = None
            mexc_bingx_spread = None
            gate_bingx_spread = None
            max_spread = 0
            
            spread_parts = []

            if mexc_price and dex_price and mexc_price > 0 and visibility.get('mexc') and visibility.get('dex'):
                mexc_dex_spread = ((dex_price - mexc_price) / mexc_price) * 100
                max_spread = max(max_spread, abs(mexc_dex_spread))
            
            if binance_price and dex_price and binance_price > 0 and visibility.get('binance') and visibility.get('dex'):
                binance_dex_spread = ((dex_price - binance_price) / binance_price) * 100
                max_spread = max(max_spread, abs(binance_dex_spread))
            
            if bybit_price and dex_price and bybit_price > 0 and visibility.get('bybit') and visibility.get('dex'):
                bybit_dex_spread = ((dex_price - bybit_price) / bybit_price) * 100
                max_spread = max(max_spread, abs(bybit_dex_spread))
            
            if mexc_price and binance_price and mexc_price > 0 and visibility.get('mexc') and visibility.get('binance'):
                mexc_binance_spread = ((binance_price - mexc_price) / mexc_price) * 100
                max_spread = max(max_spread, abs(mexc_binance_spread))
            
            if mexc_price and bybit_price and mexc_price > 0 and visibility.get('mexc') and visibility.get('bybit'):
                mexc_bybit_spread = ((bybit_price - mexc_price) / mexc_price) * 100
                max_spread = max(max_spread, abs(mexc_bybit_spread))
            
            if binance_price and bybit_price and binance_price > 0 and visibility.get('binance') and visibility.get('bybit'):
                binance_bybit_spread = ((bybit_price - binance_price) / binance_price) * 100
                max_spread = max(max_spread, abs(binance_bybit_spread))
            
            if okx_price and dex_price and okx_price > 0 and visibility.get('okx') and visibility.get('dex'):
                okx_dex_spread = ((dex_price - okx_price) / okx_price) * 100
                max_spread = max(max_spread, abs(okx_dex_spread))
            
            if bitget_price and dex_price and bitget_price > 0 and visibility.get('bitget') and visibility.get('dex'):
                bitget_dex_spread = ((dex_price - bitget_price) / bitget_price) * 100
                max_spread = max(max_spread, abs(bitget_dex_spread))
            
            if gate_price and dex_price and gate_price > 0 and visibility.get('gate') and visibility.get('dex'):
                gate_dex_spread = ((dex_price - gate_price) / gate_price) * 100
                max_spread = max(max_spread, abs(gate_dex_spread))
            
            if gate_fair_price and dex_price and gate_fair_price > 0 and visibility.get('gate_fair') and visibility.get('dex'):
                gate_fair_dex_spread = ((dex_price - gate_fair_price) / gate_fair_price) * 100
                max_spread = max(max_spread, abs(gate_fair_dex_spread))
            
            if bingx_price and dex_price and bingx_price > 0 and visibility.get('bingx') and visibility.get('dex'):
                bingx_dex_spread = ((dex_price - bingx_price) / bingx_price) * 100
                max_spread = max(max_spread, abs(bingx_dex_spread))
            
            if mexc_price and okx_price and mexc_price > 0 and visibility.get('mexc') and visibility.get('okx'):
                mexc_okx_spread = ((okx_price - mexc_price) / mexc_price) * 100
                max_spread = max(max_spread, abs(mexc_okx_spread))
            
            if binance_price and okx_price and binance_price > 0 and visibility.get('binance') and visibility.get('okx'):
                binance_okx_spread = ((okx_price - binance_price) / binance_price) * 100
                max_spread = max(max_spread, abs(binance_okx_spread))
            
            if bybit_price and okx_price and bybit_price > 0 and visibility.get('bybit') and visibility.get('okx'):
                bybit_okx_spread = ((okx_price - bybit_price) / bybit_price) * 100
                max_spread = max(max_spread, abs(bybit_okx_spread))
            
            if mexc_price and bitget_price and mexc_price > 0 and visibility.get('mexc') and visibility.get('bitget'):
                mexc_bitget_spread = ((bitget_price - mexc_price) / mexc_price) * 100
                max_spread = max(max_spread, abs(mexc_bitget_spread))
            
            if mexc_price and gate_price and mexc_price > 0 and visibility.get('mexc') and visibility.get('gate'):
                mexc_gate_spread = ((gate_price - mexc_price) / mexc_price) * 100
                max_spread = max(max_spread, abs(mexc_gate_spread))

            if mexc_price and gate_fair_price and mexc_price > 0 and visibility.get('mexc') and visibility.get('gate_fair'):
                mexc_gate_fair_spread = ((gate_fair_price - mexc_price) / mexc_price) * 100
                max_spread = max(max_spread, abs(mexc_gate_fair_spread))
            
            if mexc_fair_price and gate_fair_price and mexc_fair_price > 0 and visibility.get('mexc_fair') and visibility.get('gate_fair'):
                mexc_fair_gate_fair_spread = ((gate_fair_price - mexc_fair_price) / mexc_fair_price) * 100
                max_spread = max(max_spread, abs(mexc_fair_gate_fair_spread))

            if gate_price and gate_fair_price and gate_price > 0 and visibility.get('gate') and visibility.get('gate_fair'):
                gate_gate_fair_spread = ((gate_fair_price - gate_price) / gate_price) * 100
                max_spread = max(max_spread, abs(gate_gate_fair_spread))
            
            if mexc_price and bingx_price and mexc_price > 0 and visibility.get('mexc') and visibility.get('bingx'):
                mexc_bingx_spread = ((bingx_price - mexc_price) / mexc_price) * 100
                max_spread = max(max_spread, abs(mexc_bingx_spread))
            
            if binance_price and bitget_price and binance_price > 0 and visibility.get('binance') and visibility.get('bitget'):
                binance_bitget_spread = ((bitget_price - binance_price) / binance_price) * 100
                max_spread = max(max_spread, abs(binance_bitget_spread))
            
            if binance_price and gate_price and binance_price > 0 and visibility.get('binance') and visibility.get('gate'):
                binance_gate_spread = ((gate_price - binance_price) / binance_price) * 100
                max_spread = max(max_spread, abs(binance_gate_spread))
            
            if binance_price and bingx_price and binance_price > 0 and visibility.get('binance') and visibility.get('bingx'):
                binance_bingx_spread = ((bingx_price - binance_price) / binance_price) * 100
                max_spread = max(max_spread, abs(binance_bingx_spread))
            
            if bybit_price and bitget_price and bybit_price > 0 and visibility.get('bybit') and visibility.get('bitget'):
                bybit_bitget_spread = ((bitget_price - bybit_price) / bybit_price) * 100
                max_spread = max(max_spread, abs(bybit_bitget_spread))
            
            if bybit_price and gate_price and bybit_price > 0 and visibility.get('bybit') and visibility.get('gate'):
                bybit_gate_spread = ((gate_price - bybit_price) / bybit_price) * 100
                max_spread = max(max_spread, abs(bybit_gate_spread))
            
            if bybit_price and bingx_price and bybit_price > 0 and visibility.get('bybit') and visibility.get('bingx'):
                bybit_bingx_spread = ((bingx_price - bybit_price) / bybit_price) * 100
                max_spread = max(max_spread, abs(bybit_bingx_spread))
            
            if okx_price and bitget_price and okx_price > 0 and visibility.get('okx') and visibility.get('bitget'):
                okx_bitget_spread = ((bitget_price - okx_price) / okx_price) * 100
                max_spread = max(max_spread, abs(okx_bitget_spread))
            
            if okx_price and gate_price and okx_price > 0 and visibility.get('okx') and visibility.get('gate'):
                okx_gate_spread = ((gate_price - okx_price) / okx_price) * 100
                max_spread = max(max_spread, abs(okx_gate_spread))
            
            if okx_price and bingx_price and okx_price > 0 and visibility.get('okx') and visibility.get('bingx'):
                okx_bingx_spread = ((bingx_price - okx_price) / okx_price) * 100
                max_spread = max(max_spread, abs(okx_bingx_spread))
            
            if bitget_price and gate_price and bitget_price > 0 and visibility.get('bitget') and visibility.get('gate'):
                bitget_gate_spread = ((gate_price - bitget_price) / bitget_price) * 100
                max_spread = max(max_spread, abs(bitget_gate_spread))
            
            if gate_price and bingx_price and gate_price > 0 and visibility.get('gate') and visibility.get('bingx'):
                gate_bingx_spread = ((bingx_price - gate_price) / gate_price) * 100
                max_spread = max(max_spread, abs(gate_bingx_spread))
            
            spread_parts = []
            # ОПТИМИЗАЦИЯ: Полностью удалили формирование строк здесь.
            # Мы просто передаем сырые данные дальше. Строки будут собраны только для ТОП-50.
            pass 
            
            tags = ('low_spread',)
            if max_spread >= spread_threshold:
                alert_info = None
                if mexc_dex_spread is not None and abs(mexc_dex_spread) == max_spread and mexc_price and dex_price:
                    alert_info = (mexc_dex_spread, mexc_price, dex_price, "MEXC", "DEX")
                elif binance_dex_spread is not None and abs(binance_dex_spread) == max_spread and binance_price and dex_price:
                    alert_info = (binance_dex_spread, binance_price, dex_price, "Binance", "DEX")
                elif bybit_dex_spread is not None and abs(bybit_dex_spread) == max_spread and bybit_price and dex_price:
                    alert_info = (bybit_dex_spread, bybit_price, dex_price, "Bybit", "DEX")
                elif mexc_binance_spread is not None and abs(mexc_binance_spread) == max_spread and mexc_price and binance_price:
                    alert_info = (mexc_binance_spread, mexc_price, binance_price, "MEXC", "Binance")
                elif mexc_bybit_spread is not None and abs(mexc_bybit_spread) == max_spread and mexc_price and bybit_price:
                    alert_info = (mexc_bybit_spread, mexc_price, bybit_price, "MEXC", "Bybit")
                elif binance_bybit_spread is not None and abs(binance_bybit_spread) == max_spread and binance_price and bybit_price:
                    alert_info = (binance_bybit_spread, binance_price, bybit_price, "Binance", "Bybit")
                elif okx_dex_spread is not None and abs(okx_dex_spread) == max_spread and okx_price and dex_price:
                    alert_info = (okx_dex_spread, okx_price, dex_price, "OKX", "DEX")
                elif mexc_okx_spread is not None and abs(mexc_okx_spread) == max_spread and mexc_price and okx_price:
                    alert_info = (mexc_okx_spread, mexc_price, okx_price, "MEXC", "OKX")
                elif binance_okx_spread is not None and abs(binance_okx_spread) == max_spread and binance_price and okx_price:
                    alert_info = (binance_okx_spread, binance_price, okx_price, "Binance", "OKX")
                elif bybit_okx_spread is not None and abs(bybit_okx_spread) == max_spread and bybit_price and okx_price:
                    alert_info = (bybit_okx_spread, bybit_price, okx_price, "Bybit", "OKX")
                elif bitget_dex_spread is not None and abs(bitget_dex_spread) == max_spread and bitget_price and dex_price:
                    alert_info = (bitget_dex_spread, bitget_price, dex_price, "Bitget", "DEX")
                elif gate_dex_spread is not None and abs(gate_dex_spread) == max_spread and gate_price and dex_price:
                    alert_info = (gate_dex_spread, gate_price, dex_price, "Gate", "DEX")
                elif gate_fair_dex_spread is not None and abs(gate_fair_dex_spread) == max_spread and gate_fair_price and dex_price:
                    alert_info = (gate_fair_dex_spread, gate_fair_price, dex_price, "Gate Fair", "DEX")
                elif mexc_bitget_spread is not None and abs(mexc_bitget_spread) == max_spread and mexc_price and bitget_price:
                    alert_info = (mexc_bitget_spread, mexc_price, bitget_price, "MEXC", "Bitget")
                elif mexc_gate_spread is not None and abs(mexc_gate_spread) == max_spread and mexc_price and gate_price:
                    alert_info = (mexc_gate_spread, mexc_price, gate_price, "MEXC", "Gate")
                elif mexc_gate_fair_spread is not None and abs(mexc_gate_fair_spread) == max_spread and mexc_price and gate_fair_price:
                    alert_info = (mexc_gate_fair_spread, mexc_price, gate_fair_price, "MEXC", "Gate Fair")
                elif mexc_fair_gate_fair_spread is not None and abs(mexc_fair_gate_fair_spread) == max_spread and mexc_fair_price and gate_fair_price:
                    alert_info = (mexc_fair_gate_fair_spread, mexc_fair_price, gate_fair_price, "MEXC Fair", "Gate Fair")
                elif gate_gate_fair_spread is not None and abs(gate_gate_fair_spread) == max_spread and gate_price and gate_fair_price:
                    alert_info = (gate_gate_fair_spread, gate_price, gate_fair_price, "Gate", "Gate Fair")
                elif binance_bitget_spread is not None and abs(binance_bitget_spread) == max_spread and binance_price and bitget_price:
                    alert_info = (binance_bitget_spread, binance_price, bitget_price, "Binance", "Bitget")
                elif binance_gate_spread is not None and abs(binance_gate_spread) == max_spread and binance_price and gate_price:
                    alert_info = (binance_gate_spread, binance_price, gate_price, "Binance", "Gate")
                elif bybit_bitget_spread is not None and abs(bybit_bitget_spread) == max_spread and bybit_price and bitget_price:
                    alert_info = (bybit_bitget_spread, bybit_price, bitget_price, "Bybit", "Bitget")
                elif bybit_gate_spread is not None and abs(bybit_gate_spread) == max_spread and bybit_price and gate_price:
                    alert_info = (bybit_gate_spread, bybit_price, gate_price, "Bybit", "Gate")
                elif okx_bitget_spread is not None and abs(okx_bitget_spread) == max_spread and okx_price and bitget_price:
                    alert_info = (okx_bitget_spread, okx_price, bitget_price, "OKX", "Bitget")
                elif okx_gate_spread is not None and abs(okx_gate_spread) == max_spread and okx_price and gate_price:
                    alert_info = (okx_gate_spread, okx_price, gate_price, "OKX", "Gate")
                elif gate_bingx_spread is not None and abs(gate_bingx_spread) == max_spread and gate_price and bingx_price:
                    alert_info = (gate_bingx_spread, gate_price, bingx_price, "Gate", "BingX")

                tags = ('high_spread',)
                if alert_info:
                    # Проверяем состояние алерта перед добавлением в список
                    # Преобразуем отображаемые имена бирж в внутренние имена для ключа состояния
                    exchange_name_map = {
                        'MEXC': 'mexc',
                        'MEXC Fair': 'mexc_fair',
                        'Binance': 'binance',
                        'Bybit': 'bybit',
                        'OKX': 'okx',
                        'Bitget': 'bitget',
                        'Gate': 'gate',
                        'BingX': 'bingx',
                        'Aster': 'aster',
                        'KuCoin': 'kucoin',
                        'DEX': 'dex',
                        'CEX': 'cex'
                    }
                    exchange1_internal = exchange_name_map.get(alert_info[3], alert_info[3].lower())
                    exchange2_internal = exchange_name_map.get(alert_info[4], alert_info[4].lower())
                    # Нормализуем state_key (сортируем биржи алфавитно)
                    exchanges_sorted = tuple(sorted([exchange1_internal, exchange2_internal]))
                    state_key = f"{token_name}_{exchanges_sorted[0]}_{exchanges_sorted[1]}"
                    
                    # Проверяем состояние алерта через монитор
                    abs_spread_value = abs(alert_info[0])
                    current_alert_state = self.background_monitor.alert_state.get(state_key, False)
                    
                    # ЛОГИКА ГИСТЕРЕЗИСА:
                    # 1. Если спред < порога сброса → сбрасываем состояние (если было True)
                    # 2. Если спред >= порога алерта И состояние False → добавляем алерт
                    # 3. Если спред >= порога алерта И состояние True → не добавляем (избегаем спама)
                    # 4. Если спред между порогом сброса и порогом алерта → ничего не делаем
                    
                    if abs_spread_value < self.background_monitor.alert_reset_threshold:
                        # Спред упал ниже порога сброса - сбрасываем состояние
                        if current_alert_state:
                            self.background_monitor.alert_state[state_key] = False
                            logger.debug(f"Alert state reset in table for {token_name} ({alert_info[3]} vs {alert_info[4]}) - spread dropped to {abs_spread_value:.2f}%")
                        # Не добавляем алерт, так как спред ниже порога сброса
                    elif abs_spread_value >= spread_threshold:
                        # Спред >= порога алерта
                        if not current_alert_state:
                            # Состояние False - добавляем алерт
                            alerts.append({
                                'token': token,
                                'spread': alert_info[0],
                                'price1': alert_info[1],
                                'price2': alert_info[2],
                                'exchange1': alert_info[3],
                                'exchange2': alert_info[4]
                            })
                        else:
                            # Состояние уже True - не добавляем алерт (избегаем спама)
                            logger.debug(f"Skipping alert for {token_name} ({alert_info[3]} vs {alert_info[4]}) - alert already sent, spread: {abs_spread_value:.2f}%")
                    # else: спред между порогом сброса и порогом алерта - ничего не делаем
            else:
                tags = ('low_spread',)
            
            token_data_list.append({
                'token_name': token_name,
                'chain': chain,
                'prices': prices, # Сохраняем сырые цены для ленивого форматирования
                'has_dex_address': has_dex_address,
                'abs_spread': max_spread,
                'tags': tags,
                # Store RAW spreads for lazy formatting later
                'raw_spreads': {
                    'mexc_dex': mexc_dex_spread, 'binance_dex': binance_dex_spread, 'bybit_dex': bybit_dex_spread,
                    'mexc_binance': mexc_binance_spread, 'mexc_bybit': mexc_bybit_spread, 'binance_bybit': binance_bybit_spread,
                    'okx_dex': okx_dex_spread, 'bitget_dex': bitget_dex_spread, 'gate_dex': gate_dex_spread,
                    'gate_fair_dex': gate_fair_dex_spread, 'bingx_dex': bingx_dex_spread, 'mexc_okx': mexc_okx_spread,
                    'binance_okx': binance_okx_spread, 'mexc_bitget': mexc_bitget_spread, 'mexc_gate': mexc_gate_spread,
                    'mexc_gate_fair': mexc_gate_fair_spread, 'mexc_fair_gate_fair': mexc_fair_gate_fair_spread, 'gate_gate_fair': gate_gate_fair_spread,
                    'mexc_bingx': mexc_bingx_spread, 'binance_bitget': binance_bitget_spread, 'binance_gate': binance_gate_spread,
                    'binance_bingx': binance_bingx_spread, 'bybit_bitget': bybit_bitget_spread, 'bybit_gate': bybit_gate_spread,
                    'bybit_bingx': bybit_bingx_spread, 'okx_bitget': okx_bitget_spread, 'okx_bingx': okx_bingx_spread,
                    'okx_gate': okx_gate_spread, 'bitget_gate': bitget_gate_spread, 'gate_bingx': gate_bingx_spread,
                    'bybit_okx': bybit_okx_spread
                }
            })

        # 2. Фильтрация (ПЕРЕД сортировкой для скорости)
        if search_text:
            token_data_list = [t for t in token_data_list if search_text in t['token_name'].upper()]
        
        if show_only:
            token_data_list = [t for t in token_data_list if t['abs_spread'] >= min_spread_filter]
        
        total_tokens = len(token_data_list)

        # 1. Сортировка или Стабильный порядок (теперь сортируем только отфильтрованное)
        if do_sort or not prev_order:
            token_data_list.sort(key=lambda x: x['abs_spread'], reverse=True)
            executed_sort = True
        else:
            # Стабильный режим
            order_map = {name: i for i, name in enumerate(prev_order)}
            token_data_list.sort(key=lambda x: order_map.get(x['token_name'], float('inf')))
            executed_sort = False

        # 3. Срез (только топ-N)
        displayed_list = token_data_list[:max_rows]

        # 4. ЛЕНИВОЕ ФОРМАТИРОВАНИЕ: Только для тех, кто попал в финальный список
        final_rows = []
        for entry in displayed_list:
            token_name = entry['token_name']
            chain = entry['chain']
            prices = entry['prices']
            has_dex_address = entry['has_dex_address']
            raw_spreads = entry['raw_spreads']
            max_spread = entry['abs_spread']
            tags = entry['tags']

            # Формируем список цен (только сейчас!)
            exchange_prices_list = []
            for ex in ('mexc', 'mexc_fair', 'binance', 'binance_fair', 'bybit', 'bybit_fair', 
                       'okx', 'okx_fair', 'bitget', 'bitget_fair', 'gate', 'gate_fair', 
                       'bingx', 'bingx_fair', 'dex'):
                p = safe_float(prices.get(ex))
                if ex == 'dex' and not has_dex_address:
                    p = None
                exchange_prices_list.append(f"{p:.8f}" if p is not None else "")

            # ЛЕНИВОЕ СОЗДАНИЕ СТРОКИ СПРЕДА (Только здесь, 50 раз вместо 3000!)
            spread_parts = []
            def add_sp(name, key):
                val = raw_spreads.get(key)
                if val is not None: spread_parts.append(f"{name}:{val:.2f}%")

            add_sp("M-D", 'mexc_dex')
            add_sp("B-D", 'binance_dex')
            add_sp("By-D", 'bybit_dex')
            add_sp("M-B", 'mexc_binance')
            add_sp("M-By", 'mexc_bybit')
            add_sp("B-By", 'binance_bybit')
            add_sp("O-D", 'okx_dex')
            add_sp("Bg-D", 'bitget_dex')
            add_sp("G-D", 'gate_dex')
            add_sp("GF-D", 'gate_fair_dex')
            add_sp("Bx-D", 'bingx_dex')
            add_sp("M-O", 'mexc_okx')
            add_sp("B-O", 'binance_okx')
            add_sp("M-Bg", 'mexc_bitget')
            add_sp("M-G", 'mexc_gate')
            add_sp("M-GF", 'mexc_gate_fair')
            add_sp("MF-GF", 'mexc_fair_gate_fair')
            add_sp("G-GF", 'gate_gate_fair')
            add_sp("M-Bx", 'mexc_bingx')
            add_sp("B-Bg", 'binance_bitget')
            add_sp("B-G", 'binance_gate')
            add_sp("B-Bx", 'binance_bingx')
            add_sp("By-Bg", 'bybit_bitget')
            add_sp("By-G", 'bybit_gate')
            add_sp("By-Bx", 'bybit_bingx')
            add_sp("O-Bg", 'okx_bitget')
            add_sp("O-Bx", 'okx_bingx')
            add_sp("O-G", 'okx_gate')
            add_sp("Bg-G", 'bitget_gate')
            add_sp("G-Bx", 'gate_bingx')
            add_sp("By-O", 'bybit_okx')

            spread_str = " ".join(spread_parts) if spread_parts else "N/A"
            
            final_rows.append({
                'token_name': token_name,
                'values': [token_name, chain] + exchange_prices_list + [spread_str],
                'tags': tags,
                'abs_spread': max_spread
            })

        return {
            'rows': final_rows,
            'total_tokens': total_tokens,
            'alerts': alerts
        }, total_tokens, alerts, executed_sort

    def _apply_table_rows(self, state, result):
        if not hasattr(self, 'spread_tree'):
            self.table_update_in_progress = False
            return

        if result.get('error'):
            logger.error("Spread table compute error: %s", result['error'])
        
        # Обновляем таймер сортировки, если она была выполнена
        if result.get('executed_sort'):
            self.last_full_sort_time = time.perf_counter()

        rows = result.get('rows', [])
        total_tokens = result.get('total_tokens', 0)
        apply_start = time.perf_counter()

        # 1. Очистка: Удаляем токены, которые больше не должны быть в таблице
        desired_token_set = {row['token_name'] for row in rows}
        keys_to_delete = [name for name in self.spread_tree_items.keys() if name not in desired_token_set]
        
        if len(keys_to_delete) > 50:
            # МАССОВОЕ УДАЛЕНИЕ: Вместо удаления по одному (медленно), 
            # очищаем дерево если изменений слишком много.
            self.spread_tree.delete(*self.spread_tree.get_children(''))
            self.spread_tree_items.clear()
            self.rendered_rows.clear()
        else:
            for token_name in keys_to_delete:
                item_id = self.spread_tree_items.pop(token_name)
                if self.spread_tree.exists(item_id):
                    self.spread_tree.delete(item_id)
                self.rendered_rows.pop(token_name, None)

        # 2. Подготовка операций обновления
        desired_order = []
        row_ops = []

        for index, row in enumerate(rows):
            token_name = row['token_name']
            values = row['values']
            tags = row['tags']
            item_id = self.spread_tree_items.get(token_name)
            cached = self.rendered_rows.get(token_name)

            # Проверяем, нужно ли реально обновлять содержимое строки
            needs_update = True
            if item_id and cached:
                if cached['values'] == values and cached['tags'] == tags:
                    needs_update = False

            row_ops.append({
                'token_name': token_name,
                'values': values,
                'tags': tags,
                'needs_update': needs_update or not item_id
            })
            desired_order.append(token_name)

        self._table_pending_ops = row_ops
        self._table_pending_index = 0
        self._table_pending_alerts = result.get('alerts', [])
        self._table_pending_total_tokens = total_tokens
        self._table_pending_selected_token = state.get('selected_token')
        self._table_pending_state = state
        self._table_pending_rows_count = len(rows)
        self._table_desired_order = desired_order
        
        if not self._table_pending_ops:
            self._finalize_table_apply()
        else:
            # ✅ ОПТИМИЗАЦИЯ: Убрали after_idle, т.к. он забивал поток.
            # after(10) дает Windows время обработать события перетаскивания окна.
            self.root.after(10, self._apply_table_rows_chunk)


    def _on_tree_scroll(self, event):
        """Record time of last scroll interaction to pause updates"""
        self.last_scroll_time = time.perf_counter()

    def _apply_table_rows_chunk(self, batch_size=None):
        """
        ULTRA-FAST SYNC APPLY: No chunks, no visibility checks (overhead > gain for <200 rows).
        Just pump data into Tkinter as fast as possible.
        """
        if self._table_pending_ops is None:
            return

        ops = self._table_pending_ops
        
        # 1. OPTIMIZATION: If we are re-ordering, it's faster to detach all, update, and re-attach
        # But for stability, we just update values in-place. Tkinter is fast enough for 200 rows.
        
        for op in ops:
            token_name = op['token_name']
            values = op['values']
            tags = op['tags']
            item_id = self.spread_tree_items.get(token_name)

            if item_id:
                # Always update. Visibility checks in Python are slower than C++ Tkinter checks for 200 items.
                self.spread_tree.item(item_id, values=values, tags=tags)
            else:
                item_id = self.spread_tree.insert('', 'end', values=values, tags=tags)
                self.spread_tree_items[token_name] = item_id

        self._finalize_table_apply()



    def _finalize_table_apply(self):
        rows_count = self._table_pending_rows_count or 0
        total_tokens = self._table_pending_total_tokens or 0
        selected_token = self._table_pending_selected_token
        state = self._table_pending_state or {}
        desired_order = self._table_desired_order or []

        # FAST ORDER UPDATE: Only if order changed AND sorting was requested
        if desired_order and state.get('do_sort'):
            item_ids = [self.spread_tree_items[name] for name in desired_order if name in self.spread_tree_items]
            current_ids = self.spread_tree.get_children('')
            if len(current_ids) != len(item_ids) or list(current_ids) != item_ids:
                self.spread_tree.set_children('', *item_ids)

        if selected_token and selected_token in self.spread_tree_items:
            try:
                self.spread_tree.selection_set(self.spread_tree_items[selected_token])
            except Exception: pass
        elif selected_token:
            try:
                self.spread_tree.selection_remove(self.spread_tree.selection())
            except Exception: pass
        if hasattr(self, 'tokens_count_label'):
            # Используем актуальное общее количество из маппинга
            if hasattr(self, '_token_lookup'):
                global_total = len(self._token_lookup)
                
                # ✅ AUTO-RECOVERY: Если список токенов пуст, пробуем загрузить заново
                if global_total == 0:
                    logger.warning("CRITICAL: Token lookup is empty! Attempting auto-recovery...")
                    try:
                        loaded = self.load_tokens()
                        if loaded:
                            self.tokens_data = loaded
                            self._rebuild_token_lookup()
                            global_total = len(self._token_lookup)
                            logger.info(f"Auto-recovery successful: {global_total} tokens restored.")
                            # Force update table immediately
                            self.root.after(100, self.update_spread_table)
                    except Exception as e:
                        logger.error(f"Auto-recovery failed: {e}")

            else:
                global_total = total_tokens
            
            self.tokens_count_label.config(text=f"Showing: {rows_count} / {global_total}")

        if not self.spread_colors_loaded:
            self.load_spread_colors()
            self.apply_spread_colors() # Настраиваем теги один раз при загрузке
            self.spread_colors_loaded = True

        # ОТКЛЮЧЕНО: Алерты отправляются только из монитора через handle_high_spread_alert
        # Таблица не должна отправлять алерты, чтобы избежать дублирования
        # Монитор уже отправляет алерты в реальном времени через очередь
        # Если нужно включить алерты из таблицы, раскомментируйте код ниже:
        # for alert in self._table_pending_alerts:
        #     try:
        #         self.send_spread_alert(alert['token'], alert['spread'], alert['price1'], alert['price2'], alert['exchange1'], alert['exchange2'])
        #     except Exception as exc:
        #         logger.error(f"Error sending spread alert: {exc}")
        
        # Очищаем список алертов
        self._table_pending_alerts = []

        now = time.perf_counter()
        apply_duration = now - self._table_apply_start
        scheduled_at = state.get('scheduled_at')
        total_latency = now - scheduled_at if scheduled_at else None

        log_perf_event(
            "table_apply",
            apply_duration,
            threshold=0.15,
            rows=rows_count,
            total=total_tokens,
            pending=state.get('pending_updates_count')
        )
        if total_latency is not None:
            log_perf_event(
                "table_total_latency",
                total_latency,
                threshold=0.3,
                rows=rows_count,
                total=total_tokens,
                pending=state.get('pending_updates_count')
            )

        self.current_row_order = list(self._table_desired_order)

        # Очистка временных данных
        self._table_pending_ops = None
        self._table_pending_index = 0
        self._table_pending_alerts = []
        self._table_pending_total_tokens = 0
        self._table_pending_selected_token = None
        self._table_pending_state = None
        self._table_pending_rows_count = 0
        self._table_desired_order = []

        self.table_update_in_progress = False
    
    def load_spread_colors(self):
        """Загрузка цветов спреда из файла настроек"""
        # Цвета по умолчанию
        self.spread_colors = {
            'high_spread': '#8b3a3a',      # Красный для высокого спреда (>5%)
            'medium_spread': '#8b6914',    # Желтый для среднего спреда (2-5%)
            'low_spread': '#2d5a2d',       # Зеленый для низкого спреда (<2%)
            'no_data': '#4a4a4a'           # Серый для отсутствия данных
        }
        
        # Загружаем из файла если есть
        try:
            if os.path.exists(UI_COLORS_FILE):
                with open(UI_COLORS_FILE, 'r') as f:
                    saved_colors = json.load(f)
                    if 'high_spread' in saved_colors:
                        self.spread_colors['high_spread'] = saved_colors['high_spread']
                    if 'medium_spread' in saved_colors:
                        self.spread_colors['medium_spread'] = saved_colors['medium_spread']
                    if 'low_spread' in saved_colors:
                        self.spread_colors['low_spread'] = saved_colors['low_spread']
                    if 'no_data' in saved_colors:
                        self.spread_colors['no_data'] = saved_colors['no_data']
                    logger.info(f"Loaded spread colors from file")
        except Exception as e:
            logger.error(f"Error loading spread colors: {e}")
    
    def apply_spread_colors(self):
        """Применение цветов к тегам таблицы спреда"""
        self.spread_tree.tag_configure('high_spread', background=self.spread_colors['high_spread'], foreground='white')
        self.spread_tree.tag_configure('medium_spread', background=self.spread_colors['medium_spread'], foreground='white')
        self.spread_tree.tag_configure('low_spread', background=self.spread_colors['low_spread'], foreground='white')
        self.spread_tree.tag_configure('no_data', background=self.spread_colors['no_data'], foreground='white')
    
    def show_all_tokens(self):
        """Показать все токены без фильтрации"""
        self.show_only_with_spread.set(False)
        self.min_spread_filter.set(0.0)
        self.max_rows_display.set(1000)
        self.search_filter.set("")
        # Сбрасываем все исключения бирж
        for exchange, var in self.exchange_exclusion.items():
            var.set(False)
        self.update_spread_table()
    
    def toggle_table_visibility(self):
        """Переключение видимости таблицы для устранения лагов"""
        if not hasattr(self, 'spread_frame'):
            return
        
        if self.hide_table.get():
            # Скрываем таблицу
            self.spread_frame.grid_remove()
            logger.info("Spread table hidden - monitoring continues in background")
        else:
            # Показываем таблицу
            self.spread_frame.grid()
            # Обновляем таблицу после показа
            self.update_spread_table()
            logger.info("Spread table shown")
    
    def send_spread_alert(self, token, spread, price1, price2, exchange1="CEX", exchange2="DEX"):
        """Отправка алерта о высоком спреде из таблицы с логикой гистерезиса"""
        # Проверяем, не отключены ли алерты
        if self.background_monitor.disable_alerts:
            return
        
        # Проверяем валидность цен перед отправкой алерта
        if not price1 or not price2 or price1 <= 0 or price2 <= 0:
            logger.warning(f"Skipping alert for {token['name']} - invalid prices: {exchange1}={price1}, {exchange2}={price2}")
            return
        
        # Проверяем соотношение цен - если слишком большая разница, вероятно ошибка
        price_ratio = max(price1, price2) / min(price1, price2)
        if price_ratio > 100:
            logger.warning(f"Skipping alert for {token['name']} - suspicious price ratio: {exchange1}={price1}, {exchange2}={price2}")
            return
        
        # Преобразуем отображаемые имена бирж в внутренние имена для ключа состояния
        # Маппинг отображаемых имен в внутренние (как в мониторе)
        exchange_name_map = {
            'MEXC': 'mexc',
            'MEXC Fair': 'mexc_fair',
            'Binance': 'binance',
            'Bybit': 'bybit',
            'OKX': 'okx',
            'Bitget': 'bitget',
            'Gate': 'gate',
            'BingX': 'bingx',
            'Aster': 'aster',
            'KuCoin': 'kucoin',
            'DEX': 'dex',
            'CEX': 'cex'
        }
        exchange1_internal = exchange_name_map.get(exchange1, exchange1.lower())
        exchange2_internal = exchange_name_map.get(exchange2, exchange2.lower())
        
        # Создаем ключ состояния (как в мониторе)
        # Нормализуем state_key (сортируем биржи алфавитно)
        exchanges_sorted = tuple(sorted([exchange1_internal, exchange2_internal]))
        state_key = f"{token['name']}_{exchanges_sorted[0]}_{exchanges_sorted[1]}"
        
        # Проверяем состояние через монитор (логика гистерезиса)
        # Состояние уже проверено перед добавлением в список алертов,
        # но оставляем проверку для безопасности
        abs_spread = abs(spread)
        current_alert_state = self.background_monitor.alert_state.get(state_key, False)
        
        # Если алерт уже отправлен (состояние True), не отправляем повторно
        if current_alert_state:
            logger.debug(f"Alert already sent for {token['name']} ({exchange1} vs {exchange2}) - spread: {abs_spread:.2f}%, skipping")
            return
        
        # Устанавливаем состояние перед отправкой алерта (чтобы избежать повторной отправки)
        self.background_monitor.alert_state[state_key] = True
        logger.info(f"Sending alert for {token['name']} ({exchange1} vs {exchange2}) - spread: {abs_spread:.2f}% (state set to True)")
        
        # Звуковой сигнал
        try:
            import winsound
            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
        except ImportError:
            try:
                import os
                os.system('echo \a')
            except:
                pass
        
        # Показываем уведомление с указанием бирж
        alert_msg = f"🚨 ВНИМАНИЕ: ВЫСОКИЙ СПРЕД! 🚨\n\nТокен: {token['name']}\nСпред: {spread:.2f}%\nЦена {exchange1}: {price1:.6f}\nЦена {exchange2}: {price2:.6f}\n\nОткрыть график?"
        
        # Создаем временное окно для настройки messagebox
        temp_window = tk.Toplevel(self.root)
        temp_window.withdraw()  # Скрываем окно
        temp_window.attributes('-topmost', True)  # Устанавливаем поверх всех окон
        
        # Показываем messagebox
        result = messagebox.askyesno("🚨 Сигнал высокого спреда", alert_msg, parent=temp_window)
        
        # Закрываем временное окно
        temp_window.destroy()
        
        if result:
            # Копируем тикер в буфер обмена
            ticker = f"{token['name']}USDT"
            try:
                pyperclip.copy(ticker)
                logger.info(f"Copied ticker to clipboard: {ticker}")
            except Exception as e:
                logger.error(f"Failed to copy to clipboard: {e}")
            
            # Автоматически открываем график
            self.open_chart_for_token(token)
    
    def refresh_spread_table(self):
        """Обновление таблицы спредов (вызывается периодически)"""
        if hasattr(self, 'spread_tree'):
            self.update_spread_table()
    
    def on_spread_table_single_click(self, event):
        """Обработка одинарного клика по таблице спредов"""
        if CLICK_LOGGER_ENABLED:
            click_logger.info("=== SINGLE CLICK EVENT ===")
        # Получаем элемент под курсором
        item = self.spread_tree.identify_row(event.y)
        if CLICK_LOGGER_ENABLED:
            click_logger.info("Clicked item: %s", item)
        if item:
            # Выделяем элемент
            self.spread_tree.selection_set(item)
            
            # Получаем данные токена
            values = self.spread_tree.item(item, 'values')
            if CLICK_LOGGER_ENABLED:
                click_logger.info("Item values: %s", values)
            if values:
                token_name = values[0]
                if CLICK_LOGGER_ENABLED:
                    click_logger.info("Single click on token: %s", token_name)
                
                # Получаем теги элемента
                tags = self.spread_tree.item(item, 'tags')
                if CLICK_LOGGER_ENABLED:
                    click_logger.info("Item tags: %s", tags)
                
                # Копируем тикер в буфер обмена (например, RAILUSDT)
                ticker = f"{token_name}USDT"
                try:
                    pyperclip.copy(ticker)
                    if CLICK_LOGGER_ENABLED:
                        click_logger.info("Copied ticker to clipboard: %s", ticker)
                except Exception as e:
                    logger.error(f"Failed to copy to clipboard: {e}")
                    if CLICK_LOGGER_ENABLED:
                        click_logger.error("Failed to copy to clipboard: %s", e)
                
                # УБРАНО: задержка открытия графика
                # Теперь открываем сразу, используя умную логику обработки кликов
                self._handle_chart_open(token_name)
    
    def _handle_chart_open(self, token_name):
        """Умная обработка открытия графика (event-driven)"""
        if CLICK_LOGGER_ENABLED:
            click_logger.info("Opening chart for %s", token_name)
        
        # Проверяем, не было ли двойного клика
        if hasattr(self, '_double_click_handled') and self._double_click_handled:
            if CLICK_LOGGER_ENABLED:
                click_logger.info("Double click was handled, skipping single click for %s", token_name)
            self._double_click_handled = False
            return
        
        token_data = next((t for t in self.tokens_data if t['name'] == token_name), None)
        if token_data:
            self.open_chart_for_token(token_data)
        else:
            logger.error(f"Token {token_name} not found in tokens_data!")
            if CLICK_LOGGER_ENABLED:
                click_logger.error("Token %s not found in tokens_data!", token_name)
    
    def _delayed_open_chart(self, token_name):
        """Отложенное открытие графика (для избежания конфликта с двойным кликом)"""
        if CLICK_LOGGER_ENABLED:
            click_logger.info("=== DELAYED CHART OPEN for %s ===", token_name)
        # Проверяем, не было ли двойного клика
        if hasattr(self, '_double_click_handled') and self._double_click_handled:
            if CLICK_LOGGER_ENABLED:
                click_logger.info("Double click was handled, skipping single click for %s", token_name)
            self._double_click_handled = False
            return
        
        if CLICK_LOGGER_ENABLED:
            click_logger.info("Looking for token %s in tokens_data...", token_name)
            click_logger.info("Available tokens: %s", [t['name'] for t in self.tokens_data])
        
        # Находим токен в данных
        token_found = False
        for token in self.tokens_data:
            if token['name'] == token_name:
                if CLICK_LOGGER_ENABLED:
                    click_logger.info("Found token data for %s: %s", token_name, token)
                    click_logger.info("Opening chart for %s...", token_name)
                self.open_chart_for_token(token)
                token_found = True
                break
        
        if not token_found:
            logger.error(f"Token {token_name} not found in tokens_data!")
            if CLICK_LOGGER_ENABLED:
                click_logger.error("Token %s not found in tokens_data!", token_name)
                click_logger.error("Available tokens: %s", [t['name'] for t in self.tokens_data])
    
    def on_spread_table_double_click(self, event):
        """Обработка двойного клика по таблице спредов"""
        if CLICK_LOGGER_ENABLED:
            click_logger.info("=== DOUBLE CLICK EVENT ===")
        # Устанавливаем флаг, что двойной клик был обработан
        self._double_click_handled = True
        if CLICK_LOGGER_ENABLED:
            click_logger.info("Set _double_click_handled = True")
        
        item = self.spread_tree.selection()[0] if self.spread_tree.selection() else None
        if CLICK_LOGGER_ENABLED:
            click_logger.info("Double click item: %s", item)
        if item:
            values = self.spread_tree.item(item, 'values')
            if CLICK_LOGGER_ENABLED:
                click_logger.info("Double click values: %s", values)
            
            if values:
                token_name = values[0]
                if CLICK_LOGGER_ENABLED:
                    click_logger.info("Double click on token: %s", token_name)
                
                # Получаем теги элемента
                tags = self.spread_tree.item(item, 'tags')
                if CLICK_LOGGER_ENABLED:
                    click_logger.info("Double click tags: %s", tags)
                
                # Находим токен в данных
                token_found = False
                for token in self.tokens_data:
                    if token['name'] == token_name:
                        if CLICK_LOGGER_ENABLED:
                            click_logger.info("Found token data for %s: %s", token_name, token)
                            click_logger.info("Opening chart for %s...", token_name)
                        self.open_chart_for_token(token)
                        token_found = True
                        break
                
                if not token_found:
                    logger.error(f"Token {token_name} not found in tokens_data!")
                    if CLICK_LOGGER_ENABLED:
                        click_logger.error("Token %s not found in tokens_data!", token_name)
                        click_logger.error("Available tokens: %s", [t['name'] for t in self.tokens_data])
    

    def refresh_tokens(self):
        """Перечитать tokens.json и обновить выпадающий список без перезапуска"""
        try:
            previous_selection = ''
            if hasattr(self, 'token_combobox') and self.token_combobox is not None:
                previous_selection = self.token_combobox.get()
            if os.path.exists('tokens.json'):
                with open('tokens.json', 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    self.tokens_data = data.get('tokens', [])
            else:
                self.tokens_data = []
            self._rebuild_token_lookup()
            self._token_row_cache.clear()
            self.update_token_combobox()
            # восстановить выбор, если он всё ещё существует
            token_names = [f"{t['name']} ({t['chain']})" for t in self.tokens_data]
            if (
                hasattr(self, 'token_combobox')
                and self.token_combobox is not None
                and previous_selection in token_names
            ):
                self.token_combobox.set(previous_selection)
            
            # Обновляем таблицу спредов
            if hasattr(self, 'spread_tree'):
                self.update_spread_table()
            
            self.status_label.config(text="Токены перезагружены")
            logger.info("Tokens reloaded from tokens.json")
        except Exception as e:
            logger.error(f"Error refreshing tokens: {e}")
            messagebox.showerror("Ошибка", f"Не удалось обновить токены: {str(e)}")
    
    def add_token(self):
        """Добавление нового токена"""
        dialog = TokenDialog(self.root)
        if dialog.result:
            token = dialog.result
            self.tokens_data.append(token)
            self.save_tokens()
            self._rebuild_token_lookup()
            self._token_row_cache.clear()
            self.update_token_combobox()
            if hasattr(self, 'spread_tree'):
                self.update_spread_table()
            messagebox.showinfo("Успех", f"Токен {token['name']} успешно добавлен!")
    
    def remove_token(self):
        """Удаление выбранного токена"""
        if not hasattr(self, 'token_combobox') or self.token_combobox is None:
            messagebox.showwarning("Предупреждение", "Селектор токенов недоступен")
            return

        selected = self.token_combobox.get()
        if not selected:
            messagebox.showwarning("Предупреждение", "Пожалуйста, выберите токен для удаления")
            return
        
        if messagebox.askyesno("Подтверждение", f"Вы уверены, что хотите удалить {selected}?"):
            self.tokens_data = [t for t in self.tokens_data if f"{t['name']} ({t['chain']})" != selected]
            self.save_tokens()
            self._rebuild_token_lookup()
            self._token_row_cache.clear()
            self.update_token_combobox()
            if hasattr(self, 'spread_tree'):
                self.update_spread_table()
            messagebox.showinfo("Успех", "Токен успешно удален!")
    
    def update_token_combobox(self):
        """Обновление списка токенов в комбобоксе"""
        if not hasattr(self, 'token_combobox') or self.token_combobox is None:
            return

        # Поддержка обеих структур: с chain (спот) и без chain (фьючерсы)
        token_names = []
        for token in self.tokens_data:
            if 'chain' in token:
                token_names.append(f"{token['name']} ({token['chain']})")
            else:
                token_names.append(token['name'])
        self.token_combobox['values'] = token_names
        if token_names:
            self.token_combobox.set(token_names[0])
        
    def open_exchange_manager(self):
        """Открыть объединенный диалог управления биржами"""
        ExchangeManagerDialog(self.root, self.exchange_visibility, self.exchange_exclusion)
        # Принудительно обновляем таблицу после закрытия
        self.update_spread_table()

    def setup_ui(self):
        # Custom Title Bar (Row 0)
        self.title_bar = CustomTitleBar(self.root, self)
        self.title_bar.grid(row=0, column=0, sticky="ew")
        
        # Главный фрейм (Row 1)
        main_frame = ttk.Frame(self.root, padding="10")
        main_frame.grid(row=1, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        
        # Настройка растягивания
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=0) # Title bar fixed height
        self.root.rowconfigure(1, weight=1) # Main frame expands
        main_frame.columnconfigure(0, weight=1)
        main_frame.rowconfigure(2, weight=1)  # Table row
        
        # --- TOP TOOLBAR (Buttons) ---
        toolbar_frame = ttk.Frame(main_frame)
        toolbar_frame.grid(row=0, column=0, sticky=(tk.W, tk.E), pady=(0, 10))
        
        # Группа мониторинга
        monitor_group = ttk.LabelFrame(toolbar_frame, text="Управление", padding=5)
        monitor_group.pack(side=tk.LEFT, padx=(0, 10))
        
        self.start_monitor_button = ttk.Button(monitor_group, text="▶ Запустить", 
                                             command=self.start_background_monitoring)
        self.start_monitor_button.pack(side=tk.LEFT, padx=2)
        
        self.stop_monitor_button = ttk.Button(monitor_group, text="⏹ Остановить", 
                                            command=self.stop_background_monitoring)
        self.stop_monitor_button.pack(side=tk.LEFT, padx=2)
        
        # Группа системных действий
        system_group = ttk.LabelFrame(toolbar_frame, text="Система", padding=5)
        system_group.pack(side=tk.LEFT, padx=(0, 10))
        
        ttk.Button(system_group, text="⚙️ Настройки", 
                  command=self.open_settings_dialog).pack(side=tk.LEFT, padx=2)
        
        alert_button_text = "🔔 Алерты: ВКЛ" if not self.background_monitor.disable_alerts else "🔕 Алерты: ВЫКЛ"
        self.toggle_alerts_button = ttk.Button(system_group, text=alert_button_text, 
                                              command=self.toggle_alerts)
        self.toggle_alerts_button.pack(side=tk.LEFT, padx=2)
        
        self.blacklist_button = ttk.Button(system_group, text="🚫 Чёрный список", 
                                          command=self.open_blacklist_dialog)
        self.blacklist_button.pack(side=tk.LEFT, padx=2)

        # Статус шардинга (если включен)
        if hasattr(self, 'use_master_nodes') and self.use_master_nodes.get():
            self.sharding_indicator = ttk.Label(toolbar_frame, text="● Sharding Active", foreground="#00ff00", font=('Arial', 10, 'bold'))
            self.sharding_indicator.pack(side=tk.RIGHT, padx=15, pady=5)

        # --- FILTER BAR (Single Line) ---
        filter_bar = ttk.LabelFrame(main_frame, text="Фильтры и видимость", padding=10)
        filter_bar.grid(row=1, column=0, sticky=(tk.W, tk.E), pady=(0, 10))

        # 1. Exchange Manager
        ttk.Button(filter_bar, text="🏦 Управление биржами", 
                  command=self.open_exchange_manager).pack(side=tk.LEFT, padx=5, pady=2)
        
        ttk.Separator(filter_bar, orient='vertical').pack(side=tk.LEFT, fill='y', padx=10)

        # 2. Spread Filter
        ttk.Checkbutton(filter_bar, text="Спред >", 
                       variable=self.show_only_with_spread,
                       command=self.update_spread_table).pack(side=tk.LEFT, padx=(5, 0))
        
        min_spread_spinbox = ttk.Spinbox(filter_bar, from_=0.0, to=100.0, increment=0.5,
                                        textvariable=self.min_spread_filter, width=5,
                                        command=self.update_spread_table)
        min_spread_spinbox.pack(side=tk.LEFT, padx=2, pady=2)
        ttk.Label(filter_bar, text="%").pack(side=tk.LEFT, padx=(0, 10), pady=2)

        # 3. Max Rows
        ttk.Label(filter_bar, text="Строк:").pack(side=tk.LEFT, padx=(5, 0), pady=2)
        max_rows_spinbox = ttk.Spinbox(filter_bar, from_=50, to=2000, increment=50,
                                       textvariable=self.max_rows_display, width=6,
                                       command=self.update_spread_table)
        max_rows_spinbox.pack(side=tk.LEFT, padx=2, pady=2)

        ttk.Separator(filter_bar, orient='vertical').pack(side=tk.LEFT, fill='y', padx=10)

        # 4. Search
        ttk.Label(filter_bar, text="🔍 Поиск:").pack(side=tk.LEFT, padx=(5, 0), pady=2)
        search_entry = ttk.Entry(filter_bar, textvariable=self.search_filter, width=15)
        search_entry.pack(side=tk.LEFT, padx=2, pady=2)
        search_entry.bind('<KeyRelease>', lambda e: self.update_spread_table())

        # 5. Helper buttons
        ttk.Button(filter_bar, text="Сброс", 
                  command=self.show_all_tokens).pack(side=tk.LEFT, padx=10, pady=2)
        
        # 6. Performance helper
        ttk.Checkbutton(filter_bar, text="🙈 Скрыть таблицу", 
                       variable=self.hide_table,
                       command=self.toggle_table_visibility).pack(side=tk.RIGHT, padx=5, pady=2)

        self.tokens_count_label = ttk.Label(filter_bar, text="0 / 0", font=('Arial', 9), foreground='gray')
        self.tokens_count_label.pack(side=tk.RIGHT, padx=10, pady=2)

        
        # Панель мониторинга спредов в реальном времени
        self.spread_frame = ttk.LabelFrame(main_frame, text="Монитор спредов в реальном времени", padding="10")
        self.spread_frame.grid(row=2, column=0, sticky=(tk.W, tk.E, tk.N, tk.S), pady=10)
        self.spread_frame.columnconfigure(0, weight=1)
        self.spread_frame.rowconfigure(1, weight=1)

        # Информационная строка
        spread_buttons_frame = ttk.Frame(self.spread_frame)
        spread_buttons_frame.grid(row=0, column=0, sticky=tk.W)
        


        # Создаем Treeview для отображения спредов
        columns = ('Token', 'Chain', 'MEXC', 'MEXC Fair', 'MEXC Spot', 'Binance', 'Binance Fair', 'Bybit', 'Bybit Fair', 'OKX', 'OKX Fair', 'Bitget', 'Bitget Fair', 'Bitget Spot', 'Gate', 'Gate Fair', 'Gate Spot', 'BingX', 'BingX Fair', 'BingX Spot', 'Aster', 'Aster Fair', 'Aster Spot', 'KuCoin', 'KuCoin Fair', 'KuCoin Spot', 'DEX Price', 'Spread %')
        self.spread_tree = ttk.Treeview(self.spread_frame, columns=columns, show='headings')
        
        # Настройка колонок
        self.spread_tree.heading('Token', text='Токен')
        self.spread_tree.heading('Chain', text='Сеть')
        self.spread_tree.heading('MEXC', text='MEXC')
        self.spread_tree.heading('MEXC Fair', text='MEXC Fair')
        self.spread_tree.heading('MEXC Spot', text='MEXC Spot')
        self.spread_tree.heading('Binance', text='Binance')
        self.spread_tree.heading('Binance Fair', text='Binance Fair')
        self.spread_tree.heading('Bybit', text='Bybit')
        self.spread_tree.heading('Bybit Fair', text='Bybit Fair')
        self.spread_tree.heading('OKX', text='OKX')
        self.spread_tree.heading('OKX Fair', text='OKX Fair')
        self.spread_tree.heading('Bitget', text='Bitget')
        self.spread_tree.heading('Bitget Fair', text='Bitget Fair')
        self.spread_tree.heading('Bitget Spot', text='Bitget Spot')
        self.spread_tree.heading('Gate', text='Gate')
        self.spread_tree.heading('Gate Fair', text='Gate Fair')
        self.spread_tree.heading('Gate Spot', text='Gate Spot')
        self.spread_tree.heading('BingX', text='BingX')
        self.spread_tree.heading('BingX Fair', text='BingX Fair')
        self.spread_tree.heading('BingX Spot', text='BingX Spot')
        self.spread_tree.heading('Aster', text='Aster')
        self.spread_tree.heading('Aster Fair', text='Aster Fair')
        self.spread_tree.heading('Aster Spot', text='Aster Spot')
        self.spread_tree.heading('KuCoin', text='KuCoin')
        self.spread_tree.heading('KuCoin Fair', text='KuCoin Fair')
        self.spread_tree.heading('KuCoin Spot', text='KuCoin Spot')
        self.spread_tree.heading('DEX Price', text='Цена DEX')
        self.spread_tree.heading('Spread %', text='Спред % (сорт. по абс. знач.)')
        
        # Ширина колонок
        self.spread_tree.column('Token', width=100)
        self.spread_tree.column('Chain', width=70)
        self.spread_tree.column('MEXC', width=90)
        self.spread_tree.column('MEXC Fair', width=90)
        self.spread_tree.column('MEXC Spot', width=90)
        self.spread_tree.column('Binance', width=90)
        self.spread_tree.column('Binance Fair', width=90)
        self.spread_tree.column('Bybit', width=90)
        self.spread_tree.column('Bybit Fair', width=90)
        self.spread_tree.column('OKX', width=90)
        self.spread_tree.column('OKX Fair', width=90)
        self.spread_tree.column('Bitget', width=90)
        self.spread_tree.column('Bitget Fair', width=90)
        self.spread_tree.column('Bitget Spot', width=90)
        self.spread_tree.column('Gate', width=90)
        self.spread_tree.column('Gate Fair', width=90)
        self.spread_tree.column('Gate Spot', width=90)
        self.spread_tree.column('BingX', width=90)
        self.spread_tree.column('BingX Fair', width=90)
        self.spread_tree.column('BingX Spot', width=90)
        self.spread_tree.column('Aster', width=90)
        self.spread_tree.column('Aster Fair', width=90)
        self.spread_tree.column('Aster Spot', width=90)
        self.spread_tree.column('KuCoin', width=90)
        self.spread_tree.column('KuCoin Fair', width=90)
        self.spread_tree.column('KuCoin Spot', width=90)
        self.spread_tree.column('DEX Price', width=90)
        self.spread_tree.column('Spread %', width=80)
        
        # Скроллбар для таблицы
        scrollbar = ttk.Scrollbar(self.spread_frame, orient=tk.VERTICAL, command=self.spread_tree.yview)
        self.spread_tree.configure(yscrollcommand=scrollbar.set)

        # BIND SCROLL EVENTS FOR PAUSE (Fix Scroll Lag)
        self.spread_tree.bind('<MouseWheel>', self._on_tree_scroll)
        scrollbar.bind('<B1-Motion>', self._on_tree_scroll)
        scrollbar.bind('<ButtonPress-1>', self._on_tree_scroll)

        # Размещение элементов
        self.spread_tree.grid(row=1, column=0, sticky="nsew")
        scrollbar.grid(row=1, column=1, sticky="ns")

        # Хранение соответствий токенов и элементов таблицы для дифф-обновлений
        self.spread_tree_items = {}
        
        # Привязка одинарного и двойного клика для открытия графика
        self.spread_tree.bind('<Button-1>', self.on_spread_table_single_click)
        self.spread_tree.bind('<Double-1>', self.on_spread_table_double_click)
        
        # Инициализируем таблицу токенами
        self.update_spread_table()
        
        # Статус
        self.status_label = ttk.Label(main_frame, text="Система готова", 
                                     font=('Arial', 9), foreground='#555555')
        self.status_label.grid(row=3, column=0, pady=5)
        
        # Привязка Enter к комбобоксу
        # Горячая клавиша обновления
        self.root.bind('<F5>', lambda e: self.refresh_tokens())
        
        # ✅ FORCE INITIAL UPDATE
        self.root.after(1000, self.update_spread_table)
        
        # ✅ START ALERT PROCESSING LOOP
        self.root.after(500, self.process_monitor_queue)
        self.root.bind('<F5>', lambda e: self.refresh_tokens())
    
        
    
    def zoom_in(self, chart):
        """Приближение графика"""
        try:
            xlim = chart.ax.get_xlim()
            ylim = chart.ax.get_ylim()
            
            # Уменьшаем диапазон на 20%
            x_center = (xlim[0] + xlim[1]) / 2
            y_center = (ylim[0] + ylim[1]) / 2
            x_range = (xlim[1] - xlim[0]) * 0.8
            y_range = (ylim[1] - ylim[0]) * 0.8
            
            new_xlim = [x_center - x_range/2, x_center + x_range/2]
            new_ylim = [y_center - y_range/2, y_center + y_range/2]
            
            chart.ax.set_xlim(new_xlim)
            chart.ax.set_ylim(new_ylim)
            
            # Устанавливаем флаг ручного управления
            chart.manual_zoom = True
            chart.manual_xlim = new_xlim
            chart.manual_ylim = new_ylim
            
            chart.fig.canvas.draw()
        except Exception as e:
            logger.error(f"Error zooming in: {e}")
    
    def zoom_out(self, chart):
        """Отдаление графика"""
        try:
            xlim = chart.ax.get_xlim()
            ylim = chart.ax.get_ylim()
            
            # Увеличиваем диапазон на 25%
            x_center = (xlim[0] + xlim[1]) / 2
            y_center = (ylim[0] + ylim[1]) / 2
            x_range = (xlim[1] - xlim[0]) * 1.25
            y_range = (ylim[1] - ylim[0]) * 1.25
            
            new_xlim = [x_center - x_range/2, x_center + x_range/2]
            new_ylim = [y_center - y_range/2, y_center + y_range/2]
            
            chart.ax.set_xlim(new_xlim)
            chart.ax.set_ylim(new_ylim)
            
            # Устанавливаем флаг ручного управления
            chart.manual_zoom = True
            chart.manual_xlim = new_xlim
            chart.manual_ylim = new_ylim
            
            chart.fig.canvas.draw()
        except Exception as e:
            logger.error(f"Error zooming out: {e}")
    
    def reset_zoom(self, chart):
        """Сброс масштаба к автоматическому"""
        try:
            chart.reset_zoom()
        except Exception as e:
            logger.error(f"Error resetting zoom: {e}")
    
    def update_spread_table_spacing(self, chart, value, spacing_type):
        """Обновление отступов таблички спредов"""
        try:
            value = float(value)
            
            if spacing_type == 'vertical':
                chart.spread_table_base_v_spacing = value
                chart.spread_table_vertical_spacing = value
            elif spacing_type == 'horizontal':
                chart.spread_table_h_offset_multiplier = value
            
            # Обновляем позиции всех элементов таблички
            char_width = 0.0095
            
            for i, (text_elem1, text_elem2) in enumerate(chart.spread_table_texts):
                # Обновляем позиции с новыми отступами
                y_position = 0.02 + (i * chart.spread_table_vertical_spacing)
                text_elem1.set_position((0.02, y_position))
                
                # Вторая часть текста с учетом горизонтального отступа
                x_offset = 0.02 + (chart.spread_table_h_offset_multiplier * char_width)
                text_elem2.set_position((x_offset, y_position))
            
            chart.fig.canvas.draw()
        except Exception as e:
            logger.error(f"Error updating spread table spacing: {e}")
    
    def stop_chart(self, chart, window):
        """Остановка графика"""
        try:
            logger.info(f"Stopping chart: {chart}")
            chart.stop()
            
            # Удаляем из списка активных графиков
            self.charts = [(c, w) for c, w in self.charts if w != window]
            
            # Закрываем окно
            window.destroy()
            
            self.status_label.config(text="График остановлен")
            logger.info("Chart stopped successfully")
        except Exception as e:
            logger.error(f"Error stopping chart: {e}")
            messagebox.showerror("Ошибка", f"Ошибка при остановке графика: {str(e)}")
    
    def reconnect_all_bitget_charts(self):
        """Переподключение Bitget WebSocket для всех активных графиков"""
        try:
            reconnected_count = 0
            for chart, window in self.charts:
                if hasattr(chart, 'reconnect_bitget'):
                    chart.reconnect_bitget()
                    reconnected_count += 1
                    logger.info(f"Reconnected Bitget for chart: {chart.current_symbol}")
            
            if reconnected_count > 0:
                messagebox.showinfo("Bitget Reconnection", 
                                  f"Reconnected Bitget WebSocket for {reconnected_count} chart(s)")
                logger.info(f"Successfully reconnected {reconnected_count} Bitget connections")
            else:
                messagebox.showinfo("Bitget Reconnection", 
                                  "No active charts found to reconnect")
        except Exception as e:
            logger.error(f"Error reconnecting Bitget charts: {e}")
            messagebox.showerror("Ошибка", f"Ошибка переподключения Bitget: {str(e)}")
    
    def create_chart_sliders(self, parent_frame, chart):
        """Создание ползунков для управления графиком с организацией по вкладкам"""
        # Инициализируем переменные для ползунков
        chart.slider_vars = {}
        chart.slider_labels = {}  # Для отображения значений
        
        # Настройки по умолчанию (можно изменить)
        default_values = {
            # Основные настройки из CHART_SETTINGS_FILE
            'line_opacity': 0.9,
            'line_width': 1.28125,
            'marker_size': 8.0,
            'fill_opacity': 0.2,
            'font_size': 8.0,
            'grid_alpha': 0.2,
            'animation_speed': 100.0,
            'y_margin': 0.5,
            'spread_brightness': 1.0,
            'x_margin': 0.0,
            'title_size': 16.0,
            'legend_size': 11.0,
            'axis_label_size': 12.0,
            'tick_size': 10.0,
            'line_style_alpha': 0.8,
            'background_alpha': 0.1,
            'border_width': 1.0,
            'data_point_size': 6.0,
            'trend_line_width': 2.0,
            'volume_alpha': 0.3,
            
            # Цвета CEX линии
            'cex_color_red': 0.0,
            'cex_color_green': 1.0,
            'cex_color_blue': 0.0,
            
            # Цвета DEX линии
            'dex_color_red': 1.0,
            'dex_color_green': 0.0,
            'dex_color_blue': 0.0,
            
            # Настройки сетки
            'grid_line_width': 0.5,
            'grid_line_style': 0.0,
            
            # Цвета границ
            'spine_color_red': 1.0,
            'spine_color_green': 1.0,
            'spine_color_blue': 1.0,
            
            # Цвета текста
            'text_color_red': 1.0,
            'text_color_green': 1.0,
            'text_color_blue': 1.0,
            
            # Настройки маркеров
            'marker_edge_width': 2.0,
            'marker_alpha': 1.0,
            
            # Цвета заливки
            'fill_color_red': 0.0,
            'fill_color_green': 1.0,
            'fill_color_blue': 0.0,
            
            # Цвета заголовка
            'title_color_red': 1.0,
            'title_color_green': 1.0,
            'title_color_blue': 1.0,
            
            # Цвета таблицы (UI)
            'table_bg_red': 0.0,
            'table_bg_green': 0.0,
            'table_bg_blue': 0.0,
            'table_text_red': 1.0,
            'table_text_green': 1.0,
            'table_text_blue': 1.0,
            
            # Настройки легенды
            'legend_alpha': 0.8,
            'legend_frame_width': 1.0,
            
            # Настройки делений
            'axis_ticks_length': 4.0,
            'axis_ticks_width': 1.0,
            'axis_ticks_direction': 0.0,
            'minor_ticks_alpha': 0.3,
            'major_ticks_alpha': 1.0,
            'tick_label_pad': 3.0,
            'axis_label_pad': 10.0,
            'title_pad': 20.0,
            'legend_pad': 0.0,
            
            # Размеры элементов из CHART_SETTINGS_FILE
            'figure_width': 6.375,
            'figure_height': 4.0,
            'figure_dpi': 100.0,
            'chart_area_width': 0.67,
            'chart_area_height': 0.7,
            'legend_box_width': 0.15,
            'legend_box_height': 0.1,
            'title_box_width': 0.8,
            'title_box_height': 0.05,
            'axis_label_box_width': 0.1,
            'axis_label_box_height': 0.05,
            'tick_label_box_width': 0.08,
            'tick_label_box_height': 0.03,
            'marker_box_size': 0.01,
            'grid_cell_width': 0.1,
            'grid_cell_height': 0.1,
            'spread_box_width': 0.12,
            'spread_box_height': 0.04,
            'price_label_width': 0.07916666666666666,
            'price_label_height': 0.03,
            'volume_bar_width': 0.8,
            'volume_bar_height': 0.2,
            'trend_line_box_width': 0.1,
            'trend_line_box_height': 0.02,
            'background_box_width': 1.0,
            'background_box_height': 1.0,
            'border_box_width': 0.02,
            'border_box_height': 0.02,
            'guide_line_width': 0.3,
            'guide_line_height': 0.01,
            'badge_width': 0.11,
            'badge_height': 0.02,
            'progress_bar_width': 0.2,
            'progress_bar_height': 0.01,
            'status_text_width': 0.15,
            'status_text_height': 0.02,
            'time_label_width': 0.1,
            'time_label_height': 0.02,
            'spread_arrow_width': 0.05,
            'spread_arrow_height': 0.02,
            'price_change_width': 0.08,
            'price_change_height': 0.02,
            'volume_text_width': 0.06,
            'volume_text_height': 0.02,
            'axis_arrow_width': 0.02,
            'axis_arrow_height': 0.01,
            'grid_major_width': 0.8,
            'grid_major_height': 0.01,
            'grid_minor_width': 0.4,
            'grid_minor_height': 0.005,
            'tick_major_width': 0.01,
            'tick_major_height': 0.02,
            'tick_minor_width': 0.005,
            'tick_minor_height': 0.01,
            'spine_width': 0.01,
            'spine_height': 0.8,
            'corner_radius': 0.01,
            'shadow_width': 0.02,
            'shadow_height': 0.02,
            'glow_width': 0.05,
            'glow_height': 0.05,
            'highlight_width': 0.1,
            'highlight_height': 0.05,
            'selection_box_width': 0.2,
            'selection_box_height': 0.1,
            'zoom_box_width': 0.15,
            'zoom_box_height': 0.08,
            'pan_handle_width': 0.03,
            'pan_handle_height': 0.03,
            'scroll_bar_width': 0.02,
            'scroll_bar_height': 0.1,
            'resize_handle_width': 0.02,
            'resize_handle_height': 0.02,
            'close_button_width': 0.02,
            'close_button_height': 0.02,
            'minimize_button_width': 0.02,
            'minimize_button_height': 0.01,
            'maximize_button_width': 0.02,
            'maximize_button_height': 0.02,
            'menu_bar_width': 0.8,
            'menu_bar_height': 0.03,
            'toolbar_width': 0.6,
            'toolbar_height': 0.04,
            'status_bar_width': 0.8,
            'status_bar_height': 0.02,
            'side_panel_width': 0.2,
            'side_panel_height': 0.8,
            'bottom_panel_width': 0.8,
            'bottom_panel_height': 0.15,
            'top_panel_width': 0.8,
            'top_panel_height': 0.1,
            'left_panel_width': 0.15,
            'left_panel_height': 0.8,
            'right_panel_width': 0.15,
            'right_panel_height': 0.8,
            'center_panel_width': 0.7,
            'center_panel_height': 0.7,
            'overlay_width': 0.8,
            'overlay_height': 0.8,
            'popup_width': 0.3,
            'popup_height': 0.2,
            'dialog_width': 0.4,
            'dialog_height': 0.3,
            'modal_width': 0.5,
            'modal_height': 0.4,
            'tooltip_width': 0.15,
            'tooltip_height': 0.05,
            'notification_width': 0.25,
            'notification_height': 0.08,
            'progress_indicator_width': 0.1,
            'progress_indicator_height': 0.01,
            'loading_spinner_width': 0.05,
            'loading_spinner_height': 0.05,
            'error_message_width': 0.3,
            'error_message_height': 0.1,
            'success_message_width': 0.25,
            'success_message_height': 0.08,
            'warning_message_width': 0.28,
            'warning_message_height': 0.09,
            'info_message_width': 0.2,
            'info_message_height': 0.06,
            'debug_panel_width': 0.4,
            'debug_panel_height': 0.3,
            'console_width': 0.6,
            'console_height': 0.4,
            'log_viewer_width': 0.5,
            'log_viewer_height': 0.5,
            'settings_panel_width': 0.35,
            'settings_panel_height': 0.6,
            'preferences_width': 0.4,
            'preferences_height': 0.7,
            'about_dialog_width': 0.3,
            'about_dialog_height': 0.4,
            'help_panel_width': 0.45,
            'help_panel_height': 0.55,
            'tutorial_overlay_width': 0.6,
            'tutorial_overlay_height': 0.5,
            'welcome_screen_width': 0.7,
            'welcome_screen_height': 0.6,
            'splash_screen_width': 0.4,
            'splash_screen_height': 0.3,
            'loading_screen_width': 0.5,
            'loading_screen_height': 0.4,
            'error_screen_width': 0.6,
            'error_screen_height': 0.5,
            'main_window_width': 1.0,
            'main_window_height': 1.0,
            'chart_window_width': 0.8,
            'chart_window_height': 0.8,
            'control_panel_width': 0.25,
            'control_panel_height': 0.9,
            'data_panel_width': 0.3,
            'data_panel_height': 0.7,
            'analysis_panel_width': 0.35,
            'analysis_panel_height': 0.6,
            'trading_panel_width': 0.1,
            'trading_panel_height': 0.8,
            'portfolio_panel_width': 0.32,
            'portfolio_panel_height': 0.75,
            'news_panel_width': 0.4,
            'news_panel_height': 0.5,
            'alerts_panel_width': 0.3,
            'alerts_panel_height': 0.6,
            'history_panel_width': 0.45,
            'history_panel_height': 0.7,
            'favorites_panel_width': 0.25,
            'favorites_panel_height': 0.8,
            'watchlist_panel_width': 0.3,
            'watchlist_panel_height': 0.9,
            'market_panel_width': 0.5,
            'market_panel_height': 0.6,
            'orderbook_panel_width': 0.35,
            'orderbook_panel_height': 0.7,
            'trades_panel_width': 0.4,
            'trades_panel_height': 0.5,
            'depth_panel_width': 0.38,
            'depth_panel_height': 0.65,
            'volume_panel_width': 0.3,
            'volume_panel_height': 0.4,
            'indicators_panel_width': 0.32,
            'indicators_panel_height': 0.8,
            'tools_panel_width': 0.28,
            'tools_panel_height': 0.7,
            'drawing_panel_width': 0.25,
            'drawing_panel_height': 0.6,
            'measurement_panel_width': 0.3,
            'measurement_panel_height': 0.5,
            'annotation_panel_width': 0.35,
            'annotation_panel_height': 0.55,
            'export_panel_width': 0.4,
            'export_panel_height': 0.45,
            'import_panel_width': 0.42,
            'import_panel_height': 0.48,
            'backup_panel_width': 0.38,
            'backup_panel_height': 0.52,
            'restore_panel_width': 0.4,
            'restore_panel_height': 0.5,
            'sync_panel_width': 0.35,
            'sync_panel_height': 0.4,
            'update_panel_width': 0.3,
            'update_panel_height': 0.35,
            'install_panel_width': 0.45,
            'install_panel_height': 0.6,
            'uninstall_panel_width': 0.4,
            'uninstall_panel_height': 0.55,
            'config_panel_width': 0.5,
            'config_panel_height': 0.7,
            'advanced_panel_width': 0.6,
            'advanced_panel_height': 0.8,
            'expert_panel_width': 0.7,
            'expert_panel_height': 0.9,
            'developer_panel_width': 0.8,
            'developer_panel_height': 1.0,
            'admin_panel_width': 0.9,
            'admin_panel_height': 1.0,
            'user_panel_width': 0.3,
            'user_panel_height': 0.6,
            'profile_panel_width': 0.35,
            'profile_panel_height': 0.65,
            'account_panel_width': 0.4,
            'account_panel_height': 0.7,
            'security_panel_width': 0.45,
            'security_panel_height': 0.75,
            'privacy_panel_width': 0.5,
            'privacy_panel_height': 0.8,
            'permissions_panel_width': 0.55,
            'permissions_panel_height': 0.85,
            'subscription_panel_width': 0.6,
            'subscription_panel_height': 0.9,
            'billing_panel_width': 0.65,
            'billing_panel_height': 0.95,
            'payment_panel_width': 0.7,
            'payment_panel_height': 1.0,
            'invoice_panel_width': 0.75,
            'invoice_panel_height': 1.0,
            'receipt_panel_width': 0.8,
            'receipt_panel_height': 1.0,
            'statement_panel_width': 0.85,
            'statement_panel_height': 1.0,
            'report_panel_width': 0.9,
            'report_panel_height': 1.0,
            'analytics_panel_width': 0.95,
            'analytics_panel_height': 1.0,
            'dashboard_panel_width': 1.0,
            'dashboard_panel_height': 1.0,
            
            # Цвета фона
            'figure_edge_color_red': 0.0,
            'figure_edge_color_green': 0.0,
            'figure_edge_color_blue': 0.0,
            'figure_face_color_red': 0.0,
            'figure_face_color_green': 0.0,
            'figure_face_color_blue': 0.0,
            
            # Настройки subplot
            'subplot_adjust_left': 0.1,
            'subplot_adjust_right': 0.9,
            'subplot_adjust_top': 0.9,
            'subplot_adjust_bottom': 0.1,
            'subplot_adjust_wspace': 0.2,
            'subplot_adjust_hspace': 0.2
        }
        
        # Загружаем сохраненные настройки из файла и перезаписываем default_values
        try:
            if os.path.exists(CHART_SETTINGS_FILE):
                with open(CHART_SETTINGS_FILE, 'r', encoding='utf-8') as f:
                    saved_settings = json.load(f)
                    # Обновляем только те значения, которые есть в сохраненном файле
                    for key, value in saved_settings.items():
                        if key in default_values:
                            default_values[key] = value
                    # Загружаем дополнительные настройки (не slider)
                    if 'fill_enabled' in saved_settings and hasattr(chart, 'fill_enabled'):
                        chart.fill_enabled = saved_settings['fill_enabled']
                        logger.info(f"Loaded fill_enabled from settings: {chart.fill_enabled}")
                    logger.info(f"Loaded {len(saved_settings)} settings from {CHART_SETTINGS_FILE}")
        except Exception as e:
            logger.error(f"Error loading chart settings: {e}")
        
        # Создаем систему вкладок для организации ползунков
        notebook = ttk.Notebook(parent_frame)
        notebook.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        
        # Вкладка 1: Основные настройки
        basic_frame = ttk.Frame(notebook)
        notebook.add(basic_frame, text="🎨 Основные")
        
        # Вкладка 2: Цвета
        colors_frame = ttk.Frame(notebook)
        notebook.add(colors_frame, text="🌈 Цвета")
        
        # Вкладка 3: Размеры элементов
        sizes_frame = ttk.Frame(notebook)
        notebook.add(sizes_frame, text="📏 Размеры")
        
        # Вкладка 4: Размеры панелей
        panels_frame = ttk.Frame(notebook)
        notebook.add(panels_frame, text="🖼️ Панели")
        
        # Вкладка 5: Размеры окон
        windows_frame = ttk.Frame(notebook)
        notebook.add(windows_frame, text="🪟 Окна")
        
        # Вкладка 6: Размеры сообщений
        messages_frame = ttk.Frame(notebook)
        notebook.add(messages_frame, text="💬 Сообщения")
        
        # Вкладка 7: Размеры торговых элементов
        trading_frame = ttk.Frame(notebook)
        notebook.add(trading_frame, text="📈 Торговля")
        
        # Вкладка 8: Размеры системных элементов
        system_frame = ttk.Frame(notebook)
        notebook.add(system_frame, text="⚙️ Система")
        
        # === ВКЛАДКА 1: ОСНОВНЫЕ НАСТРОЙКИ ===
        self.create_basic_sliders(basic_frame, chart, default_values)
        
        # === ВКЛАДКА 2: ЦВЕТА ===
        self.create_color_sliders(colors_frame, chart, default_values)
        
        # === ВКЛАДКА 3: РАЗМЕРЫ ЭЛЕМЕНТОВ ===
        self.create_size_sliders(sizes_frame, chart, default_values)
        
        # === ВКЛАДКА 4: РАЗМЕРЫ ПАНЕЛЕЙ ===
        self.create_panel_sliders(panels_frame, chart, default_values)
        
        # === ВКЛАДКА 5: РАЗМЕРЫ ОКОН ===
        self.create_window_sliders(windows_frame, chart, default_values)
        
        # === ВКЛАДКА 6: РАЗМЕРЫ СООБЩЕНИЙ ===
        self.create_message_sliders(messages_frame, chart, default_values)
        
        # === ВКЛАДКА 7: РАЗМЕРЫ ТОРГОВЫХ ЭЛЕМЕНТОВ ===
        self.create_trading_sliders(trading_frame, chart, default_values)
        
        # === ВКЛАДКА 8: РАЗМЕРЫ СИСТЕМНЫХ ЭЛЕМЕНТОВ ===
        self.create_system_sliders(system_frame, chart, default_values)
        
        # Кнопки управления (внизу всех вкладок)
        buttons_frame = ttk.Frame(parent_frame)
        buttons_frame.pack(fill=tk.X, pady=10)
        
        # Кнопка сброса всех настроек
        reset_button = ttk.Button(buttons_frame, text="🔄 Reset All Settings", 
                                 command=lambda: self.reset_all_sliders(chart))
        reset_button.pack(side=tk.LEFT, padx=5)
        
        # Кнопка сохранения настроек
        save_button = ttk.Button(buttons_frame, text="💾 Save Settings", 
                                command=lambda: self.save_slider_settings(chart))
        save_button.pack(side=tk.LEFT, padx=5)
        
        # Кнопка загрузки настроек
        load_button = ttk.Button(buttons_frame, text="📁 Load Settings", 
                                command=lambda: self.load_slider_settings(chart))
        load_button.pack(side=tk.LEFT, padx=5)
        
        # Применяем настройки по умолчанию сразу после создания слайдеров
        self.apply_default_settings(chart)
    
    def apply_default_settings(self, chart):
        """Применение настроек по умолчанию к графику"""
        try:
            # Применяем все настройки по умолчанию
            self.update_line_opacity(chart)
            self.update_line_width(chart)
            self.update_marker_size(chart)
            self.update_fill_opacity(chart)
            self.update_font_size(chart)
            self.update_grid_alpha(chart)
            self.update_title_size(chart)
            self.update_y_margin(chart)
            self.update_x_margin(chart)
            self.update_axis_label_size(chart)
            self.update_tick_size(chart)
            self.update_animation_speed(chart)
            self.update_spread_brightness(chart)
            self.update_line_style_alpha(chart)
            self.update_background_alpha(chart)
            self.update_border_width(chart)
            self.update_data_point_size(chart)
            self.update_trend_line_width(chart)
            self.update_volume_alpha(chart)
            # Цвета
            self.update_cex_color(chart)
            self.update_dex_color(chart)
            self.update_grid_line_width(chart)
            self.update_grid_line_style(chart)
            self.update_spine_color(chart)
            self.update_text_color(chart)
            self.update_marker_edge_width(chart)
            self.update_marker_alpha(chart)
            self.update_fill_color(chart)
            self.update_title_color(chart)
            self.update_table_bg_color(chart)
            self.update_table_text_color(chart)
            # Размеры
            self.update_axis_ticks_length(chart)
            self.update_axis_ticks_width(chart)
            self.update_axis_ticks_direction(chart)
            self.update_minor_ticks_alpha(chart)
            self.update_major_ticks_alpha(chart)
            self.update_tick_label_pad(chart)
            self.update_axis_label_pad(chart)
            self.update_title_pad(chart)
            # Функции размеров
            self.update_figure_width(chart)
            self.update_figure_height(chart)
            self.update_chart_area_width(chart)
            self.update_title_box_width(chart)
            self.update_marker_box_size(chart)
            self.update_grid_cell_width(chart)
            self.update_grid_cell_height(chart)
            self.update_grid_major_width(chart)
            self.update_side_panel_width(chart)
            self.update_bottom_panel_height(chart)
            self.update_top_panel_height(chart)
            self.update_trading_panel_width(chart)
            self.update_portfolio_panel_width(chart)
            self.update_orderbook_panel_width(chart)
            self.update_main_window_width(chart)
            self.update_chart_window_width(chart)
            self.update_control_panel_width(chart)
            self.update_dialog_width(chart)
            self.update_modal_width(chart)
            self.update_popup_width(chart)
            self.update_notification_width(chart)
            self.update_tooltip_width(chart)
            self.update_success_message_width(chart)
            self.update_error_message_width(chart)
            self.update_warning_message_width(chart)
            self.update_info_message_width(chart)
            self.update_spread_box_width(chart)
            self.update_price_label_width(chart)
            self.update_volume_bar_width(chart)
            self.update_trend_line_box_width(chart)
            self.update_badge_width(chart)  # Это применит badge_width = 0.11
            self.update_progress_bar_width(chart)
            self.update_menu_bar_width(chart)
            self.update_toolbar_width(chart)
            self.update_status_bar_width(chart)
            self.update_close_button_width(chart)
            self.update_minimize_button_width(chart)
            self.update_maximize_button_width(chart)
            
            logger.info("Default settings applied to chart")
        except Exception as e:
            # Settings error (normal)
            pass
    
    def create_basic_sliders(self, parent_frame, chart, default_values):
        """Создание ползунков основных настроек"""
        # Создаем ScrollableFrame для прокрутки
        canvas = tk.Canvas(parent_frame)
        scrollbar = ttk.Scrollbar(parent_frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Основные настройки линий
        row1 = ttk.Frame(scrollable_frame)
        row1.pack(fill=tk.X, pady=5)
        self.create_slider_with_value(row1, "Line Opacity:", 'line_opacity', 0.1, 1.0, 
                                    default_values['line_opacity'], chart, self.update_line_opacity)
        self.create_slider_with_value(row1, "Line Width:", 'line_width', 0.5, 8.0, 
                                    default_values['line_width'], chart, self.update_line_width)
        self.create_slider_with_value(row1, "Marker Size:", 'marker_size', 2.0, 20.0, 
                                    default_values['marker_size'], chart, self.update_marker_size)
        
        # Настройки текста и сетки
        row2 = ttk.Frame(scrollable_frame)
        row2.pack(fill=tk.X, pady=5)
        self.create_slider_with_value(row2, "Font Size:", 'font_size', 6.0, 20.0, 
                                    default_values['font_size'], chart, self.update_font_size)
        self.create_slider_with_value(row2, "Grid Alpha:", 'grid_alpha', 0.0, 1.0, 
                                    default_values['grid_alpha'], chart, self.update_grid_alpha)
        self.create_slider_with_value(row2, "Title Size:", 'title_size', 8.0, 24.0, 
                                    default_values['title_size'], chart, self.update_title_size)
        
        # Настройки осей
        row3 = ttk.Frame(scrollable_frame)
        row3.pack(fill=tk.X, pady=5)
        self.create_slider_with_value(row3, "Y Margin:", 'y_margin', 0.0, 1.0, 
                                    default_values['y_margin'], chart, self.update_y_margin)
        self.create_slider_with_value(row3, "X Margin:", 'x_margin', 0.0, 0.5, 
                                    default_values['x_margin'], chart, self.update_x_margin)
        self.create_slider_with_value(row3, "Animation Speed:", 'animation_speed', 10.0, 200.0, 
                                    default_values['animation_speed'], chart, self.update_animation_speed)
        
        # Дополнительные настройки
        row4 = ttk.Frame(scrollable_frame)
        row4.pack(fill=tk.X, pady=5)
        # self.create_slider_with_value(row4, "Fill Opacity:", 'fill_opacity', 0.0, 0.8, 
        #                             default_values['fill_opacity'], chart, self.update_fill_opacity)  # Отключено
        self.create_slider_with_value(row4, "Background Alpha:", 'background_alpha', 0.0, 0.5, 
                                    default_values['background_alpha'], chart, self.update_background_alpha)
        self.create_slider_with_value(row4, "Border Width:", 'border_width', 0.5, 3.0, 
                                    default_values['border_width'], chart, self.update_border_width)
        
        # Чекбокс для fill_between (отключен по умолчанию для производительности)
        row5 = ttk.Frame(scrollable_frame)
        row5.pack(fill=tk.X, pady=10)
        fill_enabled_var = tk.BooleanVar(value=chart.fill_enabled if hasattr(chart, 'fill_enabled') else False)
        fill_checkbox = ttk.Checkbutton(
            row5,
            text="Enable Fill Between (может снизить производительность)",
            variable=fill_enabled_var,
            command=lambda: self.toggle_fill_between(chart, fill_enabled_var.get())
        )
        fill_checkbox.pack(side=tk.LEFT, padx=10)
        # Сохраняем переменную для обновления при загрузке настроек
        chart.fill_enabled_var = fill_enabled_var
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
    
    def create_color_sliders(self, parent_frame, chart, default_values):
        """Создание ползунков цветов"""
        canvas = tk.Canvas(parent_frame)
        scrollbar = ttk.Scrollbar(parent_frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Цвета CEX линии
        row1 = ttk.Frame(scrollable_frame)
        row1.pack(fill=tk.X, pady=5)
        ttk.Label(row1, text="CEX Line Colors:", font=("Arial", 10, "bold")).pack()
        row1_cex = ttk.Frame(scrollable_frame)
        row1_cex.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row1_cex, "CEX Red:", 'cex_color_red', 0.0, 1.0, 
                                    default_values['cex_color_red'], chart, self.update_cex_color)
        self.create_slider_with_value(row1_cex, "CEX Green:", 'cex_color_green', 0.0, 1.0, 
                                    default_values['cex_color_green'], chart, self.update_cex_color)
        self.create_slider_with_value(row1_cex, "CEX Blue:", 'cex_color_blue', 0.0, 1.0, 
                                    default_values['cex_color_blue'], chart, self.update_cex_color)
        
        # Цвета DEX линии
        row2 = ttk.Frame(scrollable_frame)
        row2.pack(fill=tk.X, pady=5)
        ttk.Label(row2, text="DEX Line Colors:", font=("Arial", 10, "bold")).pack()
        row2_dex = ttk.Frame(scrollable_frame)
        row2_dex.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row2_dex, "DEX Red:", 'dex_color_red', 0.0, 1.0, 
                                    default_values['dex_color_red'], chart, self.update_dex_color)
        self.create_slider_with_value(row2_dex, "DEX Green:", 'dex_color_green', 0.0, 1.0, 
                                    default_values['dex_color_green'], chart, self.update_dex_color)
        self.create_slider_with_value(row2_dex, "DEX Blue:", 'dex_color_blue', 0.0, 1.0, 
                                    default_values['dex_color_blue'], chart, self.update_dex_color)
        
        # Цвета границ
        row3 = ttk.Frame(scrollable_frame)
        row3.pack(fill=tk.X, pady=5)
        ttk.Label(row3, text="Border Colors:", font=("Arial", 10, "bold")).pack()
        row3_spine = ttk.Frame(scrollable_frame)
        row3_spine.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row3_spine, "Spine Red:", 'spine_color_red', 0.0, 1.0, 
                                    default_values['spine_color_red'], chart, self.update_spine_color)
        self.create_slider_with_value(row3_spine, "Spine Green:", 'spine_color_green', 0.0, 1.0, 
                                    default_values['spine_color_green'], chart, self.update_spine_color)
        self.create_slider_with_value(row3_spine, "Spine Blue:", 'spine_color_blue', 0.0, 1.0, 
                                    default_values['spine_color_blue'], chart, self.update_spine_color)
        
        # Цвета текста
        row4 = ttk.Frame(scrollable_frame)
        row4.pack(fill=tk.X, pady=5)
        ttk.Label(row4, text="Text Colors:", font=("Arial", 10, "bold")).pack()
        row4_text = ttk.Frame(scrollable_frame)
        row4_text.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row4_text, "Text Red:", 'text_color_red', 0.0, 1.0, 
                                    default_values['text_color_red'], chart, self.update_text_color)
        self.create_slider_with_value(row4_text, "Text Green:", 'text_color_green', 0.0, 1.0, 
                                    default_values['text_color_green'], chart, self.update_text_color)
        self.create_slider_with_value(row4_text, "Text Blue:", 'text_color_blue', 0.0, 1.0, 
                                    default_values['text_color_blue'], chart, self.update_text_color)
        
        # Цвета заливки
        row5 = ttk.Frame(scrollable_frame)
        row5.pack(fill=tk.X, pady=5)
        ttk.Label(row5, text="Fill Colors:", font=("Arial", 10, "bold")).pack()
        row5_fill = ttk.Frame(scrollable_frame)
        row5_fill.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row5_fill, "Fill Red:", 'fill_color_red', 0.0, 1.0, 
                                    default_values['fill_color_red'], chart, self.update_fill_color)
        self.create_slider_with_value(row5_fill, "Fill Green:", 'fill_color_green', 0.0, 1.0, 
                                    default_values['fill_color_green'], chart, self.update_fill_color)
        self.create_slider_with_value(row5_fill, "Fill Blue:", 'fill_color_blue', 0.0, 1.0, 
                                    default_values['fill_color_blue'], chart, self.update_fill_color)
        
        # Цвета заголовка
        row6 = ttk.Frame(scrollable_frame)
        row6.pack(fill=tk.X, pady=5)
        ttk.Label(row6, text="Title Colors:", font=("Arial", 10, "bold")).pack()
        row6_title = ttk.Frame(scrollable_frame)
        row6_title.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row6_title, "Title Red:", 'title_color_red', 0.0, 1.0, 
                                    default_values['title_color_red'], chart, self.update_title_color)
        self.create_slider_with_value(row6_title, "Title Green:", 'title_color_green', 0.0, 1.0, 
                                    default_values['title_color_green'], chart, self.update_title_color)
        self.create_slider_with_value(row6_title, "Title Blue:", 'title_color_blue', 0.0, 1.0, 
                                    default_values['title_color_blue'], chart, self.update_title_color)
        
        # Цвета таблицы (фон)
        row7 = ttk.Frame(scrollable_frame)
        row7.pack(fill=tk.X, pady=5)
        ttk.Label(row7, text="Table Background Colors:", font=("Arial", 10, "bold")).pack()
        row7_table_bg = ttk.Frame(scrollable_frame)
        row7_table_bg.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row7_table_bg, "BG Red:", 'table_bg_red', 0.0, 1.0, 
                                    default_values['table_bg_red'], chart, self.update_table_bg_color)
        self.create_slider_with_value(row7_table_bg, "BG Green:", 'table_bg_green', 0.0, 1.0, 
                                    default_values['table_bg_green'], chart, self.update_table_bg_color)
        self.create_slider_with_value(row7_table_bg, "BG Blue:", 'table_bg_blue', 0.0, 1.0, 
                                    default_values['table_bg_blue'], chart, self.update_table_bg_color)
        
        # Цвета таблицы (текст)
        row8 = ttk.Frame(scrollable_frame)
        row8.pack(fill=tk.X, pady=5)
        ttk.Label(row8, text="Table Text Colors:", font=("Arial", 10, "bold")).pack()
        row8_table_text = ttk.Frame(scrollable_frame)
        row8_table_text.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row8_table_text, "Text Red:", 'table_text_red', 0.0, 1.0, 
                                    default_values['table_text_red'], chart, self.update_table_text_color)
        self.create_slider_with_value(row8_table_text, "Text Green:", 'table_text_green', 0.0, 1.0, 
                                    default_values['table_text_green'], chart, self.update_table_text_color)
        self.create_slider_with_value(row8_table_text, "Text Blue:", 'table_text_blue', 0.0, 1.0, 
                                    default_values['table_text_blue'], chart, self.update_table_text_color)
        
        # Быстрый ввод HEX-кодов для таблицы
        row9 = ttk.Frame(scrollable_frame)
        row9.pack(fill=tk.X, pady=10)
        ttk.Label(row9, text="Quick HEX Input (Table Colors):", font=("Arial", 11, "bold")).pack()
        
        # Фон таблицы (HEX)
        row9_bg = ttk.Frame(scrollable_frame)
        row9_bg.pack(fill=tk.X, pady=5)
        ttk.Label(row9_bg, text="Background HEX:", width=20).pack(side=tk.LEFT, padx=5)
        table_bg_hex_entry = ttk.Entry(row9_bg, width=15)
        table_bg_hex_entry.pack(side=tk.LEFT, padx=5)
        table_bg_hex_entry.insert(0, "#000000")
        ttk.Button(row9_bg, text="Apply", 
                  command=lambda: self.apply_table_bg_hex(chart, table_bg_hex_entry.get())).pack(side=tk.LEFT, padx=5)
        
        # Текст таблицы (HEX)
        row9_text = ttk.Frame(scrollable_frame)
        row9_text.pack(fill=tk.X, pady=5)
        ttk.Label(row9_text, text="Text HEX:", width=20).pack(side=tk.LEFT, padx=5)
        table_text_hex_entry = ttk.Entry(row9_text, width=15)
        table_text_hex_entry.pack(side=tk.LEFT, padx=5)
        table_text_hex_entry.insert(0, "#ffffff")
        ttk.Button(row9_text, text="Apply", 
                  command=lambda: self.apply_table_text_hex(chart, table_text_hex_entry.get())).pack(side=tk.LEFT, padx=5)
        
        # Цвет выделенной строки (HEX)
        row9_selected = ttk.Frame(scrollable_frame)
        row9_selected.pack(fill=tk.X, pady=5)
        ttk.Label(row9_selected, text="Selected Row HEX:", width=20).pack(side=tk.LEFT, padx=5)
        table_selected_hex_entry = ttk.Entry(row9_selected, width=15)
        table_selected_hex_entry.pack(side=tk.LEFT, padx=5)
        table_selected_hex_entry.insert(0, "#0f0f0f")
        ttk.Button(row9_selected, text="Apply", 
                  command=lambda: self.apply_table_selected_hex(chart, table_selected_hex_entry.get())).pack(side=tk.LEFT, padx=5)
        
        # Пример популярных цветов
        row9_examples = ttk.Frame(scrollable_frame)
        row9_examples.pack(fill=tk.X, pady=5)
        ttk.Label(row9_examples, text="Quick presets:", font=("Arial", 9, "italic")).pack(anchor=tk.W, padx=5)
        presets_frame = ttk.Frame(scrollable_frame)
        presets_frame.pack(fill=tk.X, pady=2)
        
        preset_colors = [
            ("Black", "#000000"),
            ("Dark Gray", "#2b2b2b"),
            ("Navy", "#0a0e27"),
            ("Dark Green", "#001a00"),
            ("Purple", "#1a0033"),
            ("White", "#ffffff"),
            ("Light Gray", "#f0f0f0")
        ]
        
        for name, color in preset_colors:
            ttk.Button(presets_frame, text=name, 
                      command=lambda c=color, e=table_bg_hex_entry: self.set_hex_entry(e, c)).pack(side=tk.LEFT, padx=2)
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
    
    def create_size_sliders(self, parent_frame, chart, default_values):
        """Создание ползунков размеров элементов"""
        canvas = tk.Canvas(parent_frame)
        scrollbar = ttk.Scrollbar(parent_frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Основные размеры
        row1 = ttk.Frame(scrollable_frame)
        row1.pack(fill=tk.X, pady=5)
        ttk.Label(row1, text="Chart Sizes:", font=("Arial", 10, "bold")).pack()
        row1_sizes = ttk.Frame(scrollable_frame)
        row1_sizes.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row1_sizes, "Figure Width:", 'figure_width', 2.0, 12.0, 
                                    default_values['figure_width'], chart, self.update_figure_width)
        self.create_slider_with_value(row1_sizes, "Figure Height:", 'figure_height', 2.0, 8.0, 
                                    default_values['figure_height'], chart, self.update_figure_height)
        self.create_slider_with_value(row1_sizes, "Chart Area Width:", 'chart_area_width', 0.5, 1.0, 
                                    default_values['chart_area_width'], chart, self.update_chart_area_width)
        
        # Размеры элементов
        row2 = ttk.Frame(scrollable_frame)
        row2.pack(fill=tk.X, pady=5)
        ttk.Label(row2, text="Element Sizes:", font=("Arial", 10, "bold")).pack()
        row2_elements = ttk.Frame(scrollable_frame)
        row2_elements.pack(fill=tk.X, pady=2)
        # self.create_slider_with_value(row2_elements, "Legend Box Width:", 'legend_box_width', 0.1, 0.3, 
        #                             default_values['legend_box_width'], chart, self.update_legend_box_width)  # УДАЛЕНО
        self.create_slider_with_value(row2_elements, "Title Box Width:", 'title_box_width', 0.5, 1.0, 
                                    default_values['title_box_width'], chart, self.update_title_box_width)
        self.create_slider_with_value(row2_elements, "Marker Box Size:", 'marker_box_size', 0.01, 0.05, 
                                    default_values['marker_box_size'], chart, self.update_marker_box_size)
        
        # Размеры сетки
        row3 = ttk.Frame(scrollable_frame)
        row3.pack(fill=tk.X, pady=5)
        ttk.Label(row3, text="Grid Sizes:", font=("Arial", 10, "bold")).pack()
        row3_grid = ttk.Frame(scrollable_frame)
        row3_grid.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row3_grid, "Grid Cell Width:", 'grid_cell_width', 0.05, 0.2, 
                                    default_values['grid_cell_width'], chart, self.update_grid_cell_width)
        self.create_slider_with_value(row3_grid, "Grid Cell Height:", 'grid_cell_height', 0.05, 0.2, 
                                    default_values['grid_cell_height'], chart, self.update_grid_cell_height)
        self.create_slider_with_value(row3_grid, "Grid Major Width:", 'grid_major_width', 0.5, 1.0, 
                                    default_values['grid_major_width'], chart, self.update_grid_major_width)
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
    
    def create_panel_sliders(self, parent_frame, chart, default_values):
        """Создание ползунков размеров панелей"""
        canvas = tk.Canvas(parent_frame)
        scrollbar = ttk.Scrollbar(parent_frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Основные панели
        row1 = ttk.Frame(scrollable_frame)
        row1.pack(fill=tk.X, pady=5)
        ttk.Label(row1, text="Main Panels:", font=("Arial", 10, "bold")).pack()
        row1_panels = ttk.Frame(scrollable_frame)
        row1_panels.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row1_panels, "Side Panel Width:", 'side_panel_width', 0.1, 0.4, 
                                    default_values['side_panel_width'], chart, self.update_side_panel_width)
        self.create_slider_with_value(row1_panels, "Bottom Panel Height:", 'bottom_panel_height', 0.05, 0.3, 
                                    default_values['bottom_panel_height'], chart, self.update_bottom_panel_height)
        self.create_slider_with_value(row1_panels, "Top Panel Height:", 'top_panel_height', 0.05, 0.2, 
                                    default_values['top_panel_height'], chart, self.update_top_panel_height)
        
        # Торговые панели
        row2 = ttk.Frame(scrollable_frame)
        row2.pack(fill=tk.X, pady=5)
        ttk.Label(row2, text="Trading Panels:", font=("Arial", 10, "bold")).pack()
        row2_trading = ttk.Frame(scrollable_frame)
        row2_trading.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row2_trading, "Trading Panel Width:", 'trading_panel_width', 0.2, 0.4, 
                                    default_values['trading_panel_width'], chart, self.update_trading_panel_width)
        self.create_slider_with_value(row2_trading, "Portfolio Panel Width:", 'portfolio_panel_width', 0.25, 0.45, 
                                    default_values['portfolio_panel_width'], chart, self.update_portfolio_panel_width)
        self.create_slider_with_value(row2_trading, "Orderbook Panel Width:", 'orderbook_panel_width', 0.25, 0.5, 
                                    default_values['orderbook_panel_width'], chart, self.update_orderbook_panel_width)
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
    
    def create_window_sliders(self, parent_frame, chart, default_values):
        """Создание ползунков размеров окон"""
        canvas = tk.Canvas(parent_frame)
        scrollbar = ttk.Scrollbar(parent_frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Основные окна
        row1 = ttk.Frame(scrollable_frame)
        row1.pack(fill=tk.X, pady=5)
        ttk.Label(row1, text="Main Windows:", font=("Arial", 10, "bold")).pack()
        row1_windows = ttk.Frame(scrollable_frame)
        row1_windows.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row1_windows, "Main Window Width:", 'main_window_width', 0.5, 1.0, 
                                    default_values['main_window_width'], chart, self.update_main_window_width)
        self.create_slider_with_value(row1_windows, "Chart Window Width:", 'chart_window_width', 0.5, 1.0, 
                                    default_values['chart_window_width'], chart, self.update_chart_window_width)
        self.create_slider_with_value(row1_windows, "Control Panel Width:", 'control_panel_width', 0.15, 0.4, 
                                    default_values['control_panel_width'], chart, self.update_control_panel_width)
        
        # Диалоговые окна
        row2 = ttk.Frame(scrollable_frame)
        row2.pack(fill=tk.X, pady=5)
        ttk.Label(row2, text="Dialog Windows:", font=("Arial", 10, "bold")).pack()
        row2_dialogs = ttk.Frame(scrollable_frame)
        row2_dialogs.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row2_dialogs, "Dialog Width:", 'dialog_width', 0.2, 0.6, 
                                    default_values['dialog_width'], chart, self.update_dialog_width)
        self.create_slider_with_value(row2_dialogs, "Modal Width:", 'modal_width', 0.3, 0.7, 
                                    default_values['modal_width'], chart, self.update_modal_width)
        self.create_slider_with_value(row2_dialogs, "Popup Width:", 'popup_width', 0.2, 0.5, 
                                    default_values['popup_width'], chart, self.update_popup_width)
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
    
    def create_message_sliders(self, parent_frame, chart, default_values):
        """Создание ползунков размеров сообщений"""
        canvas = tk.Canvas(parent_frame)
        scrollbar = ttk.Scrollbar(parent_frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Уведомления
        row1 = ttk.Frame(scrollable_frame)
        row1.pack(fill=tk.X, pady=5)
        ttk.Label(row1, text="Notifications:", font=("Arial", 10, "bold")).pack()
        row1_notifications = ttk.Frame(scrollable_frame)
        row1_notifications.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row1_notifications, "Notification Width:", 'notification_width', 0.2, 0.4, 
                                    default_values['notification_width'], chart, self.update_notification_width)
        self.create_slider_with_value(row1_notifications, "Tooltip Width:", 'tooltip_width', 0.1, 0.3, 
                                    default_values['tooltip_width'], chart, self.update_tooltip_width)
        self.create_slider_with_value(row1_notifications, "Success Message Width:", 'success_message_width', 0.2, 0.4, 
                                    default_values['success_message_width'], chart, self.update_success_message_width)
        
        # Сообщения об ошибках
        row2 = ttk.Frame(scrollable_frame)
        row2.pack(fill=tk.X, pady=5)
        ttk.Label(row2, text="Error Messages:", font=("Arial", 10, "bold")).pack()
        row2_errors = ttk.Frame(scrollable_frame)
        row2_errors.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row2_errors, "Error Message Width:", 'error_message_width', 0.25, 0.5, 
                                    default_values['error_message_width'], chart, self.update_error_message_width)
        self.create_slider_with_value(row2_errors, "Warning Message Width:", 'warning_message_width', 0.25, 0.45, 
                                    default_values['warning_message_width'], chart, self.update_warning_message_width)
        self.create_slider_with_value(row2_errors, "Info Message Width:", 'info_message_width', 0.15, 0.35, 
                                    default_values['info_message_width'], chart, self.update_info_message_width)
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
    
    def create_trading_sliders(self, parent_frame, chart, default_values):
        """Создание ползунков размеров торговых элементов"""
        canvas = tk.Canvas(parent_frame)
        scrollbar = ttk.Scrollbar(parent_frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Торговые элементы
        row1 = ttk.Frame(scrollable_frame)
        row1.pack(fill=tk.X, pady=5)
        ttk.Label(row1, text="Trading Elements:", font=("Arial", 10, "bold")).pack()
        row1_trading = ttk.Frame(scrollable_frame)
        row1_trading.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row1_trading, "Spread Box Width:", 'spread_box_width', 0.08, 0.2, 
                                    default_values['spread_box_width'], chart, self.update_spread_box_width)
        self.create_slider_with_value(row1_trading, "Price Label Width:", 'price_label_width', 0.05, 0.15, 
                                    default_values['price_label_width'], chart, self.update_price_label_width)
        self.create_slider_with_value(row1_trading, "Volume Bar Width:", 'volume_bar_width', 0.5, 1.0, 
                                    default_values['volume_bar_width'], chart, self.update_volume_bar_width)
        
        # Аналитические элементы
        row2 = ttk.Frame(scrollable_frame)
        row2.pack(fill=tk.X, pady=5)
        ttk.Label(row2, text="Analysis Elements:", font=("Arial", 10, "bold")).pack()
        row2_analysis = ttk.Frame(scrollable_frame)
        row2_analysis.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row2_analysis, "Trend Line Box Width:", 'trend_line_box_width', 0.05, 0.2, 
                                    default_values['trend_line_box_width'], chart, self.update_trend_line_box_width)
        self.create_slider_with_value(row2_analysis, "Badge Width:", 'badge_width', 0.03, 0.1, 
                                    default_values['badge_width'], chart, self.update_badge_width)
        self.create_slider_with_value(row2_analysis, "Progress Bar Width:", 'progress_bar_width', 0.1, 0.4, 
                                    default_values['progress_bar_width'], chart, self.update_progress_bar_width)
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
    
    def create_system_sliders(self, parent_frame, chart, default_values):
        """Создание ползунков размеров системных элементов"""
        canvas = tk.Canvas(parent_frame)
        scrollbar = ttk.Scrollbar(parent_frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Системные элементы
        row1 = ttk.Frame(scrollable_frame)
        row1.pack(fill=tk.X, pady=5)
        ttk.Label(row1, text="System Elements:", font=("Arial", 10, "bold")).pack()
        row1_system = ttk.Frame(scrollable_frame)
        row1_system.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row1_system, "Menu Bar Width:", 'menu_bar_width', 0.5, 1.0, 
                                    default_values['menu_bar_width'], chart, self.update_menu_bar_width)
        self.create_slider_with_value(row1_system, "Toolbar Width:", 'toolbar_width', 0.4, 0.8, 
                                    default_values['toolbar_width'], chart, self.update_toolbar_width)
        self.create_slider_with_value(row1_system, "Status Bar Width:", 'status_bar_width', 0.5, 1.0, 
                                    default_values['status_bar_width'], chart, self.update_status_bar_width)
        
        # Кнопки управления
        row2 = ttk.Frame(scrollable_frame)
        row2.pack(fill=tk.X, pady=5)
        ttk.Label(row2, text="Control Buttons:", font=("Arial", 10, "bold")).pack()
        row2_buttons = ttk.Frame(scrollable_frame)
        row2_buttons.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row2_buttons, "Close Button Width:", 'close_button_width', 0.01, 0.05, 
                                    default_values['close_button_width'], chart, self.update_close_button_width)
        self.create_slider_with_value(row2_buttons, "Minimize Button Width:", 'minimize_button_width', 0.01, 0.05, 
                                    default_values['minimize_button_width'], chart, self.update_minimize_button_width)
        self.create_slider_with_value(row2_buttons, "Maximize Button Width:", 'maximize_button_width', 0.01, 0.05, 
                                    default_values['maximize_button_width'], chart, self.update_maximize_button_width)
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
    
    def create_slider_with_value(self, parent, label_text, var_name, min_val, max_val, default_val, chart, update_func):
        """Создание ползунка с отображением значения"""
        # Создаем фрейм для ползунка
        slider_frame = ttk.Frame(parent)
        slider_frame.pack(side=tk.LEFT, padx=(0, 15))
        
        # Метка названия
        ttk.Label(slider_frame, text=label_text, font=('Arial', 8, 'bold')).pack(anchor=tk.W)
        
        # Фрейм для ползунка и значения
        control_frame = ttk.Frame(slider_frame)
        control_frame.pack(fill=tk.X)
        
        # Ползунок
        chart.slider_vars[var_name] = tk.DoubleVar(value=default_val)
        scale = ttk.Scale(control_frame, from_=min_val, to=max_val, variable=chart.slider_vars[var_name], 
                         orient=tk.HORIZONTAL, length=80, command=lambda v: self.update_slider_value(chart, var_name, update_func))
        scale.pack(side=tk.LEFT, padx=(0, 5))
        
        # Метка значения
        chart.slider_labels[var_name] = ttk.Label(control_frame, text=f"{default_val:.2f}", 
                                                 font=('Arial', 8), width=6)
        chart.slider_labels[var_name].pack(side=tk.LEFT)
    
    def update_slider_value(self, chart, var_name, update_func):
        """Обновление значения ползунка и вызов функции обновления"""
        value = chart.slider_vars[var_name].get()
        chart.slider_labels[var_name].config(text=f"{value:.2f}")
        update_func(chart)
        # Автосохранение настроек при изменении
        self.auto_save_settings(chart)
    
    def update_line_opacity(self, chart):
        """Обновление прозрачности линий"""
        opacity = chart.slider_vars['line_opacity'].get()
        chart.line_mexc.set_alpha(opacity)
        chart.line_binance.set_alpha(opacity)
        chart.line_bybit.set_alpha(opacity)
        chart.line_okx.set_alpha(opacity)
        chart.line_bitget.set_alpha(opacity)
        chart.line_dex.set_alpha(opacity)
        chart.fig.canvas.draw()
    
    def update_line_width(self, chart):
        """Обновление толщины линий"""
        width = chart.slider_vars['line_width'].get()
        chart.line_mexc.set_linewidth(width)
        chart.line_binance.set_linewidth(width)
        chart.line_bybit.set_linewidth(width)
        chart.line_okx.set_linewidth(width)
        chart.line_bitget.set_linewidth(width)
        chart.line_dex.set_linewidth(width)
        chart.fig.canvas.draw()
    
    def toggle_fill_between(self, chart, enabled):
        """Переключение fill_between"""
        chart.fill_enabled = enabled
        logger.info(f"Fill between {'enabled' if enabled else 'disabled'} for chart")
        # График обновится автоматически на следующем кадре анимации
        # Автосохранение настроек
        self.auto_save_settings(chart)
    
    def update_marker_size(self, chart):
        """Обновление размера маркера (отключено)"""
        pass
    
    def update_fill_opacity(self, chart):
        """Обновление прозрачности заливки (отключено)"""
        # Заливка отключена для лучшей производительности
        pass
    
    def update_font_size(self, chart):
        """Обновление размера шрифта"""
        size = int(chart.slider_vars['font_size'].get())
        chart.ax.tick_params(labelsize=size)
        chart.spread_text.set_fontsize(size + 4)
        chart.cex_price_label.set_fontsize(size)
        chart.binance_price_label.set_fontsize(size)
        chart.bybit_price_label.set_fontsize(size)
        chart.okx_price_label.set_fontsize(size)
        chart.dex_price_label.set_fontsize(size)
        chart.fig.canvas.draw()
    
    def update_grid_alpha(self, chart):
        """Обновление яркости сетки"""
        alpha = chart.slider_vars['grid_alpha'].get()
        chart.ax.grid(True, alpha=alpha, linestyle='-', linewidth=0.5)
        chart.fig.canvas.draw()
    
    def update_animation_speed(self, chart):
        """Обновление скорости анимации"""
        speed = int(chart.slider_vars['animation_speed'].get())
        if hasattr(chart, 'ani'):
            chart.ani.event_source.interval = speed
        chart.animation_interval = speed
    
    def update_y_margin(self, chart):
        """Обновление отступов по Y"""
        margin = chart.slider_vars['y_margin'].get()
        chart.y_margin = margin
        # Применяем только если не ручное масштабирование
        if not chart.manual_zoom:
            if len(chart.mexc_prices) > 0:
                all_prices = chart.mexc_prices.copy()
                if len(chart.dex_prices) > 0:
                    all_prices.extend(chart.dex_prices)
                min_price = min(all_prices)
                max_price = max(all_prices)
                price_range = max_price - min_price
                if price_range > 0:
                    margin_value = price_range * margin
                    chart.ax.set_ylim(min_price - margin_value, max_price + margin_value)
        chart.fig.canvas.draw()
    
    def update_spread_brightness(self, chart):
        """Обновление яркости отображения спреда"""
        brightness = chart.slider_vars['spread_brightness'].get()
        chart.spread_brightness = brightness
        # Обновляем цвета спреда с учетом яркости
        if hasattr(chart, 'current_spread'):
            spread = chart.current_spread
            if abs(spread) >= 5.0:
                color = f'#{int(255/brightness):02x}4444'
            elif abs(spread) >= 2.0:
                color = f'#{int(255/brightness):02x}aa44'
            else:
                color = f'44{int(255/brightness):02x}44'
            chart.spread_text.set_color(color)
        chart.fig.canvas.draw()
    
    def update_title_size(self, chart):
        """Обновление размера заголовка"""
        size = int(chart.slider_vars['title_size'].get())
        chart.ax.set_title(chart.ax.get_title(), fontsize=size, fontweight='bold')
        chart.fig.canvas.draw()
    
    def update_legend_size(self, chart):
        """Обновление размера легенды - УДАЛЕНО"""
        # size = int(chart.slider_vars['legend_size'].get())
        # legend = chart.ax.get_legend()
        # if legend:
        #     for text in legend.get_texts():
        #         text.set_fontsize(size)
        # chart.fig.canvas.draw()
        pass
    
    def update_axis_label_size(self, chart):
        """Обновление размера подписей осей"""
        size = int(chart.slider_vars['axis_label_size'].get())
        chart.ax.set_xlabel(chart.ax.get_xlabel(), fontsize=size)
        chart.ax.set_ylabel(chart.ax.get_ylabel(), fontsize=size)
        chart.fig.canvas.draw()
    
    def update_tick_size(self, chart):
        """Обновление размера делений"""
        size = int(chart.slider_vars['tick_size'].get())
        chart.ax.tick_params(labelsize=size)
        chart.fig.canvas.draw()
    
    def update_x_margin(self, chart):
        """Обновление отступов по X"""
        margin = chart.slider_vars['x_margin'].get()
        chart.x_margin = margin
        if not chart.manual_zoom and len(chart.times) > 0:
            times_np = np.array(chart.times)
            if len(times_np) > 1:
                time_range = times_np[-1] - times_np[0]
                margin_value = time_range * margin
                chart.ax.set_xlim(times_np[0] - margin_value, times_np[-1] + margin_value)
        chart.fig.canvas.draw()
    
    def update_line_style_alpha(self, chart):
        """Обновление прозрачности стиля линий"""
        alpha = chart.slider_vars['line_style_alpha'].get()
        chart.line_mexc.set_alpha(alpha)
        chart.line_dex.set_alpha(alpha)
        chart.fig.canvas.draw()
    
    def update_background_alpha(self, chart):
        """Обновление прозрачности фона"""
        alpha = chart.slider_vars['background_alpha'].get()
        chart.ax.set_facecolor(f'#000000{int(alpha*255):02x}')
        chart.fig.canvas.draw()
    
    def update_border_width(self, chart):
        """Обновление толщины границ"""
        width = chart.slider_vars['border_width'].get()
        for spine in chart.ax.spines.values():
            spine.set_linewidth(width)
        chart.fig.canvas.draw()
    
    def update_data_point_size(self, chart):
        """Обновление размера точек данных (отключено)"""
        pass
    
    def update_trend_line_width(self, chart):
        """Обновление толщины трендовых линий"""
        width = chart.slider_vars['trend_line_width'].get()
        chart.cex_guide.set_linewidth(width)
        chart.binance_guide.set_linewidth(width)
        chart.bybit_guide.set_linewidth(width)
        chart.okx_guide.set_linewidth(width)
        chart.dex_guide.set_linewidth(width)
        chart.fig.canvas.draw()
    
    def update_volume_alpha(self, chart):
        """Обновление прозрачности объема (отключено)"""
        # Заливка отключена для лучшей производительности
        pass
    
    def update_cex_color(self, chart):
        """Обновление цвета CEX линии"""
        r = chart.slider_vars['cex_color_red'].get()
        g = chart.slider_vars['cex_color_green'].get()
        b = chart.slider_vars['cex_color_blue'].get()
        color = (r, g, b)
        chart.line_mexc.set_color(color)
        chart.cex_guide.set_color(color)
        chart.cex_marker.set_color(color)
        chart.cex_price_label.set_color(color)
        chart.cex_badge.set_color(color)
        chart.fig.canvas.draw()
    
    def update_dex_color(self, chart):
        """Обновление цвета DEX линии"""
        r = chart.slider_vars['dex_color_red'].get()
        g = chart.slider_vars['dex_color_green'].get()
        b = chart.slider_vars['dex_color_blue'].get()
        color = (r, g, b)
        chart.line_dex.set_color(color)
        chart.dex_guide.set_color(color)
        chart.dex_marker.set_color(color)
        chart.dex_price_label.set_color(color)
        chart.dex_badge.set_color(color)
        chart.fig.canvas.draw()
    
    def update_grid_line_width(self, chart):
        """Обновление толщины линий сетки"""
        width = chart.slider_vars['grid_line_width'].get()
        chart.ax.grid(True, linewidth=width)
        chart.fig.canvas.draw()
    
    def update_grid_line_style(self, chart):
        """Обновление стиля линий сетки"""
        style_val = chart.slider_vars['grid_line_style'].get()
        styles = ['-', '--', '-.', ':', ' ']
        style = styles[int(style_val) % len(styles)]
        chart.ax.grid(True, linestyle=style)
        chart.fig.canvas.draw()
    
    def update_spine_color(self, chart):
        """Обновление цвета границ"""
        r = chart.slider_vars['spine_color_red'].get()
        g = chart.slider_vars['spine_color_green'].get()
        b = chart.slider_vars['spine_color_blue'].get()
        color = (r, g, b)
        for spine in chart.ax.spines.values():
            spine.set_color(color)
        chart.fig.canvas.draw()
    
    def update_text_color(self, chart):
        """Обновление цвета текста"""
        r = chart.slider_vars['text_color_red'].get()
        g = chart.slider_vars['text_color_green'].get()
        b = chart.slider_vars['text_color_blue'].get()
        color = (r, g, b)
        chart.ax.tick_params(colors=color)
        chart.ax.set_xlabel(chart.ax.get_xlabel(), color=color)
        chart.ax.set_ylabel(chart.ax.get_ylabel(), color=color)
        chart.fig.canvas.draw()
    
    def update_marker_edge_width(self, chart):
        """Обновление толщины границы маркера (отключено)"""
        pass
    
    def update_marker_alpha(self, chart):
        """Обновление прозрачности маркера (отключено)"""
        pass
    
    def update_fill_color(self, chart):
        """Обновление цвета заливки (отключено)"""
        # Заливка отключена для лучшей производительности
        pass
    
    def update_title_color(self, chart):
        """Обновление цвета заголовка"""
        r = chart.slider_vars['title_color_red'].get()
        g = chart.slider_vars['title_color_green'].get()
        b = chart.slider_vars['title_color_blue'].get()
        color = (r, g, b)
        chart.ax.set_title(chart.ax.get_title(), color=color)
        chart.fig.canvas.draw()
    
    def update_table_bg_color(self, chart):
        """Обновление цвета фона таблицы"""
        r = chart.slider_vars['table_bg_red'].get()
        g = chart.slider_vars['table_bg_green'].get()
        b = chart.slider_vars['table_bg_blue'].get()
        # Конвертируем из 0-1 в hex
        bg_color = f'#{int(r*255):02x}{int(g*255):02x}{int(b*255):02x}'
        
        # Применяем к стилю таблицы
        style = ttk.Style(self.root)
        style.configure('Treeview', background=bg_color, fieldbackground=bg_color)
        style.configure('Treeview.Heading', background=bg_color)
        logger.info(f"Table background color updated to {bg_color}")
    
    def update_table_text_color(self, chart):
        """Обновление цвета текста таблицы"""
        r = chart.slider_vars['table_text_red'].get()
        g = chart.slider_vars['table_text_green'].get()
        b = chart.slider_vars['table_text_blue'].get()
        # Конвертируем из 0-1 в hex
        text_color = f'#{int(r*255):02x}{int(g*255):02x}{int(b*255):02x}'
        
        # Применяем к стилю таблицы
        style = ttk.Style(self.root)
        style.configure('Treeview', foreground=text_color)
        style.configure('Treeview.Heading', foreground=text_color)
        logger.info(f"Table text color updated to {text_color}")
    
    def apply_table_bg_hex(self, chart, hex_color):
        """Применение HEX-цвета к фону таблицы"""
        try:
            # Проверяем валидность hex-кода
            hex_color = hex_color.strip()
            if not hex_color.startswith('#'):
                hex_color = '#' + hex_color
            
            # Пробуем применить цвет
            style = ttk.Style(self.root)
            style.configure('Treeview', background=hex_color, fieldbackground=hex_color)
            style.configure('Treeview.Heading', background=hex_color)
            
            # Обновляем RGB ползунки чтобы они соответствовали
            r = int(hex_color[1:3], 16) / 255.0
            g = int(hex_color[3:5], 16) / 255.0
            b = int(hex_color[5:7], 16) / 255.0
            
            if 'table_bg_red' in chart.slider_vars:
                chart.slider_vars['table_bg_red'].set(r)
                chart.slider_labels['table_bg_red'].config(text=f"{r:.2f}")
                chart.slider_vars['table_bg_green'].set(g)
                chart.slider_labels['table_bg_green'].config(text=f"{g:.2f}")
                chart.slider_vars['table_bg_blue'].set(b)
                chart.slider_labels['table_bg_blue'].config(text=f"{b:.2f}")
            
            logger.info(f"Table background color set to {hex_color}")
            messagebox.showinfo("Success", f"Background color set to {hex_color}")
        except Exception as e:
            logger.error(f"Invalid HEX color: {hex_color} - {e}")
            messagebox.showerror("Error", f"Invalid HEX color format!\nExample: #2b2b2b or 2b2b2b")
    
    def apply_table_text_hex(self, chart, hex_color):
        """Применение HEX-цвета к тексту таблицы"""
        try:
            # Проверяем валидность hex-кода
            hex_color = hex_color.strip()
            if not hex_color.startswith('#'):
                hex_color = '#' + hex_color
            
            # Пробуем применить цвет
            style = ttk.Style(self.root)
            style.configure('Treeview', foreground=hex_color)
            style.configure('Treeview.Heading', foreground=hex_color)
            
            # Обновляем RGB ползунки
            r = int(hex_color[1:3], 16) / 255.0
            g = int(hex_color[3:5], 16) / 255.0
            b = int(hex_color[5:7], 16) / 255.0
            
            if 'table_text_red' in chart.slider_vars:
                chart.slider_vars['table_text_red'].set(r)
                chart.slider_labels['table_text_red'].config(text=f"{r:.2f}")
                chart.slider_vars['table_text_green'].set(g)
                chart.slider_labels['table_text_green'].config(text=f"{g:.2f}")
                chart.slider_vars['table_text_blue'].set(b)
                chart.slider_labels['table_text_blue'].config(text=f"{b:.2f}")
            
            logger.info(f"Table text color set to {hex_color}")
            messagebox.showinfo("Success", f"Text color set to {hex_color}")
        except Exception as e:
            logger.error(f"Invalid HEX color: {hex_color} - {e}")
            messagebox.showerror("Error", f"Invalid HEX color format!\nExample: #ffffff or ffffff")
    
    def apply_table_selected_hex(self, chart, hex_color):
        """Применение HEX-цвета к выделенной строке таблицы"""
        try:
            # Проверяем валидность hex-кода
            hex_color = hex_color.strip()
            if not hex_color.startswith('#'):
                hex_color = '#' + hex_color
            
            # Пробуем применить цвет
            style = ttk.Style(self.root)
            style.map('Treeview', background=[('selected', hex_color)])
            
            logger.info(f"Table selected row color set to {hex_color}")
            messagebox.showinfo("Success", f"Selected row color set to {hex_color}")
        except Exception as e:
            logger.error(f"Invalid HEX color: {hex_color} - {e}")
            messagebox.showerror("Error", f"Invalid HEX color format!\nExample: #0f0f0f or 0f0f0f")
    
    def set_hex_entry(self, entry_widget, hex_color):
        """Вставляет HEX-код в текстовое поле"""
        entry_widget.delete(0, tk.END)
        entry_widget.insert(0, hex_color)
    
    def update_legend_alpha(self, chart):
        """Обновление прозрачности легенды - УДАЛЕНО"""
        # alpha = chart.slider_vars['legend_alpha'].get()
        # legend = chart.ax.get_legend()
        # if legend:
        #     legend.get_frame().set_alpha(alpha)
        # chart.fig.canvas.draw()
        pass
    
    def update_legend_frame_width(self, chart):
        """Обновление толщины рамки легенды - УДАЛЕНО"""
        # width = chart.slider_vars['legend_frame_width'].get()
        # legend = chart.ax.get_legend()
        # if legend:
        #     legend.get_frame().set_linewidth(width)
        # chart.fig.canvas.draw()
        pass
    
    def update_axis_ticks_length(self, chart):
        """Обновление длины делений"""
        length = chart.slider_vars['axis_ticks_length'].get()
        chart.ax.tick_params(length=length)
        chart.fig.canvas.draw()
    
    def update_axis_ticks_width(self, chart):
        """Обновление толщины делений"""
        width = chart.slider_vars['axis_ticks_width'].get()
        chart.ax.tick_params(width=width)
        chart.fig.canvas.draw()
    
    def update_axis_ticks_direction(self, chart):
        """Обновление направления делений"""
        direction = chart.slider_vars['axis_ticks_direction'].get()
        directions = ['in', 'out', 'inout']
        direction_name = directions[int(direction) % len(directions)]
        chart.ax.tick_params(direction=direction_name)
        chart.fig.canvas.draw()
    
    def update_minor_ticks_alpha(self, chart):
        """Обновление прозрачности минорных делений"""
        alpha = chart.slider_vars['minor_ticks_alpha'].get()
        chart.ax.tick_params(which='minor', alpha=alpha)
        chart.fig.canvas.draw()
    
    def update_major_ticks_alpha(self, chart):
        """Обновление прозрачности мажорных делений"""
        alpha = chart.slider_vars['major_ticks_alpha'].get()
        chart.ax.tick_params(which='major', alpha=alpha)
        chart.fig.canvas.draw()
    
    def update_tick_label_pad(self, chart):
        """Обновление отступа подписей делений"""
        pad = chart.slider_vars['tick_label_pad'].get()
        chart.ax.tick_params(pad=pad)
        chart.fig.canvas.draw()
    
    def update_axis_label_pad(self, chart):
        """Обновление отступа подписей осей"""
        pad = chart.slider_vars['axis_label_pad'].get()
        chart.ax.set_xlabel(chart.ax.get_xlabel(), labelpad=pad)
        chart.ax.set_ylabel(chart.ax.get_ylabel(), labelpad=pad)
        chart.fig.canvas.draw()
    
    def update_title_pad(self, chart):
        """Обновление отступа заголовка"""
        pad = chart.slider_vars['title_pad'].get()
        chart.ax.set_title(chart.ax.get_title(), pad=pad)
        chart.fig.canvas.draw()
    
    # === ФУНКЦИИ ОБНОВЛЕНИЯ РАЗМЕРОВ ===
    
    def update_figure_width(self, chart):
        """Обновление ширины фигуры"""
        width = chart.slider_vars['figure_width'].get()
        chart.fig.set_figwidth(width)
        chart.fig.canvas.draw()
    
    def update_figure_height(self, chart):
        """Обновление высоты фигуры"""
        height = chart.slider_vars['figure_height'].get()
        chart.fig.set_figheight(height)
        chart.fig.canvas.draw()
    
    def update_chart_area_width(self, chart):
        """Обновление ширины области графика"""
        width = chart.slider_vars['chart_area_width'].get()
        chart.ax.set_position([0.1, 0.1, width, 0.8])
        chart.fig.canvas.draw()
    
    def update_legend_box_width(self, chart):
        """Обновление ширины блока легенды - УДАЛЕНО"""
        # width = chart.slider_vars['legend_box_width'].get()
        # legend = chart.ax.get_legend()
        # if legend:
        #     legend.get_frame().set_boxstyle(f"round,pad={width}")
        # chart.fig.canvas.draw()
        pass
    
    def update_title_box_width(self, chart):
        """Обновление ширины блока заголовка"""
        width = chart.slider_vars['title_box_width'].get()
        chart.ax.set_title(chart.ax.get_title(), bbox={'boxstyle': f"round,pad={width}"})
        chart.fig.canvas.draw()
    
    def update_marker_box_size(self, chart):
        """Обновление размера блока маркера (отключено)"""
        pass
    
    def update_grid_cell_width(self, chart):
        """Обновление ширины ячейки сетки"""
        width = chart.slider_vars['grid_cell_width'].get()
        chart.ax.grid(True, linewidth=width * 10)
        chart.fig.canvas.draw()
    
    def update_grid_cell_height(self, chart):
        """Обновление высоты ячейки сетки"""
        height = chart.slider_vars['grid_cell_height'].get()
        chart.ax.grid(True, linewidth=height * 10)
        chart.fig.canvas.draw()
    
    def update_grid_major_width(self, chart):
        """Обновление ширины мажорной сетки"""
        width = chart.slider_vars['grid_major_width'].get()
        chart.ax.grid(True, linewidth=width * 2)
        chart.fig.canvas.draw()
    
    def update_side_panel_width(self, chart):
        """Обновление ширины боковой панели"""
        width = chart.slider_vars['side_panel_width'].get()
        # Применяем к позиции графика
        chart.ax.set_position([width, 0.1, 0.8-width, 0.8])
        chart.fig.canvas.draw()
    
    def update_bottom_panel_height(self, chart):
        """Обновление высоты нижней панели"""
        height = chart.slider_vars['bottom_panel_height'].get()
        chart.ax.set_position([0.1, height, 0.8, 0.8-height])
        chart.fig.canvas.draw()
    
    def update_top_panel_height(self, chart):
        """Обновление высоты верхней панели"""
        height = chart.slider_vars['top_panel_height'].get()
        chart.ax.set_position([0.1, 0.1, 0.8, 0.8-height])
        chart.fig.canvas.draw()
    
    def update_trading_panel_width(self, chart):
        """Обновление ширины торговой панели"""
        width = chart.slider_vars['trading_panel_width'].get()
        # Применяем к позиции графика
        chart.ax.set_position([0.1, 0.1, 0.8-width, 0.8])
        chart.fig.canvas.draw()
    
    def update_portfolio_panel_width(self, chart):
        """Обновление ширины панели портфеля"""
        width = chart.slider_vars['portfolio_panel_width'].get()
        chart.ax.set_position([0.1, 0.1, 0.8-width, 0.8])
        chart.fig.canvas.draw()
    
    def update_orderbook_panel_width(self, chart):
        """Обновление ширины панели ордербука"""
        width = chart.slider_vars['orderbook_panel_width'].get()
        chart.ax.set_position([0.1, 0.1, 0.8-width, 0.8])
        chart.fig.canvas.draw()
    
    def update_main_window_width(self, chart):
        """Обновление ширины главного окна"""
        width = chart.slider_vars['main_window_width'].get()
        chart.fig.set_figwidth(width * 10)
        chart.fig.canvas.draw()
    
    def update_chart_window_width(self, chart):
        """Обновление ширины окна графика"""
        width = chart.slider_vars['chart_window_width'].get()
        chart.fig.set_figwidth(width * 8)
        chart.fig.canvas.draw()
    
    def update_control_panel_width(self, chart):
        """Обновление ширины панели управления"""
        width = chart.slider_vars['control_panel_width'].get()
        chart.ax.set_position([width, 0.1, 0.8-width, 0.8])
        chart.fig.canvas.draw()
    
    def update_dialog_width(self, chart):
        """Обновление ширины диалогового окна"""
        width = chart.slider_vars['dialog_width'].get()
        chart.fig.set_figwidth(width * 6)
        chart.fig.canvas.draw()
    
    def update_modal_width(self, chart):
        """Обновление ширины модального окна"""
        width = chart.slider_vars['modal_width'].get()
        chart.fig.set_figwidth(width * 8)
        chart.fig.canvas.draw()
    
    def update_popup_width(self, chart):
        """Обновление ширины всплывающего окна"""
        width = chart.slider_vars['popup_width'].get()
        chart.fig.set_figwidth(width * 4)
        chart.fig.canvas.draw()
    
    def update_notification_width(self, chart):
        """Обновление ширины уведомления"""
        width = chart.slider_vars['notification_width'].get()
        # Применяем к размеру текста
        chart.ax.text(0.5, 0.5, '', fontsize=width * 20, transform=chart.ax.transAxes)
        chart.fig.canvas.draw()
    
    def update_tooltip_width(self, chart):
        """Обновление ширины подсказки"""
        width = chart.slider_vars['tooltip_width'].get()
        chart.ax.text(0.5, 0.5, '', fontsize=width * 15, transform=chart.ax.transAxes)
        chart.fig.canvas.draw()
    
    def update_success_message_width(self, chart):
        """Обновление ширины сообщения об успехе"""
        width = chart.slider_vars['success_message_width'].get()
        chart.ax.text(0.5, 0.5, '', fontsize=width * 18, transform=chart.ax.transAxes)
        chart.fig.canvas.draw()
    
    def update_error_message_width(self, chart):
        """Обновление ширины сообщения об ошибке"""
        width = chart.slider_vars['error_message_width'].get()
        chart.ax.text(0.5, 0.5, '', fontsize=width * 22, transform=chart.ax.transAxes)
        chart.fig.canvas.draw()
    
    def update_warning_message_width(self, chart):
        """Обновление ширины предупреждения"""
        width = chart.slider_vars['warning_message_width'].get()
        chart.ax.text(0.5, 0.5, '', fontsize=width * 20, transform=chart.ax.transAxes)
        chart.fig.canvas.draw()
    
    def update_info_message_width(self, chart):
        """Обновление ширины информационного сообщения"""
        width = chart.slider_vars['info_message_width'].get()
        chart.ax.text(0.5, 0.5, '', fontsize=width * 16, transform=chart.ax.transAxes)
        chart.fig.canvas.draw()
    
    def update_spread_box_width(self, chart):
        """Обновление ширины блока спреда"""
        width = chart.slider_vars['spread_box_width'].get()
        # Применяем к размеру текста спреда
        if hasattr(chart, 'spread_text'):
            chart.spread_text.set_fontsize(width * 100)
        chart.fig.canvas.draw()
    
    def update_price_label_width(self, chart):
        """Обновление ширины метки цены"""
        width = chart.slider_vars['price_label_width'].get()
        chart.cex_price_label.set_fontsize(width * 80)
        chart.binance_price_label.set_fontsize(width * 80)
        chart.bybit_price_label.set_fontsize(width * 80)
        chart.okx_price_label.set_fontsize(width * 80)
        chart.dex_price_label.set_fontsize(width * 80)
        chart.fig.canvas.draw()
    
    def update_volume_bar_width(self, chart):
        """Обновление ширины бара объема"""
        width = chart.slider_vars['volume_bar_width'].get()
        if hasattr(chart, 'volume_bars'):
            for bar in chart.volume_bars:
                bar.set_width(width)
        chart.fig.canvas.draw()
    
    def update_trend_line_box_width(self, chart):
        """Обновление ширины блока трендовой линии"""
        width = chart.slider_vars['trend_line_box_width'].get()
        chart.cex_guide.set_linewidth(width * 5)
        chart.binance_guide.set_linewidth(width * 5)
        chart.dex_guide.set_linewidth(width * 5)
        chart.fig.canvas.draw()
    
    def update_badge_width(self, chart):
        """Обновление ширины бейджа"""
        width = chart.slider_vars['badge_width'].get()
        # Применяем к размеру шрифта бейджей
        if hasattr(chart, 'cex_badge'):
            chart.cex_badge.set_fontsize(width * 60)
        if hasattr(chart, 'binance_badge'):
            chart.binance_badge.set_fontsize(width * 60)
        if hasattr(chart, 'bybit_badge'):
            chart.bybit_badge.set_fontsize(width * 60)
        if hasattr(chart, 'okx_badge'):
            chart.okx_badge.set_fontsize(width * 60)
        if hasattr(chart, 'dex_badge'):
            chart.dex_badge.set_fontsize(width * 60)
        chart.fig.canvas.draw()
    
    def update_progress_bar_width(self, chart):
        """Обновление ширины прогресс-бара"""
        width = chart.slider_vars['progress_bar_width'].get()
        if hasattr(chart, 'progress_bar'):
            chart.progress_bar.set_width(width)
        chart.fig.canvas.draw()
    
    def update_menu_bar_width(self, chart):
        """Обновление ширины строки меню"""
        width = chart.slider_vars['menu_bar_width'].get()
        # Применяем к размеру заголовка
        chart.ax.set_title(chart.ax.get_title(), fontsize=width * 20)
        chart.fig.canvas.draw()
    
    def update_toolbar_width(self, chart):
        """Обновление ширины панели инструментов"""
        width = chart.slider_vars['toolbar_width'].get()
        # Применяем к размеру легенды
        legend = chart.ax.get_legend()
        if legend:
            legend.get_frame().set_linewidth(width * 3)
        chart.fig.canvas.draw()
    
    def update_status_bar_width(self, chart):
        """Обновление ширины строки состояния"""
        width = chart.slider_vars['status_bar_width'].get()
        # Применяем к размеру подписей осей
        chart.ax.set_xlabel(chart.ax.get_xlabel(), fontsize=width * 15)
        chart.ax.set_ylabel(chart.ax.get_ylabel(), fontsize=width * 15)
        chart.fig.canvas.draw()
    
    def update_close_button_width(self, chart):
        """Обновление ширины кнопки закрытия (отключено)"""
        pass
    
    def update_minimize_button_width(self, chart):
        """Обновление ширины кнопки сворачивания"""
        width = chart.slider_vars['minimize_button_width'].get()
        # Применяем к размеру делений
        chart.ax.tick_params(length=width * 100)
        chart.fig.canvas.draw()
    
    def update_maximize_button_width(self, chart):
        """Обновление ширины кнопки разворачивания"""
        width = chart.slider_vars['maximize_button_width'].get()
        # Применяем к размеру границ
        for spine in chart.ax.spines.values():
            spine.set_linewidth(width * 50)
        chart.fig.canvas.draw()
    
    def save_slider_settings(self, chart):
        """Сохранение настроек ползунков в файл (с уведомлением)"""
        try:
            settings = {}
            for var_name, var in chart.slider_vars.items():
                settings[var_name] = var.get()
            
            # Сохраняем дополнительные настройки
            if hasattr(chart, 'fill_enabled'):
                settings['fill_enabled'] = chart.fill_enabled
            
            with open(CHART_SETTINGS_FILE, 'w', encoding='utf-8') as f:
                json.dump(settings, f, indent=2, ensure_ascii=False)
            
            messagebox.showinfo("Success", "Chart settings saved")
            logger.info("Chart settings saved")
        except Exception as e:
            logger.error(f"Error saving chart settings: {e}")
            messagebox.showerror("Error", f"Failed to save settings: {str(e)}")
    
    def auto_save_settings(self, chart):
        """Автосохранение настроек с задержкой (debounce) без уведомлений"""
        # Отменяем предыдущий таймер, если он существует
        if self.auto_save_timer is not None:
            self.root.after_cancel(self.auto_save_timer)
        
        # Устанавливаем новый таймер на 500мс
        self.auto_save_timer = self.root.after(500, lambda: self._do_auto_save(chart))
    
    def _do_auto_save(self, chart):
        """Выполнение фактического сохранения настроек"""
        try:
            settings = {}
            for var_name, var in chart.slider_vars.items():
                settings[var_name] = var.get()
            
            # Сохраняем дополнительные настройки
            if hasattr(chart, 'fill_enabled'):
                settings['fill_enabled'] = chart.fill_enabled
            
            with open(CHART_SETTINGS_FILE, 'w', encoding='utf-8') as f:
                json.dump(settings, f, indent=2, ensure_ascii=False)
            
            logger.debug("Chart settings auto-saved")
        except Exception as e:
            logger.error(f"Error auto-saving chart settings: {e}")
    
    def load_slider_settings(self, chart):
        """Загрузка настроек ползунков из файла"""
        try:
            if os.path.exists(CHART_SETTINGS_FILE):
                with open(CHART_SETTINGS_FILE, 'r', encoding='utf-8') as f:
                    settings = json.load(f)
                
                for var_name, value in settings.items():
                    if var_name in chart.slider_vars:
                        chart.slider_vars[var_name].set(value)
                        chart.slider_labels[var_name].config(text=f"{value:.2f}")
                
                # Загружаем дополнительные настройки
                if 'fill_enabled' in settings and hasattr(chart, 'fill_enabled'):
                    chart.fill_enabled = settings['fill_enabled']
                    # Обновляем чекбокс, если он существует
                    if hasattr(chart, 'fill_enabled_var'):
                        chart.fill_enabled_var.set(chart.fill_enabled)
                    logger.info(f"Loaded fill_enabled: {chart.fill_enabled}")
                
                # Применяем все изменения
                self.update_line_opacity(chart)
                self.update_line_width(chart)
                self.update_marker_size(chart)
                self.update_fill_opacity(chart)
                self.update_font_size(chart)
                self.update_grid_alpha(chart)
                self.update_title_size(chart)
                # self.update_legend_size(chart)  # УДАЛЕНО
                self.update_y_margin(chart)
                self.update_x_margin(chart)
                self.update_axis_label_size(chart)
                self.update_tick_size(chart)
                self.update_animation_speed(chart)
                self.update_spread_brightness(chart)
                self.update_line_style_alpha(chart)
                self.update_background_alpha(chart)
                self.update_border_width(chart)
                self.update_data_point_size(chart)
                self.update_trend_line_width(chart)
                self.update_volume_alpha(chart)
                # Новые функции
                self.update_cex_color(chart)
                self.update_dex_color(chart)
                self.update_grid_line_width(chart)
                self.update_grid_line_style(chart)
                self.update_spine_color(chart)
                self.update_text_color(chart)
                self.update_marker_edge_width(chart)
                self.update_marker_alpha(chart)
                self.update_fill_color(chart)
                self.update_title_color(chart)
                self.update_table_bg_color(chart)
                self.update_table_text_color(chart)
                # self.update_legend_alpha(chart)  # УДАЛЕНО
                # self.update_legend_frame_width(chart)  # УДАЛЕНО
                self.update_axis_ticks_length(chart)
                self.update_axis_ticks_width(chart)
                self.update_axis_ticks_direction(chart)
                self.update_minor_ticks_alpha(chart)
                self.update_major_ticks_alpha(chart)
                self.update_tick_label_pad(chart)
                self.update_axis_label_pad(chart)
                self.update_title_pad(chart)
                # Функции размеров
                self.update_figure_width(chart)
                self.update_figure_height(chart)
                self.update_chart_area_width(chart)
                # self.update_legend_box_width(chart)  # УДАЛЕНО
                self.update_title_box_width(chart)
                self.update_marker_box_size(chart)
                self.update_grid_cell_width(chart)
                self.update_grid_cell_height(chart)
                self.update_grid_major_width(chart)
                self.update_side_panel_width(chart)
                self.update_bottom_panel_height(chart)
                self.update_top_panel_height(chart)
                self.update_trading_panel_width(chart)
                self.update_portfolio_panel_width(chart)
                self.update_orderbook_panel_width(chart)
                self.update_main_window_width(chart)
                self.update_chart_window_width(chart)
                self.update_control_panel_width(chart)
                self.update_dialog_width(chart)
                self.update_modal_width(chart)
                self.update_popup_width(chart)
                self.update_notification_width(chart)
                self.update_tooltip_width(chart)
                self.update_success_message_width(chart)
                self.update_error_message_width(chart)
                self.update_warning_message_width(chart)
                self.update_info_message_width(chart)
                self.update_spread_box_width(chart)
                self.update_price_label_width(chart)
                self.update_volume_bar_width(chart)
                self.update_trend_line_box_width(chart)
                self.update_badge_width(chart)
                self.update_progress_bar_width(chart)
                self.update_menu_bar_width(chart)
                self.update_toolbar_width(chart)
                self.update_status_bar_width(chart)
                self.update_close_button_width(chart)
                self.update_minimize_button_width(chart)
                self.update_maximize_button_width(chart)
                
                messagebox.showinfo("Success", "Chart settings loaded")
                logger.info("Chart settings loaded")
            else:
                messagebox.showwarning("Warning", "No settings file found")
        except Exception as e:
            logger.error(f"Error loading chart settings: {e}")
            messagebox.showerror("Error", f"Failed to load settings: {str(e)}")
    
    def reset_all_sliders(self, chart):
        """Сброс всех ползунков к значениям по умолчанию"""
        default_values = {
            'line_opacity': 0.9,
            'line_width': 1.28125,
            'marker_size': 8.0,
            'fill_opacity': 0.2,
            'font_size': 8.0,
            'grid_alpha': 0.2,
            'title_size': 16.0,
            'legend_size': 11.0,
            'y_margin': 0.5,
            'x_margin': 0.0,
            'axis_label_size': 12.0,
            'tick_size': 10.0,
            'animation_speed': 100.0,
            'spread_brightness': 1.0,
            'line_style_alpha': 0.8,
            'background_alpha': 0.1,
            'border_width': 1.0,
            'data_point_size': 6.0,
            'trend_line_width': 2.0,
            'volume_alpha': 0.3,
            # Цвета таблицы
            'table_bg_red': 0.0,
            'table_bg_green': 0.0,
            'table_bg_blue': 0.0,
            'table_text_red': 1.0,
            'table_text_green': 1.0,
            'table_text_blue': 1.0
        }
        
        for var_name, default_val in default_values.items():
            if var_name in chart.slider_vars:
                chart.slider_vars[var_name].set(default_val)
                chart.slider_labels[var_name].config(text=f"{default_val:.2f}")
        
        # Применяем все изменения
        self.update_line_opacity(chart)
        self.update_line_width(chart)
        self.update_marker_size(chart)
        self.update_fill_opacity(chart)
        self.update_font_size(chart)
        self.update_grid_alpha(chart)
        self.update_title_size(chart)
        # self.update_legend_size(chart)  # УДАЛЕНО
        self.update_y_margin(chart)
        self.update_x_margin(chart)
        self.update_axis_label_size(chart)
        self.update_tick_size(chart)
        self.update_animation_speed(chart)
        self.update_spread_brightness(chart)
        self.update_line_style_alpha(chart)
        self.update_background_alpha(chart)
        self.update_border_width(chart)
        self.update_data_point_size(chart)
        self.update_trend_line_width(chart)
        self.update_volume_alpha(chart)
        # Новые функции
        self.update_cex_color(chart)
        self.update_dex_color(chart)
        self.update_grid_line_width(chart)
        self.update_grid_line_style(chart)
        self.update_spine_color(chart)
        self.update_text_color(chart)
        self.update_marker_edge_width(chart)
        self.update_marker_alpha(chart)
        self.update_fill_color(chart)
        self.update_title_color(chart)
        self.update_table_bg_color(chart)
        self.update_table_text_color(chart)
        # self.update_legend_alpha(chart)  # УДАЛЕНО
        # self.update_legend_frame_width(chart)  # УДАЛЕНО
        self.update_axis_ticks_length(chart)
        self.update_axis_ticks_width(chart)
        self.update_axis_ticks_direction(chart)
        self.update_minor_ticks_alpha(chart)
        self.update_major_ticks_alpha(chart)
        self.update_tick_label_pad(chart)
        self.update_axis_label_pad(chart)
        self.update_title_pad(chart)
        # Функции размеров
        self.update_figure_width(chart)
        self.update_figure_height(chart)
        self.update_chart_area_width(chart)
        # self.update_legend_box_width(chart)  # УДАЛЕНО
        self.update_title_box_width(chart)
        self.update_marker_box_size(chart)
        self.update_grid_cell_width(chart)
        self.update_grid_cell_height(chart)
        self.update_grid_major_width(chart)
        self.update_side_panel_width(chart)
        self.update_bottom_panel_height(chart)
        self.update_top_panel_height(chart)
        self.update_trading_panel_width(chart)
        self.update_portfolio_panel_width(chart)
        self.update_orderbook_panel_width(chart)
        self.update_main_window_width(chart)
        self.update_chart_window_width(chart)
        self.update_control_panel_width(chart)
        self.update_dialog_width(chart)
        self.update_modal_width(chart)
        self.update_popup_width(chart)
        self.update_notification_width(chart)
        self.update_tooltip_width(chart)
        self.update_success_message_width(chart)
        self.update_error_message_width(chart)
        self.update_warning_message_width(chart)
        self.update_info_message_width(chart)
        self.update_spread_box_width(chart)
        self.update_price_label_width(chart)
        self.update_volume_bar_width(chart)
        self.update_trend_line_box_width(chart)
        self.update_badge_width(chart)
        self.update_progress_bar_width(chart)
        self.update_menu_bar_width(chart)
        self.update_toolbar_width(chart)
        self.update_status_bar_width(chart)
        self.update_close_button_width(chart)
        self.update_minimize_button_width(chart)
        self.update_maximize_button_width(chart)
    
    
    def run(self):
        """Запуск GUI"""
        # Запускаем цикл обновления таблицы (Pull Model)
        # Используем after() с задержкой вместо after_idle для предотвращения блокировки UI
        self.root.after(1000, self._table_refresh_loop)
        
        self.root.mainloop()
    
    def on_closing(self):
        """Обработка закрытия окна"""
        logger.info("Closing application...")
        
        # Останавливаем фоновый мониторинг
        try:
            self.background_monitor.stop_monitoring()
            logger.info("Background monitoring stopped")
        except Exception as e:
            logger.error(f"Error stopping background monitoring: {e}")
        
        # Останавливаем browser pool
        if hasattr(self, 'browser_pool') and self.browser_pool:
            try:
                logger.info("Stopping browser pool...")
                self.browser_pool.stop()
                logger.info("Browser pool stopped")
            except Exception as e:
                logger.error(f"Error stopping browser pool: {e}")
        
        # Сохраняем черный список при закрытии
        try:
            self.background_monitor.save_blacklist()
            logger.info("Blacklist saved on exit")
        except Exception as e:
            logger.error(f"Error saving blacklist on exit: {e}")
        
        # Останавливаем все активные графики
        for chart, window in self.charts:
            try:
                logger.info(f"Stopping chart for {chart}")
                chart.stop()
                window.destroy()
            except Exception as e:
                logger.error(f"Error stopping chart: {e}")
        
        # Очищаем список графиков
        self.charts.clear()
        
        # Останавливаем все Spread History Charts
        for spread_chart in self.spread_charts:
            try:
                logger.info(f"Closing spread chart")
                spread_chart.close()
            except Exception as e:
                logger.error(f"Error closing spread chart: {e}")
        
        # Очищаем список spread charts
        self.spread_charts.clear()
        
        try:
            self.table_executor.shutdown(wait=False)
        except Exception as e:
            logger.error(f"Error shutting down table executor: {e}")
        
        # Закрываем главное окно
        self.root.destroy()
        
        # Принудительно завершаем все потоки
        try:
            import threading
            import os
            import sys
            
            # Ждем завершения всех потоков (максимум 2 секунды)
            for thread in threading.enumerate():
                if thread != threading.current_thread():
                    thread.join(timeout=2.0)
            
            logger.info("All threads stopped")
        except Exception as e:
            logger.error(f"Error stopping threads: {e}")
        
        # Принудительное завершение процесса
        try:
            logger.info("Force terminating application...")
            os._exit(0)
        except Exception as e:
            logger.error(f"Error force terminating: {e}")
            sys.exit(0)

        # Завершаем внешние графики PyQtGraph
        for symbol in list(self.chart_processes.keys()):
            try:
                self._cleanup_chart_process(symbol, terminate=True)
            except Exception as e:
                logger.error(f"Error closing external chart {symbol}: {e}")
        self.chart_processes.clear()

    def _open_external_chart_process(self, token, x=None, y=None, initial_visibility=None):

        symbol = token.get('name')
        if not symbol:
            messagebox.showerror("Error", "Token has no name")
            return

        existing = self.chart_processes.get(symbol)
        if existing:
            proc = existing.get('proc')
            if proc and proc.poll() is None:
                # График уже открыт - просто выходим без показа messagebox
                logger.debug(f"Chart for {symbol} is already running - skipping duplicate")
                return
            self._cleanup_chart_process(symbol, terminate=False)

        # Use cached paths
        worker_path = self._cached_worker_path
        main_python = self._cached_python_exec

        if not worker_path:
             messagebox.showerror("Error", "chart_worker.py not found (check logs)")
             return

        if not os.path.exists(main_python) and main_python != "python":
            logger.error(f"CRITICAL: Python not found at {main_python}")
            messagebox.showerror("Error", f"Python not found:\n{main_python}")
            return

        # WARM CHART LOGIC
        from config.settings import ENABLE_WARM_CHART_PROCESS
        
        proc = None
        
        if ENABLE_WARM_CHART_PROCESS and hasattr(self, 'warm_chart_process') and self.warm_chart_process:
            # Check if process is still alive
            p = self.warm_chart_process.get("proc")
            if p and p.poll() is None:
                 logger.info(f"Using WARM chart process for {symbol}")
                 proc = p
                 
                 # 1. Activate command
                 cmd = {
                    "type": "activate",
                    "token": symbol,
                    "params": {
                        "always_on_top": self.charts_always_on_top,
                        "x": x,
                        "y": y,
                        "direct_all": True,
                        "enable_label_stacking": self.enable_label_stacking,
                        "auto_close_enabled": self.auto_close_enabled,
                        "auto_close_seconds": self.auto_close_seconds,
                     "dex_address": token.get('address'),
                        "dex_chain": token.get('chain') or token.get('chain_hint')
                    }
                 }
                 # Add dex chain ID resolution logic here if needed, but for now passing hint
                 raw_chain = token.get('chain') or token.get('chain_hint')
                 if raw_chain:
                     from monitors.dex_ws_manager import CHAIN_NAME_TO_ID
                     chain_id = CHAIN_NAME_TO_ID.get(str(raw_chain).lower())
                     if chain_id:
                         cmd["params"]["dex_chain"] = str(chain_id)
                     else:
                         # Fallback: if it's already a number or unknown string, pass it as is
                         cmd["params"]["dex_chain"] = str(raw_chain)
                 
                 try:
                    stdin_writer = self.warm_chart_process.get("stdin")
                    if stdin_writer:
                        # Если передана начальная видимость - используем её, иначе берем текущую
                        viz = initial_visibility if initial_visibility is not None else self.get_chart_visibility()
                        
                        # Отправляем параметры активации
                        stdin_writer.write(json.dumps(cmd) + "\n")
                        
                        # Сразу отправляем начальную видимость
                        payload = {
                            "type": "visibility",
                            "visibility": viz
                        }
                        stdin_writer.write(json.dumps(payload) + "\n")
                        stdin_writer.flush()
                 except Exception as e:
                    logger.error(f"Failed to activate warm process: {e}")
                    proc = None # Fallback to normal
                    
                 if proc:
                     # Success! Clear the spare slot and spawn a new one
                     self.warm_chart_process = None
                     self.root.after(1000, self._ensure_warm_chart_process)
        
        if not proc:
            logger.info(f"Launching chart worker: symbol={symbol}")
            try:
                cmd = [main_python, worker_path, symbol, "--stdin"]
                if self.charts_always_on_top:
                    cmd.append("--always-on-top")
                
                if self.double_click_spreads:
                    cmd.append("--double-click-spreads")
                
                if not self.enable_label_stacking:
                    cmd.append("--disable-stacking")
                
                if self.auto_close_enabled:
                    cmd.append("--auto-close")
                    cmd.extend(["--auto-close-seconds", str(self.auto_close_seconds)])
                
                if x is not None:
                    cmd.extend(["--x", str(x)])
                if y is not None:
                    cmd.extend(["--y", str(y)])
                
                # Передаем флаг для прямого стриминга всех бирж
                cmd.append("--direct-all")
                
                # Передаем адрес и сеть для DEX если они есть
                dex_address = token.get('address')
                dex_chain_hint = token.get('chain') or token.get('chain_hint')
                if dex_address:
                    cmd.append("--dex-address")
                    cmd.append(str(dex_address))
                    if dex_chain_hint:
                        # Пытаемся разрешить имя сети в ID
                        from monitors.dex_ws_manager import CHAIN_NAME_TO_ID
                        chain_id = CHAIN_NAME_TO_ID.get(str(dex_chain_hint).lower())
                        if chain_id:
                            cmd.append("--dex-chain")
                            cmd.append(str(chain_id))
                        else:
                            # Если не нашли - передаем как есть (возможно это уже ID)
                            cmd.append("--dex-chain")
                            cmd.append(str(dex_chain_hint))
                
                # Запуск процесса

                    
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,  # Capture stdout for hotkey events
                    text=True,
                    bufsize=1,
                )
            except Exception as exc:
                logger.error("Failed to launch chart worker for %s: %s", symbol, exc)
                messagebox.showerror("Error", f"Failed to launch chart worker: {exc}")
                return

        self.chart_processes[symbol] = {
            "proc": proc,
            "stdin": proc.stdin,
            "path": worker_path,
            "history_sent": False,
        }
        
        # Start thread to read stdout from worker (for hotkeys)
        def _read_worker_stdout(process, symbol):
            try:
                for line in process.stdout:
                    if not line: break
                    try:
                        data = json.loads(line.strip())
                        
                        # Handle debug messages
                        if data.get("type") == "debug":
                            logger.debug(f"[Chart Worker Debug] {data.get('msg')}")
                            continue

                        # Handle info messages (for history connection logs)
                        if data.get("type") == "info":
                            logger.info(f"[Chart Worker] {data.get('msg')}")
                            continue

                        # Handle hotkey events
                        if data.get("type") == "hotkey":
                            key = data.get("key")
                            token = data.get("token")
                            logger.info(f"Received hotkey {key} from external chart for {token}")
                            # Schedule processing in main thread
                            self.root.after(0, lambda k=key, t=token: self._handle_external_hotkey(k, t))
                            
                    except json.JSONDecodeError:
                        # Log raw output for debugging
                        logger.debug(f"[Chart Worker Raw] {line.strip()}")
            except Exception as e:
                logger.error(f"Error reading stdout from {symbol}: {e}")

        threading.Thread(
            target=_read_worker_stdout,
            args=(proc, symbol),
            daemon=True,
            name=f"stdout-reader-{symbol}"
        ).start()

        self.chart_live_prices[symbol] = {}
        self._chart_stream_locks[symbol] = threading.Lock()
        # self._start_direct_mexc_stream(symbol, token) # Removed: worker now handles this
        if hasattr(self, 'status_label'):
            self.status_label.config(text=f"Launched PyQt chart for {symbol}")

        # Применяем флаг always-on-top к новому окну через небольшую задержку
        # (чтобы окно успело создаться)
        if self.charts_always_on_top:
            def apply_topmost_delayed():
                time.sleep(0.5)  # Ждем полсекунды, чтобы окно создалось
                self._apply_always_on_top_to_pyqt_charts(True)
            threading.Thread(target=apply_topmost_delayed, daemon=True).start()

        # Отправляем начальную видимость
        self._send_initial_visibility(symbol, visibility=initial_visibility)

        # ✅ ОПТИМИЗАЦИЯ: В режиме шардинга НЕ отправляем локальную историю.
        # Она не нужна, так как полная история придет с ноды (см. chart_worker.py)
        from config.settings import USE_MASTER_NODES
        is_sharding = USE_MASTER_NODES
        if hasattr(self, 'background_monitor') and hasattr(self.background_monitor, 'sharding_passive_mode'):
             if self.background_monitor.sharding_passive_mode:
                 is_sharding = True

        if not is_sharding:
            threading.Thread(
                target=self._send_history_and_prime_chart,
                args=(symbol,),
                daemon=True,
            ).start()
        else:
            logger.debug(f"Skipping local history sending for {symbol} (Sharding Active)")
            # ✅ ВАЖНО: Даже если историю не шлем, нужно пометить её как "отправленную", 
            # чтобы живые тики от ноды начали рисоваться сразу, а не копились в буфере.
            self.chart_processes[symbol]["history_sent"] = True
            # Уведомляем график что пора рисовать
            self.root.after(0, lambda t=symbol: self.notify_chart_update(t))

    def _send_initial_visibility(self, token_name: str, visibility=None) -> None:
        """Отправка начальных настроек видимости в чарт"""
        info = self.chart_processes.get(token_name)
        if not info:
            return
            
        writer = info.get("stdin")
        proc = info.get("proc")
        if not writer or not proc or proc.poll() is not None:
            return
            
        viz = visibility if visibility is not None else self.get_chart_visibility()
        payload = {
            "type": "visibility",
            "visibility": viz
        }
        try:
            writer.write(json.dumps(payload) + "\n")
            writer.flush()
        except Exception as e:
            logger.error(f"Failed to send initial visibility to {token_name}: {e}")

    def _send_history_and_prime_chart(self, token_name: str) -> None:
        try:
            self._send_chart_history(token_name)
        finally:
            try:
                self.root.after(0, lambda t=token_name: self.notify_chart_update(t))
            except Exception:
                pass

    def _start_direct_mexc_stream(self, token_name: str, token: dict) -> None:
        if not self.get_exchange_visibility().get('mexc', True):
            return

        try:
            base_symbol = token.get('mexc') or token.get('name') or token_name
        except Exception:
            base_symbol = token_name

        symbol = str(base_symbol).upper()
        if symbol.endswith('_USDT'):
            ws_symbol = symbol
        elif symbol.endswith('USDT'):
            ws_symbol = symbol[:-4] + '_USDT'
        else:
            ws_symbol = f"{symbol}_USDT"

        existing = self.chart_direct_streams.get(token_name)
        if existing and existing.symbol == ws_symbol:
            return
        if existing:
            existing.stop()

        stream = DirectMexcStream(
            token_name=token_name,
            symbol=ws_symbol,
            forward_callback=self.forward_chart_tick,
            logger=logger,
        )
        self.chart_direct_streams[token_name] = stream
        stream.start()

    def _stop_direct_mexc_stream(self, token_name: str) -> None:
        stream = self.chart_direct_streams.pop(token_name, None)
        if stream:
            stream.stop()

    def _ensure_warm_chart_process(self):
        """Spawns a spare chart worker in the background"""
        from config.settings import ENABLE_WARM_CHART_PROCESS
        
        if not ENABLE_WARM_CHART_PROCESS:
            return

        if self.warm_chart_process:
            # Check if alive
            if self.warm_chart_process["proc"].poll() is not None:
                self.warm_chart_process = None
            else:
                return # Already have one

        worker_path = self._cached_worker_path
        main_python = self._cached_python_exec
        
        if not worker_path: return

        try:
            cmd = [main_python, worker_path, "--warm", "--stdin"]
            if self.charts_always_on_top:
                cmd.append("--always-on-top")
            
            if not self.enable_label_stacking:
                cmd.append("--disable-stacking")
            
            if self.double_click_spreads:
                cmd.append("--double-click-spreads")
            
            logger.debug("Spawning WARM chart process...")
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            
            self.warm_chart_process = {
                "proc": proc,
                "stdin": proc.stdin,
                "path": worker_path
            }
            
            # Start reader for this warm process
            proc.stdout_reader_active = True
            def _read_warm_stdout(process):
                try:
                    for line in process.stdout:
                        if not line: break
                        try:
                            data = json.loads(line.strip())
                            if data.get("type") == "debug":
                                logger.debug(f"[Warm Debug] {data.get('msg')}")
                            elif data.get("type") == "hotkey":
                                key = data.get("key")
                                t = data.get("token")
                                self.root.after(0, lambda k=key, t=t: self._handle_external_hotkey(k, t))
                        except Exception: pass
                except Exception: pass
            
            threading.Thread(target=_read_warm_stdout, args=(proc,), daemon=True).start()
            
        except Exception as e:
            logger.error(f"Failed to spawn warm process: {e}")

    def restart_warm_chart_process(self):
        """Kills any existing warm process and spawns a new one with current settings"""
        if self.warm_chart_process:
            logger.info("Restarting WARM chart process due to settings change...")
            try:
                self.warm_chart_process["proc"].terminate()
                self.warm_chart_process["proc"].wait(timeout=1.0)
            except:
                try:
                    self.warm_chart_process["proc"].kill()
                except:
                    pass
            self.warm_chart_process = None
        
        self._ensure_warm_chart_process()

    def _send_chart_history(self, token_name: str) -> None:
        info = self.chart_processes.get(token_name)
        if not info:
            return
        if info.get("history_sent"):
            return

        writer = info.get("stdin")
        proc = info.get("proc")
        if writer is None or proc is None:
            return

        if proc.poll() is not None:
            return

        try:
            # ✅ Сигнализируем о начале передачи истории
            writer.write(json.dumps({"type": "history_start"}) + "\n")
            writer.flush()
        except Exception:
            pass

        history = None
        try:
            history = self.background_monitor.get_history(token_name)
        except Exception as exc:
            logger.error("Failed to get history for %s: %s", token_name, exc)
            return

        if not history:
            info["history_sent"] = True
            return

        try:
            times_deque = history.get('times')
        except AttributeError:
            times_deque = None

        if not times_deque:
            info["history_sent"] = True
            return

        times = list(times_deque)
        if not times:
            info["history_sent"] = True
            return

        limit = min(len(times), PYQT_CHART_MAX_POINTS)
        start_index = len(times) - limit

        last_prices: Optional[Dict[str, float]] = None

        lock = self._chart_stream_locks.setdefault(token_name, threading.Lock())
        pending_flush_failed = False

        rolling_prices: Dict[str, float] = {}

        with lock:
            history_has_dex = info.get("_history_contains_dex", False)
            for offset in range(limit):
                index = start_index + offset
                try:
                    ts_value = times[index]
                except IndexError:
                    break

                if proc.poll() is not None:
                    return

                try:
                    timestamp = float(ts_value)
                except (TypeError, ValueError):
                    continue

                # ✅ ЗАЩИТА: Пропускаем некорректные временные метки (до 2001 года)
                if timestamp < 1000000000:
                    continue

                prices: Dict[str, float] = {}
                # ✅ ВОССТАНОВЛЕНО: Отправляем историю для ВСЕХ бирж.
                # Живые обновления (тики) по-прежнему заблокированы для CEX в GUI,
                # но история необходима для отображения графика при открытии.
                for exchange in self._chart_exchange_order:
                    key = f"{exchange}_prices"
                    series = history.get(key)
                    if not series:
                        continue
                    try:
                        raw_value = series[index]
                    except (IndexError, TypeError):
                        try:
                            series_list = list(series)
                        except TypeError:
                            continue
                        if index >= len(series_list):
                            continue
                        raw_value = series_list[index]

                    if raw_value is None:
                        continue
                    try:
                        numeric = float(raw_value)
                    except (TypeError, ValueError):
                        continue
                    
                    # ✅ ЗАЩИТА: Пропускаем нулевые или некорректные цены из истории
                    if numeric <= 0 or not math.isfinite(numeric):
                        continue
                        
                    prices[exchange] = numeric

                if not prices and not rolling_prices:
                    continue

                # Заполняем пропуски предыдущими значениями (step-like история)
                if rolling_prices:
                    for exch, val in rolling_prices.items():
                        prices.setdefault(exch, val)

                if not prices:
                    continue

                if 'dex' in rolling_prices and 'dex' not in prices:
                    prices['dex'] = rolling_prices['dex']

                if not history_has_dex and 'dex' in prices:
                    history_has_dex = True

                last_prices = prices.copy()

                for exch, val in prices.items():
                    rolling_prices[exch] = val

                # ✅ НОВОЕ: Добавляем ликвидность DEX из истории
                dex_liq = None
                dex_liq_series = history.get('dex_liquidity')
                if dex_liq_series:
                    try:
                        raw_liq = dex_liq_series[index]
                        if raw_liq is not None:
                            dex_liq = float(raw_liq)
                    except (IndexError, TypeError, ValueError):
                        pass

                payload = {
                    "token": token_name,
                    "timestamp": timestamp,
                    "prices": prices,
                    "dex_liquidity": dex_liq
                }
                try:
                    writer.write(json.dumps(payload) + "\n")
                except Exception as exc:
                    logger.error("Failed to send history payload for %s: %s", token_name, exc)
                    return

            try:
                writer.flush()
            except Exception:
                pass

            if last_prices:
                self.chart_live_prices[token_name] = last_prices.copy()

            if history_has_dex:
                info["_history_contains_dex"] = True

            info["history_sent"] = True

            try:
                self._flush_pending_chart_payloads_locked(token_name, writer)
            except Exception:
                pending_flush_failed = True

            try:
                # ✅ Сигнализируем о завершении передачи истории
                writer.write(json.dumps({"type": "history_end"}) + "\n")
                writer.flush()
            except Exception:
                pass

        if pending_flush_failed:
            self._cleanup_chart_process(token_name, terminate=True)

    def _flush_pending_chart_payloads_locked(self, token_name: str, writer) -> None:
        info = self.chart_processes.get(token_name)
        if not info:
            return

        pending = info.get("pending_payloads")
        if not pending:
            return

        proc = info.get("proc")
        if proc is None or proc.poll() is not None or writer is None:
            info["pending_payloads"] = []
            return

        try:
            dex_in_history = info.get("_history_contains_dex", False)

            if not dex_in_history:
                try:
                    price_data = getattr(self.background_monitor, "price_data", {})
                    if isinstance(price_data, dict):
                        token_prices = price_data.get(token_name, {})
                        if isinstance(token_prices, dict):
                            dex_value = token_prices.get("dex")
                            if dex_value is not None:
                                numeric = float(dex_value)
                                if math.isfinite(numeric):
                                    last_ts = pending[-1]["timestamp"] if pending else time.time()
                                    payload = {
                                        "token": token_name,
                                        "timestamp": last_ts,
                                        "prices": {"dex": numeric},
                                    }
                                    pending.insert(0, payload)
                                    info["_history_contains_dex"] = True
                except Exception:
                    pass

            for payload in pending:
                writer.write(json.dumps(payload) + "\n")
                payload_prices = payload.get("prices")
                if payload_prices:
                    state = self.chart_live_prices.setdefault(token_name, {})
                    state.update(payload_prices)
            writer.flush()
        except Exception as exc:
            info["pending_payloads"] = []
            logger.error("Failed to flush pending snapshots for %s: %s", token_name, exc)
            raise
        else:
            info["pending_payloads"] = []

    def _cleanup_chart_process(self, token_name: str, terminate: bool = True) -> None:
        info = self.chart_processes.pop(token_name, None)
        if not info:
            return

        proc = info.get('proc')
        writer = info.get('stdin')

        try:
            if writer:
                writer.close()
        except Exception:
            pass

        if terminate and proc and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

        if hasattr(self, 'status_label'):
            self.status_label.config(text=f"Chart closed for {token_name}")
        self.chart_live_prices.pop(token_name, None)
        self._chart_stream_locks.pop(token_name, None)
        self._stop_direct_mexc_stream(token_name)

    def notify_chart_update(self, token_name: str) -> None:
        if not self.use_external_chart:
            return
        if token_name not in self.chart_processes:
            return
        if token_name in self.chart_direct_streams:
            return
        self._chart_update_queue.put(token_name)

    def _flush_chart_updates(self) -> None:
        delay = 8  # Default 125Hz
        try:
            # 1. PAUSE ON SCROLL
            if (time.perf_counter() - getattr(self, 'last_scroll_time', 0)) < 0.2:
                 delay = 50
                 return

            # 2. PAUSE ON DRAG/HOLD
            fg_window = ctypes.windll.user32.GetForegroundWindow()
            if fg_window:
                pid = ctypes.c_ulong()
                ctypes.windll.user32.GetWindowThreadProcessId(fg_window, ctypes.byref(pid))
                if pid.value == os.getpid():
                    if ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000:
                        delay = 50
                        return

            updated_tokens = set()
            while True:
                try:
                    token_name = self._chart_update_queue.get_nowait()
                    if token_name not in self.chart_direct_streams:
                        updated_tokens.add(token_name)
                except queue.Empty:
                    break
            
            if updated_tokens:
                # Send snapshots for all updated tokens without flushing
                for token_name in updated_tokens:
                    self._send_snapshot_to_chart(token_name, flush=False)
                
                # Flush all active chart processes once
                for token_name, info in self.chart_processes.items():
                    writer = info.get('stdin')
                    proc = info.get('proc')
                    if writer and proc and proc.poll() is None:
                        try:
                            writer.flush()
                        except Exception:
                            pass
        except Exception as exc:
            logger.error("Error in _flush_chart_updates: %s", exc)
        finally:
            self.root.after(delay, self._flush_chart_updates)


    def _send_snapshot_to_chart(self, token_name: str, flush: bool = True) -> None:
        if token_name in self.chart_direct_streams:
            return
        info = self.chart_processes.get(token_name)
        if not info:
            return
        proc = info.get('proc')
        if proc is None or proc.poll() is not None:
            self._cleanup_chart_process(token_name, terminate=False)
            return

        snapshot = self._build_chart_snapshot(token_name, only_dex=True)
        if not snapshot:
            if token_name in self.chart_processes:
                self.root.after(500, lambda t=token_name: self.notify_chart_update(t))
            return

        writer = info.get('stdin')
        if writer is None:
            self._cleanup_chart_process(token_name, terminate=True)
            return

        lock = self._chart_stream_locks.setdefault(token_name, threading.Lock())

        try:
            with lock:
                prices = snapshot.get("prices")
                if prices:
                    self.chart_live_prices[token_name] = prices.copy()
                if prices and 'dex' in prices:
                    info["_history_contains_dex"] = True
                if not info.get("history_sent"):
                    pending = info.setdefault("pending_payloads", [])
                    pending.append(snapshot)
                    return
                writer.write(json.dumps(snapshot) + "\n")
                if flush:
                    writer.flush()
        except Exception as exc:
            # [Errno 22] Invalid argument часто случается когда пайп закрыт или процесс завершен
            if isinstance(exc, OSError) and exc.errno == 22:
                logger.debug("Failed to send snapshot to chart %s: %s (expected during closure)", token_name, exc)
            else:
                logger.error("Failed to send snapshot to chart %s: %s", token_name, exc)
            self._cleanup_chart_process(token_name, terminate=True)

    def _build_chart_snapshot(self, token_name: str, only_dex: bool = False):
        price_data = self.background_monitor.price_data.get(token_name)

        prices: Dict[str, float] = {}
        dex_liquidity = None
        
        if isinstance(price_data, dict):
            # Извлекаем ликвидность
            dex_liquidity = price_data.get('dex_liquidity')
            
            for exchange in self._chart_exchange_order:
                if only_dex and exchange != 'dex':
                    continue
                value = price_data.get(exchange)
                if value is None:
                    continue
                try:
                    numeric = float(value)
                except (TypeError, ValueError):
                    continue
                if math.isnan(numeric):
                    continue
                prices[exchange] = numeric

        if not prices and not only_dex:
            cached_row = self._token_row_cache.get(token_name)
            if cached_row and isinstance(cached_row, dict):
                values = cached_row.get('values')
                if isinstance(values, (list, tuple)) and len(values) >= 10:
                    table_values = list(values)[2:2 + len(self._chart_exchange_order)]
                    for exchange, text_value in zip(self._chart_exchange_order, table_values):
                        if not text_value or text_value in {"", "N/A"}:
                            continue
                        try:
                            numeric = float(text_value)
                        except (TypeError, ValueError):
                            continue
                        prices[exchange] = numeric

        if not prices and dex_liquidity is None:
            return None

        return {
            "token": token_name,
            "timestamp": time.time(),
            "prices": prices,
            "dex_liquidity": dex_liquidity
        }


class DirectMexcStream:
    """Подключение к MEXC для конкретного токена, чтобы получать сделки без задержки."""

    def __init__(self, token_name: str, symbol: str, forward_callback, logger: logging.Logger):
        self.token_name = token_name
        self.symbol = symbol
        self.forward_callback = forward_callback
        self.logger = logger
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._ws: Optional[websocket.WebSocketApp] = None

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(
            target=self._run,
            name=f"mexc-direct-{self.token_name}",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        ws = self._ws
        if ws:
            try:
                ws.keep_running = False
                ws.close()
            except Exception:
                pass
        if self._thread and self._thread.is_alive():
            try:
                self._thread.join(timeout=1.5)
            except Exception:
                pass
        self._thread = None
        self._ws = None

    def _run(self) -> None:
        while self._running:
            try:
                def on_message(ws, message):
                    self._handle_message(message)

                def on_open(ws):
                    self._subscribe(ws)

                def on_error(ws, error):
                    if self.logger:
                        self.logger.debug("Direct MEXC error for %s: %s", self.token_name, error)

                def on_close(ws, close_status_code, close_msg):
                    if self.logger:
                        self.logger.debug("Direct MEXC closed for %s", self.token_name)

                self._ws = websocket.WebSocketApp(
                    "wss://contract.mexc.com/edge",
                    on_message=on_message,
                    on_error=on_error,
                    on_close=on_close,
                    on_open=on_open,
                )
                self._ws.run_forever(ping_interval=20, ping_timeout=10)
            except Exception as exc:
                if self.logger:
                    self.logger.error("Direct MEXC run error for %s: %s", self.token_name, exc)
            finally:
                self._ws = None
                if self._running:
                    time.sleep(2.0)

    def _subscribe(self, ws) -> None:
        try:
            subscribe_ticker = {
                "method": "sub.ticker",
                "param": {"symbol": self.symbol},
            }
            ws.send(json.dumps(subscribe_ticker))

            subscribe_deal = {
                "method": "sub.deal",
                "param": {"symbol": self.symbol},
            }
            ws.send(json.dumps(subscribe_deal))
            if self.logger:
                self.logger.debug("Direct MEXC subscribed for %s (%s)", self.token_name, self.symbol)
        except Exception as exc:
            if self.logger:
                self.logger.error("Direct MEXC subscribe failed for %s: %s", self.token_name, exc)

    def _handle_message(self, message: str) -> None:
        try:
            data = json.loads(message)
        except Exception:
            return

        channel = data.get("channel")
        payload = data.get("data")
        if channel == "push.ticker" and isinstance(payload, dict):
            price_str = payload.get("lastPrice") or payload.get("last")
            self._forward(price_str, 'mexc')
            
            fair_price_str = payload.get("fairPrice")
            if fair_price_str:
                self._forward(fair_price_str, 'mexc_fair')
                
        elif channel == "push.deal" and isinstance(payload, list) and payload:
            last_deal = payload[-1]
            price_str = last_deal.get("price") or last_deal.get("p")
            self._forward(price_str, 'mexc')

    def _forward(self, raw_price, exchange='mexc') -> None:
        if raw_price is None:
            return
        try:
            price = float(raw_price)
        except (TypeError, ValueError):
            return
        if price <= 0:
            return
        try:
            self.forward_callback(self.token_name, exchange, price, time.time())
        except Exception as exc:
            if self.logger:
                self.logger.debug("Direct MEXC forward error for %s: %s", self.token_name, exc)
