"""Standalone PyQtGraph-based chart renderer.

The worker expects a stream of JSON messages (newline separated) on stdin by default.
Each message should have the form:

    {
        "token": "BTC",
        "timestamp": 1730900000.123,   # seconds since epoch
        "prices": {
            "mexc": 0.12345,
            "binance": 0.12340,
            ...
        }
    }

Messages can cover multiple tokens; the worker filters by the token requested via
command-line flag. Use the --demo switch to run a synthetic feed without external input.

This process is designed to be spawned from the main Tk GUI via subprocess or
`multiprocessing.Process`. Communication can be swapped to another transport by
replacing `StdInJsonStream` with an implementation that pulls from a socket or
`multiprocessing.Pipe`.
"""

from __future__ import annotations

# --- sys.path fix: ensure project root is findable when run as subprocess ---
import os as _os
import sys as _sys
_this_dir = _os.path.dirname(_os.path.abspath(__file__))
_project_root = _os.path.dirname(_this_dir)
if _project_root not in _sys.path:
    _sys.path.insert(0, _project_root)
# --------------------------------------------------------------------------

import argparse
import json
import math
import os
import queue
import random
import sys
import threading
import time
import bisect
try:
    import websocket
except ImportError:
    websocket = None
from collections import deque
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, Optional, List
from datetime import datetime
import numpy as np
import requests
import aiohttp
import asyncio
from concurrent.futures import ThreadPoolExecutor

# Import PyQtGraph settings
try:
    import config.settings as settings
    from utils.helpers import apply_external_settings
    if settings:
        apply_external_settings(settings.__dict__)
        
    from config.settings import (
        PYQT_CHART_WINDOW_WIDTH,
        PYQT_CHART_WINDOW_HEIGHT,
        PYQT_CHART_FPS,
        PYQT_CHART_WINDOW_SECONDS,
        PYQT_CHART_MAX_POINTS,
        PYQT_CHART_WINDOW_SECONDS,
        PYQT_CHART_MAX_POINTS,
        PYQT_CHART_ENABLE_CROSSHAIR,
        PYQT_CHART_SPREAD_FONT_SIZE,
        PYQT_CHART_PRICE_FONT_SIZE,
        QUICK_TRADE_HOTKEY,
        POSITION_MONITOR_HOTKEY
    )
except ImportError:
    settings = None
    # Fallback values if config not available
    PYQT_CHART_WINDOW_WIDTH = 1200
    PYQT_CHART_WINDOW_HEIGHT = 700
    PYQT_CHART_FPS = 60
    PYQT_CHART_WINDOW_SECONDS = 600.0
    PYQT_CHART_MAX_POINTS = 6000
    PYQT_CHART_ENABLE_CROSSHAIR = True
    PYQT_CHART_SPREAD_FONT_SIZE = 11
    PYQT_CHART_PRICE_FONT_SIZE = 10
    QUICK_TRADE_HOTKEY = 'T'

# Windows Scan Codes (Set 1) for A-Z
SCAN_CODE_MAP = {
    'A': 30, 'B': 48, 'C': 46, 'D': 32, 'E': 18, 'F': 33, 'G': 34, 'H': 35, 'I': 23,
    'J': 36, 'K': 37, 'L': 38, 'M': 50, 'N': 49, 'O': 24, 'P': 25, 'Q': 16, 'R': 19,
    'S': 31, 'T': 20, 'U': 22, 'V': 47, 'W': 17, 'X': 45, 'Y': 21, 'Z': 44
}


def _try_import_qt():
    try:
        from PyQt5 import QtCore, QtGui, QtWidgets  # type: ignore
    except ModuleNotFoundError as exc_pyqt5:
        try:
            from PySide6 import QtCore, QtWidgets, QtGui  # type: ignore
        except ModuleNotFoundError as exc_pyside6:  # pragma: no cover - env specific
            raise RuntimeError(
                "Neither PyQt5 nor PySide6 is installed. Install one of them to use chart_worker."
            ) from exc_pyside6
    return QtCore, QtGui, QtWidgets


def _try_import_pyqtgraph():
    try:
        import pyqtgraph as pg  # type: ignore
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            "pyqtgraph is not installed. Run 'pip install pyqtgraph' before using chart_worker."
        ) from exc
    return pg


QtCore, QtGui, QtWidgets = _try_import_qt()
pg = _try_import_pyqtgraph()
pg.setConfigOptions(antialias=False, useOpenGL=True)

# --- CUSTOM WIDGETS FOR MENU ---
class InfoTableWidget(QtWidgets.QWidget):
    """Единый дашборд для отображения всей информации о токене в меню INFO"""
    def __init__(self, parent=None):
        super().__init__(parent)
        # ✅ СВЕТЛАЯ ТЕМА И ЧЕРНЫЙ ТЕКСТ: Как просил пользователь
        self.setAttribute(QtCore.Qt.WA_StyledBackground, True)
        self.setStyleSheet("""
            InfoTableWidget { 
                background-color: #ffffff; 
                border: 1px solid #cccccc;
                border-radius: 4px;
                min-width: 500px;
            }
            QLabel { 
                background-color: transparent; 
                color: #000000;
                border: none;
            }
        """)
        
        self.layout = QtWidgets.QGridLayout(self)
        self.layout.setContentsMargins(18, 15, 18, 15)
        self.layout.setHorizontalSpacing(40)
        self.layout.setVerticalSpacing(12)
        
        # 1. Заголовок TOKEN
        self.token_lbl = QtWidgets.QLabel("TOKEN: --")
        self.token_lbl.setStyleSheet("font-weight: bold; color: #0055cc; font-size: 12pt;")
        self.layout.addWidget(self.token_lbl, 0, 0, 1, 4)
        
        # 2. DEX STATS (LIQUIDITY & VOLUME)
        self.dex_lbl = QtWidgets.QLabel("DEX LIQUIDITY: --")
        self.dex_lbl.setStyleSheet("font-weight: bold; color: #cc7700; font-size: 10pt;")
        self.layout.addWidget(self.dex_lbl, 1, 0, 1, 2)
        
        self.dex_vol_lbl = QtWidgets.QLabel("DEX VOLUME 24H: --")
        self.dex_vol_lbl.setStyleSheet("font-weight: bold; color: #008855; font-size: 10pt;")
        self.layout.addWidget(self.dex_vol_lbl, 1, 2, 1, 2)
        
        # Разделитель
        line = QtWidgets.QFrame()
        line.setFrameShape(QtWidgets.QFrame.HLine)
        line.setStyleSheet("background-color: #ddd; min-height: 1px;")
        self.layout.addWidget(line, 2, 0, 1, 4)

        # 3. Заголовки таблицы бирж
        headers = ["EXCHANGE", "MAX POS LIMIT", "VOLUME 24H", "SPOT VOL", "FUNDING", "NEXT FUNDING"]
        for c, h in enumerate(headers):
            lbl = QtWidgets.QLabel(h)
            lbl.setStyleSheet("color: #666666; font-weight: bold; font-size: 8pt; text-transform: uppercase;")
            self.layout.addWidget(lbl, 3, c)
            
        self.rows = {} # ex_name -> {col_name: label}
        self.exchanges = ['binance', 'bybit', 'okx', 'mexc', 'gate', 'bitget', 'bingx']
        
        for r_idx, ex in enumerate(self.exchanges):
            row_pos = 4 + r_idx
            
            ex_lbl = QtWidgets.QLabel(ex.upper())
            ex_lbl.setStyleSheet("font-weight: bold; color: #000000; font-size: 10pt;")
            self.layout.addWidget(ex_lbl, row_pos, 0)
            
            p_lbl = QtWidgets.QLabel("--")
            p_lbl.setStyleSheet("color: #000000; font-family: 'Consolas'; font-size: 10pt;")
            self.layout.addWidget(p_lbl, row_pos, 1)
            
            v_lbl = QtWidgets.QLabel("--")
            v_lbl.setStyleSheet("color: #333333; font-family: 'Consolas'; font-size: 10pt;")
            self.layout.addWidget(v_lbl, row_pos, 2)
            
            f_lbl = QtWidgets.QLabel("--")
            f_lbl.setStyleSheet("color: #000000; font-family: 'Consolas'; font-size: 10pt;")
            self.layout.addWidget(f_lbl, row_pos, 4)

            n_lbl = QtWidgets.QLabel("--")
            n_lbl.setStyleSheet("color: #444444; font-family: 'Consolas'; font-size: 10pt;")
            self.layout.addWidget(n_lbl, row_pos, 5)

            s_lbl = QtWidgets.QLabel("--")
            s_lbl.setStyleSheet("color: #333333; font-family: 'Consolas'; font-size: 10pt;")
            self.layout.addWidget(s_lbl, row_pos, 3)
            
            self.rows[ex] = {'pos': p_lbl, 'vol': v_lbl, 'spot': s_lbl, 'fund': f_lbl, 'next': n_lbl}



    def update_dashboard(self, token, dex_liq, ex_info, format_func, dex_vol=None):
        self.token_lbl.setText(f"TOKEN: {token.upper()}")
        
        # Фикс отображения DEX ликвидности и объема
        if dex_liq is not None:
            self.dex_lbl.setText(f"DEX LIQUIDITY: ${format_func(dex_liq)}")
        else:
            self.dex_lbl.setText("DEX LIQUIDITY: --")
            
        if dex_vol is not None:
            self.dex_vol_lbl.setText(f"DEX VOLUME 24H: ${format_func(dex_vol)}")
        else:
            self.dex_vol_lbl.setText("DEX VOLUME 24H: --")
        
        for ex, data in ex_info.items():
            if ex in self.rows:
                r = self.rows[ex]
                
                # Позиция
                val_pos = data.get('pos')
                if val_pos is not None:
                    # Если сумма маленькая, показываем как есть
                    p_txt = f"${val_pos:.1f}" if val_pos < 1000 else f"${format_func(val_pos)}"
                    r['pos'].setText(p_txt)
                else:
                    r['pos'].setText("--")
                
                # Объем
                val_vol = data.get('vol')
                r['vol'].setText(f"${format_func(val_vol)}" if val_vol else "--")

                # Spot Vol
                val_spot = data.get('spot')
                r['spot'].setText(f"${format_func(val_spot)}" if val_spot else "--")
                
                # Фандинг
                fund = data.get('fund')
                if fund is not None:
                    # Light theme colors: Red/Green for high/low, dark gray for neutral
                    color = "#cc0000" if fund > 0.0001 else "#009900" if fund < -0.0001 else "#333333"
                    r['fund'].setText(f"{fund*100:.4f}%")
                    r['fund'].setStyleSheet(f"color: {color}; font-family: 'Consolas'; font-weight: bold; font-size: 11pt; border: none;")
                else:
                    r['fund'].setText("--")
                    r['fund'].setStyleSheet("color: #666; font-size: 11pt; border: none;")

                # Next Funding Countdown
                # Next Funding Countdown
                next_ts = data.get('next_fund')
                if not next_ts:
                     # Fallback: Standard 8h cycle (00, 08, 16 UTC)
                     now = time.time()
                     period = 8 * 3600
                     next_ts = ((int(now) // period) + 1) * period

                if next_ts:
                    now_ts = time.time()
                    diff = next_ts - now_ts
                    if diff > 0:
                        h = int(diff // 3600)
                        m = int((diff % 3600) // 60)
                        s = int(diff % 60)
                        r['next'].setText(f"{h:02}:{m:02}:{s:02}")
                    else:
                        r['next'].setText("NOW")
                else:
                    r['next'].setText("--")
        
    def update_timers(self, ex_info):
        """Updates only the countdown timers to avoid full redraw overhead"""
        import time
        for ex, data in ex_info.items():
            if ex in self.rows:
                r = self.rows[ex]
                next_ts = data.get('next_fund')
                
                # Fallback: Standard 8h cycle if missing
                if not next_ts:
                     now = time.time()
                     period = 8 * 3600
                     next_ts = ((int(now) // period) + 1) * period
                
                if next_ts:
                    now_ts = time.time()
                    diff = next_ts - now_ts
                    if diff > 0:
                        h = int(diff // 3600)
                        m = int((diff % 3600) // 60)
                        s = int(diff % 60)
                        r['next'].setText(f"{h:02}:{m:02}:{s:02}")
                    else:
                        r['next'].setText("NOW")
        

from pyqtgraph.graphicsItems.DateAxisItem import DateAxisItem  # type: ignore
Signal = getattr(QtCore, "Signal", getattr(QtCore, "pyqtSignal"))


from charts.chart_engine import PriceSnapshot, VisibilityUpdate, HistoryMarker, ActivationCommand, sanitize_prices
from charts.chart_streams import (
    StdInJsonStream,
    DirectMexcStream,
    DirectBinanceStream,
    DirectBinanceSpotStream,
    DirectBybitStream,
    DirectOkxStream,
    DirectOkxSpotStream,
    DirectBitgetStream,
    DirectGateStream,
    DirectDexStream,
    DirectBingxStream,
    DirectBingxSpotStream,
    DirectMexcSpotStream,
    DirectBitgetSpotStream,
    DirectGateSpotStream,
    DirectBybitSpotStream,
    DirectAsterStream,
    DirectAsterSpotStream,
    DirectKucoinStream,
    DirectKucoinSpotStream,
    DemoFeed
)


class PriceCurve:
    """Maintains historical price data for one exchange."""

    def __init__(self, name: str, pen: pg.mkPen, max_points: int = PYQT_CHART_MAX_POINTS, allow_zero: bool = False):
        self.name = name
        self.pen = pen
        self.max_points = max_points
        self.allow_zero = allow_zero
        self.curve = pg.PlotDataItem(
            pen=self.pen,
            name=self.name,
            antialias=False,
            autoDownsampling=True,  # ✅ FIX: Re-enable downsampling to save huge CPU
            downsampleMethod='peak',  # ✅ FIX: Use peak to preserve visual spikes
            clipToView=True,
        )
        
        initial_cap = max(max_points, 10000)
        self.timestamps = np.zeros(initial_cap, dtype=np.float64)
        self.values = np.zeros(initial_cap, dtype=np.float64)
        self.count = 0  # Количество реальных точек в массиве
        self._dirty = True
        self._last_draw_time = 0.0

    def _ensure_capacity(self, needed: int):
        """Гарантирует, что буфер NumPy достаточно велик."""
        current_cap = len(self.timestamps)
        if current_cap < needed:
            # Удваиваем емкость
            new_cap = max(needed, current_cap * 2)
            self.timestamps = np.resize(self.timestamps, new_cap)
            self.values = np.resize(self.values, new_cap)

    def append(self, timestamp: float, value: float, redraw: bool = True) -> None:
        """Добавляет одну точку в NumPy-буфер."""
        if not math.isfinite(value) or timestamp < 1000000000:
            return
        if not self.allow_zero and value <= 0:
            return
            
        if self.count > 0:
            last_ts = self.timestamps[self.count - 1]
            last_val = self.values[self.count - 1]
            
            if timestamp <= last_ts:
                 # ✅ FIX: Clamp slightly out-of-order timestamps instead of dropping them.
                 # Exchange batches can arrive with trades whose real timestamps are slightly
                 # behind the last recorded point. Dropping them causes "missing peaks".
                 timestamp = last_ts + 0.000001
            
            # 2. Убрали логику "ступенек" в Live (Line Plot)
            # Просто добавляем точку
            self._ensure_capacity(self.count + 1)
            self.timestamps[self.count] = timestamp
            self.values[self.count] = value
            self.count += 1
            self._dirty = True
            return
        
        self._ensure_capacity(self.count + 1)
        self.timestamps[self.count] = timestamp
        self.values[self.count] = value
        self.count += 1
        self._dirty = True
        
        # Обрезаем если превысили лимит (с запасом, чтобы не делать это каждый тик)
        if self.count > self.max_points + 1000:
            excess = self.count - self.max_points
            self.timestamps[:-excess] = self.timestamps[excess:]
            self.values[:-excess] = self.values[excess:]
            self.count = self.max_points

        if redraw:
            self.redraw()

    def load_points(self, timestamps: List[float], values: List[float], redraw: bool = True):
        """Загрузка пачки точек (из истории) с ОПТИМИЗИРОВАННЫМ объединением."""
        if not timestamps: return
        
        ts_arr = np.array(timestamps, dtype=np.float64)
        val_arr = np.array(values, dtype=np.float64)
        
        if self.count == 0:
            self._ensure_capacity(len(ts_arr))
            self.timestamps[:len(ts_arr)] = ts_arr
            self.values[:len(ts_arr)] = val_arr
            self.count = len(ts_arr)
            self._dirty = True
        else:
            # ✅ ОПТИМИЗАЦИЯ: Если вся история ДО текущих данных, просто приклеиваем в начало (намного быстрее чем argsort)
            if ts_arr[-1] < self.timestamps[0]:
                new_count = self.count + len(ts_arr)
                self._ensure_capacity(new_count)
                
                # Сдвигаем старые данные вправо
                self.timestamps[len(ts_arr):new_count] = self.timestamps[:self.count]
                self.values[len(ts_arr):new_count] = self.values[:self.count]
                
                # Вставляем новые в начало
                self.timestamps[:len(ts_arr)] = ts_arr
                self.values[:len(ts_arr)] = val_arr
                self.count = new_count
                self._dirty = True
            else:
                # Если данные перемешаны (редкий случай), используем медленную сортировку
                current_ts = self.timestamps[:self.count]
                combined_ts = np.concatenate([current_ts, ts_arr])
                combined_val = np.concatenate([self.values[:self.count], val_arr])
                
                idx = np.argsort(combined_ts)
                self.count = len(combined_ts)
                self._ensure_capacity(self.count)
                self.timestamps[:self.count] = combined_ts[idx]
                self.values[:self.count] = combined_val[idx]
                self._dirty = True

        # Ограничиваем общий объем памяти (макс 500к точек на кривую)
        if self.count > 500000:
            shift = self.count - 400000
            self.timestamps[:400000] = self.timestamps[shift:self.count]
            self.values[:400000] = self.values[shift:self.count]
            self.count = 400000

        if redraw:
            self.redraw()

    def redraw(self, current_time: Optional[float] = None) -> None:
        """Отрисовка данных в pyqtgraph."""
        # ОПТИМИЗАЦИЯ: Отрисовка только если пришли новые данные.
        # Мы убрали "плавное продление" линии до текущего времени, чтобы сэкономить максимум процессора.
        if self.count == 0 or not self._dirty:
            return

        self.curve.setData(self.timestamps[:self.count], self.values[:self.count])
        self._dirty = False

    def clear(self) -> None:
        self.count = 0
        self.curve.clear()
        self._dirty = True


class CandleSeries:
    PREFERRED_PRICE_KEYS = (
        "mexc",
        "binance",
        "bybit",
        "okx",
        "gate",
        "bitget",
        "bingx",
        "dex",
    )

    def __init__(self, max_candles: int = 50000, base_interval: int = 1, preferred_keys: Optional[List[str]] = None):
        self.base_interval = base_interval
        self.max_candles = max_candles
        self.preferred_keys = list(preferred_keys) if preferred_keys is not None else list(self.PREFERRED_PRICE_KEYS)

        cap = max(max_candles, 10000)
        self.timestamps = np.zeros(cap, dtype=np.float64)
        self.open = np.zeros(cap, dtype=np.float64)
        self.high = np.zeros(cap, dtype=np.float64)
        self.low = np.zeros(cap, dtype=np.float64)
        self.close = np.zeros(cap, dtype=np.float64)
        self.volume = np.zeros(cap, dtype=np.float64)
        self.count = 0

        self._current_bucket: Optional[float] = None
        self._current_open: float = float('nan')
        self._current_high: float = float('nan')
        self._current_low: float = float('nan')
        self._current_close: float = float('nan')
        self._current_volume: float = 0.0

        self._timeframe_cache: Dict[int, tuple] = {}
        self._dirty = False

    def _ensure_capacity(self, needed: int) -> None:
        current_cap = len(self.timestamps)
        if current_cap < needed:
            new_cap = max(needed, current_cap * 2)
            self.timestamps = np.resize(self.timestamps, new_cap)
            self.open = np.resize(self.open, new_cap)
            self.high = np.resize(self.high, new_cap)
            self.low = np.resize(self.low, new_cap)
            self.close = np.resize(self.close, new_cap)
            self.volume = np.resize(self.volume, new_cap)

    def _invalidate_cache(self) -> None:
        self._timeframe_cache.clear()
        self._dirty = True

    def _trim(self) -> None:
        if self.count > self.max_candles:
            excess = self.count - self.max_candles
            self.timestamps[:-excess] = self.timestamps[excess:self.count]
            self.open[:-excess] = self.open[excess:self.count]
            self.high[:-excess] = self.high[excess:self.count]
            self.low[:-excess] = self.low[excess:self.count]
            self.close[:-excess] = self.close[excess:self.count]
            self.volume[:-excess] = self.volume[excess:self.count]
            self.count = self.max_candles

    def _close_current_bucket(self) -> None:
        if self._current_bucket is None or not math.isfinite(self._current_open):
            self._reset_current_bucket()
            return

        self._ensure_capacity(self.count + 1)
        idx = self.count
        self.timestamps[idx] = self._current_bucket
        self.open[idx] = self._current_open
        self.high[idx] = self._current_high
        self.low[idx] = self._current_low
        self.close[idx] = self._current_close
        self.volume[idx] = self._current_volume
        self.count += 1
        self._invalidate_cache()
        self._trim()
        self._reset_current_bucket()

    def _reset_current_bucket(self) -> None:
        self._current_bucket = None
        self._current_open = float('nan')
        self._current_high = float('nan')
        self._current_low = float('nan')
        self._current_close = float('nan')
        self._current_volume = 0.0

    def _bucket_for_timestamp(self, timestamp: float) -> float:
        return float(int(timestamp // self.base_interval) * self.base_interval)

    def append_price(self, timestamp: float, price: float, volume: float = 0.0) -> bool:
        if not math.isfinite(price) or timestamp < 1000000000:
            return False

        bucket = self._bucket_for_timestamp(timestamp)
        if self._current_bucket is None:
            self._current_bucket = bucket
            self._current_open = self._current_high = self._current_low = self._current_close = float(price)
            self._current_volume = float(volume)
            return False

        if bucket == self._current_bucket:
            self._current_high = max(self._current_high, price)
            self._current_low = min(self._current_low, price)
            self._current_close = price
            self._current_volume += float(volume)
            return False

        if bucket > self._current_bucket:
            self._close_current_bucket()
            self._current_bucket = bucket
            self._current_open = self._current_high = self._current_low = self._current_close = float(price)
            self._current_volume = float(volume)
            return True

        return False

    def clear(self) -> None:
        self.count = 0
        self._invalidate_cache()
        self._reset_current_bucket()

    def load_prices(self, timestamps: List[float], values: List[float], volumes: Optional[List[float]] = None) -> None:
        if not timestamps or not values:
            return

        self.clear()
        if volumes is None:
            volumes = [0.0] * len(values)

        sorted_pts = sorted(zip(timestamps, values, volumes), key=lambda item: item[0])

        for ts, val, vol in sorted_pts:
            self.append_price(ts, val, vol)

        self._close_current_bucket()

    def select_price(self, prices: Dict[str, float]) -> Optional[float]:
        for key in self.preferred_keys:
            if key in prices and math.isfinite(prices[key]) and prices[key] > 0:
                return float(prices[key])
        for value in prices.values():
            try:
                numeric = float(value)
            except (TypeError, ValueError):
                continue
            if math.isfinite(numeric) and numeric > 0:
                return numeric
        return None

    def get_resampled(self, timeframe: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        if timeframe == self.base_interval and self.count > 0:
            return (
                self.timestamps[:self.count].copy(),
                self.open[:self.count].copy(),
                self.high[:self.count].copy(),
                self.low[:self.count].copy(),
                self.close[:self.count].copy(),
                self.volume[:self.count].copy(),
            )

        if timeframe in self._timeframe_cache and not self._dirty:
            return self._timeframe_cache[timeframe]

        if self.count == 0:
            arrays = (
                np.array([], dtype=np.float64),
                np.array([], dtype=np.float64),
                np.array([], dtype=np.float64),
                np.array([], dtype=np.float64),
                np.array([], dtype=np.float64),
                np.array([], dtype=np.float64),
            )
            self._timeframe_cache[timeframe] = arrays
            return arrays

        ts = self.timestamps[:self.count]
        opens = self.open[:self.count]
        highs = self.high[:self.count]
        lows = self.low[:self.count]
        closes = self.close[:self.count]
        volumes = self.volume[:self.count]

        groups = (ts // timeframe).astype(np.int64)
        unique_groups, start_idx, counts = np.unique(groups, return_index=True, return_counts=True)
        ends = start_idx + counts - 1

        resampled_ts = unique_groups.astype(np.float64) * timeframe
        resampled_open = opens[start_idx].copy()
        resampled_close = closes[ends].copy()
        resampled_high = np.maximum.reduceat(highs, start_idx)
        resampled_low = np.minimum.reduceat(lows, start_idx)
        resampled_volume = np.add.reduceat(volumes, start_idx)

        arrays = (
            resampled_ts,
            resampled_open,
            resampled_high,
            resampled_low,
            resampled_close,
            resampled_volume,
        )
        self._timeframe_cache[timeframe] = arrays
        self._dirty = False
        return arrays

    def current_candle(self) -> Optional[tuple[float, float, float, float, float, float]]:
        if self._current_bucket is None or not math.isfinite(self._current_open):
            return None
        return (
            self._current_bucket,
            self._current_open,
            self._current_high,
            self._current_low,
            self._current_close,
            self._current_volume,
        )

    def current_resampled_candle(self, timeframe: int) -> Optional[tuple[float, float, float, float, float, float]]:
        current = self.current_candle()
        if current is None:
            return None

        bucket, open_val, high_val, low_val, close_val, volume_val = current
        if timeframe <= self.base_interval:
            return current

        group_start = float(int(bucket // timeframe) * timeframe)
        if self.count == 0:
            return (group_start, open_val, high_val, low_val, close_val, volume_val)

        ts = self.timestamps[:self.count]
        opens = self.open[:self.count]
        highs = self.high[:self.count]
        lows = self.low[:self.count]
        closes = self.close[:self.count]
        volumes = self.volume[:self.count]

        within_group = (ts >= group_start) & (ts < bucket)
        if not np.any(within_group):
            return (group_start, open_val, high_val, low_val, close_val, volume_val)

        group_open = float(opens[within_group][0])
        group_high = float(max(highs[within_group].max(), high_val))
        group_low = float(min(lows[within_group].min(), low_val))
        group_volume = float(volumes[within_group].sum() + volume_val)
        return (group_start, group_open, group_high, group_low, close_val, group_volume)

    def has_data(self) -> bool:
        return self.count > 0 or self._current_bucket is not None


class HistoryCandlesItem(pg.GraphicsObject):
    def __init__(self, candle_series: CandleSeries):
        super().__init__()
        self._series = candle_series
        self._picture = QtGui.QPicture()
        self._bounding_rect = QtCore.QRectF()
        self._view_range = (0.0, 0.0)
        self._timeframe = candle_series.base_interval
        self._refresh_timer = QtCore.QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.timeout.connect(self.refresh)
        self._needs_refresh = True

    def boundingRect(self) -> QtCore.QRectF:
        return self._bounding_rect

    def paint(self, painter: QtGui.QPainter, option, widget) -> None:
        if self._picture.isNull():
            return
        painter.drawPicture(0, 0, self._picture)

    def set_timeframe(self, timeframe: int) -> None:
        if self._timeframe != timeframe:
            self._timeframe = timeframe
            self._needs_refresh = True
            self.schedule_refresh()

    def set_visible_range(self, left: float, right: float) -> None:
        if not math.isfinite(left) or not math.isfinite(right):
            return
        if abs(self._view_range[0] - left) > 1e-6 or abs(self._view_range[1] - right) > 1e-6:
            self._view_range = (left, right)
            self._needs_refresh = True
            self.schedule_refresh()

    def schedule_refresh(self) -> None:
        if self._refresh_timer.isActive():
            self._refresh_timer.stop()
        self._refresh_timer.start(100)

    def clear(self) -> None:
        self._picture = QtGui.QPicture()
        self._bounding_rect = QtCore.QRectF()
        self._needs_refresh = False
        self.update()

    def mark_dirty(self) -> None:
        self._needs_refresh = True
        self.schedule_refresh()

    def refresh(self) -> None:
        if not self._needs_refresh:
            return
        self._needs_refresh = False
        x_left, x_right = self._view_range
        ts, opens, highs, lows, closes, volumes = self._series.get_resampled(self._timeframe)

        if ts.size == 0:
            self.clear()
            return

        if x_left >= x_right:
            self.clear()
            return

        start_idx = np.searchsorted(ts, x_left, side='left')
        end_idx = np.searchsorted(ts, x_right, side='right')
        end_idx = min(end_idx, ts.size)
        start_idx = max(0, start_idx)

        if start_idx >= end_idx:
            self.clear()
            return

        visible_count = end_idx - start_idx
        if visible_count > 1200:
            step = int(np.ceil(visible_count / 800.0))
            rebuild_indices = list(range(start_idx, end_idx, step))
            if rebuild_indices[-1] != end_idx - 1:
                rebuild_indices.append(end_idx - 1)
        else:
            rebuild_indices = list(range(start_idx, end_idx))

        visible_ts = ts[rebuild_indices]
        visible_open = opens[rebuild_indices]
        visible_high = highs[rebuild_indices]
        visible_low = lows[rebuild_indices]
        visible_close = closes[rebuild_indices]

        if visible_ts.size > 1:
            x_step = float(np.median(np.diff(visible_ts)))
        else:
            x_step = float(self._timeframe)
        width = max(0.6 * x_step, 1.0)

        pic = QtGui.QPicture()
        painter = QtGui.QPainter(pic)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, False)

        bg = self._get_background_color()
        bull_color, bear_color = self._get_candle_colors()
        bull_brush = QtGui.QBrush(bull_color)
        bear_brush = QtGui.QBrush(bear_color)
        wick_pen = QtGui.QPen(bull_color.lighter(120), 1)
        body_pen = QtGui.QPen(bull_color.lighter(120), 1)

        for x, o, h, l, c in zip(visible_ts, visible_open, visible_high, visible_low, visible_close):
            if not all(math.isfinite(v) for v in (x, o, h, l, c)):
                continue

            color = bull_brush if c >= o else bear_brush
            line_x = x
            painter.setPen(wick_pen)
            painter.drawLine(QtCore.QPointF(line_x, l), QtCore.QPointF(line_x, h))

            top = max(o, c)
            bottom = min(o, c)
            height = top - bottom
            painter.setPen(body_pen)
            painter.setBrush(color)
            if height < 1e-9:
                painter.drawLine(QtCore.QPointF(line_x - width / 2.0, top), QtCore.QPointF(line_x + width / 2.0, top))
            else:
                rect = QtCore.QRectF(line_x - width / 2.0, top - height, width, height)
                painter.drawRect(rect)

        painter.end()

        min_price = float(np.min(visible_low))
        max_price = float(np.max(visible_high))
        min_x = float(visible_ts[0] - width)
        max_x = float(visible_ts[-1] + width)
        rect = QtCore.QRectF(min_x, min_price, max_x - min_x, max_price - min_price)
        if rect != self._bounding_rect:
            self.prepareGeometryChange()
            self._bounding_rect = rect

        self._picture = pic
        self.update()

    def _get_background_color(self) -> QtGui.QColor:
        try:
            import config.settings as app_settings
            bg = getattr(app_settings, 'CHART_BG_COLOR', None)
            if bg:
                return QtGui.QColor(bg)
        except Exception:
            pass
        return QtGui.QColor(0, 0, 0)

    def _get_candle_colors(self) -> tuple[QtGui.QColor, QtGui.QColor]:
        try:
            import json
            path = "config/chart_ui.json"
            if os.path.exists(path):
                with open(path, 'r') as f:
                    data = json.load(f)
                    colors = data.get('colors', {})
                    bull_hex = colors.get('candle_bull', '#00c800')
                    bear_hex = colors.get('candle_bear', '#dc1e1e')
                    return QtGui.QColor(bull_hex), QtGui.QColor(bear_hex)
        except Exception:
            pass
        return QtGui.QColor(0, 200, 0), QtGui.QColor(220, 30, 30)

    def update(self) -> None:
        super().update()


class LastCandleItem(pg.GraphicsObject):
    def __init__(self, candle_series: CandleSeries):
        super().__init__()
        self._series = candle_series
        self._timeframe = candle_series.base_interval
        self._bounding_rect = QtCore.QRectF()

    def set_timeframe(self, timeframe: int) -> None:
        if self._timeframe != timeframe:
            self._timeframe = timeframe
            self.prepareGeometryChange()
            self.update()

    def boundingRect(self) -> QtCore.QRectF:
        return self._bounding_rect

    def paint(self, painter: QtGui.QPainter, option, widget) -> None:
        current = self._series.current_resampled_candle(self._timeframe)
        if current is None:
            return

        bucket, o, h, l, c, _ = current
        if not all(math.isfinite(v) for v in (bucket, o, h, l, c)):
            return

        x = bucket
        width = max(0.6 * float(self._timeframe), 1.0)
        bull_color, bear_color = self._get_candle_colors()
        bull_brush = QtGui.QBrush(bull_color)
        bear_brush = QtGui.QBrush(bear_color)
        wick_pen = QtGui.QPen(bull_color.lighter(120), 1)
        body_pen = QtGui.QPen(bull_color.lighter(120), 1)

        painter.setRenderHint(QtGui.QPainter.Antialiasing, False)
        painter.setPen(wick_pen)
        painter.drawLine(QtCore.QPointF(x, l), QtCore.QPointF(x, h))

        top = max(o, c)
        bottom = min(o, c)
        height = top - bottom
        painter.setPen(body_pen)
        painter.setBrush(bull_brush if c >= o else bear_brush)
        if height < 1e-9:
            painter.drawLine(QtCore.QPointF(x - width / 2.0, top), QtCore.QPointF(x + width / 2.0, top))
        else:
            rect = QtCore.QRectF(x - width / 2.0, top - height, width, height)
            painter.drawRect(rect)

        new_rect = QtCore.QRectF(x - width, l, width * 2.0, h - l)
        if new_rect != self._bounding_rect:
            self.prepareGeometryChange()
            self._bounding_rect = new_rect

    def _get_candle_colors(self) -> tuple[QtGui.QColor, QtGui.QColor]:
        try:
            import json
            path = "config/chart_ui.json"
            if os.path.exists(path):
                with open(path, 'r') as f:
                    data = json.load(f)
                    colors = data.get('colors', {})
                    bull_hex = colors.get('candle_bull', '#00c800')
                    bear_hex = colors.get('candle_bear', '#dc1e1e')
                    return QtGui.QColor(bull_hex), QtGui.QColor(bear_hex)
        except Exception:
            pass
        return QtGui.QColor(0, 200, 0), QtGui.QColor(220, 30, 30)

    def update(self) -> None:
        self.prepareGeometryChange()
        super().update()


class PriceAxisItem(pg.AxisItem):
    """Custom right Y-axis that paints colored price labels for each visible exchange,
    directly on the axis area (outside the ViewBox). Width adjusts dynamically."""

    def __init__(self, **kwargs):
        super().__init__(orientation='right', **kwargs)
        # {exchange: (target_y_data, price_val, (r,g,b))}
        self._price_data: Dict[str, tuple] = {}
        self._font_size: int = 10
        self._show_names: bool = True

    def update_prices(self, price_data: Dict[str, tuple], font_size: int = 10, show_names: bool = True) -> None:
        """Called each frame from _update_price_annotations with stacked positions.
        price_data = {exchange: (target_y, price, (r,g,b))}"""
        self._price_data = price_data
        self._font_size = font_size
        self._show_names = show_names

        # --- Dynamic width ---
        if price_data:
            font = QtGui.QFont()
            font.setPointSize(font_size)
            font.setBold(True)
            fm = QtGui.QFontMetrics(font)
            max_w = 60  # Minimum width
            for exchange, (_, price, _) in price_data.items():
                if self._show_names:
                    text = f"{exchange.upper()} {price:.6f}"
                else:
                    text = f"{price:.6f}"
                w = fm.horizontalAdvance(text) + 14  # padding
                if w > max_w:
                    max_w = w
            self.setWidth(max_w)
        else:
            self.setWidth(60)

        self.update()

    def paint(self, p, opt, widget):
        # 1. Draw default axis ticks/gridlines first
        super().paint(p, opt, widget)

        if not self._price_data:
            return

        view = self.linkedView()
        if view is None:
            return

        y_range = view.viewRange()[1]
        y_min, y_max = y_range
        if y_max == y_min:
            return

        h = self.height()

        p.save()
        font = QtGui.QFont()
        font.setPointSize(self._font_size)
        font.setBold(True)
        p.setFont(font)
        fm = QtGui.QFontMetrics(font)
        text_h = fm.height()

        for exchange, (target_y, price, rgb) in self._price_data.items():
            y_frac = (target_y - y_min) / (y_max - y_min)
            pix_y = h * (1.0 - y_frac)

            # Skip if out of visible area (with small margin)
            if pix_y < -text_h or pix_y > h + text_h:
                continue

            if self._show_names:
                text = f"{exchange.upper()} {price:.6f}"
            else:
                text = f"{price:.6f}"
            text_w = fm.horizontalAdvance(text)

            color = QtGui.QColor(*rgb)

            # Black/semi-transparent background rect
            bg = QtCore.QRectF(1, pix_y - text_h / 2 - 1, text_w + 10, text_h + 2)
            p.fillRect(bg, QtGui.QColor(0, 0, 0, 210))

            # Colored left border stripe (2px wide)
            p.fillRect(QtCore.QRectF(1, pix_y - text_h / 2 - 1, 3, text_h + 2), color)

            # Colored text
            p.setPen(QtGui.QPen(color))
            p.drawText(
                QtCore.QRectF(6, pix_y - text_h / 2, text_w + 4, text_h),
                QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft,
                text,
            )

        p.restore()


class TokenChart(QtWidgets.QMainWindow):

    """PyQtGraph window that renders multiple exchange prices for a single token."""
    COLOR_MAP = {
        "mexc": (0, 255, 0),
        "mexc_fair": (144, 238, 144),  # Light Green
        "mexc_spot": (0, 250, 154),  # MediumSpringGreen
        "binance": (255, 215, 0),
        "binance_fair": (255, 255, 150),  # Lighter Yellow
        "binance_spot": (255, 165, 0),   # Orange — отличается от futures (золотой)
        "bybit": (0, 128, 255),
        "bybit_fair": (135, 206, 250),  # Light Sky Blue
        "bybit_spot": (0, 191, 255),    # Deep Sky Blue
        "okx": (255, 255, 255),
        "okx_fair": (211, 211, 211),  # Light Gray
        "okx_spot": (230, 230, 250),  # Lavender
        "bitget": (64, 224, 208),
        "bitget_fair": (175, 238, 238),  # Pale Turquoise
        "bitget_spot": (32, 178, 170),  # LightSeaGreen
        "gate": (255, 127, 80),
        "gate_fair": (255, 160, 122),  # Light Salmon / Lighter Coral
        "gate_spot": (255, 99, 71),   # Tomato
        "bingx": (255, 0, 255),
        "bingx_fair": (238, 130, 238),  # Violet
        "bingx_spot": (148, 0, 211),  # DarkViolet
        "aster": (255, 204, 153),       # Light Orange
        "aster_fair": (255, 229, 204),  # Lighter Orange
        "aster_spot": (204, 153, 102),  # Dark Orange
        "kucoin": (36, 174, 143),       # KuCoin Green (#24ae8f)
        "kucoin_fair": (72, 200, 170),  # Lighter KuCoin Green
        "kucoin_spot": (20, 140, 110),  # Darker KuCoin Green
        "dex": (255, 0, 0),
    }
    
    @staticmethod
    def _get_full_chart_settings():
        """Read the combined chart settings file."""
        import os
        import json
        settings_path = os.path.join("config", "chart_ui.json")
        data = {"display": {}, "colors": {}}
        try:
            if os.path.exists(settings_path):
                with open(settings_path, 'r') as f:
                    content = json.load(f)
                    if isinstance(content, dict):
                        data["display"] = content.get("display", {})
                        data["colors"] = content.get("colors", {})
        except Exception as e:
            print(f"Error loading combined chart settings: {e}")
        return data

    @staticmethod
    def _load_custom_colors():
        """Load custom chart colors from config/chart_ui.json if it exists."""
        data = TokenChart._get_full_chart_settings()
        custom_colors = data.get("colors", {})
        
        # Convert hex to RGB tuples and update COLOR_MAP
        for exchange, hex_color in custom_colors.items():
            try:
                hex_color = hex_color.strip()
                if not hex_color.startswith('#'):
                    hex_color = '#' + hex_color
                
                # Convert hex to RGB
                r = int(hex_color[1:3], 16)
                g = int(hex_color[3:5], 16)
                b = int(hex_color[5:7], 16)
                
                TokenChart.COLOR_MAP[exchange] = (r, g, b)
            except Exception as e:
                print(f"Error parsing color for {exchange}: {e}")

    @staticmethod
    def _load_display_settings():
        """Load display settings (show_names, label_stacking) from config/chart_ui.json"""
        data = TokenChart._get_full_chart_settings()
        s = data.get("display", {})
        return {
            'show_names': s.get('show_names', True),
            'label_stacking': s.get('label_stacking', True),
        }
    def __init__(
        self,
        token: str,
        window_seconds: float = PYQT_CHART_WINDOW_SECONDS,
        demo: bool = False,
        always_on_top: bool = False,
        double_click_spreads: bool = False,
        enable_label_stacking: bool = True,
        auto_close_enabled: bool = False,
        auto_close_seconds: int = 60,
        embedded: bool = False,
    ):
        super().__init__()
        
        # ✅ ОПТИМИЗАЦИЯ: Включаем OpenGL для аппаратного ускорения отрисовки (необходимо для 120Гц+)
        # Это переносит нагрузку с процессора на видеокарту.
        try:
            pg.setConfigOptions(useOpenGL=True, antialias=True)
        except:
            pass
        
        self._load_custom_colors()
        _disp = self._load_display_settings()
        self._show_names = _disp['show_names']
        # chart_display.json takes priority over constructor arg (settings.py):
        # so user can toggle without restarting.
        self._last_display_check = time.time()
        
        self.token = token
        import config.settings as app_settings
        self.window_seconds = window_seconds if window_seconds is not None else getattr(app_settings, 'PYQT_CHART_WINDOW_SECONDS', 60)
        
        self.demo = demo
        self.always_on_top = always_on_top
        self.double_click_spreads = double_click_spreads
        # JSON preference overrides the passed-in arg (from settings.py)
        # We already loaded _disp from _load_display_settings() which reads config/chart_ui.json
        self.enable_label_stacking = _disp.get('label_stacking', enable_label_stacking)
        self.auto_close_enabled = auto_close_enabled
        self.auto_close_seconds = auto_close_seconds
        self._user_interacted = False  # Флаг: пользователь взаимодействовал с окном
        self.right_offset_ratio = 0.07  # Отступ справа (7% от ширины окна)
        
        # Устанавливаем флаг "поверх всех окон" ДО создания виджетов
        flags = self.windowFlags()
        if always_on_top:
            flags |= QtCore.Qt.WindowStaysOnTopHint
        if embedded:
            flags |= QtCore.Qt.FramelessWindowHint
        self.setWindowFlags(flags)
        
        self.setWindowTitle(f"{self.token}")
        
        # Read from app settings to get latest size
        import config.settings as app_settings
        width = getattr(app_settings, 'PYQT_CHART_WINDOW_WIDTH', 700)
        height = getattr(app_settings, 'PYQT_CHART_WINDOW_HEIGHT', 400)
        self.resize(width, height)

        # ✅ ОПТИМИЗАЦИЯ: НЕ запускаем загрузку лимита позиции в конструкторе
        # Это будет сделано ПОСЛЕ показа окна через QTimer для мгновенного открытия (<100ms)

        self._price_axis = PriceAxisItem()
        
        # Get background color from map or default to black
        bg_color = self.COLOR_MAP.get('background', (0, 0, 0))
        
        self._plot_widget = pg.PlotWidget(
            background=bg_color,
            axisItems={"bottom": DateAxisItem(), "right": self._price_axis},
        )
        self._plot_widget.showGrid(x=True, y=True, alpha=0.3)
        # Убираем надписи осей чтобы не занимали место
        # self._plot_widget.setLabel("right", "Price")
        # self._plot_widget.setLabel("bottom", "Time")
        self._plot_widget.getPlotItem().showAxis('right')  # Показываем правую ось
        self._plot_widget.getPlotItem().hideAxis('left')   # Скрываем левую ось
        self._plot_widget.setContentsMargins(18, 42, 12, 10)
        # Заголовок не устанавливаем, чтобы убрать плашку "LIVE MODE — last update"
        # self._plot_widget.setTitle(f"{mode_title} — waiting for updates", color="#AAAAAA")
        self.setCentralWidget(self._plot_widget)

        self._curves: Dict[str, PriceCurve] = {}
        self.price_labels: Dict[str, pg.TextItem] = {}
        self.price_lines: Dict[str, pg.InfiniteLine] = {}
        for exchange, rgb in self.COLOR_MAP.items():
            pen = pg.mkPen(color=rgb, width=2)
            curve = PriceCurve(name=exchange.upper(), pen=pen)
            self._curves[exchange] = curve
            curve.curve.setZValue(10)
            self._plot_widget.addItem(curve.curve)

            # TextItem labels are now replaced by PriceAxisItem — keep dict for compat but don't add to plot
            color = QtGui.QColor(*rgb)
            label = pg.TextItem(color=color, anchor=(1, 0.5))
            label.setVisible(False)  # Hidden — axis paints labels directly
            self.price_labels[exchange] = label
            # self._plot_widget.addItem(label)  # NOT added — axis draws them instead

            line_pen = pg.mkPen(color=rgb, width=1, style=QtCore.Qt.DashLine)
            # Заменяем InfiniteLine на PlotDataItem, чтобы рисовать отрезки
            line = pg.PlotDataItem(pen=line_pen)
            line.setVisible(False)
            line.setZValue(20)
            self.price_lines[exchange] = line
            self._plot_widget.addItem(line)

        self.spread_text_items = []
        # Создаем достаточно элементов для всех возможных пар спредов
        # Ограничиваем до 15 для предотвращения наложения текста
        max_spread_items = 15  # Уменьшили с 30 до 15
        for _ in range(max_spread_items):
            # Увеличили размер шрифта для лучшей читаемости
            # background-color: rgba(0, 0, 0, 200) - более плотный фон
            item = pg.TextItem(
                color="#FFFFFF",
                anchor=(0, 1),
                html=f'<div style="font-size: 11pt; font-weight: bold; background-color: rgba(0, 0, 0, 200); padding: 2px 4px; border-radius: 3px;"></div>'
            )
            item.setVisible(False)
            item.setZValue(100)
            self._plot_widget.addItem(item)
            self.spread_text_items.append(item)

        # ✅ НОВОЕ: Элемент для сворачивания панели спредов (по умолчанию скрыто)
        self._spread_panel_collapsed = True
        self.spread_toggle_item = pg.TextItem(
            html=self._get_toggle_html(collapsed=True),
            anchor=(0, 1)
        )
        self.spread_toggle_item.setZValue(101) # Поверх панели спредов
        self._plot_widget.addItem(self.spread_toggle_item)

        # Crosshair setup (профессиональный стиль с метками на осях)
        self.crosshair_enabled = PYQT_CHART_ENABLE_CROSSHAIR
        if self.crosshair_enabled:
            # Горизонтальная линия crosshair
            self.hLine = pg.InfiniteLine(angle=0, movable=False, pen=pg.mkPen(color=(128, 128, 128), width=1, style=QtCore.Qt.DashLine))
            self.hLine.setVisible(False)
            
            self.vLine = pg.InfiniteLine(angle=90, movable=False, pen=pg.mkPen(color=(128, 128, 128), width=1, style=QtCore.Qt.DashLine))
            self.vLine.setVisible(False)

            self.price_label = pg.TextItem(
                color="#000000",  # Черный текст
                fill=pg.mkBrush(255, 255, 255, 200),  # Белый фон с прозрачностью
                anchor=(1, 0.5)  # Привязка по правому краю, по центру
            )
            
            self.vLine.setZValue(200)
            self.hLine.setZValue(200)
            
            self._plot_widget.addItem(self.vLine, ignoreBounds=True)
            self._plot_widget.addItem(self.hLine, ignoreBounds=True)
            
            # Метка цены на оси Y (справа)
            self.price_label.setVisible(False)
            self.price_label.setZValue(201)
            self._plot_widget.addItem(self.price_label)
            
            # Метка времени на оси X (внизу)
            self.time_label = pg.TextItem(
                color="#000000",  # Черный текст
                fill=pg.mkBrush(255, 255, 255, 200),  # Белый фон с прозрачностью
                anchor=(0.5, 0)  # Привязка по центру сверху
            )
            self.time_label.setVisible(False)
            self.time_label.setZValue(201)
            self._plot_widget.addItem(self.time_label)
            
        # Подключаем обработчики событий мыши (всегда, для линейки)
        self._plot_widget.scene().sigMouseMoved.connect(self._on_mouse_moved)
        self._plot_widget.viewport().installEventFilter(self)

        # ✅ Ruler setup (измерительная линейка на колесико - профессиональный синий стиль)
        self._ruler_active = False
        self._ruler_start_point = None
        
        self._ruler_line = pg.PlotDataItem(pen=pg.mkPen(color='#3399FF', width=2, style=QtCore.Qt.DashLine))
        self._ruler_line.setVisible(False)
        self._ruler_line.setZValue(1000)
        self._plot_widget.addItem(self._ruler_line)
        
        self._ruler_label = pg.TextItem(
            color="#FFFFFF",
            fill=pg.mkBrush(40, 40, 40, 220), 
            anchor=(0.5, 0)
        )
        self._ruler_label.setVisible(False)
        self._ruler_label.setZValue(1001)
        self._plot_widget.addItem(self._ruler_label)
        
        self._ruler_start_marker = pg.ScatterPlotItem(size=8, pen=pg.mkPen('#3399FF'), brush=pg.mkBrush('#3399FF'))
        self._ruler_start_marker.setVisible(False)
        self._ruler_start_marker.setZValue(1002)
        self._plot_widget.addItem(self._ruler_start_marker)
        
        self._ruler_end_marker = pg.ScatterPlotItem(size=8, pen=pg.mkPen('#3399FF'), brush=pg.mkBrush('#3399FF'))
        self._ruler_end_marker.setVisible(False)
        self._ruler_end_marker.setZValue(1002)
        self._plot_widget.addItem(self._ruler_end_marker)

        # Candle chart support
        self._candle_series = CandleSeries(max_candles=50000)
        self._candlestick_mode = False
        self._candle_timeframes = [1, 5, 15, 30, 60, 300, 900, 1800, 3600, 14400, 86400]
        self._candle_timeframe_index = 4
        self._candles_history_item = HistoryCandlesItem(self._candle_series)
        self._candles_history_item.setVisible(False)
        self._candles_history_item.setZValue(15)
        self._plot_widget.addItem(self._candles_history_item)
        self._last_candle_item = LastCandleItem(self._candle_series)
        self._last_candle_item.setVisible(False)
        self._last_candle_item.setZValue(25)
        self._plot_widget.addItem(self._last_candle_item)

        self._last_candle_update_timer = QtCore.QTimer(self)
        self._last_candle_update_timer.setInterval(100)
        self._last_candle_update_timer.timeout.connect(lambda: self._last_candle_item.update() if self._candlestick_mode else None)
        self._last_candle_update_timer.start()

        self._chart_mode_button = pg.TextItem(anchor=(0, 1), html=self._chart_mode_html())
        self._chart_mode_button.setZValue(102)
        self._plot_widget.addItem(self._chart_mode_button, ignoreBounds=True)
        self._timeframe_button = pg.TextItem(anchor=(0, 1), html=self._timeframe_html())
        self._timeframe_button.setZValue(102)
        self._timeframe_button.setVisible(False)
        self._plot_widget.addItem(self._timeframe_button, ignoreBounds=True)

        # ✅ НОВОЕ: Данные для заголовка окна
        self._dex_liquidity: Optional[float] = None
        self._dex_volume: Optional[float] = None
        self._exchange_info: Dict[str, Dict] = {
            'mexc':    {'pos': None, 'vol': None, 'spot': None, 'fund': None, 'idx': None, 'next_fund': None},
            'gate':    {'pos': None, 'vol': None, 'spot': None, 'fund': None, 'idx': None, 'next_fund': None},
            'binance': {'pos': None, 'vol': None, 'spot': None, 'fund': None, 'idx': None, 'next_fund': None},
            'bybit':   {'pos': None, 'vol': None, 'spot': None, 'fund': None, 'idx': None, 'next_fund': None},
            'okx':     {'pos': None, 'vol': None, 'spot': None, 'fund': None, 'idx': None, 'next_fund': None},
            'bitget':  {'pos': None, 'vol': None, 'spot': None, 'fund': None, 'idx': None, 'next_fund': None},
            'bingx':   {'pos': None, 'vol': None, 'spot': None, 'fund': None, 'idx': None, 'next_fund': None},
        }
        self._usd_str: str = "" # Для совместимости со старым кодом MEXC
        self._risk_base_vol: Optional[float] = None # Для совместимости
        
        # ✅ НОВОЕ: Асинхронные HTTP запросы
        self._http_session: Optional[aiohttp.ClientSession] = None
        self._async_loop: Optional[asyncio.AbstractEventLoop] = None
        self._async_thread: Optional[threading.Thread] = None
        self._init_async_http()

        self._last_timestamp = 0.0
        self._y_range_padding = 0.05  # Increased from 0.015 to 0.05 (5%)
        self._history_snapshots: deque[PriceSnapshot] = deque(maxlen=PYQT_CHART_MAX_POINTS)
        self._spread_window: Optional["SpreadWindow"] = None
        
        # Auto-scale control (как в TradingView)
        self._auto_scale_enabled = True  # По умолчанию включен
        self._auto_scaling_locked = False # ✅ НОВОЕ: Блокировка отключения авто-масштаба при пакетной загрузке
        self._user_is_interacting = False  # Флаг взаимодействия пользователя
        self._initial_setup_done = False  # Флаг завершения инициализации
        self._last_prices: Dict[str, float] = {}  # ✅ ПЕРСИСТЕНТНОСТЬ: Храним последние цены для всех бирж
        self._is_wheel_interaction = False      # ✅ НОВОЕ: Флаг зума колесиком
        self._auto_fit_y = True                 # ✅ НОВОЕ: Автоподбор Y (выключается при зуме Y колесиком)
        self._manual_y_span = None              # ✅ НОВОЕ: Зафиксированный масштаб Y
        
        # ✅ ДИНАМИЧЕСКАЯ ИСТОРИЯ (Lazy Loading)
        self._earliest_timestamp = float('inf')  # Минимальная временная метка загруженных данных
        self._is_loading_more = False           # Флаг процесса подгрузки старых данных
        self._all_history_loaded = False        # Флаг того что данных больше нет
        
        # ✅ НОВОЕ: Таймер авто-закрытия (Inactivity Timer)
        self._inactivity_timer = QtCore.QTimer(self)
        self._inactivity_timer.setSingleShot(True)
        self._inactivity_timer.timeout.connect(self.close) # Закрываем окно по таймауту
        
        if self.auto_close_enabled and self.auto_close_seconds > 0:
            self._inactivity_timer.start(self.auto_close_seconds * 1000)

        # ✅ НОВОЕ: Таймер обновления лимитов позиции (каждую минуту)
        self._position_update_timer = QtCore.QTimer(self)
        self._position_update_timer.timeout.connect(self._fetch_and_update_position_limit)
        self._position_update_timer.start(60_000) # 60,000 ms = 1 minute

        # ✅ НОВОЕ: Троттлинг отрисовки (60 FPS лимит)
        # Предотвращает лаги при огромном количестве входящих тиков
        self._needs_redraw = False
        self._redraw_timer = QtCore.QTimer(self)
        self._redraw_timer.timeout.connect(self._throttled_redraw)
        # Устанавливаем интервал на основе PYQT_CHART_FPS (например, 8мс для 120 FPS)
        fps_interval = max(1, int(1000.0 / PYQT_CHART_FPS))
        self._redraw_timer.start(fps_interval)

        # ✅ НОВОЕ: Таймер обратного отсчета (фандинг) - 1 сек
        self._countdown_timer = QtCore.QTimer(self)
        self._countdown_timer.timeout.connect(self._update_info_timers)
        self._countdown_timer.start(1000)

        # Настройка ViewBox: отключаем встроенный авто-масштаб и скрываем кнопку "A"
        view_box = self._plot_widget.getPlotItem().getViewBox()
        view_box.disableAutoRange()
        view_box.setMouseMode(pg.ViewBox.PanMode)
        self._plot_widget.hideButtons() # Скрывает кнопку 'A' в углу
        
        # Подключаем сигналы для отслеживания взаимодействия пользователя с задержкой,
        # чтобы пропустить технические изменения масштаба при открытии окна.
        def enable_interaction_tracking():
            view_box.sigRangeChanged.connect(self._on_range_changed_by_user)
            if hasattr(view_box, 'sigXRangeChanged'):
                view_box.sigXRangeChanged.connect(self._on_candlestick_xrange_changed)
            self._initial_setup_done = True
            
        QtCore.QTimer.singleShot(1000, enable_interaction_tracking)
        
        scene = self._plot_widget.scene()
        if scene is not None:
            scene.sigMouseClicked.connect(self._handle_mouse_click)

        # --- CUSTOM CONTEXT MENU ---
        self.exch_menu = QtWidgets.QMenu("Exchanges", self)
        self._exch_actions = {}
        self.info_menu = QtWidgets.QMenu("INFO", self)
        self._info_actions = {}
        
        # Get the standard ViewBox menu
        vb_menu = view_box.menu
        if vb_menu:
            # Unified Dashboard Action
            self.info_table = InfoTableWidget(self)
            self.table_action = QtWidgets.QWidgetAction(self)
            self.table_action.setDefaultWidget(self.info_table)
            self.info_menu.addAction(self.table_action)
            
            vb_menu.addMenu(self.info_menu)
            vb_menu.addSeparator()
            
            vb_menu.addMenu(self.info_menu)
            vb_menu.addSeparator()

            # 2. EXCHANGES SUBMENU (Toggle visibility)
            def show_all():
                for ex, act in self._exch_actions.items():
                    act.setChecked(True)
                    self._toggle_exchange_visibility(ex, True)
                    
            def clear_all():
                for ex, act in self._exch_actions.items():
                    act.setChecked(False)
                    self._toggle_exchange_visibility(ex, False)

            btn_show_all = QtWidgets.QAction("Show All", self)
            btn_show_all.triggered.connect(show_all)
            self.exch_menu.addAction(btn_show_all)
            
            btn_clear_all = QtWidgets.QAction("Clear All", self)
            btn_clear_all.triggered.connect(clear_all)
            self.exch_menu.addAction(btn_clear_all)
            
            self.exch_menu.addSeparator()

            for exchange, color in self.COLOR_MAP.items():
                if exchange.lower() == 'background':
                    continue
                action = QtWidgets.QAction(exchange.upper(), self)
                action.setCheckable(True)
                action.setChecked(True)
                self.exch_menu.addAction(action)
                self._exch_actions[exchange] = action
                # Set initial icon
                self._refresh_exchange_action_icon(exchange)
                
                # Connect signal
                action.triggered.connect(lambda checked, ex=exchange: self._toggle_exchange_visibility(ex, checked))
            
            vb_menu.addMenu(self.exch_menu)
            
            # Install event filter to keep the menu open during multiple selections
            self.exch_menu.installEventFilter(self)

            # Install global event filter to capture hotkeys regardless of focus
            # Done at the end of __init__ to ensure all attributes are initialized
            QtWidgets.QApplication.instance().installEventFilter(self)

    def _get_toggle_html(self, collapsed: bool) -> str:
        """Возвращает профессиональный HTML для кнопки сворачивания"""
        char = "▼" if collapsed else "▲"
        # Более современный стиль: темно-серый фон, белая рамка, скругление
        return (
            f'<div style="'
            f'font-size: 10pt; '
            f'font-weight: bold; '
            f'background-color: rgba(40, 40, 40, 220); '
            f'color: #FFFFFF; '
            f'padding: 3px 10px; '
            f'border: 1px solid rgba(255, 255, 255, 50); '
            f'border-radius: 5px; '
            f'text-align: center;'
            f'width: 40px;'
            f'">{char}</div>'
        )

    def _chart_mode_html(self) -> str:
        active_text = "Свечи" if self._candlestick_mode else "Линия"
        inactive_text = "Линия" if self._candlestick_mode else "Свечи"
        active_color = "#66ff66" if self._candlestick_mode else "#ffffff"
        inactive_color = "#aaaaaa" if self._candlestick_mode else "#66ff66"
        return (
            f'<div style="padding:4px 8px; background-color: rgba(20, 20, 20, 200); '
            f'border: 1px solid rgba(255,255,255,0.15); border-radius: 6px; color: #ffffff; '
            f'font-size: 10pt; font-family: Arial, sans-serif;">'
            f'<span style="font-weight:bold; color:{active_color};">{active_text}</span>'
            f' | <span style="color:{inactive_color};">{inactive_text}</span></div>'
        )

    def _timeframe_html(self) -> str:
        timeframe = self._current_candle_timeframe()
        label = self._format_timeframe_label(timeframe)
        return (
            f'<div style="padding:4px 8px; background-color: rgba(20, 20, 20, 200); '
            f'border: 1px solid rgba(255,255,255,0.15); border-radius: 6px; color: #ffffff; '
            f'font-size: 10pt; font-family: Arial, sans-serif;">TF: {label}</div>'
        )

    def _format_timeframe_label(self, seconds: int) -> str:
        if seconds < 60:
            return f"{seconds}s"
        if seconds < 3600:
            return f"{seconds // 60}m"
        if seconds < 86400:
            return f"{seconds // 3600}h"
        return f"{seconds // 86400}d"

    def _current_candle_timeframe(self) -> int:
        return self._candle_timeframes[self._candle_timeframe_index]

    def _layout_overlay_items(self) -> None:
        try:
            (x_left, x_right), (y_bottom, y_top) = self._plot_widget.viewRange()
        except Exception:
            return

        x_span = x_right - x_left or 1.0
        y_span = y_top - y_bottom or 1.0
        margin_x = x_span * 0.02
        margin_y = y_span * 0.02

        self._chart_mode_button.setHtml(self._chart_mode_html())
        self._chart_mode_button.setPos(x_left + margin_x, y_top - margin_y)
        self._chart_mode_button.setVisible(True)

        self._timeframe_button.setHtml(self._timeframe_html())
        self._timeframe_button.setVisible(self._candlestick_mode)
        self._timeframe_button.setPos(x_left + margin_x + 120, y_top - margin_y)

    def _toggle_candlestick_mode(self) -> None:
        self._candlestick_mode = not self._candlestick_mode
        for key, curve in self._curves.items():
            curve.curve.setVisible(not self._candlestick_mode and self._exchange_visibility.get(key, True))
        self._candles_history_item.setVisible(self._candlestick_mode)
        self._last_candle_item.setVisible(self._candlestick_mode)
        self._timeframe_button.setVisible(self._candlestick_mode)
        if self._candlestick_mode:
            self._candles_history_item.set_timeframe(self._current_candle_timeframe())
            self._candles_history_item.mark_dirty()
            x_left, x_right = self._plot_widget.viewRange()[0]
            self._candles_history_item.set_visible_range(x_left, x_right)
            self._last_candle_item.set_timeframe(self._current_candle_timeframe())
            self._last_candle_item.update()
        self._chart_mode_button.setHtml(self._chart_mode_html())
        self._timeframe_button.setHtml(self._timeframe_html())
        self._update_view(self._last_timestamp, self._last_prices)

    def _cycle_candle_timeframe(self) -> None:
        self._candle_timeframe_index = (self._candle_timeframe_index + 1) % len(self._candle_timeframes)
        timeframe = self._current_candle_timeframe()
        self._candles_history_item.set_timeframe(timeframe)
        self._candles_history_item.mark_dirty()
        self._last_candle_item.set_timeframe(timeframe)
        self._last_candle_item.update()
        self._timeframe_button.setHtml(self._timeframe_html())
        self._update_view(self._last_timestamp, self._last_prices)

    def _on_candlestick_xrange_changed(self, view_box, range):
        if not self._candlestick_mode:
            return
        try:
            (x_left, x_right), _ = self._plot_widget.viewRange()
            self._candles_history_item.set_visible_range(x_left, x_right)
        except Exception:
            pass

    def _get_visible_candle_price_range(self, left: float, right: float) -> tuple[Optional[float], Optional[float]]:
        timeframe = self._current_candle_timeframe()
        ts, opens, highs, lows, closes, _ = self._candle_series.get_resampled(timeframe)
        if ts.size == 0:
            return None, None

        start_idx = np.searchsorted(ts, left, side='left')
        end_idx = np.searchsorted(ts, right, side='right')
        if start_idx >= end_idx or start_idx >= ts.size:
            return None, None

        visible_low = lows[start_idx:end_idx]
        visible_high = highs[start_idx:end_idx]
        y_min = float(np.min(visible_low)) if visible_low.size > 0 else None
        y_max = float(np.max(visible_high)) if visible_high.size > 0 else None

        current = self._candle_series.current_resampled_candle(timeframe)
        if current is not None:
            bucket, _, _, low, high, _ = current
            if left <= bucket <= right:
                if y_min is None or low < y_min:
                    y_min = low
                if y_max is None or high > y_max:
                    y_max = high

        return y_min, y_max

    def _init_async_http(self) -> None:
        """Инициализация асинхронного HTTP клиента в отдельном потоке"""
        def run_loop(loop):
            asyncio.set_event_loop(loop)
            loop.run_forever()
        
        self._async_loop = asyncio.new_event_loop()
        self._async_thread = threading.Thread(target=run_loop, args=(self._async_loop,), daemon=True)
        self._async_thread.start()
        
        # Создаем aiohttp session в asyncio loop
        async def create_session():
            connector = aiohttp.TCPConnector(limit=20, limit_per_host=5)
            self._http_session = aiohttp.ClientSession(
                connector=connector,
                timeout=aiohttp.ClientTimeout(total=3)
            )
        
        asyncio.run_coroutine_threadsafe(create_session(), self._async_loop).result()

    def _run_async_in_thread(self, coro):
        """Запускает корутину в фоновом asyncio loop"""
        if self._async_loop and not self._async_loop.is_closed():
            asyncio.run_coroutine_threadsafe(coro, self._async_loop)

    async def _fetch_all_exchanges_info_async(self) -> None:
        """Асинхронный опрос всех бирж для меню INFO (без блокировки UI)"""
        if not self._http_session or self._http_session.closed:
            return
        
        t = self.token.upper()
        
        try:
            # Создаем все запросы параллельно
            tasks = {
                'mexc_d': self._http_session.get("https://contract.mexc.com/api/v1/contract/detail"),
                'mexc_t': self._http_session.get("https://contract.mexc.com/api/v1/contract/ticker"),
                'mexc_s': self._http_session.get(f"https://api.mexc.com/api/v3/ticker/24hr?symbol={t}USDT"),
                'gate_d': self._http_session.get(f"https://api.gateio.ws/api/v4/futures/usdt/contracts/{t}_USDT"),
                'gate_t': self._http_session.get(f"https://api.gateio.ws/api/v4/futures/usdt/tickers?contract={t}_USDT"),
                'gate_s': self._http_session.get(f"https://api.gateio.ws/api/v4/spot/tickers?currency_pair={t}_USDT"),
                'bin_p': self._http_session.get(f"https://fapi.binance.com/fapi/v1/premiumIndex?symbol={t}USDT"),
                'bin_t': self._http_session.get(f"https://fapi.binance.com/fapi/v1/ticker/24hr?symbol={t}USDT"),
                'bin_s': self._http_session.get(f"https://api.binance.com/api/v3/ticker/24hr?symbol={t}USDT"),
                'bybit': self._http_session.get(f"https://api.bybit.com/v5/market/tickers?category=linear&symbol={t}USDT"),
                'bybit_s': self._http_session.get(f"https://api.bybit.com/v5/market/tickers?category=spot&symbol={t}USDT"),
                'okx_t': self._http_session.get(f"https://www.okx.com/api/v5/market/ticker?instId={t}-USDT-SWAP"),
                'okx_f': self._http_session.get(f"https://www.okx.com/api/v5/public/funding-rate?instId={t}-USDT-SWAP"),
                'okx_s': self._http_session.get(f"https://www.okx.com/api/v5/market/ticker?instId={t}-USDT"),
                'bitget': self._http_session.get(f"https://api.bitget.com/api/v2/mix/market/ticker?symbol={t}USDT&productType=USDT-FUTURES"),
                'bitget_s': self._http_session.get(f"https://api.bitget.com/api/v2/spot/market/tickers?symbol={t}USDT"),
                'bingx': self._http_session.get(f"https://open-api.bingx.com/openApi/swap/v2/quote/ticker?symbol={t}-USDT"),
                'bingx_f': self._http_session.get(f"https://open-api.bingx.com/openApi/swap/v2/quote/premiumIndex?symbol={t}-USDT"),
                'bingx_s': self._http_session.get(f"https://open-api.bingx.com/openApi/spot/v1/market/ticker?symbol={t}-USDT"),
            }
            
            # Запускаем все параллельно
            responses = await asyncio.gather(*tasks.values(), return_exceptions=True)
            resp_dict = dict(zip(tasks.keys(), responses))
            
            # Обрабатываем MEXC
            try:
                if not isinstance(resp_dict['mexc_d'], Exception) and not isinstance(resp_dict['mexc_t'], Exception):
                    if resp_dict['mexc_d'].status == 200 and resp_dict['mexc_t'].status == 200:
                        mexc_d = await resp_dict['mexc_d'].json()
                        mexc_t = await resp_dict['mexc_t'].json()
                        mexc_s = await resp_dict['mexc_s'].json() if not isinstance(resp_dict['mexc_s'], Exception) and resp_dict['mexc_s'].status == 200 else None
                        self._process_mexc_data(mexc_d, mexc_t, mexc_s)
            except: pass
            
            # Обрабатываем GATE
            try:
                if not isinstance(resp_dict['gate_d'], Exception) and not isinstance(resp_dict['gate_t'], Exception):
                    if resp_dict['gate_d'].status == 200 and resp_dict['gate_t'].status == 200:
                        gate_d = await resp_dict['gate_d'].json()
                        gate_t = await resp_dict['gate_t'].json()
                        gate_s = await resp_dict['gate_s'].json() if not isinstance(resp_dict['gate_s'], Exception) and resp_dict['gate_s'].status == 200 else None
                        self._process_gate_data(gate_d, gate_t, gate_s)
            except: pass
            
            # Обрабатываем BINANCE
            try:
                if not isinstance(resp_dict['bin_p'], Exception) and not isinstance(resp_dict['bin_t'], Exception):
                    if resp_dict['bin_p'].status == 200 and resp_dict['bin_t'].status == 200:
                        bin_p = await resp_dict['bin_p'].json()
                        bin_t = await resp_dict['bin_t'].json()
                        bin_s = await resp_dict['bin_s'].json() if not isinstance(resp_dict['bin_s'], Exception) and resp_dict['bin_s'].status == 200 else None
                        self._process_binance_data(bin_p, bin_t, bin_s)
            except: pass
            
            # Обрабатываем BYBIT
            try:
                if not isinstance(resp_dict['bybit'], Exception):
                    if resp_dict['bybit'].status == 200:
                        bybit = await resp_dict['bybit'].json()
                        bybit_s = await resp_dict['bybit_s'].json() if not isinstance(resp_dict['bybit_s'], Exception) and resp_dict['bybit_s'].status == 200 else None
                        self._process_bybit_data(bybit, bybit_s)
            except: pass
            
            # Обрабатываем OKX
            try:
                if not isinstance(resp_dict['okx_t'], Exception) and not isinstance(resp_dict['okx_f'], Exception):
                    if resp_dict['okx_t'].status == 200 and resp_dict['okx_f'].status == 200:
                        okx_t = await resp_dict['okx_t'].json()
                        okx_f = await resp_dict['okx_f'].json()
                        okx_s = await resp_dict['okx_s'].json() if not isinstance(resp_dict['okx_s'], Exception) and resp_dict['okx_s'].status == 200 else None
                        self._process_okx_data(okx_t, okx_f, okx_s)
            except: pass
            
            # Обрабатываем BITGET
            try:
                if not isinstance(resp_dict['bitget'], Exception):
                    if resp_dict['bitget'].status == 200:
                        bitget = await resp_dict['bitget'].json()
                        bitget_s = await resp_dict['bitget_s'].json() if not isinstance(resp_dict['bitget_s'], Exception) and resp_dict['bitget_s'].status == 200 else None
                        self._process_bitget_data(bitget, bitget_s)
            except: pass
            
            # Обрабатываем BINGX
            try:
                if not isinstance(resp_dict['bingx'], Exception):
                    if resp_dict['bingx'].status == 200:
                        bingx = await resp_dict['bingx'].json()
                        bingx_f = await resp_dict['bingx_f'].json() if not isinstance(resp_dict['bingx_f'], Exception) and resp_dict['bingx_f'].status == 200 else {}
                        bingx_s = await resp_dict['bingx_s'].json() if not isinstance(resp_dict['bingx_s'], Exception) and resp_dict['bingx_s'].status == 200 else None
                        self._process_bingx_data(bingx, bingx_f, bingx_s)
            except: pass
            
            # Обновляем заголовок окна
            self._update_window_title()
            
        except Exception as e:
            print(f"DEBUG: Async fetch error: {e}")

    def _fetch_and_update_position_limit(self) -> None:
        """Обертка для вызова из QTimer - запускает async версию"""
        self._run_async_in_thread(self._fetch_all_exchanges_info_async())

    def _fetch_all_exchanges_info(self) -> None:
        """Параллельный опрос всех бирж для меню INFO"""
        t = self.token.upper()
        try:
            with ThreadPoolExecutor(max_workers=8) as executor:
                futures = {}
                
                # 1. MEXC (Futures + Spot)
                futures['mexc_d'] = executor.submit(requests.get, "https://contract.mexc.com/api/v1/contract/detail", timeout=2)
                futures['mexc_t'] = executor.submit(requests.get, "https://contract.mexc.com/api/v1/contract/ticker", timeout=2)
                futures['mexc_s'] = executor.submit(requests.get, f"https://api.mexc.com/api/v3/ticker/24hr?symbol={t}USDT", timeout=2)
                
                # 2. GATE (Futures + Spot)
                futures['gate_d'] = executor.submit(requests.get, f"https://api.gateio.ws/api/v4/futures/usdt/contracts/{t}_USDT", timeout=2)
                futures['gate_t'] = executor.submit(requests.get, f"https://api.gateio.ws/api/v4/futures/usdt/tickers?contract={t}_USDT", timeout=2)
                futures['gate_s'] = executor.submit(requests.get, f"https://api.gateio.ws/api/v4/spot/tickers?currency_pair={t}_USDT", timeout=2)

                # 3. BINANCE (Futures + Spot)
                futures['bin_p'] = executor.submit(requests.get, f"https://fapi.binance.com/fapi/v1/premiumIndex?symbol={t}USDT", timeout=2)
                futures['bin_t'] = executor.submit(requests.get, f"https://fapi.binance.com/fapi/v1/ticker/24hr?symbol={t}USDT", timeout=2)
                futures['bin_s'] = executor.submit(requests.get, f"https://api.binance.com/api/v3/ticker/24hr?symbol={t}USDT", timeout=2)

                # 4. BYBIT (Futures + Spot)
                futures['bybit'] = executor.submit(requests.get, f"https://api.bybit.com/v5/market/tickers?category=linear&symbol={t}USDT", timeout=2)
                futures['bybit_s'] = executor.submit(requests.get, f"https://api.bybit.com/v5/market/tickers?category=spot&symbol={t}USDT", timeout=2)

                # 5. OKX (Futures + Spot)
                futures['okx_t'] = executor.submit(requests.get, f"https://www.okx.com/api/v5/market/ticker?instId={t}-USDT-SWAP", timeout=2)
                futures['okx_f'] = executor.submit(requests.get, f"https://www.okx.com/api/v5/public/funding-rate?instId={t}-USDT-SWAP", timeout=2)
                futures['okx_s'] = executor.submit(requests.get, f"https://www.okx.com/api/v5/market/ticker?instId={t}-USDT", timeout=2)

                # 6. BITGET (Futures + Spot)
                futures['bitget'] = executor.submit(requests.get, f"https://api.bitget.com/api/v2/mix/market/ticker?symbol={t}USDT&productType=USDT-FUTURES", timeout=2)
                futures['bitget_s'] = executor.submit(requests.get, f"https://api.bitget.com/api/v2/spot/market/tickers?symbol={t}USDT", timeout=2)

                # 7. BINGX (Futures + Spot)
                futures['bingx'] = executor.submit(requests.get, f"https://open-api.bingx.com/openApi/swap/v2/quote/ticker?symbol={t}-USDT", timeout=2)
                futures['bingx_f'] = executor.submit(requests.get, f"https://open-api.bingx.com/openApi/swap/v2/quote/premiumIndex?symbol={t}-USDT", timeout=2)
                futures['bingx_s'] = executor.submit(requests.get, f"https://open-api.bingx.com/openApi/spot/v1/market/ticker?symbol={t}-USDT", timeout=2)

                # --- PROCESS MEXC ---
                try:
                    d_r = futures['mexc_d'].result()
                    t_r = futures['mexc_t'].result()
                    s_r = futures['mexc_s'].result()
                    if d_r.status_code == 200 and t_r.status_code == 200:
                        self._process_mexc_data(d_r.json(), t_r.json(), s_r.json() if s_r.status_code == 200 else None)
                except Exception: pass

                # --- PROCESS GATE ---
                try:
                    d_res = futures['gate_d'].result()
                    t_res = futures['gate_t'].result()
                    s_res = futures['gate_s'].result()
                    if d_res.status_code == 200 and t_res.status_code == 200:
                        self._process_gate_data(
                            d_res.json(), 
                            t_res.json(), 
                            s_res.json() if s_res.status_code == 200 else None
                        )
                except Exception: pass

                # --- PROCESS BINANCE ---
                try:
                    p_res = futures['bin_p'].result()
                    t_res = futures['bin_t'].result()
                    s_res = futures['bin_s'].result()
                    if p_res.status_code == 200 and t_res.status_code == 200:
                        self._process_binance_data(
                            p_res.json(), 
                            t_res.json(),
                            s_res.json() if s_res.status_code == 200 else None
                        )
                except Exception: pass

                # --- PROCESS BYBIT ---
                try:
                    b_res = futures['bybit'].result()
                    bs_res = futures['bybit_s'].result()
                    if b_res.status_code == 200:
                        self._process_bybit_data(
                            b_res.json(),
                            bs_res.json() if bs_res.status_code == 200 else None
                        )
                except Exception: pass

                # --- PROCESS OKX ---
                try:
                    t_res = futures['okx_t'].result()
                    f_res = futures['okx_f'].result()
                    s_res = futures['okx_s'].result()
                    if t_res.status_code == 200:
                        self._process_okx_data(
                            t_res.json(), 
                            f_res.json() if f_res.status_code == 200 else {},
                            s_res.json() if s_res.status_code == 200 else None
                        )
                except Exception: pass

                # --- PROCESS BITGET ---
                try:
                    bg_res = futures['bitget'].result()
                    bgs_res = futures['bitget_s'].result()
                    if bg_res.status_code == 200:
                        self._process_bitget_data(
                            bg_res.json(),
                            bgs_res.json() if bgs_res.status_code == 200 else None
                        )
                except Exception: pass

                # --- PROCESS BINGX ---
                try:
                    bi_res = futures['bingx'].result()
                    bi_f_res = futures['bingx_f'].result()
                    bis_res = futures['bingx_s'].result()
                    if bi_res.status_code == 200:
                        self._process_bingx_data(
                            bi_res.json(), 
                            bi_f_res.json() if bi_f_res.status_code == 200 else {},
                            bis_res.json() if bis_res.status_code == 200 else None
                        )
                except Exception: pass

            self._update_window_title()
        except Exception: pass

    def _process_mexc_data(self, detail, ticker, spot_ticker=None):
        risk_vol = None; c_size = 1; fund = None; idx = None; lp = None; vol = None; next_fund = None; spot_vol = None
        target = self.token.upper()
        target_sym = f"{target}_USDT"
        
        # 1. Detail (Metadata)
        for c in detail.get('data', []):
            base = c.get('baseCoin', '').upper()
            sym = c.get('symbol', '').upper()
            if base == target or sym == target_sym:
                risk_vol = c.get('riskBaseVol')
                c_size = c.get('contractSize', 1)
                fund = c.get('fundingRate') or c.get('lastFundingRate')
                idx = c.get('indexPrice')
                next_fund = c.get('nextFundingTime') # ms
                break
                
        # 2. Ticker (Real-time)
        for t in ticker.get('data', []):
            if t.get('symbol') == target_sym:
                lp = t.get('lastPrice')
                vol = t.get('amount24') or t.get('amount24H')
                if idx is None: 
                    idx = t.get('indexPrice')
                # Ticker often has the most up-to-date funding rate
                if fund is None:
                    fund = t.get('fundingRate') or t.get('lastFundingRate')
                if next_fund is None:
                    next_fund = t.get('nextFundingTime')
                break
        
        # 3. Spot Volume
        if spot_ticker:
            if isinstance(spot_ticker, dict):
                spot_vol = spot_ticker.get('quoteVolume')
            elif isinstance(spot_ticker, list) and len(spot_ticker) > 0:
                for item in spot_ticker:
                    if item.get('symbol') == f"{target}USDT":
                        spot_vol = item.get('quoteVolume')
                        break

        # Сохраняем
        m = self._exchange_info['mexc']
        m['lp'] = float(lp) if lp else None
        m['vol'] = float(vol) if vol else None
        m['spot'] = float(spot_vol) if spot_vol else None
        m['fund'] = float(fund) if fund else None
        m['idx'] = float(idx) if idx else None
        m['next_fund'] = float(next_fund)/1000 if next_fund else None # convert ms to s
        
        if risk_vol and lp:
            m['pos'] = float(risk_vol) * float(c_size) * float(lp)
            self._risk_base_vol = float(risk_vol) # compat
            self._usd_str = f"{m['pos']/1000:.1f}k" if m['pos'] > 1000 else f"{m['pos']:.1f}"
        if risk_vol and lp:
            m['pos'] = float(risk_vol) * float(c_size) * float(lp)
            self._risk_base_vol = float(risk_vol) # compat
            self._usd_str = f"{m['pos']/1000:.1f}k" if m['pos'] > 1000 else f"{m['pos']:.1f}"

    def _process_gate_data(self, detail, ticker, spot_ticker=None):
        # Gate returns data differently
        m = self._exchange_info['gate']
        try:
            # Detail: {"name":"BTC_USDT", "funding_rate":"...", "index_price":"..."}
            m['fund'] = float(detail.get('funding_rate', 0))
            m['idx'] = float(detail.get('index_price', 0))
            m['next_fund'] = float(detail.get('funding_next_apply', 0)) # seconds
            
            # Ticker (Futures)
            t_data = {}
            if isinstance(ticker, dict):
                t_data = ticker
            elif isinstance(ticker, list) and len(ticker) > 0:
                t_data = ticker[0]
            
            m['lp'] = float(t_data.get('last') or t_data.get('last_price') or 0)
            m['vol'] = float(t_data.get('quote_volume') or t_data.get('volume_24h_quote') or 0)
            
            # Spot Vol
            if spot_ticker:
                # Gate Spot Ticker can be single dict or list
                s_data = spot_ticker[0] if isinstance(spot_ticker, list) and len(spot_ticker) > 0 else spot_ticker
                if isinstance(s_data, dict):
                    # For River/USDT: currency_pair is the key usually
                    m['spot'] = float(s_data.get('quote_volume') or s_data.get('last_24h_quote_volume') or 0)

            # В Gate лимиты позы зависят от уровня риска
            if m['vol'] > 0:
                m['pos'] = m['vol'] / 10 
            else:
                m['pos'] = None
        except Exception: pass

    def _process_binance_data(self, prem, ticker, spot_ticker=None):
        m = self._exchange_info['binance']
        try:
            # prem can be list or dict
            p_data = prem[0] if isinstance(prem, list) and len(prem) > 0 else prem
            t_data = ticker[0] if isinstance(ticker, list) and len(ticker) > 0 else ticker

            if isinstance(p_data, dict) and p_data.get('symbol'):
                f_val = p_data.get('lastFundingRate') or p_data.get('fundingRate')
                m['fund'] = float(f_val) if f_val is not None else None
                m['idx'] = float(p_data.get('indexPrice', 0))
                m['next_fund'] = float(p_data.get('nextFundingTime', 0)) / 1000
                
                now = time.time()
                if m['next_fund'] and m['next_fund'] < now:
                    period = 8 * 3600
                    m['next_fund'] = ((int(now) // period) + 1) * period
            
            if isinstance(t_data, dict) and t_data.get('symbol'):
                m['lp'] = float(t_data.get('lastPrice', 0))
                m['vol'] = float(t_data.get('quoteVolume', 0))
                m['pos'] = m['vol'] / 5 if m['vol'] > 0 else None
            
            # Spot Vol
            if spot_ticker:
                s_data = spot_ticker[0] if isinstance(spot_ticker, list) and len(spot_ticker) > 0 else spot_ticker
                if isinstance(s_data, dict):
                    m['spot'] = float(s_data.get('quoteVolume') or s_data.get('volume') or 0)
        except Exception: pass

    def _process_bybit_data(self, resp, spot_resp=None):
        m = self._exchange_info['bybit']
        try:
            if resp.get('retCode') == 0 and resp.get('result', {}).get('list'):
                data = resp['result']['list'][0]
                m['lp'] = float(data.get('lastPrice', 0))
                m['vol'] = float(data.get('turnover24h', 0))
                m['fund'] = float(data.get('fundingRate', 0))
                m['idx'] = float(data.get('indexPrice', 0))
                
                nft = data.get('nextFundingTime')
                if nft: m['next_fund'] = float(nft) / 1000
                m['pos'] = m['vol'] / 6 if m['vol'] > 0 else None
            
            # Spot Vol
            if spot_resp and spot_resp.get('retCode') == 0 and spot_resp.get('result', {}).get('list'):
                # In Bybit Spot turnover24h is quote volume
                s_data = spot_resp['result']['list'][0]
                m['spot'] = float(s_data.get('turnover24h') or s_data.get('volume24h') or 0)
        except Exception: pass

    def _process_okx_data(self, ticker, funding, spot_ticker=None):
        m = self._exchange_info['okx']
        try:
            # Ticker: {data: [{last, volCcy24h, ...}]}
            if ticker.get('data'):
                t = ticker['data'][0]
                m['lp'] = float(t.get('last', 0))
                m['vol'] = float(t.get('volCcy24h', 0)) # Volume in quote ccy (USDT)
            
            # Funding: {data: [{fundingRate, nextFundingTime}]}
            if funding.get('data'):
                f = funding['data'][0]
                m['fund'] = float(f.get('fundingRate', 0))
                nft = f.get('nextFundingTime')
                if nft: m['next_fund'] = float(nft) / 1000
            
            # Spot Vol
            if spot_ticker and spot_ticker.get('data'):
                m['spot'] = float(spot_ticker['data'][0].get('volCcy24h', 0))

            # Index is typically separate but we can skip if needed or use last
            if m['lp']: m['idx'] = m['lp'] # Approximation if no index endpoint
            
            if m['vol'] and m['vol'] > 0: m['pos'] = m['vol'] / 8
        except Exception: pass

    def _process_bitget_data(self, resp, spot_resp=None):
        m = self._exchange_info['bitget']
        try:
            # {data: [{last, quoteVolume, fundingRate, nextFundingTime, indexPrice}]}
            if resp.get('data'):
                d = resp['data'][0]
                m['lp'] = float(d.get('lastPr', 0))
                m['vol'] = float(d.get('quoteVolume', 0))
                m['fund'] = float(d.get('fundingRate', 0))
                m['idx'] = float(d.get('indexPrice', 0))
                nft = d.get('nextFundingTime')
                if nft: m['next_fund'] = float(nft) / 1000

                if m['vol'] > 0: m['pos'] = m['vol'] / 10
            
            # Spot Vol
            if spot_resp and spot_resp.get('data'):
                m['spot'] = float(spot_resp['data'][0].get('quoteVolume', 0))
        except Exception: pass

    def _process_bingx_data(self, ticker, premium, spot_ticker=None):
        m = self._exchange_info['bingx']
        try:
            # Ticker (Futures)
            if ticker.get('data'):
                d = ticker['data']
                m['lp'] = float(d.get('lastPrice', 0))
                m['vol'] = float(d.get('quoteVolume', 0))
                if m['vol'] > 0: m['pos'] = m['vol'] / 20

            # Premium Index (Futures)
            if premium.get('data'):
                p = premium['data']
                m['fund'] = float(p.get('lastFundingRate', 0))
                m['idx'] = float(p.get('indexPrice', 0))
                nft = p.get('nextFundingTime')
                if nft: m['next_fund'] = float(nft) / 1000
            
            # Spot Vol
            if spot_ticker and spot_ticker.get('data'):
                s_data = spot_ticker['data']
                # BingX returns ticks list or single dict
                if isinstance(s_data, dict):
                    ticks = s_data.get('ticks', [])
                    if ticks:
                        m['spot'] = float(ticks[0].get('quoteVolume') or ticks[0].get('amount') or 0)
                    else:
                        m['spot'] = float(s_data.get('quoteVolume') or s_data.get('amount') or 0)
        except Exception: pass



    def _on_range_changed_by_user(self) -> None:
        """Обработчик изменения диапазона - отключает auto-scale при ручном масштабировании"""
        # Если инициализация еще не завершена или это программное обновление - игнорируем
        # ✅ ДОБАВЛЕНО: self._auto_scaling_locked
        if not self._initial_setup_done or self._user_is_interacting or self._auto_scaling_locked:
            return
            
        # ✅ НОВОЕ: Если это зум колесиком - обновляем window_seconds и ПРЕРЫВАЕМ отключение авто-масштаба
        if self._is_wheel_interaction:
            try:
                (x_start, x_end), (y_start, y_end) = self._plot_widget.viewRange()
                
                # 1. Обработка X (масштаб времени)
                new_window = x_end - x_start
                if new_window > 0:
                    self.window_seconds = new_window
                
                # 2. Обработка Y (масштаб цены)
                new_y_span = y_end - y_start
                if new_y_span > 0:
                    self._manual_y_span = new_y_span
                    self._auto_fit_y = False
                    
                # Сбрасываем флаг сразу
                self._is_wheel_interaction = False
                return
            except Exception:
                pass

        # Отключаем auto-scale когда пользователь меняет масштаб/позицию (ЛКМ/ПКМ)
        self._auto_scale_enabled = False

        if self._candlestick_mode:
            try:
                (x_left, x_right), _ = self._plot_widget.viewRange()
                self._candles_history_item.set_visible_range(x_left, x_right)
            except Exception:
                pass

        # ✅ ДИНАМИЧЕСКАЯ ИСТОРИЯ: Проверяем нужно ли подгрузить еще данных
        if not self._all_history_loaded and not self._is_loading_more and math.isfinite(self._earliest_timestamp):
            try:
                (x_start, x_end), _ = self._plot_widget.viewRange()
                # Если левая граница окна близка к началу данных (запас 5% от текущего окна или 60 сек)
                threshold = self._earliest_timestamp + max(60, (x_end - x_start) * 0.05)
                
                if x_start < threshold:
                    self._is_loading_more = True
                    # Вызываем контроллер для загрузки порции старых данных
                    if hasattr(self, 'controller') and self.controller:
                        self.controller._load_more_history(self._earliest_timestamp)
            except Exception as e:
                print(f"DEBUG: Error in lazy load check: {e}")

    def clear_all_data(self) -> None:
        """Очистка всех данных графиков и сброс состояния."""
        for curve in self._curves.values():
            curve.clear()
        self._candle_series.clear()
        self._candles_history_item.clear()
        self._last_candle_item.update()
        self._history_snapshots.clear()
        self._last_timestamp = 0.0
        self._last_prices.clear()
        self._update_view(0.0, {})

    def update_visibility(self, update: VisibilityUpdate) -> None:
        """Update visibility of curves and the chart itself based on the received update."""
        # 1. Update overall chart visibility and display settings
        was_visible = getattr(self, '_is_visible', True)
        self._is_visible = update.visibility.get("is_visible", True)
        
        # Update on-the-fly settings sent from UI
        self.enable_label_stacking = update.visibility.get("label_stacking", self.enable_label_stacking)
        self._show_names = update.visibility.get("show_names", self._show_names)
        
        if self._is_visible and not was_visible:
            self._needs_redraw = True
            self._update_info_timers()

        # 2. Update individual exchanges visibility
        for exchange, visible in update.visibility.items():
            if exchange == "is_visible": continue
            
            # Update curve visibility
            curve = self._curves.get(exchange.lower())
            if curve:
                curve.curve.setVisible(visible)
            
            if not visible:
                label = self.price_labels.get(exchange.lower())
                if label: label.setVisible(False)
                line = self.price_lines.get(exchange.lower())
                if line: line.setVisible(False)
        
            # Sync context menu check states
            action = self._exch_actions.get(exchange.lower())
            if action:
                action.blockSignals(True)
                action.setChecked(visible)
                self._refresh_exchange_action_icon(exchange.lower())
                action.blockSignals(False)

        # Force redraw
        self._update_view(self._last_timestamp, {})

    def _refresh_exchange_action_icon(self, exchange: str):
        """Updates the icon for an exchange action to show both color and check state."""
        action = self._exch_actions.get(exchange.lower())
        if not action: return
        
        color_tuple = self.COLOR_MAP.get(exchange.lower(), (255, 255, 255))
        checked = action.isChecked()
        
        # Create a pixmap with status indicator
        pixmap = QtGui.QPixmap(24, 16)
        pixmap.fill(QtCore.Qt.transparent)
        
        painter = QtGui.QPainter(pixmap)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        
        # Draw color square
        painter.setBrush(QtGui.QColor(*color_tuple))
        painter.setPen(QtGui.QPen(QtCore.Qt.black, 0.5))
        painter.drawRect(0, 2, 12, 12)
        
        # Draw checkmark or empty box if needed for clarity
        if checked:
            # Draw a simple checkmark on the right side
            painter.setPen(QtGui.QPen(QtGui.QColor(0, 255, 0), 2))
            painter.drawLine(15, 8, 18, 11)
            painter.drawLine(18, 11, 23, 4)
        else:
            # Draw a small red X or just leave empty
            painter.setPen(QtGui.QPen(QtGui.QColor(255, 0, 0), 2))
            painter.drawLine(16, 4, 22, 12)
            painter.drawLine(22, 4, 16, 12)
            
        painter.end()
        action.setIcon(QtGui.QIcon(pixmap))

    def _toggle_exchange_visibility(self, exchange: str, visible: bool) -> None:
        """Toggle visibility of a specific exchange from the context menu."""
        # Update curve visibility
        curve = self._curves.get(exchange.lower())
        if curve:
            curve.curve.setVisible(visible)
            if visible:
                curve.redraw()
        
        # Update label and line visibility
        if not visible:
            label = self.price_labels.get(exchange.lower())
            if label:
                label.setVisible(False)
            line = self.price_lines.get(exchange.lower())
            if line:
                line.setVisible(False)
        
        # Update icon to show status
        self._refresh_exchange_action_icon(exchange.lower())
        
        # Force redraw/update view
        self._update_view(self._last_timestamp, self._last_prices)

    def _throttled_redraw(self):
        """Отрисовка по таймеру (не чаще 60 раз в секунду)."""
        # --- [UNIFIED CYCLE BEGIN] ---
        # 1. Опрашиваем новые данные сразу перед отрисовкой
        if hasattr(self, 'controller') and self.controller:
            self.controller._poll()
        # --- [UNIFIED CYCLE END] ---

        # Всегда уведомляем окно спредов, даже если главный график скрыт
        if hasattr(self, '_spread_notif_count'):
            self._spread_notif_count += 1
        else:
            self._spread_notif_count = 0
            
        # Обновляем спреды каждые 2 кадра (60Гц при 120 FPS)
        if self._spread_notif_count % 2 == 0:
            self._notify_spread_window(self._last_timestamp, self._last_prices)

        # Stop rendering completely if we are embedded but not currently visible
        if not getattr(self, '_is_visible', True):
            return

        # Обновляем все кривые и вид в каждом кадре для плавности движения и меток
        now = time.time()
        for curve in self._curves.values():
            curve.redraw(current_time=now)

        # Обновляем вид (Axes/Range/Annotations) используя строго системное время
        self._update_view(now, self._last_prices)
        self._needs_redraw = False

    def _update_info_timers(self):
        """Ежесекундное обновление таймеров в меню INFO"""
        if hasattr(self, 'info_table') and self.info_table.isVisible():
             self.info_table.update_timers(self._exchange_info)

    def consume_snapshot(self, snapshot: PriceSnapshot, redraw: bool = True) -> None:
        self._history_snapshots.append(snapshot)
        
        # ✅ ЗАЩИТА: Время должно только идти вперед
        if snapshot.timestamp > self._last_timestamp:
            self._last_timestamp = snapshot.timestamp
            
        timestamp = snapshot.timestamp
        if timestamp < self._earliest_timestamp:
            self._earliest_timestamp = timestamp
            
        prices = snapshot.prices
        self._last_prices.update(prices)
        
        # Записываем данные в NumPy буферы (всегда, даже если скрыто)
        for ex_name, price in prices.items():
            curve = self._curves.get(ex_name)
            if curve:
                curve.append(timestamp, price, redraw=False)

        candle_price = self._candle_series.select_price(prices)
        if candle_price is not None:
            closed_candle = self._candle_series.append_price(timestamp, candle_price)
            if closed_candle:
                self._candles_history_item.mark_dirty()
            self._last_candle_item.update()

        if redraw:
            # Вместо мгновенной отрисовки ставим флаг для троттлера
            self._needs_redraw = True
            
        if hasattr(snapshot, 'dex_liquidity') and snapshot.dex_liquidity is not None:
            if self._dex_liquidity != snapshot.dex_liquidity:
                self._dex_liquidity = snapshot.dex_liquidity
                self._needs_title_update = True
                
        if hasattr(snapshot, 'dex_volume') and snapshot.dex_volume is not None:
            if self._dex_volume != snapshot.dex_volume:
                self._dex_volume = snapshot.dex_volume
                self._needs_title_update = True

        if getattr(self, '_needs_title_update', False):
            self._update_window_title()
            self._needs_title_update = False

    def load_history(self, history_data: Dict[str, List] | HistoryMarker):
        """Заполняет график историческими данными с сервера."""
        if isinstance(history_data, HistoryMarker):
             return

        history_dict = history_data
        if not history_dict:
            self._all_history_loaded = True
            self._is_loading_more = False
            return

        is_lazy = history_dict.get('_is_lazy', False)
        if not is_lazy:
            self._auto_scaling_locked = True
        
        try:
            # Считаем общее кол-во точек для лога
            point_count = sum(len(pts) for pts in history_dict.values() if isinstance(pts, list))

            if point_count == 0 and is_lazy:
                self._all_history_loaded = True
                self._is_loading_more = False
                return

            # Обновляем общую границу истории (earliest_timestamp)
            found_earliest = []
            for pts in history_dict.values():
                if isinstance(pts, list) and pts:
                    ts_only = [p[0] for p in pts if p[0] > 1000000000]
                    if ts_only: found_earliest.append(min(ts_only))
            
            if found_earliest:
                chunk_min = np.min(found_earliest)
                if chunk_min < self._earliest_timestamp:
                    self._earliest_timestamp = chunk_min

            # Обработка каждой биржи
            for ex, points in history_dict.items():
                if not isinstance(points, list): continue
                curve = self._curves.get(ex.lower())
                if not curve: continue
                
                valid_ps = [p for p in points if len(p) >= 2 and p[0] > 1000000000]
                if not valid_ps: continue
                
                # NumPy загрузка (уже реализована в PriceCurve)
                curve.load_points([p[0] for p in valid_ps], [p[1] for p in valid_ps], redraw=False)
                
                # Обновляем кэш последних цен
                if curve.count > 0:
                     last_val = curve.values[curve.count - 1]
                     if ex not in self._last_prices or not is_lazy:
                         self._last_prices[ex] = last_val
            
            # Build candle history from merged exchange prices
            merged_points = []
            for ex, points in history_dict.items():
                if not isinstance(points, list):
                    continue
                for point in points:
                    if len(point) < 2:
                        continue
                    ts, price = point[0], point[1]
                    if ts <= 1000000000 or not math.isfinite(price) or price <= 0:
                        continue
                    merged_points.append((float(ts), ex.lower(), float(price)))
            if merged_points:
                merged_points.sort(key=lambda item: item[0])
                last_prices = {}
                for ts, ex, price in merged_points:
                    last_prices[ex] = price
                    selected_price = self._candle_series.select_price(last_prices)
                    if selected_price is not None:
                        self._candle_series.append_price(ts, selected_price)
                self._candle_series._close_current_bucket()
                if self._candlestick_mode:
                    self._candles_history_item.mark_dirty()

            # Заставляем график перерисоваться один раз после всей пачки истории
            self._needs_redraw = True
            
        except Exception as e:
            print(f"DEBUG: Error loading history: {e}")
            import traceback
            traceback.print_exc()
        finally:
            self._is_loading_more = False
            self._auto_scaling_locked = False
            if hasattr(self, 'controller'):
                 self.controller._history_loading = False
            
            if not is_lazy:
                # ✅ НОВОЕ: Включаем авто-масштаб ПЕРЕД обновлением вида (только для первой прогрузки)
                self._auto_scale_enabled = True
                self._update_view(self._last_timestamp, self._last_prices)
            
            try:
                print(f"DEBUG: [Chart] {'Lazy ' if is_lazy else ''}History load complete for {self.token}. Earliest TS now: {self._earliest_timestamp}")
            except Exception:
                pass

    def finalize_updates(self, extend_to_now: bool = True) -> None:
        """Finalize batch updates by redrawing all curves and updating view."""
        # Use current time for real-time view movement
        now = time.time() if extend_to_now else None
            
        # Redraw all curves that are visible
        for curve in self._curves.values():
            if curve.curve.isVisible():
                curve.redraw(current_time=now)
                
        self._update_view(now if now is not None else self._last_timestamp, self._last_prices)
        if self._history_snapshots:
            last_snap = self._history_snapshots[-1]
            # Use aggregated _last_prices to ensure Fair/Spot/DEX prices are included
            self._notify_spread_window(last_snap.timestamp, self._last_prices)


    def _update_view(self, timestamp: float, prices: Dict[str, float]) -> None:
        # Устанавливаем флаг что это программное обновление
        self._user_is_interacting = True
        
        # Обновляем X диапазон только если auto-scale включен
        if self._auto_scale_enabled:
            # ✅ Адаптивное окно X: показывает только реальную историю
            # Находим самую раннюю точку среди ВИДИМЫХ кривых
            earliest_timestamp = timestamp
            for curve in self._curves.values():
                if not curve.curve.isVisible() or curve.count == 0:
                    continue
                earliest_timestamp = min(earliest_timestamp, curve.timestamps[0])
            
            # Левая граница = max(самая ранняя точка, текущее время - window_seconds)
            # Это гарантирует что при открытии графика показывается только реальная история
            right_offset = self.window_seconds * self.right_offset_ratio
            right = timestamp + right_offset
            left = max(earliest_timestamp, right - self.window_seconds)
            
            if left < 0:
                left = 0.0
            
            self._plot_widget.setXRange(left, right, padding=0.0)

            # ✅ ВЕКТОРНАЯ ИЛИ СВЕЧНАЯ ОПТИМИЗАЦИЯ Y-диапазона
            y_min = None
            y_max = None
 
            if self._candlestick_mode:
                y_min, y_max = self._get_visible_candle_price_range(left, right)
            else:
                for curve in self._curves.values():
                    if not curve.curve.isVisible() or curve.count == 0:
                        continue
                     
                    # NumPy-массивы
                    ts = curve.timestamps[:curve.count]
                    vals = curve.values[:curve.count]
                     
                    # np.searchsorted в разы быстрее bisect
                    start_idx = np.searchsorted(ts, left)
                    end_idx = np.searchsorted(ts, right, side='right')
                     
                    if start_idx >= end_idx or start_idx >= curve.count:
                        continue
                     
                    # Берем срез (это view, а не копия!)
                    visible_slice = vals[start_idx:end_idx]
                    if visible_slice.size > 0:
                        local_min = visible_slice.min()
                        local_max = visible_slice.max()
                        y_min = local_min if y_min is None else min(y_min, local_min)
                        y_max = local_max if y_max is None else max(y_max, local_max)

            if y_min is not None and y_max is not None:
                if self._auto_fit_y:
                    # Стандартный автоподбор: вписываем все данные с отступом
                    if y_max == y_min:
                        padding = max(abs(y_min) * self._y_range_padding, 1e-9)
                        new_y_min, new_y_max = y_min - padding, y_max + padding
                    else:
                        span = y_max - y_min
                        padding = span * self._y_range_padding
                        new_y_min, new_y_max = y_min - padding, y_max + padding

                    # ОПТИМИЗАЦИЯ: Обновляем YRange всегда для идеальной точности (убрали порог 2%)
                    self._plot_widget.setYRange(new_y_min, new_y_max, padding=0.0)
                else:
                    # Ручной зум Y: сохраняем выбранный пользователем span, но центрируем по данным
                    y_mid = (y_min + y_max) / 2
                    half_span = self._manual_y_span / 2
                    self._plot_widget.setYRange(y_mid - half_span, y_mid + half_span, padding=0.0)
        
        # Сбрасываем флаг взаимодействия
        self._user_is_interacting = False
        
        self._last_timestamp = timestamp
        self._last_prices.update(prices)
        
        self._update_window_title()
        self._update_price_annotations(prices)
        self._update_spread_panel(prices)

    def _update_window_title(self) -> None:
        """Централизованное обновление заголовка окна и меню INFO. Троттлинг до 5 Гц."""
        now = time.time()
        if not hasattr(self, '_last_title_update'):
            self._last_title_update = 0
            
        if now - self._last_title_update < 0.2: # Обновляем заголовок не чаще 5 раз в секунду
            return
        self._last_title_update = now
        
        try:
            # ✅ ОПТИМИЗАЦИЯ: Кэш чек (включаем ликвидность, объем и инфо о биржах)
            current_vals = (self._dex_liquidity, self._dex_volume, str(self._exchange_info))
            if hasattr(self, '_prev_info_vals') and self._prev_info_vals == current_vals:
                 return
            self._prev_info_vals = current_vals

            title_parts = [self.token]
            
            # 1. Ликвидность и Объем DEX
            dex_parts = []
            if self._dex_liquidity is not None:
                liq_formatted = self._format_liquidity_short(self._dex_liquidity)
                dex_parts.append(f"Liq: ${liq_formatted}")
            if self._dex_volume is not None:
                vol_formatted = self._format_liquidity_short(self._dex_volume)
                dex_parts.append(f"Vol: ${vol_formatted}")
                
            if dex_parts:
                title_parts.append(f"DEX ({' | '.join(dex_parts)})")
                
            # 2. Позиция MEXC (для заголовка)
            m = self._exchange_info.get('mexc', {})
            if m.get('pos'):
                pos_val = self._format_liquidity_short(m['pos'])
                title_parts.append(f"MEXC: ${pos_val}")
                
            new_title = " | ".join(title_parts)
            QtCore.QMetaObject.invokeMethod(self, "setWindowTitle", QtCore.Qt.QueuedConnection, QtCore.Q_ARG(str, new_title))
            
            if hasattr(self, 'info_table') and self.info_table:
                self.info_table.update_dashboard(
                    self.token, 
                    self._dex_liquidity, 
                    self._exchange_info, 
                    self._format_liquidity_short,
                    dex_vol=self._dex_volume
                )
        except Exception: pass
        except Exception:
            pass 

    @staticmethod
    def _format_liquidity_short(vol: float) -> str:
        """Форматирует число в короткую строку (2.1M, 500k и т.д.)"""
        try:
            val = float(vol)
            if val >= 1_000_000:
                return f"{val / 1_000_000:.1f}M"
            if val >= 1_000:
                return f"{val / 1_000:.1f}k"
            return f"{val:.0f}"
        except (ValueError, TypeError):
            return "0"

    def _update_price_annotations(self, prices: Dict[str, float]) -> None:
        try:
            (x_left, x_right), (y_bottom, y_top) = self._plot_widget.viewRange()
        except Exception:
            return

        x_span = x_right - x_left
        if not math.isfinite(x_span) or x_span == 0:
            x_span = 1.0
        # Позиция меток в центре графика
        label_x = (x_left + x_right) / 2.0

        # ✅ FIX: Пиксельный размер для предотвращения нахлеста меток цен
        view_box = self._plot_widget.getPlotItem().getViewBox()
        pixel_size = view_box.viewPixelSize()
        if not pixel_size:
            return
            
        # ✅ FIX: Динамический отступ на основе размера шрифта
        # Если стекинг выключен - ставим минимальный отступ (почти 0), чтобы метки могли накладываться
        if self.enable_label_stacking:
            # 3.0x от размера шрифта дает хороший баланс между компактностью и читаемостью
            min_spacing_data = pixel_size[1] * (PYQT_CHART_PRICE_FONT_SIZE * 3.0)
        else:
            min_spacing_data = pixel_size[1] * 1.0 # Минимальный отступ (1 пиксель)

        # Собираем видимые метки для сортировки и раздвигания
        active_entries = []
        for exchange, label in self.price_labels.items():
            price = prices.get(exchange)
            curve = self._curves.get(exchange)
            
            if price is None or not curve or not curve.curve.isVisible():
                label.setVisible(False)
                line = self.price_lines.get(exchange)
                if line:
                    line.setVisible(False)
                continue
            
            active_entries.append({
                'exchange': exchange,
                'price': price,
                'label': label,
                'line': self.price_lines.get(exchange),
                'curve': curve
            })

        if not active_entries:
            self._price_axis.update_prices({})
            return

        # Сортируем по цене сверху вниз
        active_entries.sort(key=lambda x: x['price'], reverse=True)

        # ✅ АЛГОРИТМ РАЗДВИГАНИЯ (Dynamic Stacking)
        # Проходим сверху вниз и корректируем позиции, если они слишком близки
        last_y = None
        axis_data: Dict[str, tuple] = {}  # {exchange: (target_y, price, rgb)} for PriceAxisItem
        for entry in active_entries:
            target_y = entry['price']
            
            if last_y is not None:
                # Если текущая метка наезжает на предыдущую (которая выше)
                if last_y - target_y < min_spacing_data:
                    target_y = last_y - min_spacing_data
            
            # Обновляем визуальные элементы
            exchange = entry['exchange']
            price_val = entry['price']
            label = entry['label']
            line = entry['line']
            
            # Axis draws the label — collect for PriceAxisItem below
            
            if line:
                # Draw dashed line from last data point to right edge
                entry_curve = entry['curve']
                last_ts = entry_curve.timestamps[entry_curve.count - 1] if entry_curve.count > 0 else x_right
                line.setData([last_ts, x_right], [price_val, price_val])
                line.setVisible(True)

            # Accumulate data for PriceAxisItem
            rgb = self.COLOR_MAP.get(exchange, (200, 200, 200))
            axis_data[exchange] = (target_y, price_val, rgb)

            last_y = target_y

        # Feed stacked positions to the custom right axis so it draws colored labels
        self._price_axis.update_prices(axis_data, PYQT_CHART_PRICE_FONT_SIZE, show_names=self._show_names)

    def _update_spread_panel(self, prices: Dict[str, float]) -> None:
        entries = []
        # Only include visible exchanges
        exchanges = []
        for ex in self.COLOR_MAP.keys():
            if ex in prices:
                curve = self._curves.get(ex)
                if curve and curve.curve.isVisible():
                    exchanges.append(ex)
        
        for i in range(len(exchanges)):
            for j in range(i + 1, len(exchanges)):
                ex1 = exchanges[i]
                ex2 = exchanges[j]
                p1 = prices.get(ex1)
                p2 = prices.get(ex2)
                if p1 is None or p2 is None or not math.isfinite(p1) or p1 == 0:
                    continue
                spread = ((p2 - p1) / p1) * 100
                entries.append((abs(spread), spread, ex1, ex2))

        entries.sort(key=lambda item: item[0], reverse=True)

        try:
            (x_left, x_right), (y_bottom, y_top) = self._plot_widget.viewRange()
        except Exception:
            return

        x_span = x_right - x_left
        y_span = y_top - y_bottom
        if not math.isfinite(x_span) or x_span == 0:
            x_span = 1.0
        if not math.isfinite(y_span) or y_span == 0:
            y_span = 1.0

        base_x = x_left + x_span * 0.02
        
        # ✅ FIX: Динамический отступ и шаг в зависимости от размера шрифта
        view_box = self._plot_widget.getPlotItem().getViewBox()
        pixel_size = view_box.viewPixelSize()
        if pixel_size:
            font_scale = PYQT_CHART_SPREAD_FONT_SIZE
            pixel_spacing_data = pixel_size[1] * (font_scale * 3.5)
            # Сдвигаем всё ниже: отступ кнопки 4.5х, отступ списка 8.5х
            toggle_offset_data = pixel_size[1] * (font_scale * 4.5)
            top_offset_data = pixel_size[1] * (font_scale * 8.5)
        else:
            pixel_spacing_data = y_span * 0.05
            toggle_offset_data = y_span * 0.05
            top_offset_data = y_span * 0.08
            
        start_y = y_top - top_offset_data
        
        # ✅ Обновляем кнопку переключения
        # ✅ FIX: Оптимизация - обновляем текст только при изменении состояния
        # Храним последнее состояние, чтобы не вызывать дорогой setHtml каждый кадр
        if not hasattr(self, '_last_collapsed_state') or self._last_collapsed_state != self._spread_panel_collapsed:
            self.spread_toggle_item.setHtml(self._get_toggle_html(self._spread_panel_collapsed))
            self._last_collapsed_state = self._spread_panel_collapsed
        self.spread_toggle_item.setPos(base_x, y_top - toggle_offset_data)
        self.spread_toggle_item.setVisible(True)

        for index, item in enumerate(self.spread_text_items):
            # Если панель свернута - скрываем все элементы
            if self._spread_panel_collapsed:
                item.setVisible(False)
                continue

            if index < len(entries):
                abs_spread, _, ex1, ex2 = entries[index]
                ex1_color = "".join([f"{c:02x}" for c in self.COLOR_MAP.get(ex1, (200, 200, 200))])
                html_text = (
                    f'<div style="font-size: {PYQT_CHART_SPREAD_FONT_SIZE}pt; font-weight: bold; '
                    f'background-color: rgba(0, 0, 0, 200); padding: 2px 5px; border-radius: 4px; '
                    f'color: #{ex1_color};">'
                    f'{ex1.upper()} vs {ex2.upper()}: {abs_spread:.2f}%'
                    f'</div>'
                )
                # ОПТИМИЗАЦИЯ: Кешируем HTML
                if not hasattr(item, '_last_html_cache') or item._last_html_cache != html_text:
                    item.setHtml(html_text)
                    item._last_html_cache = html_text
                
                # Позиционируем с учетом фиксированного пиксельного шага и отступа под кнопкой
                # Добавляем 1 к индексу, так как на 0-й позиции (условно) кнопка
                y_pos = start_y - (index + 1) * pixel_spacing_data
                item.setPos(base_x, y_pos)
                item.setVisible(True)
            else:
                item.setVisible(False)

    def _update_ruler(self, current_x: float, current_y: float) -> None:
        """Обновление данных и UI линейки"""
        if not self._ruler_active or self._ruler_start_point is None:
            return
            
        try:
            start_x, start_y = self._ruler_start_point
            
            # Обновляем линию
            self._ruler_line.setData([start_x, current_x], [start_y, current_y])
            self._ruler_line.setVisible(True)
            
            # Обновляем конечный маркер
            self._ruler_end_marker.setData([current_x], [current_y])
            self._ruler_end_marker.setVisible(True)
            
            # Расчет разницы
            delta_y = current_y - start_y
            perc_y = (delta_y / start_y) * 100 if start_y != 0 else 0
            delta_x = current_x - start_x
            
            # Форматирование времени
            abs_delta_x = abs(delta_x)
            if abs_delta_x >= 60:
                time_str = f"{abs_delta_x/60:.1f} min"
            else:
                time_str = f"{abs_delta_x:.0f} sec"
                
            # Форматирование текста
            color_y = "#00FF00" if delta_y >= 0 else "#FF4444"
            label_html = (
                f'<div style="text-align: center; font-size: 10pt; font-weight: bold; background-color: rgba(30, 30, 30, 230); border-radius: 6px; border: 1px solid #3399FF; padding: 4px 8px; color: white;">'
                f'<div style="color: {color_y}; margin-bottom: 2px;">{perc_y:+.2f}% ({delta_y:+.6f})</div>'
                f'<div style="color: #AAAAAA; font-size: 9pt; font-weight: normal;">{time_str}</div>'
                f'</div>'
            )
            
            self._ruler_label.setHtml(label_html)
            
            # Позиционируем метку
            mid_x = (start_x + current_x) / 2
            mid_y = (start_y + current_y) / 2
            
            # Сдвиг метки
            view_range = self._plot_widget.viewRange()
            y_span = view_range[1][1] - view_range[1][0]
            label_y_offset = y_span * 0.05 if current_y >= start_y else -y_span * 0.1
            self._ruler_label.setPos(mid_x, mid_y + label_y_offset)
            self._ruler_label.setVisible(True)
        except Exception as e:
            # Небольшой дебаг в консоль воркера (будет в логах)
            print(json.dumps({"type": "debug", "msg": f"Ruler Update Error: {str(e)}"}), flush=True)

    def _on_mouse_moved(self, pos) -> None:
        """Обработчик движения мыши для crosshair и линейки"""
        self._disable_auto_close_on_interaction()
        
        if not self.crosshair_enabled and not self._ruler_active:
            return
        
        try:
            # Проверяем, находится ли курсор в области графика
            if self._plot_widget.sceneBoundingRect().contains(pos):
                mouse_point = self._plot_widget.getPlotItem().vb.mapSceneToView(pos)
                x = mouse_point.x()
                y = mouse_point.y()
                
                # 1. Обновление Crosshair (если включен)
                if self.crosshair_enabled:
                    # Обновляем позиции линий
                    self.vLine.setPos(x)
                    self.hLine.setPos(y)
                    
                    # Показываем линии
                    self.vLine.setVisible(True)
                    self.hLine.setVisible(True)
                    
                    # Получаем границы видимой области
                    try:
                        (x_left, x_right), (y_bottom, y_top) = self._plot_widget.viewRange()
                        
                        # Метка цены на правой стороне графика (внутри области)
                        x_span = x_right - x_left
                        price_text = f"{y:.6f}"
                        self.price_label.setText(price_text)
                        label_x = x_right - x_span * 0.01
                        self.price_label.setPos(label_x, y)
                        self.price_label.setVisible(True)
                        
                        # Метка времени на нижней части графика (внутри области)
                        try:
                            time_str = datetime.fromtimestamp(x).strftime('%H:%M:%S')
                        except (ValueError, OSError):
                            time_str = "N/A"
                        
                        y_span = y_top - y_bottom
                        self.time_label.setText(time_str)
                        label_y = y_bottom + y_span * 0.06
                        self.time_label.setPos(x, label_y)
                        self.time_label.setVisible(True)
                    except Exception:
                        pass
                
                # 2. Обновление линейки (если активна)
                if self._ruler_active:
                    self._update_ruler(x, y)
                
        except Exception:
            pass

    def eventFilter(self, source, event) -> bool:
        """Фильтр событий для перехвата событий мыши в viewport"""
        if event.type() in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease, 
                            QtCore.QEvent.MouseMove, QtCore.QEvent.Wheel):
            self._disable_auto_close_on_interaction()

        # Check if _plot_widget is initialized to avoid AttributeError
        if not hasattr(self, '_plot_widget'):
            return super().eventFilter(source, event)

        if source is self._plot_widget.viewport():
            if event.type() == QtCore.QEvent.Leave:
                self.vLine.setVisible(False)
                self.hLine.setVisible(False)
                self.price_label.setVisible(False)
                self.time_label.setVisible(False)
            
            # ✅ НОВОЕ: Отслеживаем колесико мыши для сохранения auto-scale
            elif event.type() == QtCore.QEvent.Wheel:
                self._is_wheel_interaction = True
                # Не возвращаем True, чтобы pyqtgraph обработал зум
            
            # ✅ НОВОЕ: Обработка линейки (средняя кнопка мыши)
            elif event.type() == QtCore.QEvent.MouseButtonPress and event.button() == QtCore.Qt.MiddleButton:
                try:
                    # ✅ ИСПРАВЛЕНО: mapToScene вызывается у самого QGraphicsView (plot_widget), а не у viewport
                    scene_pos = self._plot_widget.mapToScene(event.pos())
                    mouse_point = self._plot_widget.getPlotItem().vb.mapSceneToView(scene_pos)
                    
                    self._ruler_active = True
                    self._ruler_start_point = (mouse_point.x(), mouse_point.y())
                    
                    self._ruler_start_marker.setData([mouse_point.x()], [mouse_point.y()])
                    self._ruler_start_marker.setVisible(True)
                    return True
                except Exception:
                    pass
            
            elif event.type() == QtCore.QEvent.MouseButtonRelease and event.button() == QtCore.Qt.MiddleButton:
                self._ruler_active = False
                self._ruler_start_point = None
                self._ruler_line.setVisible(False)
                self._ruler_label.setVisible(False)
                self._ruler_start_marker.setVisible(False)
                self._ruler_end_marker.setVisible(False)
                return True
        
        # Global hotkey handling
        if event.type() == QtCore.QEvent.KeyPress:
            self._disable_auto_close_on_interaction()
            # Determine target key and scan code based on settings
            target_key_char = QUICK_TRADE_HOTKEY.upper()
            target_qt_key = getattr(QtCore.Qt, f"Key_{target_key_char}", None)
            target_scan_code = SCAN_CODE_MAP.get(target_key_char)

            # DEBUG: Print key info to stdout (will be captured by main process log)
            # print(json.dumps({
            #     "type": "debug",
            #     "msg": f"Key: {event.key()}, Scan: {event.nativeScanCode()}, TargetKey: {target_qt_key}, TargetScan: {target_scan_code}, Config: {target_key_char}"
            # }), flush=True)

            # Check for configured key (Qt Key or Windows Scan Code)
            is_hotkey = False
            if target_qt_key and event.key() == target_qt_key:
                is_hotkey = True
            elif target_scan_code and event.nativeScanCode() == target_scan_code:
                is_hotkey = True
            
            # ✅ FIX: Don't consume hotkeys if embedded in ChartWidget (let parent handle it or dialog)
            # Only consume if running standalone or if explicitly enabled
            if is_hotkey:
                # Send hotkey event to parent process via stdout
                # print(json.dumps({
                #     "type": "hotkey",
                #     "key": target_key_char,
                #     "token": self.token
                # }), flush=True)
                pass
                # return True # Consume the event -> DISABLED to allow input in dialogs

            # Check for Position Monitor Hotkey
            monitor_key_char = POSITION_MONITOR_HOTKEY.upper()
            monitor_qt_key = getattr(QtCore.Qt, f"Key_{monitor_key_char}", None)
            monitor_scan_code = SCAN_CODE_MAP.get(monitor_key_char)
            
            is_monitor_hotkey = False
            if monitor_qt_key and event.key() == monitor_qt_key:
                is_monitor_hotkey = True
            elif monitor_scan_code and event.nativeScanCode() == monitor_scan_code:
                is_monitor_hotkey = True
                
            if is_monitor_hotkey:
                # print(json.dumps({
                #     "type": "hotkey",
                #     "key": monitor_key_char,
                #     "token": self.token
                # }), flush=True)
                pass 
                # return True -> DISABLED

        
        # ✅ ОПТИМИЗАЦИЯ: Позволяем выбирать несколько бирж в меню без его закрытия
        if source == self.exch_menu and event.type() == QtCore.QEvent.MouseButtonRelease:
            action = self.exch_menu.actionAt(event.pos())
            if action and not action.isSeparator():
                action.trigger()
                return True # Предотвращаем закрытие меню
        
        return super().eventFilter(source, event)

    def _handle_mouse_click(self, event) -> None:
        self._disable_auto_close_on_interaction()
        try:
            if event.button() != QtCore.Qt.LeftButton:
                return
        except Exception:
            return

        # Handle click on chart control buttons
        try:
            scene_pos = event.scenePos()
            if self._chart_mode_button.isVisible() and self._chart_mode_button.sceneBoundingRect().contains(scene_pos):
                self._toggle_candlestick_mode()
                event.accept()
                return
            if self._timeframe_button.isVisible() and self._timeframe_button.sceneBoundingRect().contains(scene_pos):
                self._cycle_candle_timeframe()
                event.accept()
                return
        except Exception:
            pass

        # Проверяем двойной клик
        is_double_click = getattr(event, "double", lambda: False)()
        
        if is_double_click:
            try:
                view_pos = self._plot_widget.getPlotItem().vb.mapSceneToView(event.scenePos())
            except Exception:
                return

            # Если клик в области панели спредов - открываем окно спредов (если разрешено в настройках)
            if self._is_within_spread_panel(view_pos):
                if getattr(self, "double_click_spreads", True):
                    self._open_spread_window()
                event.accept()
            else:
                # Двойной клик вне панели спредов - включаем auto-scale обратно
                self._auto_scale_enabled = True
                self._auto_fit_y = True  # ✅ Сбрасываем ручной зум Y
                self._manual_y_span = None
                # Сразу обновляем вид чтобы показать эффект
                if self._last_timestamp > 0:
                    self._update_view(self._last_timestamp, {})
                event.accept()
        else:
            # ✅ НОВОЕ: Обработка одинарного клика для сворачивания панели
            try:
                view_pos = self._plot_widget.getPlotItem().vb.mapSceneToView(event.scenePos())
                if self._is_within_toggle_button(view_pos):
                    self._spread_panel_collapsed = not self._spread_panel_collapsed
                    # Сразу перерисовываем панель
                    self._update_spread_panel(self._last_prices)
                    event.accept()
            except Exception:
                pass

    def _is_within_spread_panel(self, view_pos: QtCore.QPointF) -> bool:
        try:
            (x_left, x_right), (y_bottom, y_top) = self._plot_widget.viewRange()
        except Exception:
            return False

        span_x = x_right - x_left
        span_y = y_top - y_bottom
        if span_x <= 0 or span_y <= 0:
            return False

        threshold_x = x_left + span_x * 0.35
        threshold_y = y_top - span_y * 0.35
        return view_pos.x() <= threshold_x and view_pos.y() >= threshold_y

    def _is_within_toggle_button(self, view_pos: QtCore.QPointF) -> bool:
        """Проверяет, попадает ли клик в кнопку сворачивания (с учетом отступа)"""
        try:
            (x_left, x_right), (y_bottom, y_top) = self._plot_widget.viewRange()
        except Exception:
            return False

        span_x = x_right - x_left
        span_y = y_top - y_bottom
        
        # Кнопка сдвинута вниз, поэтому проверяем область чуть ниже верхнего края
        # Визуальный отступ был 4.5 * font_scale, что примерно 5-8% высоты
        button_width = span_x * 0.10
        button_height = span_y * 0.10
        
        # Область клика: от y_top - 15% до y_top
        return (x_left <= view_pos.x() <= x_left + button_width and 
                y_top - span_y * 0.15 <= view_pos.y() <= y_top)

    def _open_spread_window(self) -> None:
        if self._spread_window and not self._spread_window.isHidden():
            self._spread_window.raise_()
            self._spread_window.activateWindow()
            return

        pairs = self._build_spread_pairs()
        if not pairs:
            QtWidgets.QMessageBox.information(
                self,
                "Spread History",
                "Недостаточно данных для построения спредов.",
            )
            return

        # Получаем флаг always_on_top из родительского окна (если есть)
        always_on_top = getattr(self, '_always_on_top', False)
        window = SpreadWindow(self, pairs, always_on_top=always_on_top)
        window.bootstrap(list(self._history_snapshots))
        window.closed.connect(self._handle_spread_window_closed)
        self._spread_window = window
        window.show()
        # Применяем флаг после показа окна (на случай если PyQt сбросил его)
        if always_on_top:
            window.setWindowFlags(window.windowFlags() | QtCore.Qt.WindowStaysOnTopHint)
            window.show()

    def _handle_spread_window_closed(self) -> None:
        self._spread_window = None

    def _build_spread_pairs(self) -> list[tuple[str, str]]:
        available = []
        # Support all exchanges that have seen at least one price update
        for name in self.COLOR_MAP.keys():
            if name in self._last_prices:
                available.append(name)

        if len(available) < 2:
            return []

        pairs: list[tuple[str, str]] = []
        # Добавляем все пары DEX с другими биржами (приоритетные)
        if "dex" in available:
            for exchange in available:
                if exchange != "dex":
                    pairs.append((exchange, "dex"))

        # Добавляем приоритетные пары между CEX биржами
        priority_pairs = [
            ("mexc", "mexc_fair"),
            ("binance", "binance_fair"),
            ("bybit", "bybit_fair"),
            ("okx", "okx_fair"),
            ("bitget", "bitget_fair"),
            ("bingx", "bingx_fair"),
            ("gate", "gate_fair"),
            ("mexc_fair", "binance_fair"),
            ("mexc_fair", "bybit_fair"),
            ("mexc_fair", "okx_fair"),
            ("mexc_fair", "bitget_fair"),
            ("mexc_fair", "gate_fair"),
            ("mexc_fair", "bingx_fair"),
            ("mexc_fair", "binance"),
            ("mexc", "binance"),
            ("mexc", "bybit"),
            ("binance", "okx"),
            ("binance", "bybit"),
            ("okx", "bybit"),
            ("mexc", "okx"),
            ("mexc", "bitget"),
            ("mexc", "gate"),
            ("mexc", "bingx"),
            ("binance", "bitget"),
            ("binance", "gate"),
            ("binance", "bingx"),
            ("bybit", "okx"),
            ("bybit", "bitget"),
            ("bybit", "gate"),
            ("bybit", "bingx"),
            ("okx", "bitget"),
            ("okx", "gate"),
            ("okx", "bingx"),
            ("bitget", "gate"),
            ("bitget", "bingx"),
            ("gate", "bingx"),
        ]
        for pair in priority_pairs:
            if pair[0] in available and pair[1] in available and pair not in pairs:
                pairs.append(pair)

        # Добавляем все остальные возможные пары
        for i in range(len(available)):
            for j in range(i + 1, len(available)):
                candidate = (available[i], available[j])
                if candidate not in pairs:
                    pairs.append(candidate)

        # Возвращаем ВСЕ пары, без ограничений
        return pairs

    def _disable_auto_close_on_interaction(self):
        """Отключение автозакрытия при первом взаимодействии пользователя"""
        if not self._user_interacted and self.auto_close_enabled:
            self._user_interacted = True
            self._inactivity_timer.stop()
            self.auto_close_enabled = False

    def _notify_spread_window(self, timestamp: float, prices: Dict[str, float]) -> None:
        if self._spread_window is not None:
            self._spread_window.append_snapshot_data(timestamp, prices)

    def closeEvent(self, event):
        """Cleanup async resources when window closes"""
        # Закрываем aiohttp session
        if self._http_session and not self._http_session.closed:
            async def close_session():
                await self._http_session.close()
            
            if self._async_loop and not self._async_loop.is_closed():
                future = asyncio.run_coroutine_threadsafe(close_session(), self._async_loop)
                try:
                    future.result(timeout=1.0)
                except:
                    pass
        
        # Останавливаем asyncio loop
        if self._async_loop and not self._async_loop.is_closed():
            self._async_loop.call_soon_threadsafe(self._async_loop.stop)
        
        event.accept()

    def keyPressEvent(self, event):
        """Handle keyboard shortcuts"""
        # Ctrl + C -> Copy ticker to clipboard
        if event.modifiers() == QtCore.Qt.ControlModifier and event.key() == QtCore.Qt.Key_C:
            ticker = f"{self.token}USDT"
            clipboard = QtWidgets.QApplication.clipboard()
            clipboard.setText(ticker)
            return

        # Также поддерживаем просто нажатие 'C' (без Ctrl) для быстроты, если пользователь захочет
        if event.key() == QtCore.Qt.Key_C:
            ticker = f"{self.token}USDT"
            clipboard = QtWidgets.QApplication.clipboard()
            clipboard.setText(ticker)
            return
            
        # Ctrl + V -> Paste ticker from clipboard
        if event.modifiers() == QtCore.Qt.ControlModifier and event.key() == QtCore.Qt.Key_V:
            clipboard = QtWidgets.QApplication.clipboard()
            raw_ticker = clipboard.text().strip()
            if raw_ticker:
                # Parse ticker (remove prefixes like BINANCE: and suffixes like .P, _USDT, etc)
                parsed_ticker = raw_ticker.upper()
                if ":" in parsed_ticker:
                    parsed_ticker = parsed_ticker.split(":")[1]
                
                # Cleanup common suffixes/fixes
                parsed_ticker = parsed_ticker.replace(".P", "").replace("-SWAP", "").replace("_", "")
                
                # Extract base token assuming it ends with USDT
                if parsed_ticker.endswith("USDT"):
                    parsed_ticker = parsed_ticker[:-4]
                
                if parsed_ticker:
                    # Print a special command to stdout that ChartWidget will intercept
                    print(f'{{"type": "change_symbol", "value": "{parsed_ticker}_USDT"}}', flush=True)
            return

        super().keyPressEvent(event)


class SpreadWindow(QtWidgets.QMainWindow):
    closed = Signal()

    @staticmethod
    def _get_pair_color(pair: tuple[str, str], color_map: Dict[str, tuple[int, int, int]], pair_index: int = 0) -> tuple[int, int, int]:
        """
        Генерирует уникальный цвет для пары спредов путем смешивания цветов двух бирж.
        Это гарантирует, что каждая пара будет иметь уникальный цвет.
        Использует нормализованное смешивание и дополнительную вариацию для различимости.
        """
        ex1, ex2 = pair
        color1 = color_map.get(ex1, (200, 200, 200))
        color2 = color_map.get(ex2, (200, 200, 200))
        
        # Нормализуем цвета для более равномерного смешивания
        # Конвертируем в float для точности
        r1, g1, b1 = color1[0] / 255.0, color1[1] / 255.0, color1[2] / 255.0
        r2, g2, b2 = color2[0] / 255.0, color2[1] / 255.0, color2[2] / 255.0
        
        # Создаем хэш из названий бирж для дополнительной вариации
        # Это гарантирует, что одинаковые комбинации бирж всегда дают одинаковый цвет
        pair_hash = hash(f"{ex1}_{ex2}") % 1000
        hash_variation = (pair_hash % 100) / 500.0  # Вариация от -0.1 до 0.1
        
        # Смешиваем с разными весами для разных каналов
        # Применяем вариацию к весам для создания большего разнообразия
        base_weight1 = 0.55
        base_weight2 = 0.45
        
        weight1_r = base_weight1 + hash_variation * 0.1
        weight2_r = base_weight2 - hash_variation * 0.1
        weight1_g = base_weight1 - hash_variation * 0.05
        weight2_g = base_weight2 + hash_variation * 0.05
        weight1_b = base_weight1 + hash_variation * 0.15
        weight2_b = base_weight2 - hash_variation * 0.15
        
        r = (r1 * weight1_r + r2 * weight2_r)
        g = (g1 * weight1_g + g2 * weight2_g)
        b = (b1 * weight1_b + b2 * weight2_b)
        
        # Применяем небольшую коррекцию для увеличения контраста
        # Увеличиваем яркость смешанного цвета для лучшей видимости
        brightness_boost = 1.15
        r = min(1.0, r * brightness_boost)
        g = min(1.0, g * brightness_boost)
        b = min(1.0, b * brightness_boost)
        
        # Гарантируем минимальную яркость для видимости на темном фоне
        min_brightness = 0.3
        current_brightness = (r + g + b) / 3.0
        if current_brightness < min_brightness:
            boost_factor = min_brightness / current_brightness
            r = min(1.0, r * boost_factor)
            g = min(1.0, g * boost_factor)
            b = min(1.0, b * boost_factor)
        
        # Конвертируем обратно в 0-255 и ограничиваем значения
        r = max(0, min(255, int(r * 255)))
        g = max(0, min(255, int(g * 255)))
        b = max(0, min(255, int(b * 255)))
        
        return (r, g, b)

    def __init__(self, parent_chart: TokenChart, pairs: Iterable[tuple[str, str]], always_on_top: bool = False):
        # ✅ SpreadWindow is a standalone window mirroring TokenChart logic
        super().__init__(None)
        self.setWindowFlags(QtCore.Qt.Window)
        self._parent_chart = parent_chart
        self.token = parent_chart.token
        self._pairs = list(dict.fromkeys(pairs))
        self.always_on_top = always_on_top
        
        self._auto_scale_enabled = True
        self._user_is_interacting = False
        self._initial_setup_done = False
        self._last_timestamp = 0.0
        self._dirty_data = False
        self._is_wheel_interaction = False # ✅ НОВОЕ: Флаг зума колесиком
        self._auto_fit_y = True            # ✅ НОВОЕ
        self._manual_y_span = None         # ✅ НОВОЕ
        
        if always_on_top:
            self.setWindowFlags(self.windowFlags() | QtCore.Qt.WindowStaysOnTopHint)
        
        self.setWindowTitle(f"Spread History — {self.token}")
        num_pairs = len(self._pairs)
        window_height = max(480, min(900, 400 + num_pairs * 25))
        self.resize(800, window_height)

        self._plot_widget = pg.PlotWidget(
            background="black",
            axisItems={"bottom": DateAxisItem()},
        )
        self._plot_widget.showGrid(x=True, y=True, alpha=0.3)
        self._plot_widget.getPlotItem().showAxis('right')
        self._plot_widget.getPlotItem().hideAxis('left')
        self._plot_widget.setContentsMargins(18, 42, 12, 10)
        self.setCentralWidget(self._plot_widget)
        
        # 1. Initialize Curves using PriceCurve class for exact same rendering
        self._curves: Dict[tuple[str, str], PriceCurve] = {}
        self.price_labels: Dict[tuple[str, str], pg.TextItem] = {}
        self.price_lines: Dict[tuple[str, str], pg.InfiniteLine] = {}
        
        for idx, pair in enumerate(self._pairs):
            color = self._get_pair_color(pair, parent_chart.COLOR_MAP, idx)
            pen = pg.mkPen(color=color, width=2)
            
            # Use PriceCurve for consistency (diagonal/step transition logic)
            curve_name = f"{pair[0].upper()}-{pair[1].upper()}"
            curve = PriceCurve(name=curve_name, pen=pen, allow_zero=True)
            self._curves[pair] = curve
            curve.curve.setZValue(10)
            self._plot_widget.addItem(curve.curve)

            color_qcolor = QtGui.QColor(*color)
            label = pg.TextItem(color=color_qcolor, anchor=(0.5, 0.5))
            label.setVisible(False)
            label.setZValue(50)
            self.price_labels[pair] = label
            self._plot_widget.addItem(label)

            line_pen = pg.mkPen(color=color, width=1, style=QtCore.Qt.DashLine)
            line = pg.InfiniteLine(angle=0, pen=line_pen)
            line.setVisible(False)
            line.setZValue(20)
            self.price_lines[pair] = line
            self._plot_widget.addItem(line)

        # 2. Crosshair setup (IDENTICAL to TokenChart)
        self.crosshair_enabled = True # Always on for spread window
        vLine_pen = pg.mkPen(color=(128, 128, 128), width=1, style=QtCore.Qt.DashLine)
        self.vLine = pg.InfiniteLine(angle=90, movable=False, pen=vLine_pen)
        self.vLine.setVisible(False)
        self.vLine.setZValue(200)
        self._plot_widget.addItem(self.vLine, ignoreBounds=True)
        
        hLine_pen = pg.mkPen(color=(128, 128, 128), width=1, style=QtCore.Qt.DashLine)
        self.hLine = pg.InfiniteLine(angle=0, movable=False, pen=hLine_pen)
        self.hLine.setVisible(False)
        self.hLine.setZValue(200)
        self._plot_widget.addItem(self.hLine, ignoreBounds=True)
        
        self.price_label = pg.TextItem(
            color="#000000",
            fill=pg.mkBrush(255, 255, 255, 200),
            anchor=(1, 0.5)
        )
        self.price_label.setVisible(False)
        self.price_label.setZValue(201)
        self._plot_widget.addItem(self.price_label)
        
        self.time_label = pg.TextItem(
            color="#000000",
            fill=pg.mkBrush(255, 255, 255, 200),
            anchor=(0.5, 0)
        )
        self.time_label.setVisible(False)
        self.time_label.setZValue(201)
        self._plot_widget.addItem(self.time_label)

        # 3. Ruler setup (IDENTICAL to TokenChart)
        self._ruler_active = False
        self._ruler_start_point = None
        
        self._ruler_line = pg.PlotDataItem(pen=pg.mkPen(color='#3399FF', width=2, style=QtCore.Qt.DashLine))
        self._ruler_line.setVisible(False)
        self._ruler_line.setZValue(1000)
        self._plot_widget.addItem(self._ruler_line)
        
        self._ruler_label = pg.TextItem(
            color="#FFFFFF",
            fill=pg.mkBrush(40, 40, 40, 220), 
            anchor=(0.5, 0)
        )
        self._ruler_label.setVisible(False)
        self._ruler_label.setZValue(1001)
        self._plot_widget.addItem(self._ruler_label)
        
        self._ruler_start_marker = pg.ScatterPlotItem(size=8, pen=pg.mkPen('#3399FF'), brush=pg.mkBrush('#3399FF'))
        self._ruler_start_marker.setVisible(False)
        self._ruler_start_marker.setZValue(1002)
        self._plot_widget.addItem(self._ruler_start_marker)
        
        self._ruler_end_marker = pg.ScatterPlotItem(size=8, pen=pg.mkPen('#3399FF'), brush=pg.mkBrush('#3399FF'))
        self._ruler_end_marker.setVisible(False)
        self._ruler_end_marker.setZValue(1002)
        self._plot_widget.addItem(self._ruler_end_marker)

        # Add zero line
        zero_pen = pg.mkPen(color=(100, 100, 100), width=1, style=QtCore.Qt.DashLine)
        self._zero_line = pg.InfiniteLine(angle=0, pen=zero_pen)
        self._plot_widget.addItem(self._zero_line)

        # Event filters
        self._plot_widget.scene().sigMouseMoved.connect(self._on_mouse_moved)
        self._plot_widget.viewport().installEventFilter(self)
        
        # ViewBox setup
        view_box = self._plot_widget.getPlotItem().getViewBox()
        view_box.disableAutoRange()
        view_box.setMouseMode(pg.ViewBox.PanMode)
        self._plot_widget.hideButtons()
        
        # Connect signals mirroring TokenChart
        def enable_interaction_tracking():
            view_box.sigRangeChanged.connect(self._on_range_changed_by_user)
            self._initial_setup_done = True
        QtCore.QTimer.singleShot(1000, enable_interaction_tracking)

        scene = self._plot_widget.scene()
        if scene:
            scene.sigMouseClicked.connect(self._handle_mouse_click)
        
        # "Liquid" Flow Timer (60 FPS mirroring main chart feel)
        # 16ms ensures smooth animations while still being safe against event loop congestion
        self._update_timer = QtCore.QTimer(self)
        self._update_timer.timeout.connect(self._refresh_plot)
        self._update_timer.start(16) 

        self._max_points = PYQT_CHART_MAX_POINTS

    def bootstrap(self, history: Iterable[PriceSnapshot]) -> None:
        """
        Improved bootstrap: Processes raw snapshots to build full history,
        even for exchanges hidden on the main chart.
        """
        if not history:
            return
            
        # 1. Rolling state to handle asynchronous updates in snapshots
        current_prices = {}
        history_list = list(history)
        
        # 2. Process snapshots in order
        for snap in history_list:
            # Update state
            if hasattr(snap, 'prices'):
                current_prices.update(snap.prices)
            
            ts = getattr(snap, 'timestamp', 0.0)
            if ts <= 0: continue
            
            # Calculate and append for each pair
            for pair in self._pairs:
                spread_val = self._calculate_spread(current_prices, pair)
                curve = self._curves.get(pair)
                if curve:
                    # No redraw here for performance
                    curve.append(ts, spread_val, redraw=False)
                    
            self._last_timestamp = ts
        
        # 3. Final redraw
        self._refresh_plot()

    def append_snapshot_data(self, timestamp: float, prices: Dict[str, float], refresh: bool = True) -> None:
        """New method to accept aggregated price state from TokenChart"""
        self._last_timestamp = timestamp
        # 1. Update PriceCurve for each pair
        for pair in self._pairs:
            spread_value = self._calculate_spread(prices, pair)
            curve = self._curves.get(pair)
            if curve:
                # Always diagonal transitions for spread charts as per user request
                curve.append(timestamp, spread_value, redraw=False)

        # 2. Mark dirty to trigger redraw on next timer tick
        self._dirty_data = True

    def append_snapshot(self, snapshot: PriceSnapshot, refresh: bool = True) -> None:
        """Legacy compatibility - forwards to new method"""
        timestamp = getattr(snapshot, "timestamp", time.time())
        prices = getattr(snapshot, "prices", {})
        self.append_snapshot_data(timestamp, prices, refresh)

    def _refresh_plot(self) -> None:
        """
        Optimized refresh: Heavy redraws only when data changes, lightweight X-axis flow always.
        """
        has_data = any(curve.timestamps for curve in self._curves.values())
        if not has_data:
            return

        # Find last timestamp for X-axis positioning
        last_ts = self._last_timestamp if self._last_timestamp > 0 else max((curve.timestamps[-1] for curve in self._curves.values() if curve.timestamps), default=0)
        
        # LIGHTWEIGHT PATH: Just update X-axis for smooth flow (no curve redraw)
        if not self._dirty_data and self._auto_scale_enabled and last_ts > 0:
            self._user_is_interacting = True
            try:
                left = last_ts - self._parent_chart.window_seconds
                if left < 0:
                    left = 0.0
                self._plot_widget.setXRange(left, last_ts, padding=0.0)
            finally:
                self._user_is_interacting = False
            return
        
        # HEAVY PATH: Full redraw when data actually changed
        if not self._dirty_data:
            return
            
        self._dirty_data = False

        # Flag programmatic update to prevent disabling auto-scale
        self._user_is_interacting = True
        try:
            # Redraw all curves
            now = time.time()
            for curve in self._curves.values():
                curve.redraw(current_time=now if now > last_ts else None)

            # Update price labels
            self._update_price_annotations()

            # Handle auto-scaling
            if self._auto_scale_enabled:
                # Y auto-scaling (Optimized with bisect)
                try:
                    (x_start, x_end), _ = self._plot_widget.viewRange()
                    all_visible_vals = []
                    for curve in self._curves.values():
                        if not curve.timestamps or not curve.values: 
                            continue
                        
                        s_idx = bisect.bisect_left(curve.timestamps, x_start)
                        e_idx = bisect.bisect_right(curve.timestamps, x_end)
                        
                        if s_idx < e_idx:
                            visible_chunk = curve.values[s_idx:e_idx]
                            if visible_chunk:
                                all_visible_vals.append(min(visible_chunk))
                                all_visible_vals.append(max(visible_chunk))
                    
                    if all_visible_vals:
                        vmin, vmax = min(all_visible_vals), max(all_visible_vals)
                        
                        if self._auto_fit_y:
                            span = vmax - vmin
                            if span <= 0: span = 1.0
                            padding = span * 0.1
                            new_y_min, new_y_max = vmin - padding, vmax + padding
                            try:
                                curr_y = self._plot_widget.viewRange()[1]
                                if abs(curr_y[0] - new_y_min) / span > 0.02 or abs(curr_y[1] - new_y_max) / span > 0.02:
                                    self._plot_widget.setYRange(new_y_min, new_y_max, padding=0)
                            except Exception:
                                self._plot_widget.setYRange(new_y_min, new_y_max, padding=0)
                        else:
                            y_mid = (vmin + vmax) / 2
                            half_span = self._manual_y_span / 2
                            self._plot_widget.setYRange(y_mid - half_span, y_mid + half_span, padding=0)
                except Exception:
                    pass

                # X auto-scaling
                if last_ts > 0:
                    left = last_ts - self._parent_chart.window_seconds
                    if left < 0:
                        left = 0.0
                    self._plot_widget.setXRange(left, last_ts, padding=0.0)
        finally:
            self._user_is_interacting = False

    def _update_price_annotations(self) -> None:
        """Ported identical right-axis price annotations from TokenChart"""
        try:
            (x_left, x_right), (y_bottom, y_top) = self._plot_widget.viewRange()
        except Exception:
            return

        x_span = x_right - x_left
        label_x = (x_left + x_right) / 2.0

        # ViewBox pixel size for overlap check
        view_box = self._plot_widget.getPlotItem().getViewBox()
        pixel_size = view_box.viewPixelSize()
        if not pixel_size:
            return
            
        if self._parent_chart.enable_label_stacking:
            label_height_data = pixel_size[1] * (PYQT_CHART_PRICE_FONT_SIZE * 3.0)
        else:
            label_height_data = pixel_size[1] * 1.0 # Minimal overlap (1px)
            
        sorted_labels = []
        
        for pair, curve in self._curves.items():
            if not curve.values:
                self.price_labels[pair].setVisible(False)
                self.price_lines[pair].setVisible(False)
                continue
                
            last_val = curve.values[-1]
            if not math.isfinite(last_val):
                self.price_labels[pair].setVisible(False)
                self.price_lines[pair].setVisible(False)
                continue
                
            sorted_labels.append({'pair': pair, 'val': last_val})
            
        sorted_labels.sort(key=lambda x: x['val'], reverse=True)
        
        last_y = float('inf')
        for item in sorted_labels:
            pair = item['pair']
            val = item['val']
            
            y_pos = val
            if last_y - y_pos < label_height_data:
                y_pos = last_y - label_height_data
            
            label = self.price_labels[pair]
            line = self.price_lines[pair]
            
            ex1, ex2 = pair
            
            # ✅ Identical style as TokenChart labels
            color_rgb = self._get_pair_color(pair, self._parent_chart.COLOR_MAP)
            color_hex = "".join([f"{c:02x}" for c in color_rgb])
            
            html_text = (
                f'<div style="font-size: {PYQT_CHART_PRICE_FONT_SIZE}pt; font-weight: bold; '
                f'background-color: rgba(0, 0, 0, 200); padding: 1px 3px; border-radius: 2px; '
                f'color: #{color_hex}; text-align: center;">'
                f'{ex1.upper()} vs {ex2.upper()} {val:.2f}%'
                f'</div>'
            )
            
            label.setHtml(html_text)
            label.setPos(label_x, y_pos)
            label.setVisible(True)
            
            line.setPos(val)
            line.setVisible(True)
            
            last_y = y_pos

    def _on_mouse_moved(self, pos: QtCore.QPointF) -> None:
        """Ported identical mouse move logic from TokenChart"""
        if self._plot_widget.sceneBoundingRect().contains(pos):
            mousePoint = self._plot_widget.getPlotItem().vb.mapSceneToView(pos)
            x = mousePoint.x()
            y = mousePoint.y()
            
            # 1. Update Crosshair
            self.vLine.setPos(x)
            self.hLine.setPos(y)
            self.vLine.setVisible(True)
            self.hLine.setVisible(True)
            
            # Tags on axis
            try:
                (x_left, x_right), (y_bottom, y_top) = self._plot_widget.viewRange()
                x_span = x_right - x_left
                y_span = y_top - y_bottom
                
                # Price tag on RIGHT axis
                self.price_label.setText(f"{y:.2f}%")
                self.price_label.setPos(x_right - x_span * 0.005, y)
                self.price_label.setVisible(True)
                
                # Time tag on BOTTOM axis
                try:
                    time_str = datetime.fromtimestamp(x).strftime('%H:%M:%S')
                except:
                    time_str = "N/A"
                self.time_label.setText(time_str)
                self.time_label.setPos(x, y_bottom + y_span * 0.06)
                self.time_label.setVisible(True)
            except:
                pass
            
            # 2. Update Ruler
            if self._ruler_active:
                self._update_ruler(x, y)

    def _update_ruler(self, current_x: float, current_y: float) -> None:
        """Ported identical ruler logic from TokenChart"""
        if not self._ruler_start_point:
            return
            
        start_x, start_y = self._ruler_start_point
        self._ruler_line.setData([start_x, current_x], [start_y, current_y])
        self._ruler_line.setVisible(True)
        self._ruler_start_marker.setData([start_x], [start_y])
        self._ruler_start_marker.setVisible(True)
        self._ruler_end_marker.setData([current_x], [current_y])
        self._ruler_end_marker.setVisible(True)
        
        delta_y = current_y - start_y
        delta_x = current_x - start_x
        abs_delta_x = abs(delta_x)
        
        if abs_delta_x >= 60:
            time_str = f"{abs_delta_x/60:.1f} min"
        else:
            time_str = f"{abs_delta_x:.0f} sec"

        color_y = "#00FF00" if delta_y >= 0 else "#FF4444"
        label_html = (
            f'<div style="text-align: center; font-size: 10pt; font-weight: bold; background-color: rgba(30, 30, 30, 230); border-radius: 6px; border: 1px solid #3399FF; padding: 4px 8px; color: white;">'
            f'<div style="color: {color_y}; margin-bottom: 2px;">{delta_y:+.2f}%</div>'
            f'<div style="color: #AAAAAA; font-size: 9pt; font-weight: normal;">{time_str}</div>'
            f'</div>'
        )
        self._ruler_label.setHtml(label_html)
        
        mid_x = (start_x + current_x) / 2
        mid_y = (start_y + current_y) / 2
        
        # Shift label
        view_range = self._plot_widget.viewRange()
        y_span = view_range[1][1] - view_range[1][0]
        label_y_offset = y_span * 0.05 if current_y >= start_y else -y_span * 0.1
        self._ruler_label.setPos(mid_x, mid_y + label_y_offset)
        self._ruler_label.setVisible(True)

    def eventFilter(self, obj, event) -> bool:
        """Ported identical event filter for crosshair leave and ruler middle click"""
        if event.type() in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease, 
                            QtCore.QEvent.MouseMove, QtCore.QEvent.Wheel):
            if hasattr(self, '_parent_chart'):
                self._parent_chart._disable_auto_close_on_interaction()

        if obj == self._plot_widget.viewport():
            if event.type() == QtCore.QEvent.Leave:
                self.vLine.setVisible(False)
                self.hLine.setVisible(False)
                self.price_label.setVisible(False)
                self.time_label.setVisible(False)
            
            # ✅ НОВОЕ: Отслеживаем колесико мыши для сохранения auto-scale
            elif event.type() == QtCore.QEvent.Wheel:
                self._is_wheel_interaction = True
            
            elif event.type() == QtCore.QEvent.MouseButtonPress:
                # Disable auto-scale on any click interaction (dragging/panning)
                if event.button() == QtCore.Qt.LeftButton:
                    self._auto_scale_enabled = False
                
                if event.button() == QtCore.Qt.MiddleButton:
                    try:
                        scene_pos = self._plot_widget.mapToScene(event.pos())
                        mouse_point = self._plot_widget.getPlotItem().vb.mapSceneToView(scene_pos)
                        self._ruler_active = True
                        self._ruler_start_point = (mouse_point.x(), mouse_point.y())
                        self._ruler_start_marker.setData([mouse_point.x()], [mouse_point.y()])
                        self._ruler_start_marker.setVisible(True)
                        return True
                    except:
                        pass
            
            elif event.type() == QtCore.QEvent.MouseButtonRelease and event.button() == QtCore.Qt.MiddleButton:
                self._ruler_active = False
                self._ruler_start_point = None
                self._ruler_line.setVisible(False)
                self._ruler_label.setVisible(False)
                self._ruler_start_marker.setVisible(False)
                self._ruler_end_marker.setVisible(False)
                return True
                
        return super().eventFilter(obj, event)


    @staticmethod
    def _calculate_spread(prices: Dict[str, float], pair: tuple[str, str]) -> float:
        ex1, ex2 = pair
        price1 = prices.get(ex1)
        price2 = prices.get(ex2)
        if price1 is None or price2 is None:
            return float("nan")
        try:
            p1 = float(price1)
            p2 = float(price2)
        except (TypeError, ValueError):
            return float("nan")
        if not math.isfinite(p1) or not math.isfinite(p2) or p1 == 0 or p2 == 0:
            return float("nan")
            
        # ✅ FIX: Spread is always positive absolute difference relative to lower price
        # This ensures the history chart is always above 0%
        lower = min(p1, p2)
        higher = max(p1, p2)
        return ((higher - lower) / lower) * 100.0

    def _on_range_changed_by_user(self) -> None:
        """Mirror TokenChart: Disable auto-scale on manual interaction"""
        if not self._initial_setup_done or self._user_is_interacting:
            return
            
        # ✅ НОВОЕ: Если это зум колесиком - обновляем window_seconds и ПРЕРЫВАЕМ отключение авто-масштаба
        if self._is_wheel_interaction:
            try:
                (x_start, x_end), (y_start, y_end) = self._plot_widget.viewRange()
                
                # 1. X (parent window_seconds)
                new_window = x_end - x_start
                if new_window > 0:
                    self._parent_chart.window_seconds = new_window
                
                # 2. Y (manual span)
                new_y_span = y_end - y_start
                if new_y_span > 0:
                    self._manual_y_span = new_y_span
                    self._auto_fit_y = False
                    
                self._is_wheel_interaction = False
                return
            except Exception:
                pass

        self._auto_scale_enabled = False

    def _handle_mouse_click(self, event) -> None:
        """Handle double-click to reset auto-scaling"""
        if hasattr(self, '_parent_chart'):
            self._parent_chart._disable_auto_close_on_interaction()
        is_double_click = getattr(event, "double", lambda: False)()
        if is_double_click:
            self._auto_scale_enabled = True
            self._auto_fit_y = True # ✅ НОВОЕ
            self._manual_y_span = None # ✅ НОВОЕ
            # For immediate visual feedback
            self._refresh_plot()
            event.accept()

    def closeEvent(self, event) -> None:
        try:
            self.closed.emit()
        finally:
            super().closeEvent(event)





class ChartController(QtCore.QObject):
    """Orchestrates data stream and updates the TokenChart on the Qt thread."""

    data_signal = Signal(object)
    visibility_signal = Signal(object)
    history_signal = Signal(object)

    def __init__(
        self,
        token: str,
        stream: Optional[StdInJsonStream] = None,
        direct_mexc_symbol: Optional[str] = None,
        direct_all: bool = False,
        dex_address: Optional[str] = None,
        dex_chain: Optional[str] = None,
        demo: bool = False,
        always_on_top: bool = False,
        double_click_spreads: bool = False,
        disable_stacking: bool = False,
        auto_close_enabled: bool = False,
        auto_close_seconds: int = 60,
        embedded: bool = False,
    ):
        super().__init__()
        self.token = token
        self.demo = demo
        self.always_on_top = always_on_top
        self.double_click_spreads = double_click_spreads
        self.enable_label_stacking = not disable_stacking
        self.auto_close_enabled = auto_close_enabled
        self.auto_close_seconds = auto_close_seconds

        self.chart = TokenChart(
            token,
            demo=demo,
            always_on_top=always_on_top,
            double_click_spreads=double_click_spreads,
            enable_label_stacking=not disable_stacking,
            auto_close_enabled=auto_close_enabled,
            auto_close_seconds=auto_close_seconds,
            embedded=embedded,
        )
        # Сохраняем флаги для передачи в SpreadWindow
        self.chart._always_on_top = always_on_top
        self.chart._double_click_spreads = double_click_spreads
        self.chart.controller = self # ✅ ДЛЯ LAZY LOADING
        
        self.is_warm = False
        if token == "WARM_STARTUP":
            self.is_warm = True
            # Don't show chart yet
        else:
            self.chart.show()
        
        # Store parameters for deferred initialization
        self._deferred_params = {
            "token": token,
            "direct_mexc_symbol": direct_mexc_symbol,
            "direct_all": direct_all,
            "dex_address": dex_address,
            "dex_chain": dex_chain
        }

        self.stream = stream
        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self._poll)
        self.data_signal.connect(self.chart.consume_snapshot)
        self.visibility_signal.connect(self.chart.update_visibility)
        self.history_signal.connect(self.chart.load_history)

        self._history_loading = False
        self._live_buffer: List[PriceSnapshot] = []

        self._demo_feed: Optional[DemoFeed] = None
        if self.demo:
            self._demo_feed = DemoFeed(self._submit_demo_snapshot, token=token)

        self._direct_streams: List[object] = []
        self._direct_queue = None

    def start(self) -> None:
        if self.stream:
            self.stream.start()
        
        # If warm startup, don't start streams or timers yet, just listen to stdin (stream)
        if self.is_warm:
             interval_ms = 50 # Poll loop for activation
             self._timer.start(interval_ms)
             return

        if self._demo_feed:
            self._demo_feed.start()
        if websocket:
            for s in self._direct_streams:
                s.start()
        
        # ✅ ОПТИМИЗАЦИЯ: Запускаем инициализацию СРАЗУ для обычных графиков.
        # Для warm-процессов это произойдет при активации.
        if not self.is_warm:
            # Запускаем немедленно в отдельном потоке, чтобы не блокировать UI
            threading.Thread(target=self._deferred_chart_init, daemon=True, name=f"deferred-init-{self.token}").start()

        # Используем FPS из настроек (по умолчанию 60 FPS = ~16ms)
        # Оптимизация: Таймер контроллера больше не нужен, циклом управляет TokenChart
        # interval_ms = int(1000.0 / PYQT_CHART_FPS) if PYQT_CHART_FPS > 0 else 33
        # self._timer.start(interval_ms)

    def stop(self) -> None:
        self._timer.stop()
        if self._demo_feed:
            self._demo_feed.stop()
        if self.stream:
            self.stream.stop()
        for s in self._direct_streams:
            s.stop()

    def _deferred_chart_init(self) -> None:
        """Выполняет тяжелые операции после того, как окно уже показано пользователю."""
        p = self._deferred_params
        token = p["token"]
        
        # 1. Initialize direct streams queue
        self._direct_queue = queue.Queue(maxsize=2000)
        
        # 2. Setup direct streams (expensive objects)
        if p["dex_address"] and p["dex_chain"]:
            self._direct_streams.append(DirectDexStream(token, p["dex_address"], p["dex_chain"], self._direct_queue))
            
        if p["direct_mexc_symbol"]:
            self._direct_streams.append(DirectMexcStream(token, p["direct_mexc_symbol"], self._direct_queue))
            
        if p["direct_all"]:
            base = token.upper()
            if base.endswith('_USDT'): 
                base = base[:-5]
            elif base.endswith('USDT'): 
                base = base[:-4]
            
            if not p["direct_mexc_symbol"]:
                self._direct_streams.append(DirectMexcStream(token, f"{base}_USDT", self._direct_queue))
            
            self._direct_streams.append(DirectBinanceStream(token, base, self._direct_queue))
            self._direct_streams.append(DirectBybitStream(token, base, self._direct_queue))
            self._direct_streams.append(DirectOkxStream(token, base, self._direct_queue))
            self._direct_streams.append(DirectOkxSpotStream(token, base, self._direct_queue))
            self._direct_streams.append(DirectBitgetStream(token, base, self._direct_queue))
            self._direct_streams.append(DirectGateStream(token, base, self._direct_queue))
            self._direct_streams.append(DirectBingxStream(token, base, self._direct_queue))
            self._direct_streams.append(DirectBingxSpotStream(token, base, self._direct_queue))
            self._direct_streams.append(DirectMexcSpotStream(token, f"{base}USDT", self._direct_queue))
            self._direct_streams.append(DirectBitgetSpotStream(token, base, self._direct_queue))
            self._direct_streams.append(DirectGateSpotStream(token, base, self._direct_queue))
            self._direct_streams.append(DirectBinanceSpotStream(token, base, self._direct_queue))
            self._direct_streams.append(DirectBybitSpotStream(token, base, self._direct_queue))
            self._direct_streams.append(DirectAsterStream(token, base, self._direct_queue))
            self._direct_streams.append(DirectAsterSpotStream(token, base, self._direct_queue))
            self._direct_streams.append(DirectKucoinStream(token, base, self._direct_queue))
            self._direct_streams.append(DirectKucoinSpotStream(token, base, self._direct_queue))

        # 3. Start direct streams
        if websocket:
            for s in self._direct_streams:
                s.start()

        threading.Thread(
            target=self.chart._fetch_and_update_position_limit,
            daemon=True,
            name=f"position-limit-deferred-{self.chart.token}"
        ).start()

        # 5. Fetch historical data from Master Data Node
        self._load_server_history()

    def _load_more_history(self, before_ts: float) -> None:
        """Triggers asynchronous loading of older history."""
        if self._history_loading:
             return
        # Для догрузки (Lazy) НЕ ставим глобальный блок, чтобы не фризить Live-линию
        self._load_server_history(before_ts=before_ts)

    def _load_server_history(self, before_ts: Optional[float] = None) -> None:
        """Requests historical trade data from the Master Data Node API."""
        token = self._deferred_params.get("token")
        if not token or token == "WARM_STARTUP":
            return

        is_lazy = before_ts is not None

        def fetch():
            try:
                sys.stderr.write(f"[WARM DEBUG] History fetch thread started for {token}\n")
                sys.stderr.flush()
                
                # 1. Get nodes from settings
                nodes = getattr(settings, 'MASTER_DATA_NODES', ["http://localhost:8000"])
                
                if not nodes:
                    sys.stderr.write(f"[WARM ERROR] No master nodes found for history fetch\n")
                    sys.stderr.flush()
                    return
                
                sys.stderr.write(f"[WARM DEBUG] Nodes count: {len(nodes)}\n")
                
                # 2. Pick node based on token hash (consistent with server sharding)
                import hashlib
                # ✅ FIX: Always hash uppercase name to avoid sharding mismatch (e.g. TRB vs trb)
                h = int(hashlib.md5(token.upper().encode()).hexdigest(), 16)
                node_idx = h % len(nodes)
                node_url = nodes[node_idx]
                
                sys.stderr.write(f"[WARM DEBUG] Selected node {node_idx}: {node_url}\n")
                
                # Construct URL with parameters
                if is_lazy:
                    seconds = getattr(settings, 'HISTORY_LAZY_FETCH_SECONDS', 100)
                else:
                    seconds = getattr(settings, 'HISTORY_FETCH_SECONDS', 100)
                    
                limit = 100000 # Max limit for extreme history
                url = f"{node_url.rstrip('/')}/api/v1/history/{token}?seconds={seconds}&limit={limit}"
                if before_ts:
                    url += f"&before={before_ts}"

                sys.stderr.write(f"[WARM DEBUG] constructed URL: {url}\n")

                # Structured logging (Minimal and non-blocking)
                log_msg = f"[HISTORY] {'LAZY' if is_lazy else 'INIT'} START | {token} | Node {node_idx}\n"
                
                try:
                    sys.stderr.write(log_msg)
                except:
                    pass

                # Local file logging for persistence
                try:
                    os.makedirs("logs", exist_ok=True)
                    with open("logs/chart_history.log", "a", encoding="utf-8") as f:
                        f.write(f"{datetime.now()}: [FETCH] {token} from Node {node_idx} ({node_url}) - lazy={is_lazy}\n")
                except: pass

                # Retry loop
                max_retries = 3
                for attempt in range(max_retries):
                    try:
                        resp = requests.get(url, timeout=30)
                        if resp.status_code == 200:
                            content = resp.content
                            
                            is_compressed = (
                                resp.headers.get('X-Zlib') == '1' or 
                                (len(content) > 2 and content[0] == 0x78 and content[1] in (0x01, 0x9C, 0xDA))
                            )
                            if is_compressed and len(content) > 0 and content[0] in (0x7B, 0x5B):
                                is_compressed = False
                            
                            if is_compressed:
                                import zlib
                                try:
                                    content = zlib.decompress(content)
                                except Exception as e:
                                    print(json.dumps({"type": "debug", "msg": f"ERROR: Decompression failed: {e}"}), flush=True)
                                    continue # Try next attempt/retry

                            history_dict = json.loads(content)
                            points_count = sum(len(p) for p in history_dict.values() if isinstance(p, list))
                            
                            success_msg = (
                                f" [HISTORY] SUCCESS: Loaded {points_count} points for {token} "
                                f"from Node {node_idx} (Attempt {attempt+1})"
                            )
                            print(json.dumps({"type": "info", "msg": success_msg}), flush=True)

                            try:
                                with open("logs/chart_history.log", "a", encoding="utf-8") as f:
                                    f.write(f"{datetime.now()}: [SUCCESS] {token} | points={points_count} | node={node_idx}\n")
                            except: pass
                            
                            # Signal start if not lazy (Only for initial full load)
                            if not is_lazy:
                                self.history_signal.emit(HistoryMarker(type="start"))
                            
                            # Attach lazy flag for TokenChart to know how to handle
                            history_dict['_is_lazy'] = is_lazy
                            self.history_signal.emit(history_dict)
                            
                            if not is_lazy:
                                self.history_signal.emit(HistoryMarker(type="end"))
                            return # Success!
                    except Exception as e:
                        if attempt == max_retries - 1:
                             print(json.dumps({"type": "debug", "msg": f"ERROR: History fetch failed after {max_retries} retries: {e}"}), flush=True)
                        time.sleep(1)

            except Exception as e:
                 sys.stderr.write(f"[WARM ERROR] Exception in history fetch thread: {e}\n")
                 import traceback
                 traceback.print_exc(file=sys.stderr)
                 print(json.dumps({"type": "debug", "msg": f"ERROR in history fetch thread: {e}"}), flush=True)
                 self._history_loading = False # Clear on failure

        threading.Thread(target=fetch, daemon=True, name=f"history-fetch-{token}-{'lazy' if is_lazy else 'init'}").start()

    def _poll(self) -> None:
        has_any_updates = False
        if self.stream:
            has_updates = False
            snapshot = self.stream.get_snapshot()
            while snapshot:
                if isinstance(snapshot, ActivationCommand):
                    if self.is_warm:
                        # ACTIVATE!
                        self.is_warm = False
                        t = snapshot.token
                        p = snapshot.params
                        
                        # Update token and chart title
                        self.chart.token = t
                        self.chart.setWindowTitle(f"Chart: {t}")
                        # self.chart._plot_widget.setTitle(f"Price Chart: {t}")
                        
                        # Update params
                        self._deferred_params["token"] = t
                        self._deferred_params.update(p)
                        
                        # Show window
                        self.chart.show()
                        self.chart.raise_()
                        self.chart.activateWindow()
                        
                        # Apply deferred settings (initially missed because warm)
                        # We need to restart timer with correct FPS and call deferred init
                        sys.stderr.write(f"[WARM DEBUG] Activating for {t}, calling _deferred_chart_init\n")
                        sys.stderr.flush()
                        try:
                            self._deferred_chart_init()
                            sys.stderr.write(f"[WARM DEBUG] _deferred_chart_init success for {t}\n")
                        except Exception as e:
                            sys.stderr.write(f"[WARM ERROR] _deferred_chart_init failed: {e}\n")
                            import traceback
                            traceback.print_exc(file=sys.stderr)
                        sys.stderr.flush()
                        
                        # Reset timer to normal FPS
                        interval = int(1000.0 / PYQT_CHART_FPS) if PYQT_CHART_FPS > 0 else 33
                        self._timer.setInterval(interval)
                        
                        # Force process events to render immediately
                        QtWidgets.QApplication.processEvents()
                        
                        # Update stacking setting if provided
                        stacking = p.get("enable_label_stacking", True)
                        self.disable_stacking = not stacking
                        self.chart.enable_label_stacking = stacking
                        
                        # Update auto-close settings if provided
                        auto_close = p.get("auto_close_enabled", False)
                        close_seconds = p.get("auto_close_seconds", 60)
                        self.chart.auto_close_enabled = auto_close
                        self.chart.auto_close_seconds = close_seconds
                        if auto_close:
                            self.chart._inactivity_timer.start(self.chart.auto_close_seconds * 1000)

                        print(json.dumps({
                            "type": "debug",
                            "msg": f"WARM CHART ACTIVATED for {t} (stacking={stacking}, auto_close={auto_close}:{close_seconds}s)"
                        }), flush=True)

                elif isinstance(snapshot, VisibilityUpdate):
                    self.visibility_signal.emit(snapshot)
                elif isinstance(snapshot, HistoryMarker):
                    if snapshot.type == "start":
                        self._history_loading = True
                        self.chart.clear_all_data()
                    else:
                        self._history_loading = False
                        # ✅ БЕСШОВНАЯ СКЛЕЙКА: Сразу вливаем накопленный буфер
                        if self._live_buffer:
                            last_ts = self.chart._last_timestamp
                            # Оставляем только те точки, которые новее последней в истории
                            for s in self._live_buffer:
                                if s.timestamp > last_ts:
                                    self.chart.consume_snapshot(s, redraw=False)
                            self._live_buffer.clear()
                            has_updates = True
                        
                        # Даем команду на финальную перерисовку всей пачки
                        self.chart.finalize_updates(extend_to_now=True)

                else:
                    # Process data snapshot
                    self.chart.consume_snapshot(snapshot, redraw=False)
                    has_updates = True
                
                # Try to get next snapshot immediately to process in batch
                snapshot = self.stream.get_snapshot()
            
            if has_updates:
                has_any_updates = True

        # Poll direct stream queue
        if self._direct_streams and self._direct_queue:
            has_direct_updates = False
            try:
                while True:
                    snapshot = self._direct_queue.get_nowait()
                    
                    if self._history_loading:
                        self._live_buffer.append(snapshot)
                    else:
                        self.chart.consume_snapshot(snapshot, redraw=False)
                        has_direct_updates = True
            except queue.Empty:
                pass
            
            if has_direct_updates:
                has_any_updates = True

        # Finalize updates once per poll ONLY IF there are changes (Strict Data-Driven)
        if has_any_updates:
            # Оптимизация: finalize_updates больше не нужен здесь, 
            # так как TokenChart._throttled_redraw сам опрашивает данные и рисует по time.time()
            pass


    def _submit_demo_snapshot(self, snapshot: PriceSnapshot) -> None:
        self.data_signal.emit(snapshot)


def parse_args(argv: Iterable[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Standalone PyQtGraph chart worker")
    parser.add_argument("token", nargs="?", default="BTC", help="Token symbol to display")
    parser.add_argument(
        "--window",
        type=float,
        default=PYQT_CHART_WINDOW_SECONDS,
        help="Window size in seconds for the rolling chart",
    )
    parser.add_argument(
        "--stdin",
        action="store_true",
        help="Read newline-delimited JSON price snapshots from stdin (default mode)",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Run synthetic data generator instead of waiting for external feed",
    )
    parser.add_argument(
        "--direct-mexc",
        type=str,
        help="Directly stream MEXC prices for the given symbol (e.g. BTC_USDT)",
    )
    parser.add_argument(
        "--direct-all",
        action="store_true",
        help="Directly stream prices from ALL supported exchanges (Binance, Bybit, OKX, etc.)",
    )
    parser.add_argument(
        "--fps",
        type=float,
        default=PYQT_CHART_FPS,
        help="Target refresh rate in frames per second",
    )
    parser.add_argument(
        "--max-points",
        type=int,
        default=PYQT_CHART_MAX_POINTS,
        help="Maximum number of historical points to keep per exchange",
    )
    parser.add_argument(
        "--always-on-top",
        action="store_true",
        help="Keep chart windows on top of all other windows",
    )
    parser.add_argument(
        "--geometry",
        type=str,
        help="Window geometry in WxH+X+Y format",
    )
    parser.add_argument(
        "--dex-address",
        type=str,
        help="Directly stream DEX prices for the given contract address",
    )
    parser.add_argument(
        "--dex-chain",
        type=str,
        help="Chain ID for the DEX token (e.g. 56 for BSC)",
    )
    parser.add_argument("--x", type=int, help="Window X position")
    parser.add_argument("--y", type=int, help="Window Y position")
    parser.add_argument("--warm", action="store_true", help="Start invisible and wait for activation")
    parser.add_argument(
        "--double-click-spreads",
        action="store_true",
        help="Enable opening spread history window on double-click",
    )
    parser.add_argument(
        "--disable-stacking",
        action="store_true",
        help="Disable price label stacking (allow overlap)",
    )
    parser.add_argument(
        "--auto-close",
        action="store_true",
        help="Close window automatically after inactivity",
    )
    parser.add_argument(
        "--auto-close-seconds",
        type=int,
        default=60,
        help="Inactivity timeout in seconds",
    )
    parser.add_argument(
        "--embedded",
        action="store_true",
        help="Run in embedded mode (frameless window)",
    )
    return parser.parse_args(list(argv))


def main(argv: Iterable[str]) -> int:
    args = parse_args(argv)

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)

    stream: Optional[StdInJsonStream] = None
    if args.stdin and not args.demo:
        # If warm, don't filter tokens initially, as we don't know the future token
        token_filter = None if args.warm else args.token
        stream = StdInJsonStream(token_filter=token_filter)

    token_arg = args.token
    if args.warm:
        token_arg = "WARM_STARTUP"

    controller = ChartController(
        token=token_arg,
        stream=stream,
        direct_mexc_symbol=args.direct_mexc,
        direct_all=args.direct_all,
        dex_address=args.dex_address,
        dex_chain=args.dex_chain,
        demo=args.demo,
        always_on_top=args.always_on_top,
        double_click_spreads=args.double_click_spreads,
        disable_stacking=args.disable_stacking,
        auto_close_enabled=args.auto_close,
        auto_close_seconds=args.auto_close_seconds,
        embedded=args.embedded,
    )
    # ✅ ОПТИМИЗАЦИЯ: Форсируем отрисовку окна ПРЯМО СЕЙЧАС, не дожидаясь app.exec_()
    # Это дает еще ~200-300мс выигрыша в восприятии скорости.
    app.processEvents()

    for curve in controller.chart._curves.values():
        curve.max_points = args.max_points

    if args.fps > 0:
        interval_ms = max(1, int(1000.0 / args.fps))
    else:
        interval_ms = 30
    controller._timer.setInterval(interval_ms)
    controller.chart.window_seconds = args.window
    
    # Применяем геометрию если передана
    if args.geometry:
        try:
            # Формат: WxH+X+Y
            import re
            match = re.match(r"(\d+)x(\d+)\+(\-?\d+)\+(\-?\d+)", args.geometry)
            if match:
                w, h, x, y = map(int, match.groups())
                controller.chart.setGeometry(x, y, w, h)
        except Exception as e:
            print(f"Error applying geometry {args.geometry}: {e}")
            
    # Применяем X и Y если переданы
    if args.x is not None and args.y is not None:
        controller.chart.move(args.x, args.y)
    elif args.x is not None:
        controller.chart.move(args.x, controller.chart.y())
    elif args.y is not None:
        controller.chart.move(controller.chart.x(), args.y)

    controller.start()
    
    # Log actual geometry and winId for embedding
    rect = controller.chart.geometry()
    win_id = int(controller.chart.winId())
    print(json.dumps({
        "type": "window_id",
        "value": win_id,
        "token": controller.token
    }), flush=True)
    
    print(json.dumps({
        "type": "debug",
        "msg": f"Chart Geometry: {rect.x()},{rect.y()} {rect.width()}x{rect.height()} | WinID: {win_id}"
    }), flush=True)

    exit_code = 0
    try:
        exit_code = app.exec_()
    finally:
        controller.stop()

    return exit_code


if __name__ == "__main__":  # pragma: no cover - manual invocation
    sys.exit(main(sys.argv[1:]))

