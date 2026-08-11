from PyQt5.QtCore import QObject, pyqtSignal, QTimer
import json
import os
import threading
import queue
import time
from config.settings_manager import load_settings, save_settings
from core.workers import (
    PrivateWSWorker, 
    BinancePrivateWSWorker, 
    OKXPrivateWSWorker, 
    BybitPrivateWSWorker, 
    GatePrivateWSWorker, 
    BitgetPrivateWSWorker,
    MexcSpotPrivateWSWorker,
    BinanceSpotPrivateWSWorker,
    OKXSpotPrivateWSWorker,
    BybitSpotPrivateWSWorker,
    GateSpotPrivateWSWorker,
    BitgetSpotPrivateWSWorker
)
try:
    from charts.chart_streams import (
        DirectMexcStream, DirectMexcSpotStream,
        DirectBinanceStream, DirectBinanceSpotStream, DirectBybitStream, DirectBybitSpotStream,
        DirectOkxStream, DirectOkxSpotStream, DirectBitgetStream,
        DirectBitgetSpotStream, DirectGateStream,
        DirectGateSpotStream, DirectBingxStream,
        DirectBingxSpotStream, DirectAsterStream, DirectAsterSpotStream,
        DirectKucoinStream, DirectKucoinSpotStream
    )
    _STREAMS_AVAILABLE = True
except ImportError as e:
    _STREAMS_AVAILABLE = False


class PublicMarketStream:
    """
    Holds one shared public WebSocket stream per exchange.
    Subscribers (processes) register by token; incoming price data
    is forwarded to their stdin as a newline-delimited JSON PriceSnapshot.
    """
    # Maps exchange key -> Direct*Stream class
    _STREAM_CLASS = {}

    def __init__(self):
        if _STREAMS_AVAILABLE:
            self._STREAM_CLASS = {
                'MEXC':         DirectMexcStream,
                'MEXC_SPOT':    DirectMexcSpotStream,
                'BINANCE':      DirectBinanceStream,
                'BINANCE_SPOT': DirectBinanceSpotStream,
                'BYBIT':        DirectBybitStream,
                'BYBIT_SPOT':   DirectBybitSpotStream,
                'OKX':          DirectOkxStream,
                'OKX_SPOT':     DirectOkxSpotStream,
                'BITGET':       DirectBitgetStream,
                'BITGET_SPOT':  DirectBitgetSpotStream,
                'GATE':         DirectGateStream,
                'GATE_SPOT':    DirectGateSpotStream,
                'BINGX':        DirectBingxStream,
                'BINGX_SPOT':   DirectBingxSpotStream,
                'ASTER':        DirectAsterStream,
                'ASTER_SPOT':   DirectAsterSpotStream,
                'KUCOIN':       DirectKucoinStream,
                'KUCOIN_SPOT':  DirectKucoinSpotStream,
            }
        # exchange -> {token -> stream_instance}
        self._streams = {}        # exchange -> token -> Direct*Stream
        # token -> list of subscriber processes
        self._subscribers = {}    # token -> [process, ...]
        self._lock = threading.Lock()

    def subscribe(self, exchange: str, token: str, process, proxy_url: str = "", proxy_mode: str = "Private Only"):
        """
        Subscribe `process` (subprocess.Popen) to market data for `token`
        from `exchange`. Starts the WebSocket stream if not already running.
        exchange: e.g. 'BINANCE', 'BYBIT', etc.
        token: base token name, e.g. 'BTC'
        process: subprocess.Popen with stdin pipe
        proxy_url: Optional proxy string
        proxy_mode: Proxy routing mode ("Disabled", "Private Only", "All Connections")
        """
        if not _STREAMS_AVAILABLE:
            return
        exchange = exchange.upper()
        token = token.upper()
        stream_cls = self._STREAM_CLASS.get(exchange)
        if not stream_cls:
            return

        with self._lock:
            # Register subscriber
            if token not in self._subscribers:
                self._subscribers[token] = []
            if process not in self._subscribers[token]:
                self._subscribers[token].append(process)

            # Start stream for this exchange+token if not running
            if exchange not in self._streams:
                self._streams[exchange] = {}
            if token not in self._streams[exchange]:
                # symbol format varies by exchange
                symbol = self._make_symbol(exchange, token)
                q = queue.Queue(maxsize=5000)
                stream = stream_cls(token_name=token, symbol=symbol, queue=q, proxy_url=proxy_url, proxy_mode=proxy_mode)
                stream.start()
                self._streams[exchange][token] = stream
                # Start broadcaster thread for this exchange+token
                t = threading.Thread(
                    target=self._broadcast_loop,
                    args=(exchange, token, q),
                    name=f"mkt-broadcast-{exchange}-{token}",
                    daemon=True
                )
                t.start()

    def unsubscribe(self, exchange: str, token: str, process):
        """Remove a subscriber. If no subscribers left for this token+exchange, stop the WS."""
        exchange = exchange.upper()
        token = token.upper()
        with self._lock:
            subs = self._subscribers.get(token, [])
            if process in subs:
                subs.remove(process)
            # If no more subscribers for this token on this exchange, stop stream
            if not subs and exchange in self._streams and token in self._streams[exchange]:
                stream = self._streams[exchange].pop(token)
                try:
                    stream.stop()
                except Exception:
                    pass
                print(f"[MarketStream] Stopped {exchange} public WS for {token} (no subscribers)")

    def unsubscribe_all(self, process):
        """Remove a process from ALL subscriptions (call on chart close)."""
        with self._lock:
            for token, subs in list(self._subscribers.items()):
                if process in subs:
                    subs.remove(process)

    def stop_all(self):
        """Stop all running market streams."""
        with self._lock:
            for ex_streams in self._streams.values():
                for stream in ex_streams.values():
                    try:
                        stream.stop()
                    except Exception:
                        pass
            self._streams.clear()
            self._subscribers.clear()

    def _make_symbol(self, exchange: str, token: str) -> str:
        """Convert base token name to exchange-specific symbol format.
        
        Note: Most Direct*Stream classes append their own suffix in _run().
        Only pass a fully-formed symbol for streams that use self.symbol directly.
        """
        t = token.upper()
        if exchange == 'MEXC':          return f"{t}_USDT"  # DirectMexcStream uses self.symbol as-is: sub.ticker BTC_USDT
        if exchange == 'MEXC_SPOT':     return f"{t}USDT"   # DirectMexcSpotStream uses self.symbol as-is: BTCUSDT
        if exchange == 'BINANCE':       return t.lower()     # DirectBinanceStream appends 'usdt' in _run: 'btcusdt@ticker'
        if exchange == 'BINANCE_SPOT':  return t.lower()     # DirectBinanceSpotStream appends 'usdt' in _run: 'btcusdt@trade'
        # Bybit, OKX, Bitget, Gate, BingX all append their own suffix in _run(), pass bare token
        return t

    def _broadcast_loop(self, exchange: str, token: str, q: queue.Queue):
        """Read PriceSnapshot objects from queue, serialize to JSON, send to stdin of subscribers."""
        while True:
            try:
                snapshot = q.get(timeout=1.0)
            except queue.Empty:
                # Check if stream still exists
                with self._lock:
                    if exchange not in self._streams or token not in self._streams.get(exchange, {}):
                        break
                continue
            except Exception:
                break

            try:
                # Build JSON line compatible with StdInJsonStream / PriceSnapshot format
                line = json.dumps({
                    "token": token,
                    "timestamp": snapshot.timestamp,
                    "prices": snapshot.prices
                }) + "\n"

                with self._lock:
                    subscribers = list(self._subscribers.get(token, []))

                dead = []
                for proc in subscribers:
                    try:
                        if proc and proc.poll() is None and proc.stdin:
                            proc.stdin.write(line)
                            proc.stdin.flush()
                        elif proc and proc.poll() is not None:
                            dead.append(proc)
                    except Exception:
                        dead.append(proc)

                # Clean up dead processes
                if dead:
                    with self._lock:
                        subs = self._subscribers.get(token, [])
                        for d in dead:
                            if d in subs:
                                subs.remove(d)
            except Exception as e:
                pass

class ConnectionManager(QObject):
    """
    Centralized manager for private WebSocket connections.
    One connection per exchange for the entire application.
    Data is broadcasted via signals.
    """
    # Signals for UI and IPC
    # exchange_name, data_dict
    balance_updated = pyqtSignal(str, float)
    orders_updated = pyqtSignal(str, list)
    position_updated = pyqtSignal(str, dict)
    status_changed = pyqtSignal(str, bool) # exchange, is_connected
    global_counts_updated = pyqtSignal(int, int, int, str) # L, S, P, Tooltip

    def __init__(self, parent=None):
        super().__init__(parent)
        self.workers = {}
        self.view_only_connected = set()  # Exchanges connected in View Only mode (no API keys)
        self.api_keys = {}
        
        # Cache for the last known state (Snapshot)
        self.last_balances = {}  # exchange -> float
        self.last_orders = {}    # exchange -> list
        self.last_positions = {} # exchange -> dict
        
        # Extended tracking for Л0 С0 П0
        self.exchange_counts = {} # exchange -> {'L': 0, 'S': 0, 'P': 0}
        self.active_positions_map = {} # exchange -> {symbol -> size}
        self.active_orders_map = {}    # exchange -> {symbol -> {'L': count, 'S': count}}
        
        # Public market data streams (shared, one per exchange)
        self.market = PublicMarketStream()
        
        self.load_keys()
        
        # Load auto-connect settings from config/settings.py
        self.settings = load_settings()
        self.auto_connect_config = self.settings.get('AUTO_CONNECT_EXCHANGES', {})
        self.view_only_config = self.settings.get('VIEW_ONLY_EXCHANGES', {})

    def _get_keys_path(self):
        """Get the absolute path to keys.json."""
        try:
            from config.settings import KEYS_FILE
            if os.path.exists(KEYS_FILE):
                return KEYS_FILE
        except Exception:
            pass
        # Fallback to legacy root location
        import sys
        root_dir = os.path.dirname(os.path.abspath(sys.argv[0]))
        keys_path = os.path.join(root_dir, 'keys.json')
        if not os.path.exists(keys_path):
            root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            keys_path = os.path.join(root_dir, 'keys.json')
        return keys_path

    def load_keys(self):
        """Load API keys from keys.json."""
        try:
            keys_path = self._get_keys_path()
            if os.path.exists(keys_path):
                with open(keys_path, 'r', encoding='utf-8') as f:
                    self.api_keys = json.load(f)
                    # print(f"[ConnectionManager] Keys loaded from {keys_path}")
            else:
                print(f"[ConnectionManager] Warning: keys.json not found at {keys_path}")
        except Exception as e:
            print(f"[ConnectionManager] Error loading keys: {e}")

    def save_keys(self):
        """Save API keys to keys.json."""
        try:
            keys_path = self._get_keys_path()
            with open(keys_path, 'w', encoding='utf-8') as f:
                json.dump(self.api_keys, f, indent=4)
            # print(f"[ConnectionManager] Keys saved to {keys_path}")
            return True
        except Exception as e:
            print(f"[ConnectionManager] Error saving keys: {e}")
            return False

    def get_key_value(self, exchange, is_futures, key_type):
        """Helper to get a specific key for an exchange."""
        json_key = self._get_json_key_name(exchange, is_futures, key_type)
        return self.api_keys.get(json_key, "")

    def set_key_value(self, exchange, is_futures, key_type, value):
        """Update a specific key and save."""
        json_key = self._get_json_key_name(exchange, is_futures, key_type)
        self.api_keys[json_key] = value
        self.save_keys()

    def get_auto_connect(self, exchange):
        """Get auto-connect preference for an exchange."""
        return self.auto_connect_config.get(exchange.upper(), False)

    def set_auto_connect(self, exchange, value):
        """Set auto-connect preference and save to settings.py."""
        exchange = exchange.upper()
        self.auto_connect_config[exchange] = value
        
        # Update global settings dict and save
        self.settings['AUTO_CONNECT_EXCHANGES'] = self.auto_connect_config
        if save_settings(self.settings):
            # print(f"[ConnectionManager] Auto-connect for {exchange} set to {value} and saved.")
            pass
        else:
            print(f"[ConnectionManager] Error: Failed to save auto-connect settings for {exchange}.")

    def get_view_only(self, exchange):
        """Get view-only preference for an exchange."""
        return self.view_only_config.get(exchange.upper(), False)

    def set_view_only(self, exchange, value):
        """Set view-only preference and save to settings.py."""
        exchange = exchange.upper()
        self.view_only_config[exchange] = value
        self.settings['VIEW_ONLY_EXCHANGES'] = self.view_only_config
        if save_settings(self.settings):
            pass
        else:
            print(f"[ConnectionManager] Error: Failed to save view-only settings for {exchange}.")

    def is_view_only(self, exchange):
        """Check if an exchange is configured for View Only mode."""
        return self.view_only_config.get(exchange.upper(), False)

    def auto_connect_all(self):
        """Connect all exchanges that have auto_connect enabled."""
        # print("[ConnectionManager] Checking auto-connect preferences...")
        for exchange, should_connect in self.auto_connect_config.items():
            if should_connect:
                # print(f"[ConnectionManager] Auto-connecting to {exchange}...")
                self.start_exchange(exchange)

    def _get_json_key_name(self, exchange, is_futures, key_type):
        """Internal helper to map exchange/type to JSON key name."""
        ex = exchange.lower()
        prefix = "futures" if is_futures else "spot"
        
        # Special case for U_ID (usually global but can be per-exchange)
        if key_type == "uid":
            return "u_id"

        # Explicit handling for proxy settings to avoid '_key' suffix
        if key_type in ("proxy_url", "proxy_mode"):
            if ex == "mexc":
                return f"{prefix}_{key_type}"
            return f"{prefix}_{ex}_{key_type}"

        if ex == "mexc":
            if key_type == "passphrase": return "futures_passphrase"
            return f"{prefix}_{key_type}_key"
            
        if key_type == "passphrase":
            return f"{prefix}_{ex}_passphrase"
        return f"{prefix}_{ex}_{key_type}_key"

    def start_exchange(self, exchange):
        exchange = exchange.upper()
        
        # --- View Only mode: connect without API keys (public market data only) ---
        if self.is_view_only(exchange):
            if exchange in self.view_only_connected:
                return  # Already connected
            self.view_only_connected.add(exchange)
            print(f"[ConnectionManager] {exchange} connected (View Only, no API keys required)")
            QTimer.singleShot(0, lambda: self.status_changed.emit(exchange, True))
            return
        
        # Reload keys from disk every time to pick up latest proxy/api changes
        self.load_keys()
        
        if exchange in self.workers:
            # If a stop is in progress (async), wait briefly for it to clear
            deadline = time.time() + 5.0
            while exchange in self.workers and time.time() < deadline:
                time.sleep(0.05)
            if exchange in self.workers:
                # Still there after 5s — truly already running, skip
                return

        # print(f"[ConnectionManager] Starting {exchange}...")
        worker = None
        
        # We use a default symbol (e.g. BTC_USDT) for the private WS initialization
        default_symbol = "BTC_USDT"

        try:
            if exchange == "MEXC":
                key = self.api_keys.get('futures_api_key') or self.api_keys.get('api_key', '')
                secret = self.api_keys.get('futures_secret_key') or self.api_keys.get('secret_key', '')
                if key and secret: worker = PrivateWSWorker(key, secret, default_symbol)
            
            elif exchange == "MEXC_SPOT":
                key = self.api_keys.get('spot_api_key') or self.api_keys.get('api_key', '')
                secret = self.api_keys.get('spot_secret_key') or self.api_keys.get('secret_key', '')
                if key and secret: worker = MexcSpotPrivateWSWorker(key, secret, default_symbol)
            
            elif exchange == "BINANCE":
                key = self.api_keys.get('futures_binance_api_key') or self.api_keys.get('binance_api_key', '')
                secret = self.api_keys.get('futures_binance_secret_key') or self.api_keys.get('binance_secret_key', '')
                if key and secret: worker = BinancePrivateWSWorker(key, secret, default_symbol)

            elif exchange == "BINANCE_SPOT":
                print(f"[ConnectionManager] Starting BINANCE_SPOT...")
                key = self.api_keys.get('spot_binance_api_key') or self.api_keys.get('binance_api_key', '')
                secret = self.api_keys.get('spot_binance_secret_key') or self.api_keys.get('binance_secret_key', '')
                print(f"[ConnectionManager] API Key present: {bool(key)}")
                if key and secret: worker = BinanceSpotPrivateWSWorker(key, secret, default_symbol)
                    
            elif exchange == "OKX":
                key = self.api_keys.get('futures_okx_api_key') or self.api_keys.get('okx_api_key', '')
                secret = self.api_keys.get('futures_okx_secret_key') or self.api_keys.get('okx_secret_key', '')
                passphrase = self.api_keys.get('futures_okx_passphrase') or self.api_keys.get('okx_passphrase', '')
                if key and secret: worker = OKXPrivateWSWorker(key, secret, passphrase, default_symbol)
            
            elif exchange == "OKX_SPOT":
                key = self.api_keys.get('spot_okx_api_key') or self.api_keys.get('okx_api_key', '')
                secret = self.api_keys.get('spot_okx_secret_key') or self.api_keys.get('okx_secret_key', '')
                passphrase = self.api_keys.get('spot_okx_passphrase') or self.api_keys.get('okx_passphrase', '')
                if key and secret: worker = OKXSpotPrivateWSWorker(key, secret, passphrase, default_symbol)
                    
            elif exchange == "BYBIT":
                key = self.api_keys.get('futures_bybit_api_key') or self.api_keys.get('bybit_api_key', '')
                secret = self.api_keys.get('futures_bybit_secret_key') or self.api_keys.get('bybit_secret_key', '')
                if key and secret: worker = BybitPrivateWSWorker(key, secret, default_symbol)

            elif exchange == "BYBIT_SPOT":
                key = self.api_keys.get('spot_bybit_api_key') or self.api_keys.get('bybit_api_key', '')
                secret = self.api_keys.get('spot_bybit_secret_key') or self.api_keys.get('bybit_secret_key', '')
                if key and secret: worker = BybitSpotPrivateWSWorker(key, secret, default_symbol)
                    
            elif exchange == "GATE":
                key = self.api_keys.get('futures_gate_api_key') or self.api_keys.get('gate_api_key', '')
                secret = self.api_keys.get('futures_gate_secret_key') or self.api_keys.get('gate_secret_key', '')
                if key and secret: worker = GatePrivateWSWorker(key, secret, default_symbol)
            
            elif exchange == "GATE_SPOT":
                key = self.api_keys.get('spot_gate_api_key') or self.api_keys.get('gate_api_key', '')
                secret = self.api_keys.get('spot_gate_secret_key') or self.api_keys.get('gate_secret_key', '')
                if key and secret: worker = GateSpotPrivateWSWorker(key, secret, default_symbol)
                    
            elif exchange == "BITGET":
                key = self.api_keys.get('futures_bitget_api_key') or self.api_keys.get('bitget_api_key', '')
                secret = self.api_keys.get('futures_bitget_secret_key') or self.api_keys.get('bitget_secret_key', '')
                passphrase = self.api_keys.get('futures_bitget_passphrase') or self.api_keys.get('bitget_passphrase', '')
                if key and secret: worker = BitgetPrivateWSWorker(key, secret, passphrase, default_symbol)

            elif exchange == "BITGET_SPOT":
                key = self.api_keys.get('spot_bitget_api_key') or self.api_keys.get('bitget_api_key', '')
                secret = self.api_keys.get('spot_bitget_secret_key') or self.api_keys.get('bitget_secret_key', '')
                passphrase = self.api_keys.get('spot_bitget_passphrase') or self.api_keys.get('bitget_passphrase', '')
                if key and secret: worker = BitgetSpotPrivateWSWorker(key, secret, passphrase, default_symbol)

            if worker:
                proxy_url = self.get_key_value(exchange, "SPOT" not in exchange, "proxy_url")
                proxy_mode = self.get_key_value(exchange, "SPOT" not in exchange, "proxy_mode")
                worker.proxy_url = proxy_url
                worker.proxy_mode = proxy_mode
                
                self._connect_worker(exchange, worker)
                worker.start()
                self.workers[exchange] = worker
                # print(f"[ConnectionManager] {exchange} worker started. Waiting for initial data...")
            else:
                print(f"[ConnectionManager] Could not start {exchange}: Missing API keys.")
                QTimer.singleShot(0, lambda: self.status_changed.emit(exchange, False))
        except Exception as e:
            print(f"[ConnectionManager] Error starting {exchange}: {e}")
            QTimer.singleShot(0, lambda: self.status_changed.emit(exchange, False))

    def stop_exchange(self, exchange):
        exchange = exchange.upper()

        # --- View Only exchanges ---
        if exchange in self.view_only_connected:
            self.view_only_connected.discard(exchange)
            # Stop public market streams for this exchange
            with self.market._lock:
                if exchange in self.market._streams:
                    for stream in self.market._streams[exchange].values():
                        try:
                            stream.stop()
                        except Exception:
                            pass
                    del self.market._streams[exchange]
                    print(f"[MarketStream] Stopped all public streams for {exchange}")
            self.status_changed.emit(exchange, False)
            return

        def _do_stop():
            if exchange in self.workers:
                # print(f"[ConnectionManager] Stopping {exchange}...")
                worker = self.workers.pop(exchange)
                worker.stop()
                # Also stop public market streams for this exchange (feeds charts)
                with self.market._lock:
                    if exchange in self.market._streams:
                        for stream in self.market._streams[exchange].values():
                            try:
                                stream.stop()
                            except Exception:
                                pass
                        del self.market._streams[exchange]
                        print(f"[MarketStream] Stopped all public streams for {exchange}")
            # Always emit so UI returns from "Disconnecting..." even if nothing was running
            self.status_changed.emit(exchange, False)

        import threading
        threading.Thread(target=_do_stop, daemon=True, name=f"stop-{exchange}").start()

    def set_symbol(self, exchange, symbol):
        exchange = exchange.upper()
        if exchange in self.workers:
            worker = self.workers[exchange]
            if hasattr(worker, 'set_symbol'):
                worker.set_symbol(symbol)
        
        # Also trigger position re-fetch for MEXC
        if exchange == "MEXC" and exchange in self.workers:
            worker = self.workers[exchange]
            if hasattr(worker, '_fetch_snapshot'):
                import threading
                threading.Thread(target=worker._fetch_snapshot, daemon=True).start()



    def _connect_worker(self, exchange, worker):
        # Track if we already signaled 'connected' for this exchange
        worker._status_reported = False

        def report_connected():
            if not worker._status_reported:
                worker._status_reported = True
                self.status_changed.emit(exchange, True)

        def check_timeout():
            """If no data arrived in 30s, assume connection failed and clean up."""
            if not worker._status_reported:
                print(f"[ConnectionManager] {exchange} connection timeout — no data received. Cleaning up.")
                # Only remove if this is still the same (stuck) worker
                if self.workers.get(exchange) is worker:
                    self.workers.pop(exchange)
                    try:
                        worker.stop()
                    except Exception:
                        pass
                self.status_changed.emit(exchange, False)

        # Connect standard signals and update cache
        worker.balance_updated.connect(lambda val: (
            self.last_balances.__setitem__(exchange, val),
            self.balance_updated.emit(exchange, val), 
            report_connected()
        ))
        worker.orders_updated.connect(lambda data: (
            self.last_orders.__setitem__(exchange, data),
            self.orders_updated.emit(exchange, data), 
            self._update_order_counts(exchange, data),
            report_connected()
        ))
        worker.position_updated.connect(lambda data: (
            self.last_positions.__setitem__(exchange, data),
            self.position_updated.emit(exchange, data), 
            self._update_position_counts(exchange, data),
            report_connected()
        ))

        # Auto-recover if no data arrives within 30 seconds
        QTimer.singleShot(30000, check_timeout)


    def _update_order_counts(self, exchange, orders):
        """Update L and S counts for an exchange per symbol."""
        sym_map = {}
        for o in orders:
            # Normalize symbol handling
            sym = o.get('symbol', 'Unknown')
            if sym not in sym_map:
                sym_map[sym] = {'L': 0, 'S': 0}
            
            # Distinguish by 'type' or 'price'. Most stops have 'triggerPrice' or similar.
            if o.get('type') == 'stop' or 'triggerPrice' in o or 'stopPrice' in o:
                sym_map[sym]['S'] += 1
            else:
                sym_map[sym]['L'] += 1
        
        self.active_orders_map[exchange] = sym_map
        self._recalculate_global_counts()

    def _update_position_counts(self, exchange, pos_data):
        """Update P count for an exchange based on active symbols."""
        if exchange not in self.active_positions_map:
            self.active_positions_map[exchange] = {}
        
        symbol = pos_data.get('symbol')
        # MEXC uses holdVol, others use size
        size = float(pos_data.get('size', pos_data.get('holdVol', pos_data.get('vol', 0))))
        
        if symbol:
            if size == 0:
                if symbol in self.active_positions_map[exchange]:
                    del self.active_positions_map[exchange][symbol]
            else:
                self.active_positions_map[exchange][symbol] = size
        
        # P count is the number of symbols with non-zero size
        p_count = len(self.active_positions_map[exchange])
        
        if exchange not in self.exchange_counts:
            self.exchange_counts[exchange] = {'L': 0, 'S': 0, 'P': 0}
        
        self.exchange_counts[exchange]['P'] = p_count
        self._recalculate_global_counts()

    def _recalculate_global_counts(self):
        """Sum up all exchange counts and emit global signal with detailed symbol breakdown."""
        total_l = 0
        total_s = 0
        total_p = 0
        
        self.exchange_counts = {} # Refresh global exchange aggregation
        exchange_summaries = []
        
        # All exchanges we have ever seen activity or workers from
        all_exchanges = sorted(set(self.workers.keys()) | set(self.active_orders_map.keys()) | set(self.active_positions_map.keys()))
        
        for exchange in all_exchanges:
            orders_sym = self.active_orders_map.get(exchange, {})
            pos_sym = self.active_positions_map.get(exchange, {})
            
            all_symbols = sorted(set(orders_sym.keys()) | set(pos_sym.keys()))
            if not all_symbols:
                continue
                
            ex_l = 0
            ex_s = 0
            ex_p = 0
            sym_lines = []
            
            for sym in all_symbols:
                o_data = orders_sym.get(sym, {})
                s_l = o_data.get('L', 0)
                s_s = o_data.get('S', 0)
                s_p = 1 if sym in pos_sym else 0
                
                ex_l += s_l
                ex_s += s_s
                ex_p += s_p
                
                parts = []
                if s_l > 0: parts.append(f"Л{s_l}")
                if s_s > 0: parts.append(f"С{s_s}")
                if s_p > 0: parts.append(f"П{s_p}")
                
                if parts:
                    sym_lines.append(f"  • {sym}: {' '.join(parts)}")
            
            total_l += ex_l
            total_s += ex_s
            total_p += ex_p
            self.exchange_counts[exchange] = {'L': ex_l, 'S': ex_s, 'P': ex_p}
            
            summary = f"{exchange}:"
            if sym_lines:
                summary += "\n" + "\n".join(sym_lines)
            exchange_summaries.append(summary)

        tooltip = "\n\n".join(exchange_summaries) if exchange_summaries else "Нет активных ордеров/позиций"
        self.global_counts_updated.emit(total_l, total_s, total_p, tooltip)

    def is_connected(self, exchange):
        ex = exchange.upper()
        return ex in self.workers or ex in self.view_only_connected

    def stop_all(self):
        for ex in list(self.workers.keys()):
            self.stop_exchange(ex)
        for ex in list(self.view_only_connected):
            self.stop_exchange(ex)
        self.market.stop_all()

    def set_symbol(self, exchange, symbol):
        exchange = exchange.upper()
        if exchange in self.workers:
            if hasattr(self.workers[exchange], 'set_symbol'):
                self.workers[exchange].set_symbol(symbol)

    # ------------------------------------------------------------------
    # Public market data subscription API
    # ------------------------------------------------------------------
    def subscribe_market(self, exchange: str, token: str, process):
        """
        Subscribe a subprocess (chart / ladder process) to public market data
        for a specific token from a specific exchange.

        Only starts a stream if the exchange has an active connection
        (private WS worker or view-only connected).

        exchange: 'BINANCE', 'BYBIT', 'OKX', 'MEXC', 'GATE', 'BITGET', 'BINGX', 'ASTER', etc.
        token: base token name, e.g. 'BTC' (without USDT)
        process: subprocess.Popen instance with stdin pipe
        """
        ex = exchange.upper()
        # Only proceed if user has this exchange connected (private WS or view-only)
        if ex not in self.workers and ex not in self.view_only_connected:
            return
            
        proxy_url = self.get_key_value(exchange, "SPOT" not in exchange, "proxy_url")
        proxy_mode = self.get_key_value(exchange, "SPOT" not in exchange, "proxy_mode")
        
        self.market.subscribe(ex, token, process, proxy_url=proxy_url, proxy_mode=proxy_mode)


    def unsubscribe_market(self, exchange: str, token: str, process):
        """Unsubscribe a process from market data for a token."""
        self.market.unsubscribe(exchange, token, process)

    def unsubscribe_market_all(self, process):
        """Unsubscribe a process from ALL market streams (call on widget close)."""
        self.market.unsubscribe_all(process)
