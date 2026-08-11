import sys
import os
import json
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QApplication, QDialog, QLabel,
    QPushButton, QSizeGrip, QGraphicsDropShadowEffect, QTabWidget,
    QScrollArea, QColorDialog, QCheckBox, QSpinBox, QMessageBox
)
from PyQt5.QtCore import pyqtSignal, Qt, QTimer, QPoint
from PyQt5.QtGui import QColor, QWindow

# Ensure root directory is in path for chart_worker imports
current_dir = os.path.dirname(os.path.abspath(__file__))
# current_dir is .../ui/workspace
# up 1: .../ui
# up 2: .../grinder_1.4.1.9 (Project Root)
root_dir = os.path.dirname(os.path.dirname(current_dir)) 
if root_dir not in sys.path:
    sys.path.append(root_dir)

try:
    from charts.chart_worker import ChartController
except ImportError:
    # Fallback: add charts dir to path manually
    charts_dir = os.path.join(root_dir, 'charts')
    if charts_dir not in sys.path:
        sys.path.insert(0, charts_dir)
    from chart_worker import ChartController

import config.settings as settings
from config.settings_manager import save_settings

# No longer patching history parameters, they are handled via settings dialog

from ui.workspace.components import CustomTitleBar, TokenSelectorDialog
import subprocess
import json
import threading
import queue
# QWindow imported via PyQt5.QtGui above
try:
    from monitors.dex_ws_manager import CHAIN_NAME_TO_ID
except ImportError:
    CHAIN_NAME_TO_ID = {}

# ---------------------------------------------------------------------------
# Default exchange color map (mirrors TokenChart.COLOR_MAP in chart_worker.py)
# ---------------------------------------------------------------------------
_DEFAULT_COLORS = {
    "mexc": "#00ff00",
    "mexc_fair": "#90ee90",
    "mexc_spot": "#00fa9a",
    "binance": "#ffd700",
    "binance_fair": "#ffff96",
    "binance_spot": "#ffa500",
    "bybit": "#0080ff",
    "bybit_fair": "#87cefa",
    "bybit_spot": "#00bfff",
    "okx": "#ffffff",
    "okx_fair": "#d3d3d3",
    "okx_spot": "#e6e6fa",
    "bitget": "#40e0d0",
    "bitget_fair": "#afeeee",
    "bitget_spot": "#20b2aa",
    "gate": "#ff7f50",
    "gate_fair": "#ffa07a",
    "gate_spot": "#ff6347",
    "bingx": "#ff00ff",
    "bingx_fair": "#ee82ee",
    "bingx_spot": "#9400d3",
    "aster": "#ffcc99",
    "aster_fair": "#ffe5cc",
    "aster_spot": "#cc9966",
    "kucoin": "#24ae8f",
    "kucoin_fair": "#48c8aa",
    "kucoin_spot": "#148c6e",
    "dex": "#ff0000",
    "background": "#000000",
}

_CHART_UI_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "config", "chart_ui.json"
)

def _get_full_chart_settings() -> dict:
    """Read the combined chart settings file."""
    data = {"display": {}, "colors": {}}
    try:
        if os.path.exists(_CHART_UI_PATH):
            with open(_CHART_UI_PATH, "r", encoding="utf-8") as f:
                content = json.load(f)
                if isinstance(content, dict):
                    data["display"] = content.get("display", {})
                    data["colors"] = content.get("colors", {})
    except Exception as e:
        print(f"[ChartSettings] load error: {e}")
    return data

def _save_full_chart_settings(data: dict) -> None:
    """Write the combined chart settings file."""
    try:
        # Create config directory if it doesn't exist
        os.makedirs(os.path.dirname(_CHART_UI_PATH), exist_ok=True)
        with open(_CHART_UI_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        print(f"[ChartSettings] save error: {e}")

def _load_colors(data: dict = None) -> dict:
    """Return merged dict: defaults overridden by config/chart_ui.json."""
    merged = dict(_DEFAULT_COLORS)
    if data is None:
        data = _get_full_chart_settings()
    if "colors" in data:
        merged.update(data["colors"])
    return merged

def _save_colors(colors: dict) -> None:
    """Write only non-default color overrides to config/chart_ui.json."""
    overrides = {k: v for k, v in colors.items() if v != _DEFAULT_COLORS.get(k)}
    data = _get_full_chart_settings()
    data["colors"] = overrides
    _save_full_chart_settings(data)

def _load_display_settings(data: dict = None) -> dict:
    """Return merged display settings from config/chart_ui.json."""
    if data is None:
        data = _get_full_chart_settings()
    disp = data.get("display", {})
    
    # Defaults
    res = {
        "show_names": disp.get("show_names", True),
        "label_stacking": disp.get("label_stacking", getattr(settings, 'PYQT_CHART_ENABLE_LABEL_STACKING', False))
    }
    return res

def _save_display_settings(settings: dict):
    data = _get_full_chart_settings()
    data["display"] = settings
    _save_full_chart_settings(data)


class ColorLabel(QLabel):
    clicked = pyqtSignal()

    def __init__(self, color_hex, parent=None):
        super().__init__(parent)
        self.setFixedSize(90, 20)
        self.setCursor(Qt.PointingHandCursor)
        self._color = color_hex
        self.update_color(color_hex)

    def update_color(self, hex_val):
        self._color = hex_val
        self.setStyleSheet(
            f"background-color: {hex_val};"
            f"border: 1px solid #444; border-radius: 3px;"
        )
        self.setToolTip(hex_val)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class ChartSettingsDialog(QDialog):
    """Chart settings: COLORS tab + future tabs."""

    def __init__(self, parent=None, on_visibility_changed=None):
        super().__init__(parent)
        self._on_visibility_changed = on_visibility_changed
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Dialog)
        self.setMinimumSize(460, 420)
        self.setStyleSheet("""
            QDialog { background-color: #050505; border: 1px solid #333; }
            QLabel, QCheckBox { color: #eee; font-size: 11px; font-weight: bold; letter-spacing: 1px; }
            QTabWidget::pane  { border: 1px solid #2a2a2a; background: #0a0a0a; top: -1px; }
            QTabBar::tab {
                background: #111; color: #777; padding: 7px 16px;
                border: 1px solid #2a2a2a; border-bottom: none;
                border-top-left-radius: 4px; border-top-right-radius: 4px;
                margin-right: 2px; font-size: 10px; font-weight: bold;
            }
            QTabBar::tab:selected { background: #0a0a0a; color: #00ff88; border-bottom: 2px solid #00ff88; }
            QScrollArea { border: none; background: transparent; }
            QPushButton { 
                background: #1a1a1a; border: 1px solid #333; color: #ccc; 
                font-size: 11px; padding: 4px 12px; border-radius: 3px; 
            }
            QPushButton:hover { background: #2a2a2a; border-color: #555; color: #fff; }
            QPushButton#close_btn { background: transparent; border: none; color: #666; font-size: 18px; padding: 0; }
            QPushButton#close_btn:hover { color: #cc0000; background: transparent; border: none; }
            QPushButton#reset_btn {
                background: transparent; border: 1px solid #333; color: #888;
                font-size: 10px; font-weight: bold; padding: 3px 8px;
                border-radius: 3px;
            }
            QPushButton#reset_btn:hover { border-color: #cc3333; color: #cc3333; }
            QLineEdit, QSpinBox { background: #111; color: #eee; border: 1px solid #333; padding: 2px; border-radius: 2px; }
        """)

        # Consolidate disk I/O: load all settings once
        full_settings_data = _get_full_chart_settings()
        self._colors = _load_colors(full_settings_data)
        self._display_settings = _load_display_settings(full_settings_data)
        self._swatch_btns: dict[str, ColorLabel] = {}
        self._exch_checkboxes: dict[str, QCheckBox] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(1, 1, 1, 1)
        root.setSpacing(0)

        # ---- title bar ----
        title_row = QHBoxLayout()
        title_row.setContentsMargins(12, 7, 6, 7)
        ttl = QLabel("CHART SETTINGS")
        title_row.addWidget(ttl)
        title_row.addStretch()
        btn_close = QPushButton("\u00d7")
        btn_close.setObjectName("close_btn")
        btn_close.setFixedSize(30, 24)
        btn_close.clicked.connect(self.accept)
        title_row.addWidget(btn_close)
        root.addLayout(title_row)

        div = QWidget(); div.setFixedHeight(1); div.setStyleSheet("background: #2a2a2a;")
        root.addWidget(div)

        # ---- tabs ----
        self.tabs = QTabWidget()
        self.tabs.currentChanged.connect(self._on_tab_changed)
        root.addWidget(self.tabs, 1)
        
        # Set flags before adding tabs since addTab triggers currentChanged synchronously
        self._display_built = False
        self._perf_built = False
        self._colors_built = False

        # Placeholders for tabs (lazy loaded)
        self.tab_display = QWidget(); self.tab_display.setStyleSheet("background: #0a0a0a;")
        self.tabs.addTab(self.tab_display, "DISPLAY")

        self.tab_perf = QWidget(); self.tab_perf.setStyleSheet("background: #0a0a0a;")
        self.tabs.addTab(self.tab_perf, "PERFORMANCE")
        
        self.tab_colors = QWidget(); self.tab_colors.setStyleSheet("background: #0a0a0a;")
        self.tabs.addTab(self.tab_colors, "COLORS")

        # ---- grip ----
        grip_row = QHBoxLayout()
        grip_row.setContentsMargins(0, 0, 4, 4)
        grip_row.addStretch()
        grip = QSizeGrip(self)
        grip.setStyleSheet("background: transparent;")
        grip_row.addWidget(grip)
        root.addLayout(grip_row)
        
        self._drag_pos = QPoint()

    def refresh_data(self, data=None):
        """Update settings from file/memory and refresh UI controls without full rebuild."""
        if data is None:
            data = _get_full_chart_settings()
        
        self._colors = _load_colors(data)
        self._display_settings = _load_display_settings(data)
        
        # Update display checkboxes
        if hasattr(self, 'chk_label_stacking'):
            self.chk_label_stacking.blockSignals(True)
            self.chk_label_stacking.setChecked(self._display_settings.get("label_stacking", False))
            self.chk_label_stacking.blockSignals(False)
            
        # Update exchange visibility checkboxes
        on_demand = list(getattr(settings, 'CHART_ON_DEMAND_EXCHANGES', []))
        for ex, chk in self._exch_checkboxes.items():
            chk.blockSignals(True)
            chk.setChecked(ex in on_demand)
            chk.blockSignals(False)
            
        # Update color swatches if the tab was already built
        if self._colors_built:
            for ex, color_val in self._colors.items():
                if ex in self._swatch_btns:
                    self._swatch_btns[ex].update_color(color_val)

    def _on_tab_changed(self, index):
        txt = self.tabs.tabText(index)
        if txt == "DISPLAY" and not self._display_built:
            self._build_display_tab()
            self._display_built = True
        elif txt == "PERFORMANCE" and not self._perf_built:
            self._build_performance_tab()
            self._perf_built = True
        elif txt == "COLORS" and not self._colors_built:
            self._build_colors_tab()
            self._colors_built = True

    # ------------------------------------------------------------------
    def _build_display_tab(self):
        tab = self.tab_display
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(15, 20, 15, 20)
        layout.setSpacing(12)

        self.chk_show_names = QCheckBox("Show Exchange Names")
        self.chk_show_names.setChecked(self._display_settings.get("show_names", True))
        self.chk_show_names.stateChanged.connect(self._on_display_settings_changed)
        layout.addWidget(self.chk_show_names)

        self.chk_label_stacking = QCheckBox("Separate overlapping labels")
        self.chk_label_stacking.setChecked(self._display_settings.get("label_stacking", False))
        self.chk_label_stacking.stateChanged.connect(self._on_display_settings_changed)
        layout.addWidget(self.chk_label_stacking)

        # ---- Visible exchanges section ----
        sep = QWidget(); sep.setFixedHeight(1)
        sep.setStyleSheet("background: #2a2a2a; margin-top: 4px; margin-bottom: 4px;")
        layout.addWidget(sep)

        hdr = QLabel("VISIBLE EXCHANGES")
        hdr.setStyleSheet("color: #00ff88; font-size: 9px; font-weight: bold; letter-spacing: 2px;")
        layout.addWidget(hdr)

        # All exchanges matching DEFAULT_EXCHANGE_VISIBILITY keys
        MAIN_EXCHANGES = [
            ("mexc",         "#00ff00"),
            ("mexc_fair",    "#90ee90"),
            ("mexc_spot",    "#00fa9a"),
            ("binance",      "#ffd700"),
            ("binance_fair", "#ffff96"),
            ("binance_spot", "#ffa500"),
            ("bybit",        "#0080ff"),
            ("bybit_fair",   "#87cefa"),
            ("bybit_spot",   "#00bfff"),
            ("okx",          "#ffffff"),
            ("okx_fair",     "#d3d3d3"),
            ("okx_spot",     "#e6e6fa"),
            ("gate",         "#ff7f50"),
            ("gate_fair",    "#ffa07a"),
            ("gate_spot",    "#ff6347"),
            ("bitget",       "#40e0d0"),
            ("bitget_fair",  "#afeeee"),
            ("bitget_spot",  "#20b2aa"),
            ("bingx",        "#ff00ff"),
            ("bingx_fair",   "#ee82ee"),
            ("bingx_spot",   "#9400d3"),
            ("aster",        "#ffcc99"),
            ("aster_fair",   "#ffe5cc"),
            ("aster_spot",   "#cc9966"),
            ("kucoin",       "#24ae8f"),
            ("kucoin_fair",  "#48c8aa"),
            ("kucoin_spot",  "#148c6e"),
            ("dex",          "#ff0000"),
        ]

        on_demand = list(getattr(settings, 'CHART_ON_DEMAND_EXCHANGES', []))
        self._exch_checkboxes = {}

        # Optimized style template to reduce CSS parsing overhead
        CHECKBOX_STYLE = (
            "QCheckBox { font-size: 11px; font-weight: bold; margin-bottom: 2px; }"
            " QCheckBox::indicator { width: 14px; height: 14px; }"
        )

        for ex, color in MAIN_EXCHANGES:
            chk = QCheckBox(ex.upper())
            chk.setChecked(ex in on_demand)
            # Use direct color setting + optimized common style
            chk.setStyleSheet(f"{CHECKBOX_STYLE} QCheckBox {{ color: {color}; }}")
            chk.stateChanged.connect(self._on_exchange_vis_changed)
            layout.addWidget(chk)
            self._exch_checkboxes[ex] = chk

        layout.addStretch()

    def _on_display_settings_changed(self):
        self._display_settings["show_names"] = self.chk_show_names.isChecked()
        self._display_settings["label_stacking"] = self.chk_label_stacking.isChecked()
        _save_display_settings(self._display_settings)
        # Notify the running chart immediately
        if callable(self._on_visibility_changed):
            self._on_visibility_changed()

    def _on_exchange_vis_changed(self):
        """Save updated CHART_ON_DEMAND_EXCHANGES and notify the running chart."""
        new_list = [ex for ex, chk in self._exch_checkboxes.items() if chk.isChecked()]
        if save_settings({'CHART_ON_DEMAND_EXCHANGES': new_list}):
            settings.CHART_ON_DEMAND_EXCHANGES = new_list
        if callable(self._on_visibility_changed):
            self._on_visibility_changed()

    def _build_performance_tab(self):
        tab = self.tab_perf
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(15, 20, 15, 20)
        layout.setSpacing(15)
        
        # FPS
        fps_row = QHBoxLayout()
        fps_lbl = QLabel("Кадров в секунду (FPS):")
        self.spin_fps = QSpinBox()
        self.spin_fps.setRange(10, 144)
        self.spin_fps.setValue(getattr(settings, 'PYQT_CHART_FPS', 30))
        self.spin_fps.setFixedWidth(80)
        self.spin_fps.valueChanged.connect(self._save_performance_settings)
        fps_row.addWidget(fps_lbl)
        fps_row.addStretch()
        fps_row.addWidget(self.spin_fps)
        layout.addLayout(fps_row)
        
        # History Window (Visual)
        win_row = QHBoxLayout()
        win_lbl = QLabel("Окно отображения графика (сек):")
        self.spin_window = QSpinBox()
        self.spin_window.setRange(10, 600)
        self.spin_window.setValue(getattr(settings, 'PYQT_CHART_WINDOW_SECONDS', 60))
        self.spin_window.setFixedWidth(80)
        self.spin_window.valueChanged.connect(self._save_performance_settings)
        win_row.addWidget(win_lbl)
        win_row.addStretch()
        win_row.addWidget(self.spin_window)
        layout.addLayout(win_row)
        
        # History Fetch
        fetch_row = QHBoxLayout()
        fetch_lbl = QLabel("Длительность загрузки истории (сек):")
        self.spin_fetch = QSpinBox()
        self.spin_fetch.setRange(10, 86400)
        self.spin_fetch.setSingleStep(100)
        self.spin_fetch.setValue(getattr(settings, 'HISTORY_FETCH_SECONDS', 3600))
        self.spin_fetch.setFixedWidth(80)
        self.spin_fetch.valueChanged.connect(self._save_performance_settings)
        fetch_row.addWidget(fetch_lbl)
        fetch_row.addStretch()
        fetch_row.addWidget(self.spin_fetch)
        layout.addLayout(fetch_row)
        
        # History Lazy Fetch
        lazy_row = QHBoxLayout()
        lazy_lbl = QLabel("Длительность подгрузки кусками (сек):")
        self.spin_lazy = QSpinBox()
        self.spin_lazy.setRange(10, 86400)
        self.spin_lazy.setSingleStep(100)
        self.spin_lazy.setValue(getattr(settings, 'HISTORY_LAZY_FETCH_SECONDS', 3600))
        self.spin_lazy.setFixedWidth(80)
        self.spin_lazy.valueChanged.connect(self._save_performance_settings)
        lazy_row.addWidget(lazy_lbl)
        lazy_row.addStretch()
        lazy_row.addWidget(self.spin_lazy)
        layout.addLayout(lazy_row)
        
        # Max Points
        pts_row = QHBoxLayout()
        pts_lbl = QLabel("Макс. точек на графике:")
        self.spin_points = QSpinBox()
        self.spin_points.setRange(1000, 100000)
        self.spin_points.setSingleStep(1000)
        self.spin_points.setValue(getattr(settings, 'PYQT_CHART_MAX_POINTS', 10000))
        self.spin_points.setFixedWidth(80)
        self.spin_points.valueChanged.connect(self._save_performance_settings)
        pts_row.addWidget(pts_lbl)
        pts_row.addStretch()
        pts_row.addWidget(self.spin_points)
        layout.addLayout(pts_row)
        
        layout.addStretch()

    def _save_performance_settings(self):
        new_settings = {
            'PYQT_CHART_FPS': self.spin_fps.value(),
            'PYQT_CHART_WINDOW_SECONDS': self.spin_window.value(),
            'PYQT_CHART_MAX_POINTS': self.spin_points.value(),
            'HISTORY_FETCH_SECONDS': self.spin_fetch.value(),
            'HISTORY_LAZY_FETCH_SECONDS': self.spin_lazy.value()
        }
        
        if save_settings(new_settings):
            # Also update the runtime imported module so next chart picks it up without app restart
            settings.PYQT_CHART_FPS = new_settings['PYQT_CHART_FPS']
            settings.PYQT_CHART_WINDOW_SECONDS = new_settings['PYQT_CHART_WINDOW_SECONDS']
            settings.PYQT_CHART_MAX_POINTS = new_settings['PYQT_CHART_MAX_POINTS']
            settings.HISTORY_FETCH_SECONDS = new_settings['HISTORY_FETCH_SECONDS']
            settings.HISTORY_LAZY_FETCH_SECONDS = new_settings['HISTORY_LAZY_FETCH_SECONDS']
        else:
            print("Failed to auto-save performance settings")

    def _build_colors_tab(self):
        tab = self.tab_colors
        outer = QVBoxLayout(tab)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(4)

        # scroll area for the list
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollBar:vertical { background:#111; width:8px; border-radius:4px; } QScrollBar::handle:vertical { background:#333; border-radius:4px; }")
        inner = QWidget()
        inner.setStyleSheet("background: transparent;")
        grid = QVBoxLayout(inner)
        grid.setContentsMargins(4, 4, 4, 4)
        grid.setSpacing(2)

        for exchange, default_hex in _DEFAULT_COLORS.items():
            current_hex = self._colors.get(exchange, default_hex)
            row = QHBoxLayout()
            row.setSpacing(10)

            label_text = exchange.upper() if exchange != "background" else "background color"
            lbl = QLabel(label_text)
            lbl.setFixedWidth(140)
            lbl.setStyleSheet(f"color: {default_hex}; font-size: 10px; font-weight: bold; margin: 0;")
            row.addWidget(lbl)

            swatch = ColorLabel(current_hex)
            swatch.clicked.connect(lambda ex=exchange: self._pick_color(ex))
            self._swatch_btns[exchange] = swatch
            row.addWidget(swatch)

            reset = QPushButton("reset")
            reset.setObjectName("reset_btn")
            reset.setFixedSize(46, 20)
            reset.setCursor(Qt.PointingHandCursor)
            reset.clicked.connect(lambda checked, ex=exchange: self._reset_color(ex))
            row.addWidget(reset)

            row.addStretch()
            grid.addLayout(row)

        grid.addStretch()
        scroll.setWidget(inner)
        outer.addWidget(scroll)

    def _pick_color(self, exchange: str):
        current_hex = self._colors.get(exchange, _DEFAULT_COLORS.get(exchange, "#ffffff"))
        color = QColorDialog.getColor(QColor(current_hex), self, f"Select Color for {exchange.upper()}")
        if color.isValid():
            new_hex = color.name()
            self._colors[exchange] = new_hex
            if exchange == "background" and hasattr(self, "btn_bg"):
                self.btn_bg.update_color(new_hex)
            elif exchange in self._swatch_btns:
                self._swatch_btns[exchange].update_color(new_hex)
            _save_colors(self._colors)

    def _reset_color(self, exchange: str):
        if exchange in _DEFAULT_COLORS:
            new_hex = _DEFAULT_COLORS[exchange]
            self._colors[exchange] = new_hex
            if exchange == "background" and hasattr(self, "btn_bg"):
                self.btn_bg.update_color(new_hex)
            elif exchange in self._swatch_btns:
                self._swatch_btns[exchange].update_color(new_hex)
            _save_colors(self._colors)

    # ------------------------------------------------------------------
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_pos = event.globalPos() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event):
        if event.buttons() == Qt.LeftButton and not self._drag_pos.isNull():
            self.move(event.globalPos() - self._drag_pos)


class ChartWidget(QWidget):
    close_requested = pyqtSignal()
    detach_requested = pyqtSignal(object, QPoint) # Emits self, press_pos
    symbol_changed = pyqtSignal(object, str)
    link_group_changed = pyqtSignal(object, str)

    def __init__(self, parent=None, symbol="BTC_USDT", connection_manager=None):
        super().__init__(parent)
        self.symbol = ""
        self.link_group = "---"
        self._is_visible = False
        
        self._settings_dlg = None  # Dialog cache
        
        self.token_details = {} # Cache for address/chain info
        self._connection_manager = connection_manager  # shared market data manager
        if connection_manager:
            # Re-run subscribe when an exchange connects (fixes race: chart starts before auto-connect)
            connection_manager.status_changed.connect(self._on_exchange_connected)
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet("background-color: #050505;")
        
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(4, 2, 4, 4)
        self.layout.setSpacing(0)
        
        # Pre-warm settings dialog in background to make first open instantaneous
        QTimer.singleShot(1000, self._prewarm_settings)
        
        # 1. Custom Title Bar (Reusable component)
        self.title_bar = CustomTitleBar(self)
        self.title_bar.detach_requested.connect(lambda pos: self.detach_requested.emit(self, pos))
        self.title_bar.btn_close.clicked.disconnect() # Re-connect to our signal
        self.title_bar.btn_close.clicked.connect(self.close_requested.emit)
        self.title_bar.btn_link.group_changed.connect(self.on_link_group_changed)
        self.layout.addWidget(self.title_bar)
        
        # 2. External Chart Process Management
        self.process = None
        self.container = None
        self.external_window = None
        
        # Start initial token
        self.set_symbol(symbol)
        
        # Load tokens for selector
        self.available_tokens = self.load_tokens()
        
        # Enable keyboard focus on the widget itself as fallback
        self.setFocusPolicy(Qt.StrongFocus)
        
        # Ctrl+V paste ticker shortcut - works even when embedded window has focus
        # because QShortcut is registered at the window level
        from PyQt5.QtWidgets import QShortcut
        from PyQt5.QtGui import QKeySequence
        self._paste_shortcut = QShortcut(QKeySequence("Ctrl+V"), self)
        self._paste_shortcut.setContext(Qt.WidgetWithChildrenShortcut)
        self._paste_shortcut.activated.connect(self._on_paste_ticker)
        
        self._copy_shortcut = QShortcut(QKeySequence("Ctrl+C"), self)
        self._copy_shortcut.setContext(Qt.WidgetWithChildrenShortcut)
        self._copy_shortcut.activated.connect(self._on_copy_ticker)

    def _on_paste_ticker(self):
        """Handle Ctrl+V: paste ticker from clipboard."""
        from PyQt5.QtWidgets import QApplication
        raw_ticker = QApplication.clipboard().text().strip()
        if not raw_ticker:
            return
        parsed_ticker = raw_ticker.upper()
        if ":" in parsed_ticker:
            parsed_ticker = parsed_ticker.split(":")[1]
        parsed_ticker = parsed_ticker.replace(".P", "").replace("-SWAP", "").replace("_", "")
        if parsed_ticker.endswith("USDT"):
            parsed_ticker = parsed_ticker[:-4]
        if parsed_ticker:
            self.on_user_symbol_selected(f"{parsed_ticker}_USDT")

    def _on_copy_ticker(self):
        """Handle Ctrl+C: copy current ticker to clipboard."""
        from PyQt5.QtWidgets import QApplication
        ticker = self.symbol.replace("_", "")
        QApplication.clipboard().setText(ticker)

    def keyPressEvent(self, event):
        """Fallback handler if QShortcut misses the event."""
        from PyQt5.QtWidgets import QApplication
        if event.modifiers() == Qt.ControlModifier and event.key() == Qt.Key_V:
            self._on_paste_ticker()
            return
        if event.modifiers() == Qt.ControlModifier and event.key() == Qt.Key_C:
            self._on_copy_ticker()
            return
        super().keyPressEvent(event)

    def load_tokens(self):
        try:
            # Try to load from all_futures_new_format.json details if available
            path = os.path.join(root_dir, "config", "all_futures_new_format.json")
            if not os.path.exists(path):
                path = os.path.join(root_dir, "all_futures_new_format.json")  # legacy fallback
            if os.path.exists(path):
                with open(path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    
                    tokens = []
                    # Check for "tokens" list wrapper
                    if "tokens" in data and isinstance(data["tokens"], list):
                        for item in data["tokens"]:
                            # Filter for valid futures (e.g. check "mexc" field)
                            name = item.get("name")
                            mexc_id = item.get("mexc")
                            
                            if name:
                                # Check if ANY supported exchange has this token
                                supported_exchanges = ["mexc", "binance", "bybit", "okx", "bitget", "gate"]
                                found = False
                                for ex in supported_exchanges:
                                    if item.get(ex) and item.get(ex) != "None":
                                        found = True
                                        break
                                
                                if found:
                                    # Use underscore format for consistency: BTC_USDT
                                    full_symbol = f"{name}_USDT"
                                    tokens.append(full_symbol)
                                    # Cache details for DEX lookup
                                    self.token_details[name] = item
                                    self.token_details[full_symbol] = item
                                
                    if tokens:
                        return sorted(tokens)
        except Exception as e:
            print(f"ChartWidget: Error loading tokens: {e}")
            pass
        return ["BTC_USDT", "ETH_USDT", "SOL_USDT", "XRP_USDT"] # Fallback

    def keyPressEvent(self, event):
        # Check for 'Q' (native 81) or Qt.Key_Q to support all layouts (like Russian Й)
        if event.key() == Qt.Key_Q or event.nativeVirtualKey() == 81:
            self.show_token_selector()
        else:
            super().keyPressEvent(event)
            
    def show_token_selector(self):
        dlg = TokenSelectorDialog(self.available_tokens, self.symbol, self)
        dlg.symbol_selected.connect(self.on_user_symbol_selected)
        dlg.exec_()
        
    def on_user_symbol_selected(self, symbol):
        self.set_symbol(symbol)
        self.symbol_changed.emit(self, symbol)
        
    def on_link_group_changed(self, group):
        self.link_group = group
        self.link_group_changed.emit(self, group)

    def stop(self):
        """Stops the chart process and cleaning up timers."""
        if hasattr(self, '_poll_timer') and self._poll_timer.isActive():
            self._poll_timer.stop()
        if hasattr(self, '_msg_timer') and self._msg_timer.isActive():
            self._msg_timer.stop()

        # Release all market stream subscriptions before killing process
        if self._connection_manager and self.process:
            try:
                self._connection_manager.unsubscribe_market_all(self.process)
            except Exception:
                pass

        if self.process:
            # First, stop the timer to prevent access to dead process
            if hasattr(self, '_poll_timer'):
                self._poll_timer.stop()

            # Detach the container from layout to avoid C++ side-effects during close
            if self.container:
                try:
                    self.layout.removeWidget(self.container)
                    self.container.setParent(None)
                    self.container.deleteLater()
                    self.container = None
                except Exception as e:
                    print(f"[ChartWidget] container cleanup error: {e}")

            # Kill process without waiting in the UI thread
            p = self.process
            self.process = None
            
            def kill_task():
                try:
                    p.terminate()
                    import time
                    time.sleep(0.5)
                    if p.poll() is None:
                        p.kill()
                except Exception as e:
                    print(f"[ChartWidget] kill_task error: {e}")
            
            threading.Thread(target=kill_task, daemon=True).start()

    def set_symbol(self, symbol):
        if symbol == self.symbol and self.process: return
        
        # print(f"ChartWidget: Switching to {symbol} (Subprocess Mode)")
        self.symbol = symbol
        
        # 1. Kill existing process
        self.stop()
        
        # 2. Cleanup container
        if self.container:
            self.layout.removeWidget(self.container)
            self.container.deleteLater()
            self.container = None
            
        # Look up DEX details
        dex_address = None
        dex_chain = None
        base_name = symbol.split('_')[0] if '_' in symbol else symbol
        details = self.token_details.get(symbol) or self.token_details.get(base_name)
        
        if details:
            dex_address = details.get('address')
            chain_hint = details.get('chain') or details.get('chain_hint')
            if chain_hint:
                dex_chain = CHAIN_NAME_TO_ID.get(str(chain_hint).lower(), str(chain_hint))
            
        # 3. Launch chart_worker.py as a separate process
        # Using sys.executable to ensure same environment
        worker_path = os.path.join(root_dir, "charts", "chart_worker.py")
        if not os.path.exists(worker_path):  # legacy fallback
            worker_path = os.path.join(root_dir, "chart_worker.py")
        
        cmd = [
            sys.executable, 
            worker_path, 
            base_name,
            "--stdin",
            "--fps", str(getattr(settings, "PYQT_CHART_FPS", 30)),
            "--window", str(getattr(settings, "PYQT_CHART_WINDOW_SECONDS", 3600)),
            "--embedded"
        ]
        
        if dex_address and dex_chain and dex_address != "FUTURES":
            cmd.extend(["--dex-address", str(dex_address), "--dex-chain", str(dex_chain)])
            
        # print(f"ChartWidget: Spawning: {' '.join(cmd)}")
        
        # Start process with captured stdout to get window_id
        try:
            self.process = subprocess.Popen(
                cmd, 
                stdin=subprocess.PIPE, # Need stdin to send visibility events
                stdout=subprocess.PIPE, 
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1, # Line buffered
                cwd=root_dir,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
            )
            
            # Use a thread-safe queue for stdout reading (Windows fix)
            self._stdout_queue = queue.Queue()
            self._reader_thread = threading.Thread(target=self._read_stdout, daemon=True)
            self._reader_thread.start()
            
            # Start a timer to poll for the window_id
            self._poll_timer = QTimer(self)
            self._poll_timer.timeout.connect(self._check_process_output)
            self._poll_timer.start(50)
            self._poll_attempts = 0
            
            # Send initial visibility state
            QTimer.singleShot(1000, self._send_visibility_state)
            
            # Subscribe this process to market data from connected exchanges
            self._subscribe_market_streams(base_name)
            
        except Exception as e:
            print(f"ChartWidget Error: Failed to start process: {e}")

    def _on_exchange_connected(self, exchange: str, is_connected: bool):
        """Called when an exchange connects. Subscribe the current chart process to it."""
        if not is_connected or not self.process or not self._connection_manager:
            return
        token = self.symbol.split('_')[0] if '_' in self.symbol else self.symbol
        self._connection_manager.subscribe_market(exchange, token, self.process)

    def _subscribe_market_streams(self, token: str):
        """Subscribe process to market data for token on all connected exchanges."""
        if not self._connection_manager or not self.process:
            return
        cm = self._connection_manager
        # Subscribe to all exchange variants that ConnectionManager knows about
        for exchange in ['MEXC', 'MEXC_SPOT', 'BINANCE', 'BINANCE_SPOT',
                          'BYBIT', 'BYBIT_SPOT', 'OKX', 'OKX_SPOT',
                          'GATE', 'GATE_SPOT', 'BITGET', 'BITGET_SPOT',
                          'BINGX', 'BINGX_SPOT', 'ASTER', 'ASTER_SPOT',
                          'KUCOIN', 'KUCOIN_SPOT']:
            cm.subscribe_market(exchange, token, self.process)


    def _send_visibility_state(self):
        """Sends the current visibility state to the worker process via stdin.
        
        Replicates chart_gui.py behavior: all exchanges default to False,
        only exchanges listed in CHART_ON_DEMAND_EXCHANGES are set to True.
        """
        if not self.process or not self.process.stdin: return
        is_visible = self.isVisible() and not self.isHidden()
        try:
            # Build per-exchange visibility exactly like chart_gui.get_chart_visibility()
            # All known exchanges start as False (hidden)
            all_exchanges = [
                'mexc', 'mexc_spot', 'mexc_fair',
                'binance', 'binance_spot', 'binance_fair',
                'bybit', 'bybit_spot', 'bybit_fair',
                'okx', 'okx_fair', 'okx_spot',
                'gate', 'gate_spot', 'gate_fair',
                'bitget', 'bitget_spot', 'bitget_fair',
                'bingx', 'bingx_spot', 'bingx_fair',
                'aster', 'aster_fair', 'aster_spot',
                'kucoin', 'kucoin_fair', 'kucoin_spot',
                'dex',
            ]
            viz = {ex: False for ex in all_exchanges}
            # Enable only on-demand exchanges
            on_demand = getattr(settings, 'CHART_ON_DEMAND_EXCHANGES', [])
            for ex in on_demand:
                viz[ex] = True
            viz["is_visible"] = is_visible
            
            # Include display settings for instant toggle without disk I/O
            disp = _load_display_settings()
            viz["label_stacking"] = disp.get("label_stacking", True)
            viz["show_names"] = disp.get("show_names", True)

            cmd = json.dumps({"type": "visibility", "visibility": viz}) + "\n"
            self.process.stdin.write(cmd)
            self.process.stdin.flush()
            # print(f"ChartWidget: Sent visibility (on_demand={on_demand}) to process")
        except Exception as e:
            print(f"ChartWidget Error: Failed to send visibility state: {e}")

    def showEvent(self, event):
        super().showEvent(event)
        self._send_visibility_state()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._send_visibility_state()

    def _read_stdout(self):
        """Thread worker to read stdout lines and put them in a queue."""
        if not self.process or not self.process.stdout: return
        try:
            for line in iter(self.process.stdout.readline, ''):
                if not line: break
                self._stdout_queue.put(line)
        except:
            pass # Process likely stopped

    def _check_process_output(self):
        """Polls the thread-safe queue for the window_id JSON."""
        # ✅ FIX: Check if widget is still valid
        try:
            if not self.process:
                self._poll_timer.stop()
                return
        except RuntimeError: # C++ object already deleted
            return
            
        self._poll_attempts += 1
        if self._poll_attempts > 200: # 10 seconds timeout
            print("ChartWidget: Timeout waiting for window_id")
            self._poll_timer.stop()
            return
            
        # Read all available lines from queue
        while not self._stdout_queue.empty():
            line = self._stdout_queue.get_nowait()
            try:
                # Check for window_id message
                if '"type": "window_id"' in line:
                    data = json.loads(line)
                    win_id = data.get("value")
                    if win_id:
                        self._embed_window(win_id)
                        self._poll_timer.stop()
                        return
                    
                # Check for change_symbol message (e.g. from Ctrl+V)
                elif '"type": "change_symbol"' in line:
                    data = json.loads(line)
                    new_symbol = data.get("value")
                    if new_symbol:
                        self.on_user_symbol_selected(new_symbol)
            except Exception as e:
                print(f"[ChartWidget] stdout parse error: {e}")


    def _embed_window(self, win_id):
        """Captures the external window and embeds it into this widget."""
        # print(f"ChartWidget: Embedding window 0x{win_id:X}")
        try:
            self.external_window = QWindow.fromWinId(win_id)
            # Important: container must have a parent to stay embedded correctly
            self.container = QWidget.createWindowContainer(self.external_window, self)
            self.layout.addWidget(self.container)
            
            # Request focus for the container to pass shortcut keys
            self.container.setFocus()
            
            # After embed, keep draining stdout so we can handle
            # messages like change_symbol (sent by chart_worker on Ctrl+V)
            self._msg_timer = QTimer(self)
            self._msg_timer.timeout.connect(self._drain_stdout_queue)
            self._msg_timer.start(200)  # check every 200ms
            
        except Exception as e:
            print(f"ChartWidget Error: Failed to embed window: {e}")

    def _drain_stdout_queue(self):
        """Reads pending stdout lines from the subprocess and handles messages."""
        try:
            if not self.process:
                self._msg_timer.stop()
                return
        except RuntimeError:
            return

        while not self._stdout_queue.empty():
            line = self._stdout_queue.get_nowait()
            try:
                if '"type": "change_symbol"' in line:
                    data = json.loads(line)
                    new_symbol = data.get("value")
                    if new_symbol:
                        self.on_user_symbol_selected(new_symbol)
            except Exception as e:
                print(f"[ChartWidget] msg parse error: {e}")


    def open_settings(self):
        """Called by CustomTitleBar SETTINGS button. Dialog is cached for performance."""
        if self._settings_dlg is None:
            self._settings_dlg = ChartSettingsDialog(self, on_visibility_changed=self._send_visibility_state)
        
        # Fast refresh of data before showing
        self._settings_dlg.refresh_data()
        self._settings_dlg.exec_()

    def get_state(self):
        return {'symbol': self.symbol, 'link_group': self.link_group}

    def apply_state(self, state):
        if 'symbol' in state:
            self.set_symbol(state['symbol'])
        if 'link_group' in state and state['link_group'] != '---':
            self.link_group = state['link_group']
            self.title_bar.btn_link.set_group(self.link_group)
            
    def _prewarm_settings(self):
        """Build the settings dialog in the background."""
        if self._settings_dlg is None:
            try:
                dlg = ChartSettingsDialog(self, on_visibility_changed=self._send_visibility_state)
                # Force building the first tab in the background
                dlg._on_tab_changed(0)
                self._settings_dlg = dlg
            except:
                pass

    def __del__(self):
        # We don't call stop() here because C++ object might be gone
        # Instead we rely on stop() being called explicitly or the process being killed by OS
        pass
        
    def closeEvent(self, event):
        self.stop()
        super().closeEvent(event)
