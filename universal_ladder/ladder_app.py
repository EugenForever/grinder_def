import json
import time
import re
import os
import sys
import threading
import queue
import hashlib
import hmac
import requests
import websocket
from datetime import datetime
from urllib.parse import urlencode
import argparse
import ctypes
from ctypes import wintypes
import math
from PyQt5.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, 
                             QHBoxLayout, QLabel, QFrame, QComboBox, QSpinBox, QPushButton, QSplitter,
                             QDialog, QLineEdit, QListWidget, QAbstractItemView, QSizeGrip, QGraphicsDropShadowEffect, QStyle, QMenu, QColorDialog, QTabWidget, QToolButton)
from PyQt5.QtCore import Qt, pyqtSignal, QObject, QTimer, QRectF, QPointF, QRect, QThread, QEvent, QPoint, pyqtSlot, QMetaObject, Q_ARG
from PyQt5.QtGui import QFont, QColor, QBrush, QPen, QPainter, QFontMetrics, QIcon, QPainterPath
from universal_ladder.mexc_metascalp_trader import MetaScalpTrader
from universal_ladder.bybit_trader import BybitTrader
from universal_ladder.gate_trader import GateTrader
from universal_ladder.utils.helpers import format_value, format_price, quantize
from utils.helpers import parse_proxy_url
from universal_ladder.utils.constants import (STYLE_SHEET, COLOR_BUY, COLOR_SELL, COLOR_BG, COLOR_MEXC, COLOR_BINANCE, COLOR_OKX, COLOR_BYBIT, COLOR_GATE, COLOR_BITGET, COLOR_KUCOIN, COLOR_ASTER,
                             COLOR_MY_BUY_ORDER_BORDER, COLOR_MY_BUY_ORDER_BG, COLOR_MY_SELL_ORDER_BORDER, COLOR_MY_SELL_ORDER_BG,
                             COLOR_BEST_BID, COLOR_BEST_ASK,
                             DEFAULT_SYMBOL, DEFAULT_VOLUME_PRESETS,
                             DEFAULT_BUBBLE_SIZE, DEFAULT_TAPE_SPACING, DEFAULT_VOLUME_WEIGHT)
from universal_ladder.ui.layers import ClusterManager, ClusterLayer, BubbleLayer, PriceLayer
from universal_ladder.ui.components import TokenSelectorDialog, PinButton, CustomTitleBar, SettingsDialog, VolumeOverlay
from universal_ladder.core.workers import (DataSignals, MEXCWorker, OKXWorker, BinanceWorker, BybitWorker, GateWorker, BitgetWorker, FastOrderWorker, 
                          PrivateWSWorker, BinancePrivateWSWorker, MexcTrader, GatePrivateWSWorker)
from universal_ladder.bitget_trader import BitgetTrader

# --- UI COMPONENTS MOVED TO ui/components.py ---

# --- SNIPER ENGINE INTEGRATION REMOVED (Browserless Mode) ---

# LEGACY STYLE_SHEET MOVED TO utils/constants.py

# --- WORKER LOGIC MOVED TO core/workers.py ---

# --- WORKER LOGIC MOVED TO core/workers.py ---

# --- CLUSTER LOGIC MOVED TO ui/layers.py ---

# --- UI DRAWING LAYERS MOVED TO ui/layers.py ---

# --- UI COMPONENTS MOVED TO ui/components.py ---

class StdinListener(QThread):
    symbol_received = pyqtSignal(str)
    balance_received = pyqtSignal(float, str)
    orders_received = pyqtSignal(list, str)
    position_received = pyqtSignal(dict, str)
    
    def run(self):
        import sys
        while True:
            try:
                line = sys.stdin.readline()
                if not line: break
                line = line.strip()
                if not line: continue
                
                # print(f"[IPC] {line}", flush=True)

                if line.startswith("SYMBOL:"):
                    # SYMBOL:BTCUSDT
                    self.symbol_received.emit(line.split(":", 1)[1])
                elif line.startswith("BALANCE:"):
                    # BALANCE:MEXC:123.45
                    parts = line.split(":")
                    if len(parts) >= 3:
                        ex = parts[1]
                        bal = float(parts[2])
                        self.balance_received.emit(bal, ex)
                elif line.startswith("ORDERS:"):
                    # ORDERS:MEXC:[{...}]
                    parts = line.split(":", 2)
                    if len(parts) >= 3:
                        ex = parts[1]
                        orders = json.loads(parts[2])
                        self.orders_received.emit(orders, ex)
                elif line.startswith("POSITION:"):
                    # POSITION:MEXC:{"entryPrice": 0.0, "size": 0.0, ...}
                    parts = line.split(":", 2)
                    if len(parts) >= 3:
                        ex = parts[1]
                        pos = json.loads(parts[2])
                        self.position_received.emit(pos, ex)
            except Exception as e:
                print(f"[Ladder] StdinListener error: {e}")

class KucoinWorker(QThread):
    def __init__(self, symbol, signals, market_type="futures"):
        super().__init__()
        self.signals = signals
        self.market_type = market_type.lower()
        # Kucoin symbol formatting: handle BTC, BTC-USDT, BTC_USDT
        s = symbol.upper().replace('-', '_')
        base, quote = s.split('_') if '_' in s else (s, "USDT")
        if self.market_type == "futures":
            if base == "BTC": base = "XBT"
            self.symbol = f"{base}{quote}M"
        else:
            self.symbol = f"{base}-{quote}"
            
        self.running = True
        self.ws = None
        self.snapshot_received = False
        self.buffer = []
        self.last_seq = -1
        self.proxy_url = None
        self.proxy_mode = None
        print(f"[KucoinWorker] Initialized for {self.symbol} (Market: {self.market_type})")

    def get_ws_url(self):
        try:
            proxies = None
            if self.proxy_url and self.proxy_mode in ["All Connections"]:
                proxies = {"http": self.proxy_url, "https": self.proxy_url}
                
            domain = "api-futures" if self.market_type == "futures" else "api"
            url = f"https://{domain}.kucoin.com/api/v1/bullet-public"
            r = requests.post(url, timeout=5, proxies=proxies).json()
            if r.get('data') and r.get('data').get('instanceServers'):
                server = r['data']['instanceServers'][0]
                return f"{server['endpoint']}?token={r['data']['token']}"
        except: return None

    def _fetch_snapshot(self):
        try:
            proxies = None
            if self.proxy_url and self.proxy_mode in ["All Connections"]:
                proxies = {"http": self.proxy_url, "https": self.proxy_url}
                
            if self.market_type == "futures":
                url = f"https://api-futures.kucoin.com/api/v1/level2/snapshot?symbol={self.symbol}"
            else:
                url = f"https://api.kucoin.com/api/v1/market/orderbook/level2_100?symbol={self.symbol}"
            
            r = requests.get(url, timeout=5, proxies=proxies)
            res = r.json()
            if res.get('code') == '200000' and res.get('data'):
                snap = res['data']
                self.last_seq = int(snap.get('sequence') or 0)
                # Emit snapshot to UI
                self.signals.sec_depth_updated.emit({
                    "asks": snap.get('asks', []),
                    "bids": snap.get('bids', []),
                    "exchange": "KUCOIN",
                    "action": "snapshot"
                })
                
                # Process buffer
                for data in self.buffer:
                    if self.market_type == "futures":
                        self._process_delta_futures(data)
                    else:
                        self._process_delta_spot(data)
                self.buffer.clear()
                self.snapshot_received = True
        except Exception as e:
            print(f"[KucoinWorker] Snapshot error: {e}")

    def run(self):
        while self.running:
            url = self.get_ws_url()
            if not url: 
                time.sleep(5)
                continue
                
            phost, pport, pauth, ptype = None, None, None, None
            if self.proxy_url and self.proxy_mode in ["All Connections"]:
                phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

            self.ws = websocket.WebSocketApp(
                url, 
                on_message=self.on_message, 
                on_open=self.on_open,
                on_error=self.on_error,
                on_close=self.on_close
            )
            self.ws.run_forever(
                ping_interval=20, ping_timeout=10,
                http_proxy_host=phost, http_proxy_port=pport, 
                http_proxy_auth=pauth, proxy_type=ptype
            )
            time.sleep(2)

    def on_open(self, ws):
        self.snapshot_received = False
        self.buffer.clear()
        
        # Subscribe to Level 2 (Incremental)
        if self.market_type == "futures":
            topic = f"/contractMarket/level2:{self.symbol}"
            trade_topic = f"/contractMarket/execution:{self.symbol}"
        else:
            topic = f"/market/level2:{self.symbol}"
            trade_topic = f"/market/match:{self.symbol}"
        
        ws.send(json.dumps({"id": int(time.time()), "type": "subscribe", "topic": topic, "response": True}))
        ws.send(json.dumps({"id": int(time.time() + 1), "type": "subscribe", "topic": trade_topic, "response": True}))
        
        # Trigger snapshot fetch in a separate thread
        import threading
        threading.Thread(target=self._fetch_snapshot, daemon=True).start()

    def on_message(self, ws, message):
        if not self.running: return
        try:
            msg = json.loads(message)
            if msg.get("type") != "message": return
            
            topic = msg.get("topic", "")
            data = msg.get("data", {})
            
            if "level2" in topic:
                if not self.snapshot_received:
                    self.buffer.append(data)
                else:
                    now = time.time()
                    if not hasattr(self, '_last_depth_time'): self._last_depth_time = 0
                    if now - self._last_depth_time >= 0.01:
                        if self.market_type == "futures":
                            self._process_delta_futures(data)
                        else:
                            self._process_delta_spot(data)
                        self._last_depth_time = now
            
            elif "execution" in topic or "match" in topic:
                if not hasattr(self, '_trade_buffer'): self._trade_buffer = []
                if not hasattr(self, '_last_trade_emit'): self._last_trade_emit = 0
                
                p = data.get("price")
                sz = data.get("size")
                side_str = data.get("side", "")
                ts_val = data.get("time", data.get("ts", int(time.time()*1000)))
                ts = int(str(ts_val)[:13]) if ts_val else int(time.time()*1000)
                if p is not None and sz is not None:
                    self._trade_buffer.append({
                        "p": p, "v": sz, 
                        "S": 1 if side_str.lower() == 'buy' else 2, 
                        "t": ts, 
                        "exchange": "KUCOIN"
                    })
                
                now = time.time()
                if now - self._last_trade_emit >= 0.01:
                    if self._trade_buffer:
                        self.signals.sec_trades_batch_received.emit(self._trade_buffer)
                        self._trade_buffer = []
                    self._last_trade_emit = now
        except Exception as e:
            pass

    def _process_delta_futures(self, data):
        seq = data.get('sequence')
        if seq <= self.last_seq: return
        
        change = data.get('change', '')
        if not change: return
        parts = change.split(',')
        if len(parts) != 3: return
        
        price = float(parts[0])
        side = parts[1] # "buy" or "sell"
        size = float(parts[2])
        
        upd = {"exchange": "KUCOIN", "action": "update"}
        if side == 'buy':
            upd["bids"] = [[price, size]]
            upd["asks"] = []
        else:
            upd["asks"] = [[price, size]]
            upd["bids"] = []
            
        self.signals.sec_depth_updated.emit(upd)
        self.last_seq = seq

    def _process_delta_spot(self, data):
        # Spot: {"sequenceStart": 123, "sequenceEnd": 125, "changes": {"asks": [...], "bids": [...]}}
        start = int(data.get('sequenceStart', 0))
        end = int(data.get('sequenceEnd', 0))
        
        if end <= self.last_seq: return
        
        changes = data.get('changes', {})
        upd = {"exchange": "KUCOIN", "action": "update"}
        upd["asks"] = [[float(e[0]), float(e[1])] for e in changes.get('asks', [])]
        upd["bids"] = [[float(e[0]), float(e[1])] for e in changes.get('bids', [])]
            
        self.signals.sec_depth_updated.emit(upd)
        self.last_seq = end

    def on_error(self, ws, error):
        pass

    def on_close(self, ws, a, b):
        pass

    def stop(self):
        self.running = False
        if self.ws:
            import threading
            threading.Thread(target=self.ws.close, daemon=True).start()

class LadderWindow(QMainWindow):
    balance_fetched = pyqtSignal(float, str)
    
    def __init__(self):
        super().__init__()
        self.is_exchanges_collapsed = False
        self.is_vol_collapsed = False
        
        self.setMinimumSize(50, 500)
        self.setStyleSheet(STYLE_SHEET)
        
        # --- UNIVERSAL LADDER MODE ---
        self.ladder_type = os.environ.get("GRINDER_LADDER_TYPE", "futures").lower() # 'spot' or 'futures'
        
        # Check for embedding marker
        self.embed_title = os.environ.get("GRINDER_EMBED_TITLE", "")
        # Robust check for embedded mode via Env Var OR Command Line args
        self.is_embedded = bool(self.embed_title) or "--mode" in sys.argv or "--m" in sys.argv

        if self.is_embedded:
            title_prefix = "MEXC Spot" if self.ladder_type == "spot" else "MEXC Futures"
            self.setWindowTitle(f"{title_prefix} - {self.embed_title}")
        else:
            self.setWindowTitle("Universal Ladder (Spot)" if self.ladder_type == "spot" else "Universal Ladder (Futures)")
        
        self.current_symbol = DEFAULT_SYMBOL
        self.view_center_price = 0.0 
        self.tick_size = 0.1
        self.compression = 1
        self.display_mode = "USD" 
        self.vol_divider = 10.0 
        self.default_vol = 10 
        self.contract_multiplier = 0.001 
        self.volume_presets = DEFAULT_VOLUME_PRESETS 
        self.bubble_size = DEFAULT_BUBBLE_SIZE
        self.tape_spacing = DEFAULT_TAPE_SPACING
        self.volume_weight = DEFAULT_VOLUME_WEIGHT 
        self.row_height = 20
        self.tape_volume_power = 0.4      # New
        self.tape_anim_speed = 0.7       # New
        self.tape_adaptive_sizing = False # New
        
        # API Keys
        self.api_key = ""
        self.secret_key = ""
        self.u_id = ""
        self.mexc_futures_api_method = "metascalp"
        
        # Pre-load API method from keys.json before FastOrderWorker is created
        try:
            base_dir = os.path.dirname(os.path.abspath(__file__))
            root_dir = os.path.dirname(base_dir)
            keys_path = os.path.join(root_dir, 'config', 'keys.json')
            if not os.path.exists(keys_path):
                keys_path = os.path.join(root_dir, 'keys.json')
            if os.path.exists(keys_path):
                with open(keys_path, 'r', encoding='utf-8') as f:
                    k = json.load(f)
                self.mexc_futures_api_method = k.get('mexc_futures_api_method', 'metascalp')
        except Exception:
            pass
        
        self.binance_api_key = ""
        self.binance_secret_key = ""
        self.color_my_buy_border = COLOR_MY_BUY_ORDER_BORDER
        self.color_my_buy_bg = COLOR_MY_BUY_ORDER_BG
        self.color_my_sell_border = COLOR_MY_SELL_ORDER_BORDER
        self.color_my_sell_bg = COLOR_MY_SELL_ORDER_BG
        self.okx_api_key = ""
        self.okx_secret_key = ""
        self.okx_passphrase = ""
        self.bybit_api_key = ""
        self.bybit_secret_key = ""
        
        # --- NEW: Smart Density thresholds ---
        self.avg_volume_5m = 0 
        self.vol_stats = {} # {Exchange: "Formatted String"}
        self.threshold_gold = 0
        self.threshold_significant = 0
        self.threshold_binance_gold = 0
        self.threshold_binance_sig = 0
        self.threshold_okx_sig = 0
        self.threshold_kucoin_sig = 0
        self.threshold_aster_sig = 0.0
        self.threshold_aster_book = 0.0
        
        # --- NEW: Dynamic Book Thresholds ---
        self.density_top_pct = 5
        self.density_book_multiplier = 2.0
        self.collapse_btn_width = 60
        self.collapse_btn_height = 15
        self.threshold_mexc_book = 0
        self.threshold_binance_book = 0
        self.threshold_okx_book = 0
        self.threshold_bybit_book = 0
        self.threshold_gate_book = 0
        self.threshold_bitget_book = 0
        self.threshold_kucoin_book = 0
        self.threshold_aster_book = 0
        
        # --- NEW: Dual-Exchange support ---
        self.active_source = "MEXC" # or "BINANCE" or "OKX"
        self.order_book_mexc = {'asks': {}, 'bids': {}}
        self.order_book_binance = {'asks': {}, 'bids': {}}
        self.order_book_okx = {'asks': {}, 'bids': {}}
        self.order_book_bybit = {'asks': {}, 'bids': {}}
        self.order_book_gate = {'asks': {}, 'bids': {}}
        self.order_book_bitget = {'asks': {}, 'bids': {}}
        self.order_book_kucoin = {'asks': {}, 'bids': {}}
        self.order_book_aster = {'asks': {}, 'bids': {}}
        self.position_mexc = None
        self.positions_mexc = {}  # symbol -> position data
        self.position_binance = None
        self.positions_binance = {}
        self.position_okx = None
        self.position_bybit = None
        self.position_gate = None
        self.position_bitget = None
        self.position_kucoin = None
        self.position_aster = None

        # --- NEW: Orders Cache for Snapshot ---
        self.orders_mexc = []
        self.orders_binance = []
        self.orders_okx = []
        self.orders_bybit = []
        self.orders_gate = []
        self.orders_bitget = []
        self.orders_kucoin = []
        self.orders_aster = []
        self.okx_worker = None
        self.bybit_worker = None
        self.gate_worker = None
        self.bitget_worker = None
        self.kucoin_worker = None
        self.aster_worker = None
        self.okx_contract_multiplier = 1.0 # Default
        self.okx_tick_size = 0.1 # Default
        self.bybit_contract_multiplier = 1.0 # Default
        self.bybit_tick_size = 0.1 # Default
        self.kucoin_contract_multiplier = 0.001 # Default
        self.aster_contract_multiplier = 1.0
        self.balance_aster = 0
        
        # UI Reference to "Active" data (will be updated on switch)
        self.order_book = self.order_book_mexc
        
        # UI Colors
        self.color_buy = COLOR_BUY
        self.color_sell = COLOR_SELL
        self.color_bg = COLOR_BG
        self.color_mexc = COLOR_MEXC
        self.color_binance = COLOR_BINANCE
        self.color_okx = COLOR_OKX
        self.color_bybit = COLOR_BYBIT
        self.color_gate = COLOR_GATE
        self.color_bitget = COLOR_BITGET
        self.color_kucoin = COLOR_KUCOIN
        self.color_aster = COLOR_ASTER
        self.color_best_bid = COLOR_BEST_BID
        self.color_best_ask = COLOR_BEST_ASK

        self.multi_tape_enabled = False
        self.multi_tape_mode = "Consolidated" # Default: Consolidated or Independent
        self.hidden_tapes = []
        
        # API KEYS
        self.api_key = ""
        self.secret_key = ""
        # load_config moved to the end of __init__
        self.gate_api_key = ""
        self.gate_secret_key = ""
        self.bitget_api_key = ""
        self.bitget_secret_key = ""
        self.bitget_passphrase = ""
        
        self.api_trader = MexcTrader(self.api_key, self.secret_key)
        self.gate_trader = GateTrader()
        self.bitget_trader = BitgetTrader(market_type=self.ladder_type)
        
        self.trader = None # Будет инициализирован если нужно для REST
        
        self.contract_data = {}
        self.load_mexc_contract_details()
        self.available_tokens = self.load_tokens()
        
        # Интеграция FastOrderWorker (Thread Re-use)
        self.fast_worker = FastOrderWorker(
            getattr(self, 'u_id', ''),
            market_type=self.ladder_type,
            api_method=getattr(self, 'mexc_futures_api_method', 'metascalp')
        )
        self.fast_worker.parent_win = self # Link parent for keys
        
        # DEFAULT HOTKEYS (With Physical Scan Codes for Layout Independence)
        # F=0x46, Q=0x51, H=0x48, Shift=0x10, Up=0x26, Down=0x28
        self.hotkeys = {
            'cancel_all':     {'key': Qt.Key_F,     'native': 0x46},
            'market_buy':     {'key': Qt.Key_Up,    'native': 0x26},
            'market_sell':    {'key': Qt.Key_Down,  'native': 0x28},
            'close_position': {'key': Qt.Key_X,     'native': 0x58},
            'recenter':       {'key': Qt.Key_Shift, 'native': 0x10},
            'tokens':         {'key': Qt.Key_Q,     'native': 0x51},
            'scale':          {'key': Qt.Key_H,     'native': 0x48},
            'sl_tp':          {'key': Qt.Key_T,     'native': 0x54}
        }
        self.fast_worker.order_done.connect(self.on_order_complete)
        self.fast_worker.start()
        self.fast_worker.queue.put({'type': 'WARMUP', 'exchange': 'MEXC'})
        
        # Data Signals for WebSockets
        self.signals = DataSignals()
        self.signals.depth_updated.connect(self.on_depth)
        self.signals.trade_received.connect(self.on_trade)
        self.signals.sec_depth_updated.connect(self.on_sec_depth)
        self.signals.sec_trade_received.connect(self.on_sec_trade)
        
        # 100Hz Batch signals
        self.signals.trades_batch_received.connect(self.on_trades_batch)
        self.signals.sec_trades_batch_received.connect(self.on_sec_trades_batch)
        
        self.signals.avg_vol_updated.connect(self.on_avg_vol_updated)

        self.mexc_worker = None 
        self.binance_worker = None
        self.acc_worker = None # MEXC Private data
        self.binance_acc_worker = None
        self.okx_acc_worker = None
        self.gate_worker = None
        self.aster_worker = None
        
        self.binance_tick_size = 0.1
        self.binance_contract_multiplier = 1.0
        self.bybit_tick_size = 0.1
        self.bybit_contract_multiplier = 1.0
        self.gate_tick_size = 0.1
        self.gate_contract_multiplier = 1.0
        self.bitget_tick_size = 0.1
        self.bitget_contract_multiplier = 1.0
        
        self.is_locked = True
        # is_embedded is set at top of __init__ from ENV
        self.h_key_pressed = False
        self.sl_tp_key_pressed = False
        self.pendings_key_pressed = False
        self.pending_slippage = 0 # In ticks, 0 = Market, >0 = Stop Limit
        self.position_mexc = None
        self.position_binance = None
        self.position_okx = None
        self.position_bybit = None
        self.balance_mexc = 0
        self.balance_binance = 0
        self.balance_okx = 0
        self.balance_bybit = 0
        self.balance_gate = 0
        self.balance_bitget = 0
        self.balance_kucoin = 0
        self.position_gate = None
        self.position_bitget = None
        self.current_position = None # {entryPrice, size, side, pnl}
        self.last_price = 0
        self.mouse_price = None
        
        # Native Resizing is handled via nativeEvent, no manual state needed
        
        # UI Refresh Throttling (100Hz for "Instant" feel)
        self.refresh_timer = QTimer(self)
        self.refresh_timer.timeout.connect(self.refresh_ui)
        self.refresh_timer.start(10)  # 10ms = 100 FPS target (instant response)
        self._needs_refresh = False
        self.cached_buckets = {ex: {'asks': {}, 'bids': {}} for ex in ["mexc", "binance", "okx", "bybit", "gate", "bitget", "kucoin", "aster"]}
        self._buckets_dirty = {ex: False for ex in ["mexc", "binance", "okx", "bybit", "gate", "bitget", "kucoin", "aster"]}

        # IPC Listener (for Workspace communication)
        if self.is_embedded:
            self.stdin_thread = StdinListener()
            self.stdin_thread.balance_received.connect(self.on_balance)
            self.stdin_thread.orders_received.connect(self.on_ws_orders)
            self.stdin_thread.position_received.connect(self.on_ws_position_updated)
            self.stdin_thread.symbol_received.connect(self.connect_symbol)
            self.stdin_thread.start()

        self.central = QWidget()
        self.setCentralWidget(self.central)
        
        # Frameless Window Setup
        self.setWindowFlags(Qt.FramelessWindowHint)
        # Main stylesheet applied in constructor via STYLE_SHEET
        
        # Main Layout
        self.layout = QVBoxLayout(self.central)
        self.layout.setContentsMargins(0,0,0,0); self.layout.setSpacing(0)
        
        # 1. Custom Title Bar
        self.title_bar = CustomTitleBar(self)
        self.title_bar.btn_market.set_type(self.ladder_type)
        self.title_bar.btn_market.type_changed.connect(self.switch_market_type)
        self.layout.addWidget(self.title_bar)
        
        # 2. Header (Existing)
        self.header = QFrame(); self.header.setFixedHeight(60); self.header.setStyleSheet("border-bottom: 2px solid #222;")
        h_layout = QHBoxLayout(self.header)
        h_layout.setContentsMargins(5, 5, 5, 5)
        h_layout.setSpacing(5)
        
        self.btn_ticker = QPushButton(self.current_symbol)
        self.btn_ticker.setFixedWidth(150)
        self.btn_ticker.setStyleSheet("""
            QPushButton { 
                background: #111; color: #00ff88; border: 1px solid #333; 
                padding: 8px; font-weight: bold; font-size: 14px; text-align: left;
            }
            QPushButton:hover { background: #222; border-color: #555; }
        """)
        self.btn_ticker.clicked.connect(self.open_token_selector)
        self.btn_ticker.setCursor(Qt.PointingHandCursor)
        h_layout.addWidget(self.btn_ticker)

        # 2a. More Button (Hidden by default)
        self.btn_more = QToolButton()
        self.btn_more.setText("...")
        self.btn_more.setFixedWidth(30)
        self.btn_more.setStyleSheet("background: #333; color: white; border: 1px solid #555; padding: 2px; font-weight: bold;")
        self.btn_more.setCursor(Qt.PointingHandCursor)
        self.btn_more.setPopupMode(QToolButton.InstantPopup)
        self.btn_more.setVisible(False)
        h_layout.addWidget(self.btn_more)

        h_layout.addStretch()
        
        self.btn_mode = QPushButton("USD")
        self.btn_mode.setObjectName("ModeBtn")
        self.btn_mode.setProperty("variant", "usd")
        self.btn_mode.setStyleSheet("""
            QPushButton#ModeBtn {
                background: #151515;
                color: #ccc;
                border: 1px solid #333;
                padding: 10px 15px;
                font-weight: bold;
                border-radius: 4px;
            }
            QPushButton#ModeBtn:hover {
                background: #1a1a1a;
                border-color: #00ff88;
                color: #00ff88;
            }
        """)
        self.btn_mode.clicked.connect(self.toggle_mode)
        self.btn_mode.setCursor(Qt.PointingHandCursor)
        h_layout.addWidget(self.btn_mode)

        self.btn_lock = QPushButton("LOCKED")
        self.btn_lock.setObjectName("LockBtn")
        self.btn_lock.setProperty("locked", "true")
        self.btn_lock.setCursor(Qt.PointingHandCursor)
        self.btn_lock.clicked.connect(self.toggle_lock)
        h_layout.addWidget(self.btn_lock)


        self.vol_input = QSpinBox()
        self.vol_input.setRange(1, 100000); self.vol_input.setValue(10); self.vol_input.setFixedWidth(80)
        self.vol_input.setToolTip("Введите объем сделки в USDT")
        h_layout.addWidget(self.vol_input)




        self.comp_box = QSpinBox()
        self.comp_box.setRange(1, 10000); self.comp_box.setValue(1); self.comp_box.setFixedWidth(90)
        self.comp_box.setToolTip("Уровень сжатия стакана (шаг цены)")
        self.comp_box.valueChanged.connect(self.change_compression)
        h_layout.addWidget(self.comp_box)
        
        self.spread_lbl = QLabel("")
        self.spread_lbl.setHidden(True)
        # h_layout.addWidget(self.spread_lbl)

        self.balance_lbl = QLabel("Bal: ---")
        self.balance_lbl.setStyleSheet("color: #00ff88; font-weight: bold; font-size: 14px;")
        h_layout.addWidget(self.balance_lbl)

        self.sniper_status = QLabel("")
        self.sniper_status.setHidden(True)
        # h_layout.addWidget(self.sniper_status)
        
        self.setup_overflow_menu()
        self.layout.addWidget(self.header)
        self._setup_main_area()

    def setup_overflow_menu(self):
        """Creates a popup menu for elements that don't fit in the header."""
        from PyQt5.QtWidgets import QWidgetAction
        
        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu { background-color: #1a1a1a; border: 1px solid #333; padding: 5px; }
            QMenu::item { color: #ccc; padding: 8px 20px; border-radius: 4px; }
            QMenu::item:selected { background-color: #2b2b2b; color: #00ff88; }
            QMenu::separator { height: 1px; background: #333; margin: 4px 0px; }
            QLabel { color: #888; font-size: 11px; font-weight: bold; }
            QSpinBox { 
                background: #111; color: #00ff88; border: 1px solid #444; 
                padding: 4px; border-radius: 3px; font-weight: bold;
            }
        """)

        # 1. Volume Section
        vol_action = QWidgetAction(menu)
        vol_container = QWidget()
        vol_lay = QHBoxLayout(vol_container)
        vol_lay.setContentsMargins(10, 4, 10, 4)
        lbl_vol = QLabel("SIZE (USDT):")
        vol_lay.addWidget(lbl_vol)
        
        menu_vol = QSpinBox()
        menu_vol.setRange(1, 100000)
        menu_vol.setValue(self.vol_input.value())
        menu_vol.setFixedWidth(80)
        menu_vol.valueChanged.connect(self.vol_input.setValue)
        self.vol_input.valueChanged.connect(menu_vol.setValue)
        vol_lay.addWidget(menu_vol)
        vol_action.setDefaultWidget(vol_container)
        menu.addAction(vol_action)

        # 2. Compression Section
        comp_action = QWidgetAction(menu)
        comp_container = QWidget()
        comp_lay = QHBoxLayout(comp_container)
        comp_lay.setContentsMargins(10, 4, 10, 4)
        lbl_comp = QLabel("STEP (COMP):")
        comp_lay.addWidget(lbl_comp)
        
        menu_comp = QSpinBox()
        menu_comp.setRange(1, 10000)
        menu_comp.setValue(self.comp_box.value())
        menu_comp.setFixedWidth(80)
        menu_comp.valueChanged.connect(self.comp_box.setValue)
        self.comp_box.valueChanged.connect(menu_comp.setValue)
        comp_lay.addWidget(menu_comp)
        comp_action.setDefaultWidget(comp_container)
        menu.addAction(comp_action)

        menu.addSeparator()

        # 3. Mode Toggle Section
        mode_action = QWidgetAction(menu)
        mode_container = QWidget()
        mode_lay = QHBoxLayout(mode_container)
        mode_lay.setContentsMargins(10, 4, 10, 4)
        lbl_mode = QLabel("CURRENCY:")
        mode_lay.addWidget(lbl_mode)
        
        self.menu_btn_mode = QPushButton(self.btn_mode.text())
        self.menu_btn_mode.setFixedWidth(80)
        self.menu_btn_mode.setStyleSheet(self.btn_mode.styleSheet())
        self.menu_btn_mode.clicked.connect(self.toggle_mode)
        mode_lay.addWidget(self.menu_btn_mode)
        mode_action.setDefaultWidget(mode_container)
        menu.addAction(mode_action)

        # 4. Lock Toggle Section
        lock_action = QWidgetAction(menu)
        lock_container = QWidget()
        lock_lay = QHBoxLayout(lock_container)
        lock_lay.setContentsMargins(10, 4, 10, 4)
        lbl_lock = QLabel("CENTRING:")
        lock_lay.addWidget(lbl_lock)
        
        self.menu_btn_lock = QPushButton(self.btn_lock.text())
        self.menu_btn_lock.setFixedWidth(80)
        self.menu_btn_lock.setStyleSheet("""
            QPushButton { 
                background: #151515; color: #ccc; border: 1px solid #333; 
                padding: 5px; font-weight: bold; border-radius: 4px;
            }
            QPushButton:hover { background: #1a1a1a; border-color: #00ff88; color: #00ff88; }
        """)
        self.menu_btn_lock.clicked.connect(self.toggle_lock)
        lock_lay.addWidget(self.menu_btn_lock)
        lock_action.setDefaultWidget(lock_container)
        menu.addAction(lock_action)

        self.btn_more.setMenu(menu)

    def resizeEvent(self, event):
        # Responsive Header Logic
        width = self.width()
        # Threshold for compact view
        is_compact = width < 400
        
        # Apply header styling
        if is_compact:
            self.header.setStyleSheet("border-bottom: 2px solid #333;")
        else:
            self.header.setStyleSheet("border-bottom: 2px solid #222;")

        self.btn_more.setVisible(is_compact)
        
        # Hide/Show elements based on compactness
        self.btn_mode.setVisible(not is_compact)
        self.btn_lock.setVisible(not is_compact)
        self.vol_input.setVisible(not is_compact)
        self.comp_box.setVisible(not is_compact)
        # self.balance_lbl.setVisible(not is_compact) # Always visible per user request

        # Dynamic ticker width
        if is_compact:
            self.btn_ticker.setFixedWidth(min(120, width // 4))
        else:
            self.btn_ticker.setFixedWidth(150)

        # Позиционируем оверлей в левом нижнем углу main_area
        self.position_vol_overlay()
            
        # Update SizeGrip position
        if hasattr(self, 'size_grip') and hasattr(self, 'bottom_bar'):
             self.size_grip.move(self.bottom_bar.width()-15, self.bottom_bar.height()-15)
             
        super().resizeEvent(event)

    def _setup_main_area(self):
        # Continue UI construction
        self.main_area = QWidget()
        self.main_area.setMouseTracking(True)
        self.main_area_layout = QVBoxLayout(self.main_area)
        self.main_area_layout.setContentsMargins(12,0,0,0)
        
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setHandleWidth(2)
        self.splitter.setStyleSheet("QSplitter::handle { background: #333; }")
        
        # Dual Managers
        self.cluster_mgr_mexc = ClusterManager()
        self.cluster_mgr_binance = ClusterManager()
        self.cluster_mgr_okx = ClusterManager()
        self.cluster_mgr_bybit = ClusterManager()
        self.cluster_mgr_gate = ClusterManager()
        self.cluster_mgr_bitget = ClusterManager()
        self.cluster_mgr_kucoin = ClusterManager()
        self.cluster_mgr_aster = ClusterManager()
        self.bubbles_mexc = BubbleLayer(source="MEXC")
        self.bubbles_binance = BubbleLayer(source="BINANCE")
        self.bubbles_okx = BubbleLayer(source="OKX")
        self.bubbles_bybit = BubbleLayer(source="BYBIT")
        self.bubbles_binance.hide()
        self.bubbles_okx.hide()
        self.bubbles_bybit.hide()
        self.bubbles_gate = BubbleLayer(source="GATE")
        self.bubbles_gate.hide()
        self.bubbles_bitget = BubbleLayer(source="BITGET")
        self.bubbles_bitget.hide()
        self.bubbles_kucoin = BubbleLayer(source="KUCOIN")
        self.bubbles_kucoin.hide()
        self.bubbles_aster = BubbleLayer(source="ASTER")
        self.bubbles_aster.hide()
        
        # List of all bubble layers for multi-tape synchronization
        self.all_bubble_layers = [
            self.bubbles_mexc, self.bubbles_binance, self.bubbles_okx, 
            self.bubbles_bybit, self.bubbles_gate, self.bubbles_bitget, 
            self.bubbles_kucoin, self.bubbles_aster
        ]
        
        # Set active bubble reference (critical for initial animation)
        self.bubbles = self.bubbles_mexc
        
        self.cluster_layer = ClusterLayer(self.cluster_mgr_mexc)
        self.cluster_layer.source = "MEXC"
        self.price_layer = PriceLayer()
        
        self.splitter.addWidget(self.cluster_layer)
        self.splitter.addWidget(self.bubbles_mexc)
        self.splitter.addWidget(self.bubbles_binance)
        self.splitter.addWidget(self.bubbles_okx)
        self.splitter.addWidget(self.bubbles_bybit)
        self.splitter.addWidget(self.bubbles_gate)
        self.splitter.addWidget(self.bubbles_bitget)
        self.splitter.addWidget(self.bubbles_kucoin)
        self.splitter.addWidget(self.bubbles_aster)
        self.splitter.addWidget(self.price_layer)
        
        # Initial proportions
        self.splitter.setStretchFactor(0, 0) # Clusters
        self.splitter.setStretchFactor(1, 1) # Bubbles MEXC
        self.splitter.setStretchFactor(2, 1) # Bubbles BINANCE
        self.splitter.setStretchFactor(3, 1) # Bubbles OKX
        self.splitter.setStretchFactor(4, 1) # Bubbles BYBIT
        self.splitter.setStretchFactor(5, 1) # Bubbles GATE
        self.splitter.setStretchFactor(6, 1) # Bubbles BITGET
        self.splitter.setStretchFactor(7, 1) # Bubbles KUCOIN
        self.splitter.setStretchFactor(8, 1) # Bubbles ASTER
        self.splitter.setStretchFactor(9, 0) # PriceLayer
        self.splitter.setSizes([150, 450, 450, 450, 450, 450, 450, 450, 450, 220])
        
        self.main_area_layout.addWidget(self.splitter)
        self.layout.addWidget(self.main_area)
        
        # Save splitter sizes whenever they are changed manually
        self.splitter.splitterMoved.connect(lambda: self.save_config())
        
        self.splitter.splitterMoved.connect(lambda: self.position_vol_overlay())
        
        # --- VOLUME OVERLAY ---
        self.vol_overlay = VolumeOverlay(self.main_area)
        self.vol_overlay.rebuild_buttons(self.volume_presets)
        self.vol_overlay.show()
        
        # --- PHASE 3: LOAD CONFIG AND APPLY THEME ---
        # Called after UI creation so apply_settings can find layers, 
        # but before workers start so they get correct API keys.
        self.load_config()
        
        # Position immediately (don't wait for resizeEvent)
        QTimer.singleShot(100, self.position_vol_overlay)
        
        # --- BOTTOM BAR (PING) ---
        self.bottom_bar = QFrame()
        self.bottom_bar.setFixedHeight(25)
        self.bottom_bar.setStyleSheet("border-top: 1px solid #222;")
        bb_layout = QHBoxLayout(self.bottom_bar)
        bb_layout.setContentsMargins(10, 0, 10, 0)
        
        # bb_layout.addWidget(self.ping_lbl) # Hiding Ping as requested
        
        self.sent_ping_lbl = QLabel("Sent: --- ms")
        self.sent_ping_lbl.setStyleSheet("color: #666; font-family: Consolas; margin-left: 15px; background: transparent;")
        bb_layout.addWidget(self.sent_ping_lbl)
        
        self.order_ping_lbl = QLabel("Trade: --- ms")
        self.order_ping_lbl.setStyleSheet("color: #666; font-family: Consolas; margin-left: 15px; background: transparent;")
        bb_layout.addWidget(self.order_ping_lbl)
        
        bb_layout.addStretch()

        # Position Info (Right Aligned - Multi Segment)
        self.pos_entry_lbl = QLabel("")
        self.pos_entry_lbl.setAlignment(Qt.AlignCenter)
        self.pos_entry_lbl.setMinimumWidth(0)
        self.pos_entry_lbl.setStyleSheet("color: white; font-family: Consolas; font-weight: bold; background: transparent; border-right: 1px solid #333;")
        bb_layout.addWidget(self.pos_entry_lbl)

        self.pos_size_lbl = QLabel("")
        self.pos_size_lbl.setAlignment(Qt.AlignCenter)
        self.pos_size_lbl.setMinimumWidth(0)
        self.pos_size_lbl.setStyleSheet("color: white; font-family: Consolas; font-weight: bold; background: transparent; border-left: 1px solid #333;")
        bb_layout.addWidget(self.pos_size_lbl)

        self.pos_pnl_lbl = QLabel("")
        self.pos_pnl_lbl.setAlignment(Qt.AlignCenter)
        self.pos_pnl_lbl.setMinimumWidth(0)
        self.pos_pnl_lbl.setStyleSheet("color: white; font-family: Consolas; font-weight: bold; background: transparent; border-left: 1px solid #333;")
        bb_layout.addWidget(self.pos_pnl_lbl)
        
        self.layout.addWidget(self.bottom_bar)

        # Size Grip for resizing (since frameless)
        self.size_grip_layout = QHBoxLayout()
        self.size_grip_layout.setContentsMargins(0,0,0,0)
        self.size_grip_layout.addStretch()
        self.size_grip = QSizeGrip(self)
        self.size_grip.setFixedSize(15, 15)
        self.size_grip.setStyleSheet("background: transparent;")
        # Overlay size grip on bottom right
        self.size_grip.setParent(self.bottom_bar)
        self.size_grip.move(self.width()-15, self.bottom_bar.height()-15)

        # Перехват событий клавиатуры
        self.setFocusPolicy(Qt.StrongFocus)
        self.main_area.setFocusPolicy(Qt.StrongFocus)
        
        self.main_area.wheelEvent = self.handle_wheel
        self.main_area.leaveEvent = self.handle_leave


        
        # Private Data Workers will be started in connect_symbol(self.current_symbol) below
        
        self.balance_mexc = 0
        self.balance_binance = 0
        self.position_mexc = None
        self.position_mexc = None
        self.position_binance = None
        
        self.cluster_bar_width = 75
        self.collapse_btn_width = 60
        self.collapse_btn_height = 15
        
        # Smart Density Thresholds (Initial defaults)
        self.threshold_gold = 1000000
        self.threshold_significant = 2000000
        self.threshold_binance_gold = 1000000
        self.threshold_binance_sig = 2000000
        self.threshold_bybit_gold = 1000000
        self.threshold_bybit_sig = 2000000
        self.avg_volume_5m = 1000000
        
        # Load settings and keys from config.json
        
        # Connect to initial symbol is now deferred to __main__ to respect CLI args
        
        # Ensure focus and set default exchange
        QTimer.singleShot(500, lambda: self.switch_exchange("MEXC"))
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFocus()
        
        # MetaScalp Trader initialization already handled above
        
        self.pending_executions = [] # List of {'time': t, 'price': p, 'side': s, 'oid': None}
        self.id_to_time = {} # orderId -> sending_time
        self.cancel_start_time = 0
        
        # Install event filter to catch F key globally
        self.installEventFilter(self)
        
        self.balance_fetched.connect(self.on_balance)
        
        # No browser to start
        
        # Periodic UI Label Sync (Bulletproof fix for stale labels)
        self.ui_refresh_timer = QTimer(self)
        self.ui_refresh_timer.timeout.connect(self.update_ui_labels_force)
        self.ui_refresh_timer.start(500)

        if self.embed_title:
            self.stdin_listener = StdinListener(self)
            self.stdin_listener.symbol_received.connect(self.change_ticker)
            self.stdin_listener.balance_received.connect(self.on_balance)
            self.stdin_listener.orders_received.connect(self.on_ws_orders)
            self.stdin_listener.position_received.connect(self.on_ws_position_updated)
            self.stdin_listener.start()
        
    def update_ui_labels_force(self):
        """Forcefully sync UI labels from internal variables to prevent stale displays."""
        try:
            source = self.active_source
            bal = 0
            if source == "BITGET": bal = getattr(self, 'balance_bitget', 0)
            elif source == "MEXC": bal = getattr(self, 'balance_mexc', 0)
            elif source == "BINANCE": bal = getattr(self, 'balance_binance', 0)
            elif source == "OKX": bal = getattr(self, 'balance_okx', 0)
            elif source == "BYBIT": bal = getattr(self, 'balance_bybit', 0)
            elif source == "GATE": bal = getattr(self, 'balance_gate', 0)
            
            # Use getattr with a default of 0 to avoid tracebacks if internal variables aren't initialized
            # But DO NOT CALL on_balance, as it overrides the internal variable and log spam.
            if hasattr(self, 'balance_lbl'): # Changed from balance_label to balance_lbl based on context
                self.balance_lbl.setText(f"Bal: {bal:.2f} $")

            title = f"{source} Ladder | {self.current_symbol} | Balance: {bal:.2f} USDT"
            if self.embed_title:
                title = f"{title} - {self.embed_title}"
            self.setWindowTitle(title)
        except Exception as e:
            print(f"[FuturesLadder] update_ui_labels_force error: {e}")


    def _is_hotkey(self, event, action):
        hk = self.hotkeys.get(action)
        if not hk: return False
        if isinstance(hk, dict):
            if event.nativeVirtualKey() == hk.get('native', 0): return True
            if event.key() == hk.get('key', 0): return True
        else:
            if event.key() == hk: return True
        return False

    def eventFilter(self, obj, event):
        if event.type() == event.KeyPress:
            # Dynamic Hotkeys (Layout Independent)
            if self._is_hotkey(event, 'cancel_all'):
                print(f"[Ladder] Cancel All")
                threading.Thread(target=self.cancel_all_thread, daemon=True).start()
                return True
            elif self._is_hotkey(event, 'market_buy'):
                print(f"[Ladder] Market Buy")
                usd_vol = float(self.vol_input.value())
                contracts = self.get_contracts_from_usd(usd_vol)
                self.fast_worker.queue.put({
                    'type': 'MARKET', 'symbol': self.current_symbol, 
                    'vol': contracts, 'side': 1, 'exchange': self.active_source
                })
                return True
            elif self._is_hotkey(event, 'market_sell'):
                print(f"[Ladder] Market Sell")
                usd_vol = float(self.vol_input.value())
                contracts = self.get_contracts_from_usd(usd_vol)
                self.fast_worker.queue.put({
                    'type': 'MARKET', 'symbol': self.current_symbol, 
                    'vol': contracts, 'side': 3, 'exchange': self.active_source
                })
                return True
            elif self._is_hotkey(event, 'close_position'):
                print(f"[Ladder] Close Position")
                threading.Thread(target=self.close_position_thread, daemon=True).start()
                return True
        return super().eventFilter(obj, event)
        

        
    def cancel_all_thread(self):
        # if self.browser_trader._cancel_pending: return -- REMOVED
        self.cancel_start_time = time.time()
        self.order_ping_lbl.setText("Cancel: ...")
        
        # CRITICAL FIX: Clear visual ghost orders IMMEDIATELY, don't wait for WebSocket
        if hasattr(self, 'price_layer'):
            self.price_layer.orders = []
            self.price_layer.update()
        
        self.fast_worker.queue.put({
            'type': 'CANCEL_ALL',
            'symbol': self.current_symbol,
            'exchange': self.active_source
        })

    def close_position_thread(self):
        self.fast_worker.queue.put({
            'type': 'CLOSE_POSITION',
            'symbol': self.current_symbol,
            'exchange': self.active_source
        })

        


    def on_ws_position_updated(self, data, source="MEXC"):
        # STRICT FILTER: Ensure Spot and Futures events are isolated.
        is_spot_data = "_SPOT" in source.upper()
        if self.ladder_type == "futures" and is_spot_data:
            return
        if self.ladder_type == "spot" and not is_spot_data:
            # Embedded workspace correctly suffixes all Spot data. Reject non-spot here.
            if getattr(self, "is_embedded", False):
                return

        # Normalize symbol for comparison
        def normalize(s): return str(s).replace('_', '').replace('-', '').replace('SWAP', '').replace('SPOT', '').upper()
        target = normalize(self.current_symbol)
        
        # Centralized symbol filter (using 'symbol' field added to workers)
        item_sym = data.get('symbol') if isinstance(data, dict) else None
        if item_sym and normalize(item_sym) != target:
            # print(f"[Ladder] {source} Position ignored: {item_sym} != {self.current_symbol}")
            return

        # MEXC Keys: holdVol (size), entryPrice, side (1=Long, 2=Short), pnl
        if source == "BITGET":
            # print(f"[DEBUG] Bitget Position Update: {data}")
            self.position_bitget = data if data and data.get('size', 0) > 0 else None
            if not self.position_bitget and data:
                # print("[DEBUG] Bitget Position CLEARED (size=0 or empty)")
                pass
        elif source == "MEXC":
            pos = data if isinstance(data, dict) else (data[0] if data else None)
            if pos:
                sym = pos.get('symbol', '')
                raw_side = pos.get('side', pos.get('positionType', pos.get('positionSide', pos.get('holdSide', 1))))
                if isinstance(raw_side, str):
                    side = 1 if raw_side.lower() in ['long', 'buy', '1'] else 2
                else:
                    side = int(raw_side)
                size = float(pos.get('holdVol', pos.get('positionSize', pos.get('vol', 0))))
                if size > 0:
                    pos_data = {
                        'entryPrice': float(pos.get('openAvgPrice', pos.get('holdAvgPrice', pos.get('entryPrice', pos.get('avgEntryPrice', pos.get('openPrice', 0)))))),
                        'size': size,
                        'side': side,
                        'pnl': float(pos.get('pnl', pos.get('unrealizedPnl', pos.get('profitRatio', 0)))),
                        'positionId': pos.get('positionId', pos.get('id', 0)),
                        'symbol': sym
                    }
                    self.positions_mexc[sym] = pos_data
                    self.position_mexc = pos_data
                else:
                    if sym in self.positions_mexc:
                        del self.positions_mexc[sym]
                    self.position_mexc = None
            else:
                self.positions_mexc.clear()
                self.position_mexc = None
        elif source == "BINANCE":
            self.position_binance = data if data and data.get('size', 0) > 0 else None
            # PROACTIVE CLEANUP: If position is 0, clear all SL/TP orders for this symbol from cache
            if not self.position_binance and hasattr(self, 'orders_binance'):
                target = normalize(self.current_symbol)
                new_orders = [o for o in self.orders_binance if not (normalize(o.get('symbol','')) == target and o.get('type') in ['stop', 'take_profit', 'take_profit_market', 'stop_market'])]
                if len(new_orders) != len(self.orders_binance):
                    self.orders_binance = new_orders
                    if self.active_source == "BINANCE":
                        self.update_orders_display()
        elif source == "OKX":
            self.position_okx = data if data and data.get('size', 0) > 0 else None
        elif source == "BYBIT":
            self.position_bybit = data if data and data.get('size', 0) > 0 else None
        elif source == "GATE":
            self.position_gate = data if data and data.get('size', 0) > 0 else None
        
        if source != self.active_source: return
        
        # update current position reference
        if source == "MEXC": self.current_position = self.position_mexc
        elif source == "BINANCE": self.current_position = self.position_binance
        elif source == "OKX": self.current_position = self.position_okx
        elif source == "BYBIT": self.current_position = self.position_bybit
        elif source == "GATE": self.current_position = self.position_gate
        elif source == "BITGET": self.current_position = self.position_bitget
    
        self._needs_refresh = True
        self.update_position_ui()

    def update_position_ui(self):
        # Get position for current symbol
        if self.active_source == "MEXC":
            pos = self.positions_mexc.get(self.current_symbol)
        else:
            pos = self.current_position

        if not pos or pos.get('size', 0) == 0:
            # Clear labels and revert to neutral style
            self.pos_entry_lbl.setText("")
            self.pos_size_lbl.setText("")
            self.pos_pnl_lbl.setText("")
            self.pos_size_lbl.setStyleSheet("color: white; font-family: Consolas; font-weight: bold; background: transparent; border-left: 1px solid #333;")
            self.pos_pnl_lbl.setStyleSheet("color: white; font-family: Consolas; font-weight: bold; background: transparent; border-left: 1px solid #333;")
            return

        # Determine PnL based on Mark Price (if available) or Last Price
        entry = pos['entryPrice']
        side = pos['side'] # 1=Long, 2=Short
        last_p = getattr(self, 'last_price', entry) # Fallback to entry price if no market data yet
        
        pnl_pct = 0
        if entry > 0:
            if side == 1: pnl_pct = (last_p - entry) / entry * 100
            else: pnl_pct = (entry - last_p) / entry * 100
        
        is_profit = pnl_pct >= 0
        bg_color = "#008800" if is_profit else "#880000" # Background for Size and PnL segments
        
        self.pos_entry_lbl.setText(f"{entry:,.2f}" if entry >= 1 else f"{entry:.6f}")
        adj_size = self.get_adjusted_vol(pos['size'])
        if self.display_mode == "USD":
            v_usd = adj_size * entry
            self.pos_size_lbl.setText(format_value(v_usd, "USD"))
        else:
            self.pos_size_lbl.setText(f"{adj_size:g}")
        self.pos_pnl_lbl.setText(f"{pnl_pct:+.2f}%")
        
        # Style segments individually to match screenshot
        self.pos_size_lbl.setStyleSheet(f"color: white; font-family: Consolas; font-weight: bold; background: {bg_color}; border-left: 1px solid #ffffff33;")
        self.pos_pnl_lbl.setStyleSheet(f"color: white; font-family: Consolas; font-weight: bold; background: {bg_color}; border-left: 1px solid #ffffff33;")
        self.bottom_bar.setStyleSheet("background: #050505; border-top: 1px solid #222;") # Reset main bar color

    def on_balance(self, bal, source="MEXC"):
        # STRICT FILTER: Ensure Spot and Futures events are isolated.
        is_spot_data = "_SPOT" in source.upper()
        if self.ladder_type == "futures" and is_spot_data:
            return
        if self.ladder_type == "spot" and not is_spot_data:
            # Embedded workspace correctly suffixes all Spot data. Reject non-spot here.
            if getattr(self, "is_embedded", False):
                return
        # If in spot mode, we normalize the source name for the local variables below
        clean_source = source.upper().replace("_SPOT", "")
            
        if clean_source == "MEXC": self.balance_mexc = bal
        elif clean_source == "BINANCE": self.balance_binance = bal
        elif clean_source == "OKX": self.balance_okx = bal
        elif clean_source == "BYBIT": self.balance_bybit = bal
        elif clean_source == "GATE": self.balance_gate = bal
        elif clean_source == "BITGET": self.balance_bitget = bal
        elif clean_source == "ASTER": self.balance_aster = bal
    
        if clean_source == self.active_source.upper():
            title = f"{clean_source} Ladder | {self.current_symbol} | Balance: {bal:.2f} USDT"
            if self.embed_title:
                title = f"{title} - {self.embed_title}"
            self.setWindowTitle(title)
            self.balance_lbl.setText(f"Bal: {bal:.2f} $")
            # print(f"[DEBUG UI] Balance Label updated to: {bal:.2f} $")

    def on_ws_orders(self, orders, source="MEXC"):
        # STRICT FILTER: Ensure Spot and Futures events are isolated.
        is_spot_data = "_SPOT" in source.upper()
        if self.ladder_type == "futures" and is_spot_data:
            return
        if self.ladder_type == "spot" and not is_spot_data:
            # Embedded workspace correctly suffixes all Spot data. Reject non-spot here.
            if getattr(self, "is_embedded", False):
                return
        
        clean_source = source.upper().replace("_SPOT", "")

        # Update local cache for all exchanges (STORE ALL ORDERS, NOT FILTERED)
        if clean_source == "MEXC": self.orders_mexc = orders
        elif clean_source == "BINANCE": self.orders_binance = orders
        elif clean_source == "OKX": self.orders_okx = orders
        elif clean_source == "BYBIT": self.orders_bybit = orders
        elif clean_source == "GATE": self.orders_gate = orders
        elif clean_source == "BITGET": self.orders_bitget = orders
        elif clean_source == "KUCOIN": self.orders_kucoin = orders
        elif clean_source == "ASTER": self.orders_aster = orders

        # Update display if this is the active source
        if clean_source == self.active_source.upper().replace("_SPOT", ""):
            self.update_orders_display()

    def update_orders_display(self):
        """Filters the current active source's orders by current symbol and updates the UI."""
        source = self.active_source.upper().replace("_SPOT", "")
        if source == "MEXC": raw_orders = self.orders_mexc
        elif source == "BINANCE": raw_orders = self.orders_binance
        elif source == "OKX": raw_orders = self.orders_okx
        elif source == "BYBIT": raw_orders = self.orders_bybit
        elif source == "GATE": raw_orders = self.orders_gate
        elif source == "BITGET": raw_orders = self.orders_bitget
        elif source == "KUCOIN": raw_orders = getattr(self, 'orders_kucoin', [])
        elif source == "ASTER": raw_orders = getattr(self, 'orders_aster', [])
        else: raw_orders = []
        
        # Normalize function for filtering
        def normalize(s): return str(s).replace('_', '').replace('-', '').replace('SWAP', '').replace('SPOT', '').upper()
        target = normalize(self.current_symbol)
        
        # Filter by current symbol
        filtered = [o for o in raw_orders if normalize(o.get('symbol', '')) == target]
        
        if hasattr(self, 'price_layer'):
            self.price_layer.update_orders(filtered)


    

    def position_vol_overlay(self):
        """Позиционируем кнопки выбора биржи"""
        if hasattr(self, 'vol_overlay') and hasattr(self, 'main_area') and hasattr(self, 'splitter'):
            self.vol_overlay.adjustSize()
            
            mapping = {
                "MEXC": 1, "BINANCE": 2, "OKX": 3, 
                "BYBIT": 4, "GATE": 5, "BITGET": 6, 
                "KUCOIN": 7
            }
            
            idx = mapping.get(self.active_source, 1)
            handle_x = self.splitter.handle(idx).x()
            
            x = self.splitter.x() + handle_x + 5
            y = self.main_area.height() - self.vol_overlay.sizeHint().height() - 20
            
            self.vol_overlay.move(x, y)
            self.vol_overlay.raise_()


    def ensure_price_column_width(self):
        """Checks if the price column is wide enough and expands it if necessary."""
        if not hasattr(self, 'price_layer') or not hasattr(self, 'splitter'):
            return
            
        req_w = self.price_layer.get_required_width(self)
        sizes = self.splitter.sizes()
        if len(sizes) < 8: return
        
        current_price_w = sizes[7]
        if current_price_w < req_w:
            # Expand price column and shrink the bubble columns proportionally
            diff = req_w - current_price_w
            sizes[7] = req_w
            
            # Substract diff from bubble columns (indices 1 to 6)
            per_col_diff = diff // 6
            for i in range(1, 7):
                sizes[i] = max(50, sizes[i] - per_col_diff)
            
            self.splitter.setSizes(sizes)
            # setSizes triggers splitterMoved which saves config.


    def set_volume(self, val):
        self.vol_input.setValue(val)
        # Визуальный фидбек на оверлее можно добавить, но пока просто меняем инпут
    def get_adjusted_vol(self, raw_vol, source=None):
        src = source or self.active_source
        if src == "BINANCE":
            # Binance quantities are already in base units (e.g., BTC, ETH)
            return raw_vol
        elif src == "BITGET":
            # Bitget V2 quantities (size) are in base units (BTC/ETH)
            return raw_vol
        elif src == "OKX":
            # OKX quantities (sz) are in contracts, multiply by ctVal (multiplier)
            return raw_vol * getattr(self, 'okx_contract_multiplier', 1.0)
        elif src == "MEXC":
            # MEXC quantities are in contracts, so we multiply by the contract size
            return raw_vol * getattr(self, 'mexc_contract_multiplier', 0.001)
        elif src == "BYBIT":
            return raw_vol * getattr(self, 'bybit_contract_multiplier', 1.0)
        elif src == "GATE":
            return raw_vol * getattr(self, 'gate_contract_multiplier', 1.0)
        elif src == "KUCOIN":
            if self.ladder_type == "spot": return raw_vol
            return raw_vol * getattr(self, 'kucoin_contract_multiplier', 0.001)
        return raw_vol * self.contract_multiplier

    def get_contracts_from_usd(self, usd_vol, price=None):
        if price is None: price = self.view_center_price
        if not price or price <= 0: return 1.0
        raw_contracts = usd_vol / (price * self.contract_multiplier) if self.contract_multiplier > 0 else 0
        
        # If it's BYBIT, BINANCE, or BITGET, we use exact float (format_quantity will handle rounding)
        if self.active_source in ["BYBIT", "BINANCE", "BITGET"]:
            return raw_contracts
            
        # For others (MEXC, OKX), we usually use rounded/integer contracts
        # For GATE Spot, use exact float (tokens). For GATE Futures, contracts are integers.
        if self.active_source == "GATE":
            if getattr(self, 'ladder_type', 'futures') == 'spot':
                return raw_contracts
            else:
                # Return rounded int for futures. If 0, the caller's guard catches it safely.
                return float(int(round(raw_contracts)))
        
        # For OKX, use lot size for rounding, don't force integer contracts.
        if self.active_source == "OKX":
            lot_sz = getattr(self, "okx_lot_size", 1.0)
            if lot_sz <= 0: lot_sz = 1.0
            
            # Round to nearest multiple of lot_sz
            contracts = round(raw_contracts / lot_sz) * lot_sz
            
            if contracts < lot_sz:
                contract_value = (price or self.view_center_price or 1) * self.contract_multiplier
                min_usd = contract_value * lot_sz
                print(f"[OKX] Volume too small: ${usd_vol:.1f} < min lot {lot_sz} (~${min_usd:.2f})")
                return 0.0
            
            # Use appropriate precision based on lot_sz (e.g. 0.01 -> 2 decimals)
            import math
            if lot_sz < 1:
                decimals = max(0, int(-math.log10(lot_sz)))
                return float(round(contracts, decimals))
            return int(contracts)

            
        return max(1, round(raw_contracts))

    def load_config(self):
        try:
            # 1. Resolve Project Root
            base_dir = os.path.dirname(os.path.abspath(__file__)) # universal_ladder
            root_dir = os.path.dirname(base_dir)
            
            # 2. Get Prefix based on ladder_type
            prefix = "spot_" if self.ladder_type == "spot" else "futures_"
            
            # 3. Load Keys
            keys_path = os.path.join(root_dir, 'config', 'keys.json')
            if not os.path.exists(keys_path):
                keys_path = os.path.join(root_dir, 'keys.json')  # legacy fallback
            if os.path.exists(keys_path):
                with open(keys_path, 'r', encoding='utf-8') as f:
                    k = json.load(f)
                    self.u_id = k.get('u_id', '').strip()
                    self.mexc_futures_api_method = k.get('mexc_futures_api_method', 'metascalp').strip()
                    # Unified key loading with fallback to legacy keys for migration
                    self.api_key = k.get(f'{prefix}api_key', k.get('api_key', '')).strip()
                    self.secret_key = k.get(f'{prefix}secret_key', k.get('secret_key', '')).strip()
                    self.binance_api_key = k.get(f'{prefix}binance_api_key', k.get('binance_api_key', '')).strip()
                    self.binance_secret_key = k.get(f'{prefix}binance_secret_key', k.get('binance_secret_key', '')).strip()
                    self.okx_api_key = k.get(f'{prefix}okx_api_key', k.get('okx_api_key', '')).strip()
                    self.okx_secret_key = k.get(f'{prefix}okx_secret_key', k.get('okx_secret_key', '')).strip()
                    self.okx_passphrase = k.get(f'{prefix}okx_passphrase', k.get('okx_passphrase', '')).strip()
                    self.bybit_api_key = k.get(f'{prefix}bybit_api_key', k.get('bybit_api_key', '')).strip()
                    self.bybit_secret_key = k.get(f'{prefix}bybit_secret_key', k.get('bybit_secret_key', '')).strip()
                    self.gate_api_key = k.get(f'{prefix}gate_api_key', k.get('gate_api_key', '')).strip()
                    self.gate_secret_key = k.get(f'{prefix}gate_secret_key', k.get('gate_secret_key', '')).strip()
                    self.bitget_api_key = k.get(f'{prefix}bitget_api_key', k.get('bitget_api_key', '')).strip()
                    self.bitget_secret_key = k.get(f'{prefix}bitget_secret_key', k.get('bitget_secret_key', '')).strip()
                    self.bitget_passphrase = k.get(f'{prefix}bitget_passphrase', k.get('bitget_passphrase', '')).strip()
                    self.aster_api_key = k.get(f'{prefix}aster_api_key', '').strip()
                    self.aster_secret_key = k.get(f'{prefix}aster_secret_key', '').strip()

                    # Proxy settings
                    self.proxy_url = k.get(f'{prefix}proxy_url', '').strip()
                    self.proxy_mode = k.get(f'{prefix}proxy_mode', 'Private Only').strip()
                    self.binance_proxy_url = k.get(f'{prefix}binance_proxy_url', '').strip()
                    self.binance_proxy_mode = k.get(f'{prefix}binance_proxy_mode', 'Private Only').strip()
                    self.okx_proxy_url = k.get(f'{prefix}okx_proxy_url', '').strip()
                    self.okx_proxy_mode = k.get(f'{prefix}okx_proxy_mode', 'Private Only').strip()
                    self.bybit_proxy_url = k.get(f'{prefix}bybit_proxy_url', '').strip()
                    self.bybit_proxy_mode = k.get(f'{prefix}bybit_proxy_mode', 'Private Only').strip()
                    self.gate_proxy_url = k.get(f'{prefix}gate_proxy_url', '').strip()
                    self.gate_proxy_mode = k.get(f'{prefix}gate_proxy_mode', 'Private Only').strip()
                    self.bitget_proxy_url = k.get(f'{prefix}bitget_proxy_url', '').strip()
                    self.bitget_proxy_mode = k.get(f'{prefix}bitget_proxy_mode', 'Private Only').strip()
                    self.aster_proxy_url = k.get(f'{prefix}aster_proxy_url', '').strip()
                    self.aster_proxy_mode = k.get(f'{prefix}aster_proxy_mode', 'Private Only').strip()

            # 4. Load UI Settings
            ui_filename = 'spot_ladder_ui.json' if self.ladder_type == "spot" else 'futures_ladder_ui.json'
            ui_config_path = os.path.join(root_dir, 'config', ui_filename)
            if os.path.exists(ui_config_path):
                with open(ui_config_path, 'r', encoding='utf-8') as f:
                    cfg = json.load(f)
                    self.hotkeys = cfg.get('hotkeys', self.hotkeys)
                    self.volume_presets = cfg.get('volume_presets', [10, 5, 50, 250, 1000])
                    self.bubble_size = cfg.get('bubble_size', 15)
                    self.tape_spacing = cfg.get('tape_spacing', 42)
                    self.volume_weight = cfg.get('volume_weight', 100)
                    self.row_height = cfg.get('row_height', 20)
                    self.color_buy = cfg.get('color_buy', COLOR_BUY)
                    self.color_sell = cfg.get('color_sell', "#ff4d4d")
                    self.color_bg = cfg.get('color_bg', "#050505")
                    self.color_mexc = cfg.get('color_mexc', COLOR_MEXC)
                    self.color_binance = cfg.get('color_binance', COLOR_BINANCE)
                    self.color_okx = cfg.get('color_okx', COLOR_OKX)
                    self.color_bybit = cfg.get('color_bybit', COLOR_BYBIT)
                    self.color_gate = cfg.get('color_gate', COLOR_GATE)
                    self.color_bitget = cfg.get('color_bitget', COLOR_BITGET)
                    self.color_my_buy_border = cfg.get('color_my_buy_border', COLOR_MY_BUY_ORDER_BORDER)
                    self.color_my_buy_bg = cfg.get('color_my_buy_bg', COLOR_MY_BUY_ORDER_BG)
                    self.color_my_sell_border = cfg.get('color_my_sell_border', COLOR_MY_SELL_ORDER_BORDER)
                    self.color_my_sell_bg = cfg.get('color_my_sell_bg', COLOR_MY_SELL_ORDER_BG)
                    self.color_best_bid = cfg.get('color_best_bid', COLOR_BEST_BID)
                    self.color_best_ask = cfg.get('color_best_ask', COLOR_BEST_ASK)
                    self.link_group = cfg.get('link_group', '---')
                    self.multi_tape_enabled = cfg.get('multi_tape_enabled', False)
                    self.multi_tape_mode = cfg.get('multi_tape_mode', 'Consolidated')
                    self.is_exchanges_collapsed = cfg.get('is_exchanges_collapsed', False)
                    self.is_vol_collapsed = cfg.get('is_vol_collapsed', False)
                    self.cluster_bar_width = cfg.get('cluster_bar_width', 75)
                    self.hidden_tapes = cfg.get('hidden_tapes', [])
                    self.density_top_pct = cfg.get('density_top_pct', 5)
                    self.density_book_multiplier = cfg.get('density_book_multiplier', 2.0)
                    self.collapse_btn_width = cfg.get('collapse_btn_width', 60)
                    self.collapse_btn_height = cfg.get('collapse_btn_height', 15)
                    self.tape_volume_power = cfg.get('tape_volume_power', 0.4)
                    self.tape_anim_speed = cfg.get('tape_anim_speed', 0.7)
                    self.tape_adaptive_sizing = cfg.get('tape_adaptive_sizing', False)
                    
                    if hasattr(self, 'splitter') and 'splitter_sizes' in cfg:
                        sz = cfg.get('splitter_sizes')
                        if sz and len(sz) == self.splitter.count():
                            self.splitter.setSizes(sz)
            
            # Sync to traders
            if hasattr(self, 'api_trader'):
                self.api_trader.api_key = self.api_key
                self.api_trader.secret_key = self.secret_key
            if hasattr(self, 'gate_trader'):
                self.gate_trader.api_key = self.gate_api_key
                self.gate_trader.secret_key = self.gate_secret_key
            if hasattr(self, 'bitget_trader'):
                self.bitget_trader.api_key = self.bitget_api_key
                self.bitget_trader.secret_key = self.bitget_secret_key
                self.bitget_trader.passphrase = self.bitget_passphrase
            
            if hasattr(self, 'fast_worker'):
                self.fast_worker.u_id = self.u_id
            
            if hasattr(self, 'vol_overlay'):
                self.vol_overlay.apply_button_sizes()
                self.vol_overlay.rebuild_buttons(self.volume_presets)
            
            # Apply visual settings
            self.apply_settings(
                self.volume_presets, self.bubble_size, self.tape_spacing,
                self.volume_weight, self.row_height, self.color_buy, self.color_sell, self.color_bg,
                self.color_mexc, self.color_binance, self.color_okx, self.color_bybit, self.color_gate, self.color_bitget,
                self.color_my_buy_border, self.color_my_buy_bg, self.color_my_sell_border, self.color_my_sell_bg,
                self.color_best_bid, self.color_best_ask, self.collapse_btn_width, self.collapse_btn_height,
                density_top_pct=self.density_top_pct, density_book_multiplier=self.density_book_multiplier,
                multi_tape_enabled=self.multi_tape_enabled, multi_tape_mode=self.multi_tape_mode,
                tape_volume_power=self.tape_volume_power, tape_anim_speed=self.tape_anim_speed,
                tape_adaptive_sizing=self.tape_adaptive_sizing)

            
            m_key = self.api_key[-5:] if self.api_key else 'None'
            # print(f"[Ladder] Centralized config loaded. MEXC ID: ...{m_key}")
        except Exception as e:
            # print(f"[Ladder] Config load error: {e}")
            pass

    def save_config(self):
        try:
            # 1. Resolve Project Root
            base_dir = os.path.dirname(os.path.abspath(__file__)) # universal_ladder
            root_dir = os.path.dirname(base_dir)
            os.makedirs(os.path.join(root_dir, 'config'), exist_ok=True)
            
            # 2. Prefix based on ladder_type
            prefix = "spot_" if self.ladder_type == "spot" else "futures_"
            
            # 3. Save Keys
            keys_path = os.path.join(root_dir, 'config', 'keys.json')
            if not os.path.exists(keys_path):
                keys_path = os.path.join(root_dir, 'keys.json')  # legacy fallback
            try:
                existing_keys = {}
                if os.path.exists(keys_path):
                    with open(keys_path, 'r', encoding='utf-8') as f:
                        existing_keys = json.load(f)
                
                # Dynamic update based on prefix
                update_dict = {
                    'u_id': getattr(self, 'u_id', ''),
                    'mexc_futures_api_method': getattr(self, 'mexc_futures_api_method', 'metascalp'),
                    f'{prefix}api_key': getattr(self, 'api_key', ''),
                    f'{prefix}secret_key': getattr(self, 'secret_key', ''),
                    f'{prefix}binance_api_key': getattr(self, 'binance_api_key', ''),
                    f'{prefix}binance_secret_key': getattr(self, 'binance_secret_key', ''),
                    f'{prefix}okx_api_key': getattr(self, 'okx_api_key', ''),
                    f'{prefix}okx_secret_key': getattr(self, 'okx_secret_key', ''),
                    f'{prefix}okx_passphrase': getattr(self, 'okx_passphrase', ''),
                    f'{prefix}bybit_api_key': getattr(self, 'bybit_api_key', ''),
                    f'{prefix}bybit_secret_key': getattr(self, 'bybit_secret_key', ''),
                    f'{prefix}gate_api_key': getattr(self, 'gate_api_key', ''),
                    f'{prefix}gate_secret_key': getattr(self, 'gate_secret_key', ''),
                    f'{prefix}bitget_api_key': getattr(self, 'bitget_api_key', ''),
                    f'{prefix}bitget_secret_key': getattr(self, 'bitget_secret_key', ''),
                    f'{prefix}bitget_passphrase': getattr(self, 'bitget_passphrase', ''),
                }
                existing_keys.update(update_dict)
                
                with open(keys_path, 'w', encoding='utf-8') as f:
                    json.dump(existing_keys, f, indent=4, ensure_ascii=False)
            except Exception as ke:
                pass
            
            # 4. Save UI visual presets
            ui_filename = 'spot_ladder_ui.json' if self.ladder_type == "spot" else 'futures_ladder_ui.json'
            ui_config_path = os.path.join(root_dir, 'config', ui_filename)
            
            data = {
                'volume_presets': self.volume_presets,
                'bubble_size': self.bubble_size,
                'tape_spacing': self.tape_spacing,
                'volume_weight': self.volume_weight,
                'row_height': self.row_height,
                'color_buy': self.color_buy,
                'color_sell': self.color_sell,
                'color_bg': self.color_bg,
                'color_mexc': self.color_mexc,
                'color_binance': self.color_binance,
                'color_okx': self.color_okx,
                'color_bybit': self.color_bybit,
                'color_gate': self.color_gate,
                'color_bitget': self.color_bitget,
                'color_my_buy_border': self.color_my_buy_border,
                'color_my_buy_bg': self.color_my_buy_bg,
                'color_my_sell_border': self.color_my_sell_border,
                'color_my_sell_bg': self.color_my_sell_bg,
                'color_best_bid': self.color_best_bid,
                'color_best_ask': self.color_best_ask,
                'link_group': getattr(self, 'link_group', '---'),
                'collapse_btn_width': getattr(self, 'collapse_btn_width', 60),
                'collapse_btn_height': getattr(self, 'collapse_btn_height', 15),
                'density_top_pct': self.density_top_pct,
                'density_book_multiplier': self.density_book_multiplier,
                'hotkeys': self.hotkeys,
                'splitter_sizes': self.splitter.sizes(),
                'is_exchanges_collapsed': self.is_exchanges_collapsed,
                'is_vol_collapsed': self.is_vol_collapsed,
                'cluster_bar_width': self.cluster_bar_width,
                'multi_tape_enabled': self.multi_tape_enabled,
                'multi_tape_mode': self.multi_tape_mode,
                'hidden_tapes': self.hidden_tapes,
                'tape_volume_power': self.tape_volume_power,
                'tape_anim_speed': self.tape_anim_speed,
                'tape_adaptive_sizing': self.tape_adaptive_sizing
            }
            
            with open(ui_config_path, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=4)
        except Exception as e:
            pass


    def apply_settings(self, presets, bubble_size, tape_spacing, volume_weight, row_height=None, 
                       buy_col=None, sell_col=None, bg_col=None,
                       c_mexc=None, c_binance=None, c_okx=None, c_bybit=None, c_gate=None, c_bitget=None,
                       c_my_buy_border=None, c_my_buy_bg=None, c_my_sell_border=None, c_my_sell_bg=None,
                       c_best_bid=None, c_best_ask=None, collapse_btn_width=60, collapse_btn_height=15,
                       density_top_pct=None, density_book_multiplier=None,
                       multi_tape_enabled=None, multi_tape_mode=None,
                       tape_volume_power=None, tape_anim_speed=None,
                       tape_adaptive_sizing=None):
        self.volume_presets = presets
        self.bubble_size = bubble_size
        self.tape_spacing = tape_spacing
        self.volume_weight = volume_weight
        self.collapse_btn_width = collapse_btn_width
        self.collapse_btn_height = collapse_btn_height
        if density_top_pct is not None:
            self.density_top_pct = density_top_pct
        if density_book_multiplier is not None:
            self.density_book_multiplier = density_book_multiplier
        if tape_volume_power is not None:
            self.tape_volume_power = tape_volume_power
        if tape_anim_speed is not None:
            self.tape_anim_speed = tape_anim_speed
        if tape_adaptive_sizing is not None:
            self.tape_adaptive_sizing = tape_adaptive_sizing
        if row_height is not None:
            self.row_height = row_height
        if multi_tape_enabled is not None:
            self.multi_tape_enabled = multi_tape_enabled
        if multi_tape_mode is not None:
            self.multi_tape_mode = multi_tape_mode
        
        old_bg = self.color_bg
        if buy_col: self.color_buy = buy_col
        if sell_col: self.color_sell = sell_col
        if bg_col: 
            self.color_bg = bg_col
            # Dynamically update the main background
            style = self.styleSheet()
            if "QMainWindow {" in style:
                style = re.sub(r"(QMainWindow\s*\{[^}]*background-color:\s*)(#[a-fA-F0-9]+)(\s*;[^}]*\})", 
                               fr"\1{bg_col}\3", style)
            else:
                style += f"\nQMainWindow {{ background-color: {bg_col}; }}"
            self.setStyleSheet(style)
        
        if c_mexc: self.color_mexc = c_mexc
        if c_binance: self.color_binance = c_binance
        if c_okx: self.color_okx = c_okx
        if c_bybit: self.color_bybit = c_bybit
        if c_gate: self.color_gate = c_gate
        if c_bitget: self.color_bitget = c_bitget
        
        if c_my_buy_border: self.color_my_buy_border = c_my_buy_border
        if c_my_buy_bg: self.color_my_buy_bg = c_my_buy_bg
        if c_my_sell_border: self.color_my_sell_border = c_my_sell_border
        if c_my_sell_bg: self.color_my_sell_bg = c_my_sell_bg
        
        if c_best_bid: self.color_best_bid = c_best_bid
        if c_best_ask: self.color_best_ask = c_best_ask
        
        if hasattr(self, 'vol_overlay'):
            self.vol_overlay.apply_button_sizes()
            self.vol_overlay.rebuild_buttons(self.volume_presets)
            # Force layout application and reposition with a tiny delay
            self.vol_overlay.adjustSize()
            QTimer.singleShot(10, self.position_vol_overlay)
        
        if hasattr(self, 'price_layer'): self.price_layer.update()
        if hasattr(self, 'bubbles'): self.bubbles.update() 
        if hasattr(self, 'cluster_layer'): self.cluster_layer.update()
    
        # NEW: Recalculate density thresholds immediately
        self.recalculate_all_density_thresholds()

        # Save persistence
        self.save_config()

    def recalculate_all_density_thresholds(self):
        """Updates book thresholds for all exchanges based on current density settings."""
        for ex in ["mexc", "binance", "okx", "bybit", "gate", "bitget", "kucoin", "aster"]:
            try:
                val = self._calc_book_threshold(ex)
                setattr(self, f"threshold_{ex}_book", val)
            except:
                pass
        # Trigger refresh
        self._needs_refresh = True
            
    def toggle_tape_visibility(self, source):
        if not source: return
        source = source.lower()
        if source in self.hidden_tapes:
            self.hidden_tapes.remove(source)
        else:
            self.hidden_tapes.append(source)
        
        if hasattr(self, 'vol_overlay'):
            self.vol_overlay.apply_button_sizes()
            
        self._needs_refresh = True
        self.save_config()
        
        if getattr(self, 'is_embedded', False):
            # print("[Ladder] Running in embedded mode. Skipping individual private WS workers (centralized by Workspace).")
            return
            
        # 1. MEXC
        if self.api_key and self.secret_key:
            if not hasattr(self, 'acc_worker_mexc') or not self.acc_worker_mexc or self.acc_worker_mexc.api_key != self.api_key:
                if hasattr(self, 'acc_worker_mexc') and self.acc_worker_mexc: self.acc_worker_mexc.stop()
                from core.workers import PrivateWSWorker
                self.acc_worker_mexc = PrivateWSWorker(self.api_key, self.secret_key, self.current_symbol, market_type=self.ladder_type)
                self.acc_worker_mexc.proxy_url = getattr(self, 'proxy_url', '')
                self.acc_worker_mexc.proxy_mode = getattr(self, 'proxy_mode', 'Private Only')
                self.acc_worker_mexc.balance_updated.connect(lambda b: self.on_balance(b, "MEXC"))
                self.acc_worker_mexc.position_updated.connect(lambda p: self.on_ws_position_updated(p, "MEXC"))
                self.acc_worker_mexc.orders_updated.connect(lambda o: self.on_ws_orders(o, "MEXC"))
                self.acc_worker_mexc.start()
        
        # 2. Binance
        if self.binance_api_key and self.binance_secret_key:
            if not hasattr(self, 'acc_worker_binance') or not self.acc_worker_binance or self.acc_worker_binance.api_key != self.binance_api_key:
                if hasattr(self, 'acc_worker_binance') and self.acc_worker_binance: self.acc_worker_binance.stop()
                from core.workers import BinancePrivateWSWorker
                self.acc_worker_binance = BinancePrivateWSWorker(self.binance_api_key, self.binance_secret_key, self.current_symbol, market_type=self.ladder_type)
                self.acc_worker_binance.proxy_url = getattr(self, 'binance_proxy_url', '')
                self.acc_worker_binance.proxy_mode = getattr(self, 'binance_proxy_mode', 'Private Only')
                self.acc_worker_binance.balance_updated.connect(lambda b: self.on_balance(b, "BINANCE"))
                self.acc_worker_binance.position_updated.connect(lambda p: self.on_ws_position_updated(p, "BINANCE"))
                self.acc_worker_binance.orders_updated.connect(lambda o: self.on_ws_orders(o, "BINANCE"))
                self.acc_worker_binance.start()

        # 3. OKX
        if self.okx_api_key and self.okx_secret_key and self.okx_passphrase:
            if not hasattr(self, 'acc_worker_okx') or not self.acc_worker_okx or self.acc_worker_okx.api_key != self.okx_api_key:
                if hasattr(self, 'acc_worker_okx') and self.acc_worker_okx: self.acc_worker_okx.stop()
                from core.workers import OKXPrivateWSWorker
                self.acc_worker_okx = OKXPrivateWSWorker(self.okx_api_key, self.okx_secret_key, self.okx_passphrase, self.current_symbol, market_type=self.ladder_type)
                self.acc_worker_okx.proxy_url = getattr(self, 'okx_proxy_url', '')
                self.acc_worker_okx.proxy_mode = getattr(self, 'okx_proxy_mode', 'Private Only')
                self.acc_worker_okx.balance_updated.connect(lambda b: self.on_balance(b, "OKX"))
                self.acc_worker_okx.position_updated.connect(lambda p: self.on_ws_position_updated(p, "OKX"))
                self.acc_worker_okx.orders_updated.connect(lambda o: self.on_ws_orders(o, "OKX"))
                self.acc_worker_okx.start()

        # 4. Bybit
        if self.bybit_api_key and self.bybit_secret_key:
            if not hasattr(self, 'acc_worker_bybit') or not self.acc_worker_bybit or self.acc_worker_bybit.api_key != self.bybit_api_key:
                if hasattr(self, 'acc_worker_bybit') and self.acc_worker_bybit: self.acc_worker_bybit.stop()
                from core.workers import BybitPrivateWSWorker
                self.acc_worker_bybit = BybitPrivateWSWorker(self.bybit_api_key, self.bybit_secret_key, self.current_symbol, market_type=self.ladder_type)
                self.acc_worker_bybit.proxy_url = getattr(self, 'bybit_proxy_url', '')
                self.acc_worker_bybit.proxy_mode = getattr(self, 'bybit_proxy_mode', 'Private Only')
                self.acc_worker_bybit.balance_updated.connect(lambda b: self.on_balance(b, "BYBIT"))
                self.acc_worker_bybit.position_updated.connect(lambda p: self.on_ws_position_updated(p, "BYBIT"))
                self.acc_worker_bybit.orders_updated.connect(lambda o: self.on_ws_orders(o, "BYBIT"))
                self.acc_worker_bybit.start()
        
        # 5. Bitget
        if self.bitget_api_key and self.bitget_secret_key and self.bitget_passphrase:
            if not hasattr(self, 'acc_worker_bitget') or not self.acc_worker_bitget or self.acc_worker_bitget.api_key != self.bitget_api_key:
                if hasattr(self, 'acc_worker_bitget') and self.acc_worker_bitget: self.acc_worker_bitget.stop()
                from core.workers import BitgetPrivateWSWorker
                self.acc_worker_bitget = BitgetPrivateWSWorker(self.bitget_api_key, self.bitget_secret_key, self.bitget_passphrase, self.current_symbol, market_type=self.ladder_type)
                self.acc_worker_bitget.proxy_url = getattr(self, 'bitget_proxy_url', '')
                self.acc_worker_bitget.proxy_mode = getattr(self, 'bitget_proxy_mode', 'Private Only')
                self.acc_worker_bitget.balance_updated.connect(lambda b: self.on_balance(b, "BITGET"))
                self.acc_worker_bitget.position_updated.connect(lambda p: self.on_ws_position_updated(p, "BITGET"))
                self.acc_worker_bitget.orders_updated.connect(lambda o: self.on_ws_orders(o, "BITGET"))
                self.acc_worker_bitget.start()
        
        # Save UI settings on change
        self.save_config()

    def open_settings(self):
        print("[DEBUG] LadderWindow.open_settings() called")
        try:
            # We don't care about the return value now since it auto-saves
            dialog = SettingsDialog(self, self.volume_presets, self.bubble_size, self.tape_spacing, self.volume_weight,
                                    self.collapse_btn_width, self.collapse_btn_height, self.multi_tape_enabled)
            print("[DEBUG] SettingsDialog instance created, calling exec_()...")
            dialog.exec_()
            print("[DEBUG] SettingsDialog closed.")
        except Exception as e:
            print(f"[DEBUG] Error opening settings: {e}")
            import traceback
            traceback.print_exc()

    def load_mexc_contract_details(self):
        """Fetches tick sizes and contract multipliers from MEXC API."""
        try:
            url = "https://contract.mexc.com/api/v1/contract/detail"
            resp = requests.get(url, timeout=10).json()
            if resp.get('success') and 'data' in resp:
                for item in resp['data']:
                    symbol = item.get('symbol')
                    if symbol:
                        self.contract_data[symbol] = {
                            'tickSize': float(item.get('priceUnit', 0.1)),
                            'contractSize': float(item.get('contractSize', 1.0))
                        }
            # print(f"[Ladder] Metadata loaded for {len(self.contract_data)} contracts.")
        except Exception as e:
            print(f"[Ladder] Error loading contract metadata: {e}")

    def load_tokens(self):
        """Loads symbols from all_futures_new_format.json."""
        try:
            base_dir = os.path.dirname(os.path.abspath(__file__))
            # Try multiple possible relative paths for all_futures_new_format.json
            paths = [
                os.path.join(os.path.dirname(base_dir), 'config', 'all_futures_new_format.json'),
                os.path.join(os.getcwd(), 'config', 'all_futures_new_format.json'),
                os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), 'config', 'all_futures_new_format.json'),
                os.path.join(base_dir, 'all_futures_new_format.json'),
                os.path.join(os.path.dirname(base_dir), 'all_futures_new_format.json'),
                os.path.join(os.getcwd(), 'all_futures_new_format.json'),
                os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), 'all_futures_new_format.json')
            ]
            
            json_path = None
            for p in paths:
                if os.path.exists(p):
                    json_path = p
                    break
            
            if json_path:
                with open(json_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    tokens = data.get('tokens', [])
                    # Return symbols where mexc is not None, with _USDT suffix
                    symbols = [f"{t['mexc']}_USDT" for t in tokens if t.get('mexc') and t['mexc'] != "None"]
                    final_list = sorted(list(set(symbols)))
                    # print(f"[Ladder] Loaded {len(final_list)} symbols from {os.path.basename(json_path)}")
                    return final_list
            else:
                print("[Ladder] Error: all_futures_new_format.json not found in searched paths.")
        except Exception as e:
            print(f"[Ladder] Error loading tokens.json: {e}")
        return ["BTC_USDT", "ETH_USDT", "SOL_USDT"] # Fallback



    def toggle_mode(self):
        self.display_mode = "USD" if self.display_mode == "QTY" else "QTY"
        self.btn_mode.setText(self.display_mode)
        self.btn_mode.setProperty("variant", self.display_mode.lower())
        self.btn_mode.setStyle(self.btn_mode.style())
        if hasattr(self, 'menu_btn_mode'):
            self.menu_btn_mode.setText(self.display_mode)
        if hasattr(self, 'price_layer'):
            self.price_layer.mark_dirty()
            self.price_layer.update()
        self.bubbles.update()
        self.update_position_ui()

    def handle_wheel(self, event):
        delta = event.angleDelta().y()
        
        if self.h_key_pressed:
            # Меняем сжатие
            current = self.comp_box.value()
            step_change = 1
            if current >= 10: step_change = 2
            if current >= 20: step_change = 5
            if current >= 50: step_change = 10
            
            new_val = current + (step_change if delta > 0 else -step_change)
            self.comp_box.setValue(max(1, new_val))
            return

        # NEW: Horizontal zoom for clusters
        if hasattr(self, 'cluster_layer') and self.cluster_layer.underMouse():
            step = 5 if abs(delta) > 120 else 2
            new_w = self.cluster_bar_width + (step if delta > 0 else -step)
            self.cluster_bar_width = max(30, min(250, new_w))
            self.cluster_layer.update()
            self.save_config()
            return

        # Если крутим колесо - отключаем авто-центр временно
        if self.is_locked: self.set_lock(False)
        
        step = self.tick_size * self.compression
        self.view_center_price += (delta / 120) * step * 5
        
        # Refresh all layers
        if hasattr(self, 'price_layer'): 
            self.price_layer.mark_dirty()
            self.price_layer.update()
        if hasattr(self, 'bubbles'): self.bubbles.update()
        if hasattr(self, 'cluster_layer'): self.cluster_layer.update()

    def keyPressEvent(self, event):
        if self._is_hotkey(event, 'tokens'):
            self.open_token_selector()
            return

        if self._is_hotkey(event, 'scale'):
            self.h_key_pressed = True
        elif self._is_hotkey(event, 'sl_tp'):
            self.sl_tp_key_pressed = True
        elif self._is_hotkey(event, 'pendings'):
            self.pendings_key_pressed = True
        elif self._is_hotkey(event, 'recenter'):
            self.set_lock(True)
            self.recenter_ladder()
            
        # Ctrl + C -> Copy ticker to clipboard
        if event.modifiers() == Qt.ControlModifier and event.key() == Qt.Key_C:
            ticker = self.current_symbol.replace("_", "")
            from PyQt5.QtWidgets import QApplication
            clipboard = QApplication.clipboard()
            clipboard.setText(ticker)
            return

        # Также поддерживаем просто нажатие 'C' (без Ctrl) для быстроты
        if event.key() == Qt.Key_C:
            ticker = self.current_symbol.replace("_", "")
            from PyQt5.QtWidgets import QApplication
            clipboard = QApplication.clipboard()
            clipboard.setText(ticker)
            return
            
        # Ctrl + V -> Paste ticker from clipboard
        if event.modifiers() == Qt.ControlModifier and event.key() == Qt.Key_V:
            from PyQt5.QtWidgets import QApplication
            clipboard = QApplication.clipboard()
            raw_ticker = clipboard.text().strip()
            if raw_ticker:
                parsed_ticker = raw_ticker.upper()
                if ":" in parsed_ticker:
                    parsed_ticker = parsed_ticker.split(":")[1]
                parsed_ticker = parsed_ticker.replace(".P", "").replace("-SWAP", "").replace("_", "")
                if parsed_ticker.endswith("USDT"):
                    parsed_ticker = parsed_ticker[:-4]
                
                if parsed_ticker:
                    new_symbol = f"{parsed_ticker}_USDT"
                    self.connect_symbol(new_symbol)
                    # Notify workspace proxy via IPC so linked widgets update too
                    print(f"[IPC] SYMBOL_CHANGED:{new_symbol}", flush=True)
            return

        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if self._is_hotkey(event, 'scale'):
            self.h_key_pressed = False
        elif self._is_hotkey(event, 'sl_tp'):
            self.sl_tp_key_pressed = False
        elif self._is_hotkey(event, 'pendings'):
            self.pendings_key_pressed = False
        super().keyReleaseEvent(event)

    def handle_leave(self, event):
        if not self.is_locked: self.set_lock(True)

    def toggle_lock(self): self.set_lock(not self.is_locked)

    def set_lock(self, locked):
        self.is_locked = locked
        txt = "LOCKED" if self.is_locked else "FREE"
        self.btn_lock.setText(txt)
        self.btn_lock.setProperty("locked", str(self.is_locked).lower())
        self.btn_lock.setStyle(self.btn_lock.style())
        if hasattr(self, 'menu_btn_lock'):
            self.menu_btn_lock.setText(txt)
        if self.is_locked: self.recenter_ladder()

    def recenter_ladder(self):
        asks = self.order_book.get('asks', {})
        bids = self.order_book.get('bids', {})
        if asks and bids:
            ba = min(asks.keys())
            bb = max(bids.keys())
            step = self.tick_size * self.compression
            mid = (ba + bb) / 2
            self.view_center_price = quantize(mid, step)
        elif asks:
            self.view_center_price = min(asks.keys())
        elif bids:
            self.view_center_price = max(bids.keys())

        self.price_layer.mark_dirty()
        self.price_layer.update()
        if hasattr(self, 'cluster_layer'): self.cluster_layer.update()

    # --- NATIVE WINDOWS RESIZING (WM_NCHITTEST) ---
    def nativeEvent(self, eventType, message):
        if eventType == "windows_generic_MSG":
            msg = wintypes.MSG.from_address(message.__int__())
            if msg.message == 0x00A1: # WM_NCLBUTTONDOWN
                if getattr(self, 'is_embedded', False) and 10 <= msg.wParam <= 17:
                    sys.stdout.write(f"[IPC] RESIZE_REQUEST:{msg.wParam}\n")
                    sys.stdout.flush()
                    return True, 0

            elif msg.message == 0x0084: # WM_NCHITTEST
                # Calculate coordinates relative to window
                x = (msg.lParam & 0xFFFF)
                # Handle negative coordinates (signed 16-bit)
                if x > 32767: x -= 65536
                y = (msg.lParam >> 16) & 0xFFFF
                if y > 32767: y -= 65536
                
                pt = self.mapFromGlobal(QPoint(x, y))
                
                w = self.width()
                h = self.height()
                edge = 8 # Increased for better reliability
                
                # Resize zones
                if pt.y() < edge and pt.x() < edge: return True, 0xd # HTTOPLEFT
                if pt.y() < edge and pt.x() > w - edge: return True, 0xe # HTTOPRIGHT
                if pt.y() > h - edge and pt.x() < edge: return True, 0x10 # HTBOTTOMLEFT
                if pt.y() > h - edge and pt.x() > w - edge: return True, 0x11 # HTBOTTOMRIGHT
                if pt.y() < edge: return True, 0xc # HTTOP
                if pt.y() > h - edge: return True, 0xf # HTBOTTOM
                if pt.x() < edge: return True, 0xa # HTLEFT
                if pt.x() > w - edge: return True, 0xb # HTRIGHT
                
                # Title bar drag zone (top 22 pixels)
                # We prioritize HTCAPTION but allow clicks to pass to buttons (HTCLIENT)
                # The buttons occupy the right side (~140px) and left side (~110px SETTINGS)
                if pt.y() < 22:
                     if getattr(self, 'is_embedded', False):
                         return True, 0x1 # HTCLIENT
                     
                     # Check if clicking on buttons
                     child = self.childAt(pt)
                     if child and (isinstance(child, QPushButton) or child.parent() and isinstance(child.parent(), QPushButton)):
                         return True, 0x1 # HTCLIENT
                     else:
                         return True, 0x2 # HTCAPTION
                
                return True, 0x1 # HTCLIENT
                
        return super().nativeEvent(eventType, message)

    def change_ticker(self, s): 
        if not s or s == self.current_symbol: return
        self.connect_symbol(s)
        print(f"[IPC] SYMBOL_CHANGED:{s}", flush=True)
        
        # Warmup for the new symbol/session
        if hasattr(self, 'fast_worker'):
            self.fast_worker.queue.put({'type': 'WARMUP', 'exchange': self.active_source})

    def on_token_selected(self, s):
        self.change_ticker(s)

    def open_token_selector(self):
        dialog = TokenSelectorDialog(self.available_tokens, self.current_symbol, self)
        dialog.symbol_selected.connect(self.on_token_selected)
        dialog.exec_()

    def change_compression(self, v): 
        self.compression = v
        if hasattr(self, 'price_layer'): self.price_layer.update()
        if hasattr(self, 'bubbles'): self.bubbles.update()
        if hasattr(self, 'cluster_layer'): self.cluster_layer.update()
        print(f"[IPC] COMPRESSION_CHANGED:{v}", flush=True)


    def switch_exchange(self, source):
        self.active_source = source
        print(f"[IPC] EXCHANGE_CHANGED:{source}", flush=True)
        # Re-filter orders for the new active source
        self.update_orders_display()
        if hasattr(self, 'vol_overlay'):
            self.vol_overlay.btn_mexc.setChecked(source == "MEXC")
            self.vol_overlay.btn_binance.setChecked(source == "BINANCE")
            self.vol_overlay.btn_okx.setChecked(source == "OKX")
            self.vol_overlay.btn_bybit.setChecked(source == "BYBIT")
            self.vol_overlay.btn_gate.setChecked(source == "GATE")
            self.vol_overlay.btn_bitget.setChecked(source == "BITGET")
            self.vol_overlay.btn_kucoin.setChecked(source == "KUCOIN")
            self.vol_overlay.btn_aster.setChecked(source == "ASTER")
            self.vol_overlay.btn_aster.setChecked(source == "ASTER")
# Switch Active Data References
        if source == "MEXC":
            self.order_book = self.order_book_mexc
            self.cluster_layer.manager = self.cluster_mgr_mexc
            self.cluster_layer.source = "MEXC"
            self.bubbles = self.bubbles_mexc
            self.bubbles_mexc.show()
            self.bubbles_binance.hide()
            self.bubbles_okx.hide()
            self.bubbles_bybit.hide()
            self.bubbles_gate.hide()
            self.bubbles_bitget.hide()
            self.bubbles_kucoin.hide()
            self.bubbles_aster.hide()
            self.current_position = self.position_mexc
            bal = self.balance_mexc
            self.tick_size = getattr(self, 'mexc_tick_size', 0.01)
            self.contract_multiplier = getattr(self, 'mexc_contract_multiplier', 1.0)
        elif source == "BINANCE":
            self.order_book = self.order_book_binance
            self.cluster_layer.manager = self.cluster_mgr_binance
            self.cluster_layer.source = "BINANCE"
            self.bubbles = self.bubbles_binance
            self.bubbles_mexc.hide()
            self.bubbles_binance.show()
            self.bubbles_okx.hide()
            self.bubbles_bybit.hide()
            self.bubbles_gate.hide()
            self.bubbles_bitget.hide()
            self.bubbles_kucoin.hide()
            self.bubbles_aster.hide()
            self.current_position = self.position_binance
            bal = self.balance_binance
            self.tick_size = self.binance_tick_size
            self.contract_multiplier = self.binance_contract_multiplier
        elif source == "OKX":
            self.order_book = self.order_book_okx
            self.cluster_layer.manager = self.cluster_mgr_okx
            self.cluster_layer.source = "OKX"
            self.bubbles = self.bubbles_okx
            self.bubbles_mexc.hide()
            self.bubbles_binance.hide()
            self.bubbles_okx.show()
            self.bubbles_bybit.hide()
            self.bubbles_gate.hide()
            self.bubbles_bitget.hide()
            self.bubbles_kucoin.hide()
            self.bubbles_aster.hide()
            self.current_position = self.position_okx
            bal = self.balance_okx
            self.tick_size = self.okx_tick_size
            self.contract_multiplier = self.okx_contract_multiplier
        elif source == "BYBIT":
            self.order_book = self.order_book_bybit
            self.cluster_layer.manager = self.cluster_mgr_bybit
            self.cluster_layer.source = "BYBIT"
            self.bubbles = self.bubbles_bybit
            self.bubbles_mexc.hide()
            self.bubbles_binance.hide()
            self.bubbles_okx.hide()
            self.bubbles_bybit.show()
            self.bubbles_gate.hide()
            self.bubbles_bitget.hide()
            self.bubbles_kucoin.hide()
            self.bubbles_aster.hide()
            self.current_position = self.position_bybit
            bal = self.balance_bybit
            self.tick_size = getattr(self, 'bybit_tick_size', 0.1)
            self.contract_multiplier = getattr(self, 'bybit_contract_multiplier', 1.0)
        elif source == "GATE":
            self.order_book = self.order_book_gate
            self.cluster_layer.manager = self.cluster_mgr_gate
            self.cluster_layer.source = "GATE"
            self.bubbles = self.bubbles_gate
            self.bubbles_mexc.hide()
            self.bubbles_binance.hide()
            self.bubbles_okx.hide()
            self.bubbles_bybit.hide()
            self.bubbles_gate.show()
            self.bubbles_bitget.hide()
            self.bubbles_kucoin.hide()
            self.bubbles_aster.hide()
            self.current_position = self.position_gate
            bal = self.balance_gate
            self.tick_size = getattr(self, 'gate_tick_size', 0.1)
            self.contract_multiplier = getattr(self, 'gate_contract_multiplier', 1.0)
        elif source == "BITGET":
            self.order_book = self.order_book_bitget
            self.cluster_layer.manager = self.cluster_mgr_bitget
            self.cluster_layer.source = "BITGET"
            self.bubbles = self.bubbles_bitget
            self.bubbles_mexc.hide()
            self.bubbles_binance.hide()
            self.bubbles_okx.hide()
            self.bubbles_bybit.hide()
            self.bubbles_gate.hide()
            self.bubbles_bitget.show()
            self.bubbles_kucoin.hide()
            self.bubbles_aster.hide()
            self.current_position = self.position_bitget
            bal = self.balance_bitget
            self.tick_size = getattr(self, 'bitget_tick_size', 0.1)
            self.contract_multiplier = getattr(self, 'bitget_contract_multiplier', 1.0)
            # Ensure metadata is loaded if we switch to Bitget
            if hasattr(self, 'bitget_trader'):
                self.bitget_trader.load_exchange_info(self.current_symbol)
        elif source == "KUCOIN":
            self.order_book = self.order_book_kucoin
            self.cluster_layer.manager = self.cluster_mgr_kucoin
            self.cluster_layer.source = "KUCOIN"
            self.bubbles = self.bubbles_kucoin
            self.bubbles_mexc.hide()
            self.bubbles_binance.hide()
            self.bubbles_okx.hide()
            self.bubbles_bybit.hide()
            self.bubbles_gate.hide()
            self.bubbles_bitget.hide()
            self.bubbles_kucoin.show()
            self.bubbles_aster.hide()
            self.current_position = self.position_kucoin
            bal = self.balance_kucoin
            self.tick_size = getattr(self, 'kucoin_tick_size', 0.1)
            self.contract_multiplier = getattr(self, 'kucoin_contract_multiplier', 1.0)
        elif source == "ASTER":
            self.order_book = self.order_book_aster
            self.cluster_layer.manager = self.cluster_mgr_aster
            self.cluster_layer.source = "ASTER"
            self.bubbles = self.bubbles_aster
            self.bubbles_mexc.hide()
            self.bubbles_binance.hide()
            self.bubbles_okx.hide()
            self.bubbles_bybit.hide()
            self.bubbles_gate.hide()
            self.bubbles_bitget.hide()
            self.bubbles_kucoin.hide()
            self.bubbles_aster.show()
            self.current_position = self.position_aster
            bal = self.balance_aster
            self.tick_size = getattr(self, 'aster_tick_size', 0.1)
            self.contract_multiplier = getattr(self, 'aster_contract_multiplier', 1.0)
        else:
            bal = 0
            
        # Update UI for the new active source
        self.on_balance(bal, source)
        self.update_position_ui()
        
        # Re-filter orders for the new active source
        self.update_orders_display()
        
        # Update layout to show active bubble layer
        self.update_active_ui_layers()
        
        if source == "BINANCE" or source == "OKX" or source == "BYBIT" or source == "GATE" or source == "BITGET":
            if hasattr(self, 'fast_worker'):
                self.fast_worker.queue.put({'type': 'WARMUP', 'exchange': source})
            
        self.ensure_price_column_width()
        # print(f"[Ladder] Switched to {source}")

    def update_active_ui_layers(self):
        # Hide the inactive ones, show the active one
        self.bubbles_mexc.setHidden(self.active_source != "MEXC")
        self.bubbles_binance.setHidden(self.active_source != "BINANCE")
        self.bubbles_okx.setHidden(self.active_source != "OKX")
        self.bubbles_bybit.setHidden(self.active_source != "BYBIT")
        self.bubbles_gate.setHidden(self.active_source != "GATE")
        self.bubbles_bitget.setHidden(self.active_source != "BITGET")
        
        self.cluster_layer.update()
        self.price_layer.update()
        self._needs_refresh = True

    def on_depth(self, data):
        try:
            for s in ['asks', 'bids']:
                for e in data.get(s, []):
                    p, v = float(e[0]), float(e[1])
                    if v == 0: self.order_book_mexc[s].pop(p, None)
                    else: self.order_book_mexc[s][p] = v
            
            self._buckets_dirty['mexc'] = True
            if self.active_source == "MEXC":
                self.order_book = self.order_book_mexc
                self.process_depth_logic(self.order_book_mexc)
            elif self.view_center_price == 0:
                # If we are lost, use MEXC for centering even if not active
                self.process_depth_logic(self.order_book_mexc)
        except Exception as e:
            print(f"[Ladder] Error in on_depth (MEXC): {e}")

    def on_sec_depth(self, data):
        try:
            exc = data.get('exchange', 'BINANCE')
            if exc == 'BINANCE': target_book = self.order_book_binance
            elif exc == 'OKX': target_book = self.order_book_okx
            elif exc == 'BYBIT': target_book = self.order_book_bybit
            elif exc == 'GATE': target_book = self.order_book_gate
            elif exc == 'BITGET': 
                target_book = self.order_book_bitget
                if data.get('action') == 'snapshot':
                    target_book['asks'].clear()
                    target_book['bids'].clear()
            elif exc == 'KUCOIN':
                target_book = self.order_book_kucoin
                if data.get('action') == 'snapshot':
                    target_book['asks'].clear()
                    target_book['bids'].clear()
            elif exc == 'ASTER':
                target_book = self.order_book_aster
                if data.get('action') == 'snapshot':
                    target_book['asks'].clear()
                    target_book['bids'].clear()
            
            for s in ['asks', 'bids']:
                for e in data.get(s, []):
                    try:
                        p, v = float(e[0]), float(e[1])
                        if v == 0: target_book[s].pop(p, None)
                        else: target_book[s][p] = v
                    except Exception as err:
                        print(f"[Ladder] Depth element error: {err} | Element: {e} | Type: {type(e)}")
            
            self._buckets_dirty[exc.lower()] = True
            if self.active_source == exc:
                self.order_book = target_book
                self.process_depth_logic(target_book)
            elif self.view_center_price == 0:
                # Use any source to center if we are currently at 0
                self.process_depth_logic(target_book)
        except Exception as e:
            print(f"[Ladder] Error in on_sec_depth ({exc}): {e}")

    def process_depth_logic(self, book):
        # 1. Faster Best Bid/Ask detection (O(N) instead of O(N log N))
        asks = book.get('asks', {})
        bids = book.get('bids', {})
        if not asks and not bids: return

        ba = min(asks.keys()) if asks else None
        bb = max(bids.keys()) if bids else None

        # 2. Fast Pruning (Self-healing) - Only if crossed
        if ba is not None and bb is not None and ba <= bb:
            for p in list(asks.keys()):
                if p <= bb: asks.pop(p)
            for p in list(bids.keys()):
                if p >= ba: bids.pop(p)
            ba = min(asks.keys()) if asks else None
            bb = max(bids.keys()) if bids else None
            if ba is None or bb is None: return

        # 3. Mid Price Calculation
        if ba is not None and bb is not None:
            mid = (ba + bb) / 2
        elif ba is not None:
            mid = ba
        else:
            mid = bb
        
        if self.view_center_price == 0: 
            self.view_center_price = mid
        
        if self.is_locked:
            self.apply_lock_logic(mid)
        
        if hasattr(self, 'spread_lbl') and ba is not None and bb is not None:
            self.spread_lbl.setText(f"Спред: {ba-bb:.2f}")
        self._needs_refresh = True



    def apply_lock_logic(self, mid):
        step = self.tick_size * self.compression
        dist_rows = abs(self.view_center_price - mid) / step
        if dist_rows > 25:
            self.view_center_price = quantize(mid, step)

    def on_sec_trade(self, t):
        # Fallback for single trades if any old workers are used
        self.on_sec_trades_batch([t])

    def on_sec_trades_batch(self, trades):
        if not trades: return
        exc = trades[0].get('exchange', 'BINANCE')
        
        target_mgr = None
        target_bubble = None
        
        if exc == 'BINANCE': 
            target_mgr = self.cluster_mgr_binance
            target_bubble = self.bubbles_binance
        elif exc == 'OKX': 
            target_mgr = self.cluster_mgr_okx
            target_bubble = self.bubbles_okx
        elif exc == 'BYBIT': 
            target_mgr = self.cluster_mgr_bybit
            target_bubble = self.bubbles_bybit
        elif exc == 'GATE': 
            target_mgr = self.cluster_mgr_gate
            target_bubble = self.bubbles_gate
        elif exc == 'BITGET': 
            target_mgr = self.cluster_mgr_bitget
            target_bubble = self.bubbles_bitget
        elif exc == 'KUCOIN': 
            target_mgr = self.cluster_mgr_kucoin
            target_bubble = self.bubbles_kucoin
        elif exc == 'ASTER': 
            target_mgr = self.cluster_mgr_aster
            target_bubble = self.bubbles_aster

        if not target_mgr: return

        for t in trades:
            if t.get('p') is None or t.get('v') is None: continue
            
            side = t.get('S', 1)
            if isinstance(side, str):
                side = 1 if side.lower() == 'buy' else 2
            
            bt = {'p': float(t['p']), 'v': float(t['v']), 'S': side, 't': t.get('t', time.time())}
            target_mgr.add_trade(bt)
            
            if self.multi_tape_enabled:
                for layer in self.all_bubble_layers:
                    layer.add_trade(bt, source=exc)
            else:
                target_bubble.add_trade(bt)

        if self.active_source == exc:
            self.last_price = float(trades[-1]['p'])
            self._needs_refresh = True

    def on_trade(self, t):
        # Fallback
        self.on_trades_batch([t])

    def on_trades_batch(self, trades):
        if not trades: return
        for t in trades:
            # 1. Update Cluster
            self.cluster_mgr_mexc.add_trade(t)
            # 2. Update Bubbles
            if self.multi_tape_enabled:
                self.bubbles.add_trade(t, source="MEXC")
            else:
                self.bubbles_mexc.add_trade(t)
            
        self.last_price = float(trades[-1]['p'])
        self._needs_refresh = True
        
        if self.active_source == "MEXC":
            self._needs_refresh = True

    def on_avg_vol_updated(self, avg_vol):
        self.avg_volume_5m = avg_vol
        # User requested 100% for significant highlighting
        self.threshold_gold = avg_vol * 0.5       # Weak highlight at 50% of avg
        self.threshold_significant = avg_vol * 1.0 # Strong outline at 100% of avg
        # print(f"[SmartDensity] Thresholds updated: Gold={self.threshold_gold:,.0f} Significant={self.threshold_significant:,.0f}")

    def start_volume_analysis_timer(self, symbol):
        # Stop existing timer if any
        if hasattr(self, 'vol_timer') and self.vol_timer:
            self.vol_timer.stop()
        
        self.vol_timer = QTimer(self)
        self.vol_timer.timeout.connect(lambda: self.fetch_volume_analysis(symbol))
        self.vol_timer.start(300000) # 5 minutes (300,000 ms)
        
        # Initial trigger
        self.fetch_volume_analysis(symbol)

    def fetch_volume_analysis(self, symbol):
        def _task():
            # 1. MEXC Analysis
            try:
                if self.ladder_type == "futures":
                    url = f"https://contract.mexc.com/api/v1/contract/kline/{symbol}"
                    res = requests.get(url, params={"interval": "Min5", "limit": 6}, timeout=5).json()
                    if res.get("success"):
                        vol_data = res.get("data", {}).get("amount", []) # Quote volume (USDT)
                else:
                    ssym = symbol.replace('_', '')
                    url = "https://api.mexc.com/api/v3/klines"
                    res = requests.get(url, params={"symbol": ssym, "interval": "5m", "limit": 6}, timeout=5).json()
                    if isinstance(res, list):
                        vol_data = [float(k[7]) for k in res] # index 7 is quote volume
                
                if vol_data:
                    v_list = [float(v) for v in vol_data]
                    avg_mexc = sum(v_list) / len(v_list)
                    self.threshold_mexc_book = self._calc_book_threshold('mexc')
                    v_str = ", ".join([f"${v/1000:,.1f}k" for v in v_list])
                    self.vol_stats['MEXC'] = f"Avg: ${avg_mexc:,.0f} | Book: ${self.threshold_mexc_book:,.0f}\nChunks: [{v_str}]"
                    
                    # Direct assignment to fix the "full scale" issue when MEXC is not the active tab during update
                    self.threshold_significant = avg_mexc * 1.0
                    self.threshold_gold = avg_mexc * 0.5

                    if self.active_source == "MEXC":
                        self.signals.avg_vol_updated.emit(avg_mexc)
            except Exception: pass

            # 2. Binance Analysis
            try:
                bsym = symbol.replace("_", "")
                if self.ladder_type == "futures":
                    url = "https://fapi.binance.com/fapi/v1/klines"
                else:
                    url = "https://api.binance.com/api/v3/klines"
                res = requests.get(url, params={"symbol": bsym, "interval": "5m", "limit": 6}, timeout=5).json()
                if isinstance(res, list) and len(res) > 0:
                    v_list = [float(k[7]) for k in res] # quote volume
                    avg_binance = sum(v_list) / len(v_list)
                    self.threshold_binance_gold = avg_binance * 0.5
                    self.threshold_binance_sig = avg_binance * 1.0
                    self.threshold_binance_book = self._calc_book_threshold('binance')
                    v_str = ", ".join([f"${v/1000:,.1f}k" for v in v_list])
                    self.vol_stats['BINANCE'] = f"Avg: ${avg_binance:,.0f} | Book: ${self.threshold_binance_book:,.0f}\nChunks: [{v_str}]"
                    if self.active_source == "BINANCE":
                        self.signals.avg_vol_updated.emit(avg_binance)
            except Exception: pass

            # 3. OKX Analysis
            try:
                base, quote = symbol.split('_') if '_' in symbol else (symbol, "USDT")
                if self.ladder_type == "futures":
                    instId = f"{base}-{quote}-SWAP"
                else:
                    instId = f"{base}-{quote}"
                url = "https://www.okx.com/api/v5/market/candles"
                res = requests.get(url, params={"instId": instId, "bar": "5m", "limit": 6}, timeout=5).json()
                if res.get('code') == '0' and res.get('data'):
                    v_list = [float(k[7]) for k in res['data']] # quote volume (USDT)
                    avg_okx = sum(v_list) / len(v_list)
                    self.threshold_okx_gold = avg_okx * 0.5
                    self.threshold_okx_sig = avg_okx * 1.0
                    self.threshold_okx_book = self._calc_book_threshold('okx')
                    v_str = ", ".join([f"${v/1000:,.1f}k" for v in v_list])
                    self.vol_stats['OKX'] = f"Avg: ${avg_okx:,.0f} | Book: ${self.threshold_okx_book:,.0f}\nChunks: [{v_str}]"
                    if self.active_source == "OKX":
                        self.signals.avg_vol_updated.emit(avg_okx)
            except Exception: pass

            # 4. Bybit Analysis
            try:
                bsym = symbol.replace("_", "")
                cat = "linear" if self.ladder_type == "futures" else "spot"
                url = "https://api.bybit.com/v5/market/kline"
                res = requests.get(url, params={"category": cat, "symbol": bsym, "interval": "5", "limit": 6}, timeout=5).json()
                if res.get('retCode') == 0 and res.get('result', {}).get('list'):
                    # Bybit kline quote volume is index 6
                    v_list = [float(k[6]) for k in res['result']['list']] 
                    avg_bybit = sum(v_list) / len(v_list)
                    self.threshold_bybit_gold = avg_bybit * 0.5
                    self.threshold_bybit_sig = avg_bybit * 1.0
                    self.threshold_bybit_book = self._calc_book_threshold('bybit')
                    v_str = ", ".join([f"${v/1000:,.1f}k" for v in v_list])
                    self.vol_stats['BYBIT'] = f"Avg: ${avg_bybit:,.0f} | Book: ${self.threshold_bybit_book:,.0f}\nChunks: [{v_str}]"
                    if self.active_source == "BYBIT":
                        self.signals.avg_vol_updated.emit(avg_bybit)
            except Exception: pass

            # 5. Gate Analysis
            try:
                if self.ladder_type == "futures":
                    gsym = symbol if '_' in symbol else (symbol[:-4] + '_' + symbol[-4:] if symbol.upper().endswith('USDT') else symbol)
                    url = "https://fx-api.gateio.ws/api/v4/futures/usdt/candlesticks"
                    res = requests.get(url, params={"contract": gsym, "interval": "5m", "limit": 6}, timeout=5).json()
                    if isinstance(res, list):
                        v_list = [float(k.get('sum', 0)) if isinstance(k, dict) else float(k[1])*float(k[2]) for k in res]
                else:
                    gsym = symbol if '_' in symbol else (symbol[:-4] + '_' + symbol[-4:] if symbol.upper().endswith('USDT') else symbol)
                    url = "https://api.gateio.ws/api/v4/spot/candlesticks"
                    res = requests.get(url, params={"currency_pair": gsym, "interval": "5m", "limit": 6}, timeout=5).json()
                    if isinstance(res, list):
                        # Spot: [timestamp, volume, close, high, low, open]
                        # Multiply volume (base) by close to get rough quote
                        v_list = [float(k[1]) * float(k[2]) for k in res]
                
                if isinstance(res, list) and len(res) > 0:
                    avg_gate = sum(v_list) / len(v_list)
                    self.threshold_gate_gold = avg_gate * 0.5
                    self.threshold_gate_sig = avg_gate * 1.0
                    self.threshold_gate_book = self._calc_book_threshold('gate')
                    v_str = ", ".join([f"${v/1000:,.1f}k" for v in v_list])
                    self.vol_stats['GATE'] = f"Avg: ${avg_gate:,.0f} | Book: ${self.threshold_gate_book:,.0f}\nChunks: [{v_str}]"
                    if self.active_source == "GATE":
                        self.signals.avg_vol_updated.emit(avg_gate)
            except Exception: pass

            # 6. Bitget Analysis
            try:
                bsym = symbol.replace("_", "")
                if self.ladder_type == "futures":
                    url = "https://api.bitget.com/api/v2/mix/market/candles"
                    params = {"symbol": bsym, "productType": "USDT-FUTURES", "granularity": "5m", "limit": 6}
                else:
                    url = "https://api.bitget.com/api/v2/spot/market/candles"
                    # For Spot V2, granularity must be '5min' (not '5m')
                    params = {"symbol": bsym, "granularity": "5min", "limit": 6}
                
                res = requests.get(url, params=params, timeout=5).json()
                if res.get('code') == '00000' and res.get('data'):
                    # Bitget kline quote volume is index 6
                    v_list = [float(k[6]) for k in res['data']]
                    avg_bitget = sum(v_list) / len(v_list)
                    self.threshold_bitget_gold = avg_bitget * 0.5
                    self.threshold_bitget_sig = avg_bitget * 1.0
                    self.threshold_bitget_book = self._calc_book_threshold('bitget')
                    v_str = ", ".join([f"${v/1000:,.1f}k" for v in v_list])
                    self.vol_stats['BITGET'] = f"Avg: ${avg_bitget:,.0f} | Book: ${self.threshold_bitget_book:,.0f}\nChunks: [{v_str}]"
                    if self.active_source == "BITGET":
                        self.signals.avg_vol_updated.emit(avg_bitget)
            except Exception: pass

            # 7. Kucoin Analysis
            try:
                if self.ladder_type == "futures":
                    # Kucoin Futures symbol: XBTUSDTM
                    k_sym = symbol.upper().replace('-', '_')
                    base, quote = k_sym.split('_') if '_' in k_sym else (k_sym, "USDT")
                    if base == "BTC": base = "XBT"
                    ksym = f"{base}{quote}M"
                    url = "https://api-futures.kucoin.com/api/v1/kline/query"
                    params = {"symbol": ksym, "granularity": "5", "limit": 6}
                else:
                    # Kucoin Spot symbol: BTC-USDT
                    k_sym = symbol.upper().replace('_', '-')
                    url = "https://api.kucoin.com/api/v1/market/candles"
                    params = {"symbol": k_sym, "type": "5min", "limit": 6}
                
                res = requests.get(url, params=params, timeout=5).json()
                if res.get('code') == '200000' and res.get('data'):
                    # Kucoin kline turnover (quote volume) is index 6
                    # KuCoin API ignores 'limit' param, so we slice manually
                    v_list = [float(k[6]) for k in res['data'][:6]]
                    avg_kucoin = sum(v_list) / len(v_list)
                    self.threshold_kucoin_gold = avg_kucoin * 0.5
                    self.threshold_kucoin_sig = avg_kucoin * 1.0
                    self.threshold_kucoin_book = self._calc_book_threshold('kucoin')
                    v_str = ", ".join([f"${v/1000:,.1f}k" for v in v_list])
                    self.vol_stats['KUCOIN'] = f"Avg: ${avg_kucoin:,.0f} | Book: ${self.threshold_kucoin_book:,.0f}\nChunks: [{v_str}]"
                    if self.active_source == "KUCOIN":
                        self.signals.avg_vol_updated.emit(avg_kucoin)
            except Exception: pass

            # 8. AsterDex Analysis
            try:
                bsym = symbol.replace("_", "")
                if self.ladder_type == "futures":
                    url = "https://fapi.asterdex.com/fapi/v1/klines"
                else:
                    url = "https://sapi.asterdex.com/api/v3/klines"
                res = requests.get(url, params={"symbol": bsym, "interval": "5m", "limit": 6}, timeout=5).json()
                if isinstance(res, list) and len(res) > 0:
                    v_list = [float(k[7]) for k in res] # quote volume
                    avg_aster = sum(v_list) / len(v_list)
                    self.threshold_aster_gold = avg_aster * 0.5
                    self.threshold_aster_sig = avg_aster * 1.0
                    self.threshold_aster_book = self._calc_book_threshold('aster')
                    v_str = ", ".join([f"${v/1000:,.1f}k" for v in v_list])
                    self.vol_stats['ASTER'] = f"Avg: ${avg_aster:,.0f} | Book: ${self.threshold_aster_book:,.0f}\nChunks: [{v_str}]"
                    if self.active_source == "ASTER":
                        self.signals.avg_vol_updated.emit(avg_aster)
            except Exception: pass

            # 8. Final Step: Calculate Book-based Thresholds
            try:
                self.threshold_mexc_book = self._calc_book_threshold('mexc')
                self.threshold_binance_book = self._calc_book_threshold('binance')
                self.threshold_okx_book = self._calc_book_threshold('okx')
                self.threshold_bybit_book = self._calc_book_threshold('bybit')
                self.threshold_gate_book = self._calc_book_threshold('gate')
                self.threshold_bitget_book = self._calc_book_threshold('bitget')
                self.threshold_kucoin_book = self._calc_book_threshold('kucoin')
            except Exception: pass
            
            from PyQt5.QtCore import QMetaObject, Q_ARG
            QMetaObject.invokeMethod(self, "update_ticker_tooltip", Qt.QueuedConnection)

        threading.Thread(target=_task, daemon=True).start()

    @pyqtSlot()
    def update_ticker_tooltip(self):
        if not hasattr(self, 'btn_ticker') or not self.vol_stats: return
        mode = self.ladder_type.upper()
        lines = [f"VOLUME ANALYSIS ({mode}) - Last 30m"]
        lines.append("-" * 30)
        for ex, text in self.vol_stats.items():
            lines.append(f"[{ex}]")
            lines.append(text)
            lines.append("")
        lines.append("-" * 30)
        lines.append("Used for high volume highlighting")
        self.btn_ticker.setToolTip("\n".join(lines))

    def _calc_book_threshold(self, exchange_name):
        """Calculates threshold by taking average of top N% volumes in the order book."""
        try:
            book = getattr(self, f'order_book_{exchange_name}', {})
            if not book: return 0
            
            # Use current center price for USD conversion if target is quote volume
            price = self.view_center_price or 1.0
            mult = self.get_adjusted_vol(1.0, exchange_name.upper())
            
            # Collect all volumes from both sides
            vols = []
            for side in ['asks', 'bids']:
                for p, q in book.get(side, {}).items():
                    # Calculate USD value of the order
                    # For futures, mult usually accounts for contract size. 
                    # v_usd = qty * mult * price
                    # Note: p is price, q is quantity (in contracts/base)
                    v_usd = q * mult * p
                    vols.append(v_usd)
            
            if not vols: return 0
            
            vols.sort(reverse=True)
            # Take top N% (default 5%)
            count = max(1, int(len(vols) * (self.density_top_pct / 100.0)))
            top_vols = vols[:count]
            
            avg_top = sum(top_vols) / len(top_vols)
            return avg_top * self.density_book_multiplier
        except Exception as e:
            print(f"[_calc_book_threshold] Error for {exchange_name}: {e}")
            return 0

    def connect_symbol(self, symbol):
        self.current_symbol = symbol
        self.ensure_price_column_width()
        self.btn_ticker.setText(symbol)
        
        # Reset local data
        self.order_book = {'asks': {}, 'bids': {}}
        self.order_book_mexc = {'asks': {}, 'bids': {}}
        self.order_book_binance = {'asks': {}, 'bids': {}}
        self.order_book_okx = {'asks': {}, 'bids': {}}
        self.order_book_bybit = {'asks': {}, 'bids': {}}
        self.order_book_gate = {'asks': {}, 'bids': {}}
        self.order_book_bitget = {'asks': {}, 'bids': {}}
        self.order_book_kucoin = {'asks': {}, 'bids': {}}
        self.order_book_aster = {'asks': {}, 'bids': {}}
        self.view_center_price = 0
        self.current_position = None
        
        # Reset Smart Density Thresholds for the new symbol
        # Using a default of 1,000,000 instead of 0 to avoid "full scale" bars 
        # during the few seconds before the first volume analysis completes.
        self.threshold_gold = 1000000.0 * 0.5
        self.threshold_significant = 1000000.0
        self.threshold_binance_gold = 1000000.0 * 0.5
        self.threshold_binance_sig = 1000000.0
        self.threshold_kucoin_book = 500000.0
        self.threshold_gate_book = 500000.0
        self.threshold_bitget_book = 500000.0
        
        # Clear Clusters
        if hasattr(self, 'cluster_mgr_mexc'): self.cluster_mgr_mexc.clear()
        if hasattr(self, 'cluster_mgr_binance'): self.cluster_mgr_binance.clear()
        if hasattr(self, 'cluster_mgr_kucoin'): self.cluster_mgr_kucoin.clear()
        if hasattr(self, 'cluster_mgr_aster'): self.cluster_mgr_aster.clear()
        
        # Load contract multiplier and tick size
        self.load_contract_details(symbol)
        self.fetch_okx_contract_details(symbol)
        
        # Start volume analysis (5m updates)
        self.start_volume_analysis_timer(symbol)
        self.fetch_bybit_contract_details(symbol)
        self.fetch_binance_contract_details(symbol)
        self.fetch_bitget_contract_details(symbol)
        self.fetch_kucoin_contract_details(symbol)
        self.fetch_aster_contract_details(symbol)
            
        # print(f"[Ladder] Connected to {self.current_symbol} | Tick: {self.tick_size} | Multiplier: {self.contract_multiplier}")
            
        # Stop existing workers
        if self.mexc_worker: self.mexc_worker.stop()
        if self.binance_worker: self.binance_worker.stop()
        if self.okx_worker: self.okx_worker.stop()
        if self.bybit_worker: self.bybit_worker.stop()
        if self.gate_worker: self.gate_worker.stop()
        if self.bitget_worker: self.bitget_worker.stop()
        if hasattr(self, 'kucoin_worker') and self.kucoin_worker: self.kucoin_worker.stop()
        if hasattr(self, 'aster_worker') and self.aster_worker: self.aster_worker.stop()
        if hasattr(self, 'acc_worker_mexc') and self.acc_worker_mexc: self.acc_worker_mexc.stop()
        if hasattr(self, 'acc_worker_binance') and self.acc_worker_binance: self.acc_worker_binance.stop()
        if hasattr(self, 'acc_worker_okx') and self.acc_worker_okx: self.acc_worker_okx.stop()
        if hasattr(self, 'acc_worker_bybit') and self.acc_worker_bybit: self.acc_worker_bybit.stop()
        if hasattr(self, 'acc_worker_bitget') and self.acc_worker_bitget: self.acc_worker_bitget.stop()
        if hasattr(self, 'acc_worker_gate') and self.acc_worker_gate: self.acc_worker_gate.stop()
        
        # Initialize and start new workers
        self.mexc_worker = MEXCWorker(self.current_symbol, self.signals, market_type=self.ladder_type)
        self.mexc_worker.proxy_url = getattr(self, 'proxy_url', '')
        self.mexc_worker.proxy_mode = getattr(self, 'proxy_mode', 'Private Only')
        self.mexc_worker.start()
        
        self.binance_worker = BinanceWorker(self.current_symbol, self.signals, market_type=self.ladder_type)
        self.binance_worker.proxy_url = getattr(self, 'binance_proxy_url', '')
        self.binance_worker.proxy_mode = getattr(self, 'binance_proxy_mode', 'Private Only')
        self.binance_worker.start()
        
        self.okx_worker = OKXWorker(self.current_symbol, self.signals, market_type=self.ladder_type)
        self.okx_worker.proxy_url = getattr(self, 'okx_proxy_url', '')
        self.okx_worker.proxy_mode = getattr(self, 'okx_proxy_mode', 'Private Only')
        self.okx_worker.start()
        
        self.bybit_worker = BybitWorker(self.current_symbol, self.signals, market_type=self.ladder_type)
        self.bybit_worker.proxy_url = getattr(self, 'bybit_proxy_url', '')
        self.bybit_worker.proxy_mode = getattr(self, 'bybit_proxy_mode', 'Private Only')
        self.bybit_worker.start()
        
        self.gate_worker = GateWorker(symbol, self.signals, market_type=self.ladder_type)
        self.gate_worker.proxy_url = getattr(self, 'gate_proxy_url', '')
        self.gate_worker.proxy_mode = getattr(self, 'gate_proxy_mode', 'Private Only')
        self.gate_worker.start()
        
        self.bitget_worker = BitgetWorker(symbol, self.signals, market_type=self.ladder_type)
        self.bitget_worker.proxy_url = getattr(self, 'bitget_proxy_url', '')
        self.bitget_worker.proxy_mode = getattr(self, 'bitget_proxy_mode', 'Private Only')
        self.bitget_worker.start()
        
        # 6. Kucoin Public worker
        self.kucoin_worker = KucoinWorker(self.current_symbol, self.signals, market_type=self.ladder_type)
        self.kucoin_worker.proxy_url = getattr(self, 'proxy_url', '') # Fallback to general for kucoin
        self.kucoin_worker.proxy_mode = getattr(self, 'proxy_mode', 'Private Only')
        self.kucoin_worker.start()

        # 7. AsterDex Public worker
        from core.workers import AsterDexWorker
        self.aster_worker = AsterDexWorker(self.current_symbol, self.signals, self.ladder_type)
        self.aster_worker.proxy_url = getattr(self, 'proxy_url', '')
        self.aster_worker.proxy_mode = getattr(self, 'proxy_mode', 'Private Only')
        self.aster_worker.start()
        print(f"[WS] Started AsterDexWorker for {self.current_symbol}")
        
        # MetaMetadata
        self.fetch_gate_contract_details(symbol)

        # Fetch maximum possible depth from REST (Max 1000 levels)
        self.fetch_depth_snapshot(symbol)
        
        # Re-filter existing orders for the new symbol immediately
        self.update_orders_display()

        # Restart Private workers for new symbol (ONLY if not embedded in workspace)
        if self.is_embedded:
            # print("[Ladder] Running in embedded mode. Skipping individual private WS workers (centralized by Workspace).")
            return

        from core.workers import PrivateWSWorker, BinancePrivateWSWorker, OKXPrivateWSWorker, BybitPrivateWSWorker, BitgetPrivateWSWorker, GatePrivateWSWorker
        
        self.acc_worker_mexc = PrivateWSWorker(self.api_key, self.secret_key, self.current_symbol, market_type=self.ladder_type)
        self.acc_worker_mexc.balance_updated.connect(lambda b: self.on_balance(bal=b, source="MEXC"))
        self.acc_worker_mexc.orders_updated.connect(lambda o: self.on_ws_orders(o, "MEXC"))
        self.acc_worker_mexc.order_activated.connect(self.on_ws_order_activated)
        self.acc_worker_mexc.order_removed.connect(lambda: self.on_ws_order_removed("MEXC"))
        self.acc_worker_mexc.position_updated.connect(lambda p: self.on_ws_position_updated(data=p, source="MEXC"))
        self.acc_worker_mexc.start()
        
        self.acc_worker_binance = BinancePrivateWSWorker(self.binance_api_key, self.binance_secret_key, self.current_symbol, market_type=self.ladder_type)
        self.acc_worker_binance.balance_updated.connect(lambda b: self.on_balance(bal=b, source="BINANCE"))
        self.acc_worker_binance.orders_updated.connect(lambda o: self.on_ws_orders(o, "BINANCE"))
        self.acc_worker_binance.order_removed.connect(lambda: self.on_ws_order_removed("BINANCE"))
        self.acc_worker_binance.position_updated.connect(lambda p: self.on_ws_position_updated(data=p, source="BINANCE"))
        self.acc_worker_binance.start()

        if self.bitget_api_key and self.bitget_secret_key and self.bitget_passphrase:
            self.acc_worker_bitget = BitgetPrivateWSWorker(self.bitget_api_key, self.bitget_secret_key, self.bitget_passphrase, self.current_symbol, market_type=self.ladder_type)
            self.acc_worker_bitget.balance_updated.connect(lambda b: self.on_balance(bal=b, source="BITGET"))
            self.acc_worker_bitget.orders_updated.connect(lambda o: self.on_ws_orders(o, "BITGET"))
            self.acc_worker_bitget.order_removed.connect(lambda: self.on_ws_order_removed("BITGET"))
            self.acc_worker_bitget.position_updated.connect(lambda p: self.on_ws_position_updated(data=p, source="BITGET"))
            self.acc_worker_bitget.start()

        self.acc_worker_okx = OKXPrivateWSWorker(self.okx_api_key, self.okx_secret_key, self.okx_passphrase, self.current_symbol, market_type=self.ladder_type)
        self.acc_worker_okx.balance_updated.connect(lambda b: self.on_balance(bal=b, source="OKX"))
        self.acc_worker_okx.orders_updated.connect(lambda o: self.on_ws_orders(o, "OKX"))
        self.acc_worker_okx.order_removed.connect(lambda: self.on_ws_order_removed("OKX"))
        self.acc_worker_okx.position_updated.connect(lambda p: self.on_ws_position_updated(data=p, source="OKX"))
        self.acc_worker_okx.start()

        self.acc_worker_bybit = BybitPrivateWSWorker(self.bybit_api_key, self.bybit_secret_key, self.current_symbol, market_type=self.ladder_type)
        self.acc_worker_bybit.balance_updated.connect(lambda b: self.on_balance(bal=b, source="BYBIT"))
        self.acc_worker_bybit.orders_updated.connect(lambda o: self.on_ws_orders(o, "BYBIT"))
        self.acc_worker_bybit.order_removed.connect(lambda: self.on_ws_order_removed("BYBIT"))
        self.acc_worker_bybit.position_updated.connect(lambda p: self.on_ws_position_updated(data=p, source="BYBIT"))
        self.acc_worker_bybit.start()

        self.acc_worker_gate = GatePrivateWSWorker(self.gate_api_key, self.gate_secret_key, self.current_symbol, market_type=self.ladder_type)
        self.acc_worker_gate.balance_updated.connect(lambda b: self.on_balance(bal=b, source="GATE"))
        self.acc_worker_gate.orders_updated.connect(lambda o: self.on_ws_orders(o, "GATE"))
        self.acc_worker_gate.position_updated.connect(lambda p: self.on_ws_position_updated(data=p, source="GATE"))
        self.acc_worker_gate.start()
        
        # Private WS workers removed from here as they were public ones mixed in or duplicates

        # Initial Rest Fetch for Gate Balance
        if self.gate_api_key:
             def fetch_gate_bal():
                 try:
                     res = self.gate_trader.get_balance()
                     if isinstance(res, list):
                         for acc in res:
                             if acc.get('currency') == 'USDT':
                                 QMetaObject.invokeMethod(self, "on_balance", Qt.QueuedConnection, Q_ARG(float, float(acc.get('total', 0))), Q_ARG(str, "GATE"))
                                 break
                 except Exception: pass
             threading.Thread(target=fetch_gate_bal, daemon=True).start()

        # Fetch maximum possible depth from REST (Max 1000 levels)
        self.fetch_depth_snapshot(self.current_symbol)
        
        # Re-filter existing orders for the new symbol
        self.update_orders_display()

    def switch_market_type(self, new_type):
        """Switches between 'spot' and 'futures' at runtime."""
        target_type = new_type.lower()
        if self.ladder_type == target_type: return
        
        print(f"[Ladder] Switching Market Type: {self.ladder_type.upper()} -> {target_type.upper()}")
        self.ladder_type = target_type
        
        # Update FastOrderWorker
        if hasattr(self, 'fast_worker'):
            self.fast_worker.market_type = self.ladder_type
            
        # Update Title
        title_prefix = "MEXC Spot" if self.ladder_type == "spot" else "MEXC Futures"
        if self.is_embedded:
            self.setWindowTitle(f"{title_prefix} - {self.embed_title}")
        else:
            self.setWindowTitle(f"Universal Ladder ({'Spot' if self.ladder_type == 'spot' else 'Futures'})")

        # Notify Workspace (IPC)
        print(f"[IPC] MARKET_TYPE_CHANGED:{self.ladder_type}", flush=True)
        
        # Restart Workers for new type
        self.connect_symbol(self.current_symbol)

    def fetch_depth_snapshot(self, symbol):
        def _fetch_mexc():
            try:
                if self.ladder_type == "futures":
                    url = f"https://contract.mexc.com/api/v1/contract/depth/{symbol}"
                    params = {"limit": 1000}
                else:
                    url = "https://api.mexc.com/api/v3/depth"
                    params = {"symbol": symbol.replace('_', ''), "limit": 1000}
                
                r = requests.get(url, params=params, timeout=5)
                if r.status_code == 200:
                    data = r.json()
                    # MEXC Futures format: success, data: {asks, bids}
                    # MEXC Spot format: {asks: [[p, v], ...], bids: [[p, v], ...]}
                    depth = data.get('data', data) if self.ladder_type == "futures" else data
                    for s_type in ['asks', 'bids']:
                        for e in depth.get(s_type, []):
                            p, v = float(e[0]), float(e[1])
                            self.order_book_mexc[s_type][p] = v
                    print(f"[REST] Loaded MEXC({self.ladder_type}) depth: {len(depth.get('asks', []))} asks for {symbol}")
            except Exception as e:
                print(f"[REST Depth MEXC Error] {e}")

        def _fetch_binance():
            try:
                bsym = symbol.replace("_", "")
                if self.ladder_type == "futures":
                    url = "https://fapi.binance.com/fapi/v1/depth"
                else:
                    url = "https://api.binance.com/api/v3/depth"
                    
                br = requests.get(url, params={"symbol": bsym, "limit": 1000}, timeout=5)
                if br.status_code == 200:
                    depth = br.json()
                    if "bids" in depth:
                        for s_type in ['asks', 'bids']:
                            for e in depth.get(s_type, []):
                                p, v = float(e[0]), float(e[1])
                                self.order_book_binance[s_type][p] = v
                        print(f"[REST] Loaded Binance({self.ladder_type}) depth: {len(depth.get('asks', []))} asks for {bsym}")
            except Exception as e:
                print(f"[REST Depth Binance Error] {e}")

        def _fetch_okx():
            try:
                base, quote = symbol.split('_') if '_' in symbol else (symbol, "USDT")
                if self.ladder_type == "futures":
                    instId = f"{base}-{quote}-SWAP"
                else:
                    instId = f"{base}-{quote}"
                
                or_res = requests.get(
                    f"https://www.okx.com/api/v5/market/books?instId={instId}&sz=400", timeout=5).json()
                if or_res.get('code') == '0' and or_res.get('data'):
                    book_data = or_res['data'][0]
                    for s_type in ['asks', 'bids']:
                        for e in book_data.get(s_type, []):
                            p, v = float(e[0]), float(e[1])
                            self.order_book_okx[s_type][p] = v
                    print(f"[REST] Loaded OKX({self.ladder_type}) depth: {instId} (400 levels)")
            except Exception as e:
                print(f"[REST Depth OKX Error] {e}")

        def _fetch_bybit():
            try:
                bsym = symbol.replace("_", "")
                cat = "linear" if self.ladder_type == "futures" else "spot"
                by_res = requests.get(
                    f"https://api.bybit.com/v5/market/orderbook?category={cat}&symbol={bsym}&limit=200",
                    timeout=5).json()
                if by_res.get('retCode') == 0:
                    book_data = by_res['result']
                    for s_ptr in [('a', 'asks'), ('b', 'bids')]:
                        for e in book_data.get(s_ptr[0], []):
                            p, v = float(e[0]), float(e[1])
                            self.order_book_bybit[s_ptr[1]][p] = v
                    print(f"[REST] Loaded Bybit({self.ladder_type}) depth: {bsym} (200 levels)")
            except Exception as e:
                print(f"[REST Depth Bybit Error] {e}")

        def _fetch_gate():
            try:
                gsym = symbol if '_' in symbol else (symbol[:-4] + '_' + symbol[-4:] if symbol.upper().endswith('USDT') else symbol)
                if self.ladder_type == "futures":
                    url = f"https://fx-api.gateio.ws/api/v4/futures/usdt/order_book?settle=usdt&contract={gsym}"
                else:
                    url = f"https://api.gateio.ws/api/v4/spot/order_book?currency_pair={gsym}"
                
                r = requests.get(url, timeout=5).json()
                # Gate v4 format: {asks: [{p, s}, ...], bids: [{p, s}, ...]}
                # In common format it might be lists of lists too depending on API version or settings.
                # But typically it is {asks: [['p', 's'], ...]}
                for s_type in ['asks', 'bids']:
                    items = r.get(s_type, [])
                    if items and isinstance(items[0], dict):
                        for e in items:
                            p, v = float(e.get('p', 0)), float(e.get('s', 0))
                            self.order_book_gate[s_type][p] = v
                    else:
                        for e in items:
                            p, v = float(e[0]), float(e[1])
                            self.order_book_gate[s_type][p] = v
                print(f"[REST] Loaded Gate({self.ladder_type}) depth: {symbol}")
            except Exception as e:
                print(f"[REST Depth Gate Error] {e}")

        def _fetch_bitget():
            try:
                bsym = symbol.replace("_", "")
                if self.ladder_type == "futures":
                    url = f"https://api.bitget.com/api/v2/mix/market/depth?symbol={bsym}&productType=USDT-FUTURES"
                else:
                    url = f"https://api.bitget.com/api/v2/spot/market/depth?symbol={bsym}"
                
                r = requests.get(url, timeout=5).json()
                if r.get('code') == '00000':
                    data = r.get('data', {})
                    for s_type in ['asks', 'bids']:
                        for e in data.get(s_type, []):
                            p, v = float(e[0]), float(e[1])
                            self.order_book_bitget[s_type][p] = v
                    print(f"[REST] Loaded Bitget({self.ladder_type}) depth: {bsym}")
            except Exception as e:
                print(f"[REST Depth Bitget Error] {e}")

        def _fetch_kucoin():
            try:
                base, quote = symbol.split('_') if '_' in symbol else (symbol, "USDT")
                if self.ladder_type == "futures":
                    if base == "BTC": base = "XBT"
                    ksym = f"{base}{quote}M"
                    url = f"https://api-futures.kucoin.com/api/v1/level2/snapshot?symbol={ksym}"
                else:
                    ksym = f"{base}-{quote}"
                    url = f"https://api.kucoin.com/api/v1/market/orderbook/level2_100?symbol={ksym}"
                
                r = requests.get(url, timeout=5).json()
                data = r.get('data', {})
                if data:
                    for s_type in ['asks', 'bids']:
                        items = data.get(s_type)
                        if not items: continue
                        for e in items:
                            p, v = float(e[0]), float(e[1])
                            self.order_book_kucoin[s_type][p] = v
                    print(f"[REST] Loaded Kucoin({self.ladder_type}) depth: {ksym}")
            except Exception as e:
                print(f"[REST Depth Kucoin Error] {e}")

        def _fetch_aster():
            try:
                # AsterDEX is Binance compatible
                bsym = symbol.replace("_", "")
                if self.ladder_type == "futures":
                    url = "https://fapi.asterdex.com/fapi/v1/depth"
                else:
                    url = "https://sapi.asterdex.com/api/v3/depth"
                    
                br = requests.get(url, params={"symbol": bsym, "limit": 1000}, timeout=5)
                if br.status_code == 200:
                    depth = br.json()
                    if "bids" in depth:
                        for s_type in ['asks', 'bids']:
                            for e in depth.get(s_type, []):
                                p, v = float(e[0]), float(e[1])
                                self.order_book_aster[s_type][p] = v
                        print(f"[REST] Loaded AsterDEX({self.ladder_type}) depth: {bsym}")
            except Exception as e:
                print(f"[REST Depth AsterDEX Error] {e}")

        def _task():
            threads = [
                threading.Thread(target=_fetch_mexc, daemon=True),
                threading.Thread(target=_fetch_binance, daemon=True),
                threading.Thread(target=_fetch_okx, daemon=True),
                threading.Thread(target=_fetch_bybit, daemon=True),
                threading.Thread(target=_fetch_gate, daemon=True),
                threading.Thread(target=_fetch_bitget, daemon=True),
                threading.Thread(target=_fetch_kucoin, daemon=True),
                threading.Thread(target=_fetch_aster, daemon=True),
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=7)
            self._needs_refresh = True

        threading.Thread(target=_task, daemon=True).start()


    def load_contract_details(self, symbol):
        # MEXC specific fetching (usually for main depth)
        def _task():
            try:
                if self.ladder_type == "futures":
                    url = f"https://contract.mexc.com/api/v1/contract/detail?symbol={symbol}"
                    res = requests.get(url, timeout=5).json()
                    if res.get('success'):
                        data = res['data']
                        self.mexc_tick_size = float(res.get('priceUnit', 0.1)) # This is odd in some versions, check field
                        # Some versions use 'priceUnit', some 'tickSize'
                        # Let's try common ones
                        self.mexc_tick_size = float(data.get('priceUnit', data.get('tickSize', 0.1)))
                        self.mexc_contract_multiplier = float(data.get('contractSize', 1.0))
                else:
                    url = f"https://api.mexc.com/api/v3/exchangeInfo?symbol={symbol.replace('_', '')}"
                    res = requests.get(url, timeout=5).json()
                    if 'symbols' in res:
                        for s in res['symbols']:
                            filters = {f['filterType']: f for f in s['filters']}
                            pf = filters.get('PRICE_FILTER', {})
                            
                            # Пытаемся взять tickSize из PRICE_FILTER, если он есть
                            raw_tick = float(pf.get('tickSize', 1.0)) # Используем 1.0 как "не задано"
                            
                            # MEXC часто не возвращает PRICE_FILTER, поэтому quotePrecision надежнее
                            # Обычно quotePrecision соответствует количеству знаков после запятой
                            q_prec = int(s.get('quotePrecision', 2))
                            qa_prec = int(s.get('quoteAssetPrecision', 2))
                            
                            # Высчитываем tick_size на основе максимальной точности из параметров ассета
                            fallback_tick = 10 ** -max(q_prec, qa_prec)
                            
                            # Выбираем минимальный (самый точный) из найденных вариантов
                            self.mexc_tick_size = min(raw_tick, fallback_tick)
                            
                            if self.mexc_tick_size > 1.0: # Если вдруг получили 1.0 как дефолт, откатываемся к 0.01
                                self.mexc_tick_size = 0.01 if max(q_prec, qa_prec) >= 2 else 0.1
                            
                            print(f"[MEXC Metadata] {symbol} tick_size={self.mexc_tick_size} (Raw: {raw_tick}, QP: {q_prec}, QAP: {qa_prec})")
                            
                            self.mexc_contract_multiplier = 1.0
                            break
                            
                if self.active_source == "MEXC":
                    self.tick_size = self.mexc_tick_size
                    self.contract_multiplier = self.mexc_contract_multiplier
                    self.vol_divider = 1.0 / self.contract_multiplier if self.contract_multiplier > 0 else 1.0
                    self._needs_refresh = True
            except Exception as e:
                print(f"[MEXC Metadata Error] {e}")
        
        threading.Thread(target=_task, daemon=True).start()

    def fetch_okx_contract_details(self, symbol):
        """Fetches tick size and multiplier from OKX V5 Public API."""
        def _task():
            try:
                # Better splitting for OKX
                s_up = symbol.upper()
                if '_' in s_up:
                    base, quote = s_up.split('_')
                elif s_up.endswith('USDT'):
                    base, quote = s_up[:-4], 'USDT'
                elif s_up.endswith('USDC'):
                    base, quote = s_up[:-4], 'USDC'
                else:
                    base, quote = s_up, 'USDT'

                if self.ladder_type == "futures":
                    instId = f"{base}-{quote}-SWAP"
                    instType = "SWAP"
                else:
                    instId = f"{base}-{quote}"
                    instType = "SPOT"
                
                url = f"https://www.okx.com/api/v5/public/instruments?instType={instType}&instId={instId}"
                res = requests.get(url, timeout=5).json()
                if res.get('code') == '0' and res.get('data'):
                    data = res['data'][0]
                    self.okx_tick_size = float(data.get('tickSz', 0.1))
                    ct_val = data.get('ctVal', '1.0')
                    if not ct_val or ct_val == '':
                        ct_val = '1.0'
                    self.okx_contract_multiplier = float(ct_val)
                    self.okx_lot_size = float(data.get('lotSz', 1.0))
                    
                    if self.active_source == "OKX":
                        self.tick_size = self.okx_tick_size
                        self.contract_multiplier = self.okx_contract_multiplier
                        self.vol_divider = 1.0 / self.contract_multiplier if self.contract_multiplier > 0 else 1.0
                        self._needs_refresh = True
            except Exception as e:
                print(f"[OKX Metadata] Error: {e}")
        
        threading.Thread(target=_task, daemon=True).start()

    def fetch_bybit_contract_details(self, symbol):
        """Fetches tick size and multiplier from Bybit V5 Public API."""
        def _task():
            try:
                bsym = symbol.replace("_", "")
                cat = "linear" if self.ladder_type == "futures" else "spot"
                url = f"https://api.bybit.com/v5/market/instruments-info?category={cat}&symbol={bsym}"
                res = requests.get(url, timeout=5).json()
                if res.get('retCode') == 0 and res.get('result', {}).get('list'):
                    data = res['result']['list'][0]
                    self.bybit_tick_size = float(data.get('priceFilter', {}).get('tickSize', 0.1))
                    self.bybit_contract_multiplier = 1.0 
                    
                    if self.active_source == "BYBIT":
                        self.tick_size = self.bybit_tick_size
                        self.contract_multiplier = self.bybit_contract_multiplier
                        self.vol_divider = 1.0 / self.contract_multiplier if self.contract_multiplier > 0 else 1.0
                        self._needs_refresh = True
            except Exception as e:
                print(f"[Bybit Metadata] Error: {e}")
        
        threading.Thread(target=_task, daemon=True).start()

    def fetch_binance_contract_details(self, symbol):
        """Fetches tick size and multiplier from Binance exchangeInfo."""
        def _task():
            try:
                bsym = symbol.replace("_", "")
                if self.ladder_type == "futures":
                    url = "https://fapi.binance.com/fapi/v1/exchangeInfo"
                else:
                    url = "https://api.binance.com/api/v3/exchangeInfo"
                    
                res = requests.get(url, timeout=5).json()
                if 'symbols' in res:
                    for s in res['symbols']:
                        if s['symbol'] == bsym:
                            filters = {f['filterType']: f for f in s['filters']}
                            pf = filters.get('PRICE_FILTER', {})
                            
                            self.binance_tick_size = float(pf.get('tickSize', 0.1))
                            self.binance_contract_multiplier = 1.0 
                            
                            if self.active_source == "BINANCE":
                                self.tick_size = self.binance_tick_size
                                self.contract_multiplier = self.binance_contract_multiplier
                                self.vol_divider = 1.0 / self.contract_multiplier if self.contract_multiplier > 0 else 1.0
                                self._needs_refresh = True
                            break
            except Exception as e:
                print(f"[Binance Metadata] Error: {e}")
        
        threading.Thread(target=_task, daemon=True).start()

    def on_trade(self, t): 
        # Always route to MEXC managers
        if t:
            self.last_price = float(t.get('p', 0))
            source = t.get('source', 'MEXC')
            
            if self.multi_tape_enabled:
                if hasattr(self, 'all_bubble_layers'):
                    for layer in self.all_bubble_layers:
                        layer.add_trade(t, source="MEXC")
                self.cluster_mgr_mexc.add_trade(t) # Clusters usually keep MEXC only or separate
                self._needs_refresh = True
                return

            self.bubbles_mexc.add_trade(t)
            self.cluster_mgr_mexc.add_trade(t)
            if self.active_source == "MEXC":
                self._needs_refresh = True


    def fetch_gate_contract_details(self, symbol):
        """Fetches tick size and multiplier from Gate.io V4 API."""
        def _task():
            max_retries = 3
            for attempt in range(max_retries):
                try:
                    # Normalize Gate symbol
                    s_up = symbol.upper()
                    if '_' in s_up:
                        gsym = s_up
                    elif s_up.endswith('USDT'):
                        gsym = s_up[:-4] + '_' + s_up[-4:]
                    else:
                        gsym = s_up

                    if self.ladder_type == "futures":
                        url = f"https://api.gateio.ws/api/v4/futures/usdt/contracts/{gsym}"
                    else:
                        url = f"https://api.gateio.ws/api/v4/spot/currency_pairs/{gsym}"
                    
                    res = requests.get(url, timeout=10).json()
                    
                    if self.ladder_type == "futures":
                        if 'name' in res:
                            self.gate_tick_size = float(res.get('order_price_round', 0.01))
                            self.gate_contract_multiplier = float(res.get('quanto_multiplier', 1.0))
                            success = True
                        else: success = False
                    else:
                        # Spot format: {id, base, quote, precision, ...}
                        if 'id' in res:
                            precision = int(res.get('precision', 2))
                            self.gate_tick_size = 10 ** -precision
                            self.gate_contract_multiplier = 1.0
                            success = True
                        else: success = False

                    if success:
                        if self.active_source == "GATE":
                            self.tick_size = self.gate_tick_size
                            self.contract_multiplier = self.gate_contract_multiplier
                            self.vol_divider = 1.0 / self.contract_multiplier if self.contract_multiplier > 0 else 1.0
                            self._needs_refresh = True
                        return
                except Exception as e:
                    print(f"[Gate Metadata] Error (Attempt {attempt+1}): {e}")
                    time.sleep(1)
            print(f"[Gate Metadata] Failed. Using defaults.")
        
        threading.Thread(target=_task, daemon=True).start()
        
        threading.Thread(target=_task, daemon=True).start()

    def fetch_bitget_contract_details(self, symbol):
        """Fetches tick size and multiplier from Bitget Trader rules."""
        def _task():
            if not hasattr(self, 'bitget_trader'): return
            r = self.bitget_trader.load_exchange_info(symbol)
            if r:
                self.bitget_tick_size = 10 ** -r.get("pricePrec", 2)
                self.bitget_contract_multiplier = r.get("multiplier", 1.0)
                if self.active_source == "BITGET":
                    self.tick_size = self.bitget_tick_size
                    self.contract_multiplier = self.bitget_contract_multiplier
                    self.vol_divider = 1.0 / self.contract_multiplier if self.contract_multiplier > 0 else 1.0
                    self._needs_refresh = True
        threading.Thread(target=_task, daemon=True).start()

    def fetch_kucoin_contract_details(self, symbol):
        """Fetches tick size and multiplier from Kucoin API."""
        def _task():
            max_retries = 3
            for attempt in range(max_retries):
                try:
                    base, quote = symbol.split('_') if '_' in symbol else (symbol, "USDT")
                    if self.ladder_type == "futures":
                        if base == "BTC": base = "XBT"
                        ksym = f"{base}{quote}M"
                        url = f"https://api-futures.kucoin.com/api/v1/contracts/{ksym}"
                        res = requests.get(url, timeout=10).json()
                        if res.get('code') == '200000' and res.get('data'):
                            data = res['data']
                            self.kucoin_tick_size = float(data.get('tickSize', 0.1))
                            self.kucoin_contract_multiplier = float(data.get('multiplier', 1.0))
                            if self.active_source == "KUCOIN":
                                self.tick_size = self.kucoin_tick_size
                                self.contract_multiplier = self.kucoin_contract_multiplier
                                self.vol_divider = 1.0 / self.contract_multiplier if self.contract_multiplier > 0 else 1.0
                                self._needs_refresh = True
                            return
                    else:
                        ksym = f"{base}-{quote}"
                        url = f"https://api.kucoin.com/api/v2/symbols/{ksym}"
                        res = requests.get(url, timeout=10).json()
                        if res.get('code') == '200000' and res.get('data'):
                            data = res['data']
                            self.kucoin_tick_size = float(data.get('priceIncrement', 0.01))
                            self.kucoin_contract_multiplier = 1.0
                            if self.active_source == "KUCOIN":
                                self.tick_size = self.kucoin_tick_size
                                self.contract_multiplier = self.kucoin_contract_multiplier
                                self.vol_divider = 1.0 / self.contract_multiplier if self.contract_multiplier > 0 else 1.0
                                self._needs_refresh = True
                            return
                            return
                except Exception as e:
                    print(f"[Kucoin Metadata] Error (Attempt {attempt+1}): {e}")
                    time.sleep(1)
            print(f"[Kucoin Metadata] Failed. Using defaults.")
        
        threading.Thread(target=_task, daemon=True).start()

    def fetch_aster_contract_details(self, symbol):
        """Fetches tick size and multiplier from AsterDEX API (Binance compatible)."""
        def _task():
            max_retries = 3
            for attempt in range(max_retries):
                try:
                    bsym = symbol.replace("_", "")
                    if self.ladder_type == "futures":
                        url = "https://fapi.asterdex.com/fapi/v1/exchangeInfo"
                    else:
                        url = "https://sapi.asterdex.com/api/v3/exchangeInfo"
                        
                    res = requests.get(url, timeout=10).json()
                    if 'symbols' in res:
                        for s in res['symbols']:
                            if s['symbol'] == bsym:
                                filters = {f['filterType']: f for f in s['filters']}
                                pf = filters.get('PRICE_FILTER', {})
                                
                                self.aster_tick_size = float(pf.get('tickSize', 0.1))
                                self.aster_contract_multiplier = 1.0 
                                
                                if self.active_source == "ASTER":
                                    self.tick_size = self.aster_tick_size
                                    self.contract_multiplier = self.aster_contract_multiplier
                                    self.vol_divider = 1.0 / self.contract_multiplier if self.contract_multiplier > 0 else 1.0
                                    self._needs_refresh = True
                                return
                except Exception as e:
                    print(f"[AsterDEX Metadata] Error (Attempt {attempt+1}): {e}")
                    time.sleep(1)
            print(f"[AsterDEX Metadata] Failed. Using defaults.")
                    
        threading.Thread(target=_task, daemon=True).start()
    def _rebuild_bucket_cache(self):
        """Recomputes bucket dicts only for exchanges with new data. Called once per refresh."""
        from universal_ladder.ui.layers import get_buckets
        books = {
            "mexc": self.order_book_mexc,
            "binance": self.order_book_binance,
            "okx": self.order_book_okx,
            "bybit": self.order_book_bybit,
            "gate": self.order_book_gate,
            "bitget": self.order_book_bitget,
            "kucoin": self.order_book_kucoin,
            "aster": self.order_book_aster,
        }
        vcp = self.view_center_price or 0
        for ex, dirty in self._buckets_dirty.items():
            if dirty:
                book = books[ex]
                self.cached_buckets[ex] = {
                    'asks': get_buckets(book['asks'], self.tick_size, self.compression, vcp),
                    'bids': get_buckets(book['bids'], self.tick_size, self.compression, vcp),
                }
                self._buckets_dirty[ex] = False

    def refresh_ui(self):
        if not self.isVisible():
            return
            
        now = time.monotonic()

        # --- Bubbles animation: only the ACTIVE exchange bubbles ---
        active_src_lower = self.active_source.lower()
        active_bubbles = getattr(self, f'bubbles_{active_src_lower}', None)
        bubbles_changed = False
        if active_bubbles and (active_bubbles.bubbles or active_bubbles.exchange_bubbles):
            bubbles_changed = active_bubbles.animate()

        # --- Price + Cluster: only when order book data changed ---
        if self._needs_refresh:
            self._rebuild_bucket_cache()
            if hasattr(self, 'cluster_layer'): self.cluster_layer.update()
            if hasattr(self, 'price_layer'):
                self.price_layer.mark_dirty()
                self.price_layer.update()
            self.update_position_ui()
            self._needs_refresh = False

        # --- Bubbles repaint: independent of price layer ---
        if bubbles_changed and active_bubbles:
            active_bubbles.update()


    def update_sniper_status(self, status):
        if hasattr(self, 'sniper_status'):
            self.sniper_status.setText(status)
            if "READY" in status: self.sniper_status.setStyleSheet("color: #00ff88; font-weight: bold;")

    def place_order_at(self, price, usd_vol, side):
        # usd_vol теперь берем из UI
        usd_vol = float(self.vol_input.value())
        contracts = self.get_contracts_from_usd(usd_vol, price)
        
        # Guard: OKX requires at least 1 contract, don't place 0-contract order
        if contracts <= 0:
            ctval = getattr(self, 'contract_multiplier', 1.0)
            cost = (price or 0) * ctval
            print(f"[Order] Skipped: ${usd_vol:.1f} too small for 1 contract (~${cost:.0f}). Use a higher USD volume.")
            return
        
        # Всегда бьем через FastOrderWorker! (Thread Re-use)
        now_ts = datetime.now()
        now_str = now_ts.strftime("%H:%M:%S.%f")[:-3]
        print(f"[{now_str}] [SNIPER] QUEUEING: {price} | USD: {usd_vol} | Contracts: {contracts} | Side: {side}")
        
        # Record for latency tracking
        self.pending_executions.append({
            'time': time.time(),
            'price': float(price),
            'side': int(side)
        })
        if len(self.pending_executions) > 10: self.pending_executions.pop(0)

        self.order_ping_lbl.setText("Order: ...")
        self.order_ping_lbl.setStyleSheet("color: #888; margin-left: 15px;")
        
        # Добавление в очередь воркера
        self.fast_worker.queue.put({
            'type': 'LIMIT', 'symbol': self.current_symbol, 
            'price': float(price), 'vol': contracts, 'side': side, 
            'exchange': self.active_source
        })

    def place_sl_tp_at(self, price, side):
        """Places SL or TP order based on current position and mode."""
        pos = self.current_position
        if not pos: 
            print("[Ladder] place_sl_tp_at: No open position found")
            return

        entry = pos['entryPrice']
        pos_side = pos['side'] # 1=Long, 2=Short
        size = pos['size']

        # Determine if it's SL or TP relative to CURRENT MARKET PRICE (not entry)
        # This allows placing SL in profit (locking in gains)
        current_p = getattr(self, 'last_price', entry)
        is_tp = (price > current_p) if pos_side == 1 else (price < current_p)
        o_type = "TAKE_PROFIT_MARKET" if is_tp else "STOP_MARKET"

        # Closing side is always OPPOSITE of position side
        # Long (1) → close with Sell (3); Short (2) → close with Buy (1)
        close_side = 3 if pos_side == 1 else 1

        print(f"[Ladder] Placing {o_type} at {price} for {size} contracts | Pos side: {'Long' if pos_side==1 else 'Short'} | Close side: {'SELL' if close_side==3 else 'BUY'}")

        task = {
            'type': o_type,
            'symbol': self.current_symbol,
            'p': float(price),
            'vol': size,
            'side': close_side,
            'exchange': self.active_source,
            'reduce_only': True
        }
        # Pass positionId for MEXC SL/TP endpoint
        if pos.get('positionId'):
            task['position_id'] = pos['positionId']

        self.fast_worker.queue.put(task)
        return

    def place_pending_at(self, price, side):
        """Places a breakout/deferred STOP_MARKET order."""
        # For Pendings (Deferred Orders), we usually want STOP_MARKET
        # that triggers when price CROSSES the level.
        # Side is passed from the click (BUY=1, SELL=2)
        
        # In a typical breakout trader's mind:
        # Buy Stop is placed ABOVE current price.
        # Sell Stop is placed BELOW current price.
        
        # On Binance, STOP_MARKET requires:
        # Buy: price > current_price
        # Sell: price < current_price
        
        slippage = getattr(self, "pending_slippage", 0)
        o_type = "STOP_MARKET" if slippage == 0 else "STOP"
        limit_price = float(price)
        
        if slippage > 0:
            tick = self.tick_size
            if side == 1: # BUY
                limit_price = float(price) + (slippage * tick)
            else: # SELL
                limit_price = float(price) - (slippage * tick)
            print(f"[Ladder] Placing DEFERRED STOP (Limit) at Trig:{price} Limit:{limit_price} | Side: {'BUY' if side==1 else 'SELL'}")
        else:
            print(f"[Ladder] Placing DEFERRED STOP_MARKET at {price} | Side: {'BUY' if side==1 else 'SELL'}")

        usd_vol = float(self.vol_input.value())
        contracts = self.get_contracts_from_usd(usd_vol, price)
        
        # Guard: Ensure we have at least minimum contracts
        if contracts <= 0:
            return

        self.fast_worker.queue.put({
            'type': o_type,
            'symbol': self.current_symbol,
            'p': limit_price,      # Compatibility
            'trigger_p': float(price),
            'limit_p': limit_price if o_type == "STOP" else None,
            'vol': contracts,
            'side': side,
            'exchange': self.active_source,
            'reduce_only': False # Pendings usually open/add to positions
        })
        return

        # FALLBACK: REST API
        if self.api_key and self.secret_key:
            print(f"[API] FALLBACK SENDING: {price} | Contracts: {contracts} | Side: {side}")
            def call_api():
                res = self.api_trader.place_limit_order(self.current_symbol, side, price, contracts)
                print(f"[API] Result: {res}")
                if res.get('success'):
                    self.on_order_complete("OK API", 0)
                else:
                    self.on_order_complete(f"ERR {res.get('code') or res.get('message')}", 0)
            threading.Thread(target=call_api, daemon=True).start()
            return

        if not self.api_key:
            print(f"[Simulation] Order: {'Buy' if side==1 else 'Sell'} {vol} @ {price}")
            # Здесь можно добавить вызов PyAutoGUI, если API не настроен
            # import pyautogui
            # ...
            return

    def on_order_complete(self, res_json, dt_ms):
        try:
            # Если это строка (результат API), а не JSON
            if not res_json.startswith('{'):
                print(f"[Ladder] Order Status: {res_json} | DT: {dt_ms}ms")
                return

            res = json.loads(res_json)
            now_ts = datetime.now()
            now_str = now_ts.strftime("%H:%M:%S.%f")[:-3]
            print(f"[{now_str}] [SNIPER] RESULT: {res_json} | DT: {dt_ms}ms")
            
            # Показываем скорость отправки сразу в отдельное поле
            if dt_ms > 0:
                self.show_ping(f"Sent: {dt_ms} ms", dt_ms, self.sent_ping_lbl)
            
            if isinstance(res, dict) and 'data' in res:
                data = res['data']
                oid = None
                if isinstance(data, dict): oid = str(data.get('orderId') or '')
                else: oid = str(data)
                
                if oid:
                    for req in self.pending_executions:
                        if req.get('oid') is None:
                            req['oid'] = oid
                            self.id_to_time[oid] = req['time']
                            break
            elif isinstance(res, dict) and res.get('type') == 'CANCEL_ALL':
                pass
        except Exception as e:
            print(f"[Ladder] Action Done Error: {e}")

    def on_ws_order_activated(self, oid, price, side):
        now = time.time()
        match_time = self.id_to_time.pop(oid, None)
        
        if not match_time:
            # FALLBACK: по цене/стороне
            for i, req in enumerate(self.pending_executions):
                 if 'price' in req and abs(req['price'] - price) < self.tick_size / 2 and req['side'] == side:
                     match_time = self.pending_executions.pop(i)['time']
                     break
        
        if match_time:
            exec_time = int((now - match_time) * 1000)
            self.show_ping(f"Trade: {exec_time} ms", exec_time)
            print(f"[{datetime.now().strftime('%H:%M:%S.%f')[:-3]}] [SNIPER] REAL LATENCY: {exec_time}ms (Order {price} {side})")

    def on_ws_order_removed(self, source="MEXC"):
        if self.cancel_start_time > 0:
            now = time.time()
            dt = int((now - self.cancel_start_time) * 1000)
            self.show_ping(f"Cancel: {dt} ms", dt)
            # Сбрасываем только если воркер подтвердил, что в стакане 0 ордеров
            target_worker = self.acc_worker_mexc if source == "MEXC" else getattr(self, 'acc_worker_binance', None)
            if target_worker and len(getattr(target_worker, 'orders_map', {})) == 0:
                self.cancel_start_time = 0
        
        # Clear visual ghost orders only if we are sure everything is cancelled
        # But generally on_ws_orders(empty_list) will be called by the worker anyway.
        if hasattr(self, 'price_layer'):
            self.price_layer.update()

    def show_ping(self, text, val, target_label=None):
        label = target_label or self.order_ping_lbl
        label.setText(text)
        if val < 300: color = "#00ff88"
        elif val < 500: color = "#ffcc00"
        else: color = "#ff4444"
        label.setStyleSheet(f"color: {color}; font-weight: bold; margin-left: 15px; background: transparent;")

    def closeEvent(self, event):
        # Notify proxy that we're closing
        if getattr(self, 'is_embedded', False):
            import sys
            sys.stdout.write("[IPC] CLOSE_REQUESTED\n")
            sys.stdout.flush()
            
        # Stop all threads before closing
        if hasattr(self, 'mexc_worker') and self.mexc_worker: self.mexc_worker.stop()
        if hasattr(self, 'binance_worker') and self.binance_worker: self.binance_worker.stop()
        if hasattr(self, 'acc_worker_mexc') and self.acc_worker_mexc: self.acc_worker_mexc.stop()
        if hasattr(self, 'acc_worker_binance') and self.acc_worker_binance: self.acc_worker_binance.stop()
        if hasattr(self, 'bybit_acc_worker') and self.bybit_acc_worker: self.bybit_acc_worker.stop()
        if hasattr(self, 'fast_worker') and self.fast_worker: self.fast_worker.stop()
        event.accept()

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Grinder Pro Ladder Standalone")
    parser.add_argument("--type", type=str, default=None, help="Market type (spot or futures)")
    parser.add_argument("--mode", type=str, default="standalone", help="Execution mode (standalone or embedded)")
    parser.add_argument("--symbol", type=str, default="", help="Initial symbol")
    parser.add_argument("--exchange", type=str, default="", help="Initial exchange")
    parser.add_argument("--compression", type=int, default=0, help="Initial tick compression")
    parser.add_argument("--link-group", type=str, default="---", help="Initial link group")
    args = parser.parse_args()

    app = QApplication(sys.argv)
    
    # Set environment variable for the instance if provided via CLI
    if args.type:
        os.environ["GRINDER_LADDER_TYPE"] = args.type.lower()
    
    win = LadderWindow()
    
    # Apply CLI arguments
    if args.symbol:
        win.current_symbol = args.symbol
        win.btn_ticker.setText(args.symbol)
    
    if args.mode == "embedded":
        win.is_embedded = True

    # Start data workers with the correct symbol
    win.connect_symbol(win.current_symbol)
    if args.compression:
        win.compression = args.compression
        win.comp_box.setValue(args.compression)
    if args.exchange:
        # We'll switch exchange after the window is shown to ensure all workers are ready
        QTimer.singleShot(100, lambda: win.switch_exchange(args.exchange))
    
    if args.link_group and args.link_group != '---':
        # Apply link group to the UI button without emitting changed signal endlessly
        win.link_group = args.link_group
        win.title_bar.btn_link.set_group(args.link_group)
    
    if args.mode == "embedded":
        # In embedded mode, we might want to hide some elements or change behavior
        win.setWindowFlags(Qt.FramelessWindowHint | Qt.SubWindow)
        # We start minimized or hidden to avoid the 'pop-up' effect before embedding
        win.showMinimized()
    else:
        win.show()

    sys.exit(app.exec_())


