import re
import time
from PyQt5.QtCore import QObject, pyqtSignal, QTimer, QThread
import queue
import multiprocessing
from multiprocessing import shared_memory
import numpy as np
import math
import struct

def format_value(val, display_mode="USD"):
    """Formats volume/USD values with K/M suffixes."""
    prefix = "$" if display_mode == "USD" else ""
    if abs(val) >= 1_000_000: return f"{prefix}{val/1_000_000:.1f}M"
    if abs(val) >= 1_000: return f"{prefix}{val/1_000:.1f}K"
    if abs(val) >= 0.01: return f"{prefix}{val:.2f}"
    if abs(val) > 0: return f"{prefix}{val:.4f}"
    return ""

def format_price(price, tick_size=0.1):
    """Formats price based on the current tick size precision and applies small-number compression."""
    if price <= 0: return "0.00"
    
    # 1. Determine precision from tick_size
    prec = 2
    if tick_size > 0:
        s_tick = f"{tick_size:.12f}".rstrip('0')
        if '.' in s_tick:
            prec = len(s_tick.split('.')[1])
        else:
            prec = 0
    
    # 2. Format with fixed precision
    s_val = f"{price:.{prec}f}"
    
    # 3. Apply (N) compression for small numbers (e.g., 0.00191 -> (2)191)
    if 0 < price < 1.0:
        match = re.search(r'^0\.(0+)([1-9].*)', s_val)
        if match:
            zeros_count = len(match.group(1))
            if zeros_count > 0:
                remain = match.group(2)
                return f"({zeros_count}){remain}"
                
    return s_val

def quantize(price, step): 
    """Rounds a price to the nearest tick size."""
    if not step or step <= 0: return price
    return round(round(price / step) * step, 8)

class UIHeartbeat(QObject):
    pulse = pyqtSignal()
    _instance = None
    
    @classmethod
    def get_instance(cls):
        if not cls._instance:
            cls._instance = UIHeartbeat()
        return cls._instance

    def __init__(self):
        super().__init__()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.pulse.emit)
        self.timer.start(8) # 120 FPS

def bucket_process_worker(in_q, out_q):
    """Worker process: reads binary data from SharedMemory for speed."""
    # Local imports
    from mexc_futures_ladder.ui.layers import get_buckets
    
    # Map for shared memory objects
    shm_objects = {}
    
    while True:
        try:
            req = in_q.get(timeout=1.0)
            if req == "STOP": break
            
            # Unpack: (id_key, tick, comp, center, shm_name, ask_count, bid_count)
            id_key, tick, comp, center, shm_name, ask_count, bid_count = req
            
            if shm_name not in shm_objects:
                try:
                    shm_objects[shm_name] = shared_memory.SharedMemory(name=shm_name)
                except: continue
                
            shm = shm_objects[shm_name]
            # Data format: [asks_price_vol...][bids_price_vol...]
            # Each level is 2 floats (16 bytes)
            data_arr = np.ndarray((ask_count + bid_count, 2), dtype=np.float64, buffer=shm.buf)
            
            # Reconstruct dictionaries for get_buckets
            asks = {data_arr[i, 0]: data_arr[i, 1] for i in range(ask_count)}
            bids = {data_arr[i + ask_count, 0]: data_arr[i + ask_count, 1] for i in range(bid_count)}
            
            res = { (id_key, tick, comp): {
                'asks': get_buckets(asks, tick, comp, center_price=center),
                'bids': get_buckets(bids, tick, comp, center_price=center)
            }}
            out_q.put(res)
                
        except queue.Empty: continue
        except Exception as e:
            print(f"[Worker Process] Error: {e}")

    for shm in shm_objects.values():
        shm.close()

class GlobalBucketManager(QThread):
    buckets_ready = pyqtSignal(dict)
    _instance = None

    @classmethod
    def get_instance(cls):
        if not cls._instance:
            cls._instance = GlobalBucketManager()
        return cls._instance

    def __init__(self, num_workers=3):
        super().__init__()
        self.in_q = multiprocessing.Queue()
        self.out_q = multiprocessing.Queue()
        self.workers = []
        self._running = True
        self.shm_pool = {} # win_id -> SharedMemory
        
        # Deduplication state
        self._last_req_times = {}
        self._last_data_versions = {}
        
        # Window registry for auto-polling
        self._registered_windows = []  # List of weak references to LadderWidget instances
        self._poll_timer = None
        
        for _ in range(num_workers):
            p = multiprocessing.Process(
                target=bucket_process_worker, args=(self.in_q, self.out_q), daemon=True
            )
            p.start()
            self.workers.append(p)
        self.start()
        
    def register_window(self, window):
        """Register a window for auto-polling."""
        import weakref
        self._registered_windows.append(weakref.ref(window))
        
        # Start polling timer if not already running
        if self._poll_timer is None:
            from PyQt5.QtCore import QTimer
            self._poll_timer = QTimer()
            self._poll_timer.timeout.connect(self._poll_all_windows)
            self._poll_timer.start(20)  # 50Hz global heartbeat
    
    def _poll_all_windows(self):
        """Centralized polling: check all windows and batch-process dirty symbols."""
        if not self._registered_windows: return
        
        # Clean up dead window references
        self._registered_windows = [ref for ref in self._registered_windows if ref() is not None]
        
        # Collect unique symbol/exchange combos that need processing
        pending_requests = {}  # (symbol, exchange) -> (tick, comp, book, center_price)
        
        for window_ref in self._registered_windows:
            window = window_ref()
            if window is None: continue
                
            # Check each exchange for dirty state
            for ex, dirty in window._buckets_dirty.items():
                if not dirty: continue
                    
                # Get the order book for this exchange
                book = None
                if ex == "mexc": book = window.order_book_mexc
                elif ex == "binance": book = window.order_book_binance
                elif ex == "okx": book = window.order_book_okx
                elif ex == "bybit": book = window.order_book_bybit
                elif ex == "gate": book = window.order_book_gate
                elif ex == "bitget": book = window.order_book_bitget
                
                if book:
                    # Key now includes tick and compression to separate different views of the same symbol
                    key = (window.current_symbol, ex, window.tick_size, window.compression)
                    if key not in pending_requests:
                        pending_requests[key] = (
                            window.tick_size,
                            window.compression,
                            book,
                            getattr(window, 'view_center_price', None)
                        )
        
        # Process all unique requests in one batch
        if pending_requests:
            for (symbol, exchange, tick, comp), (_, _, book, center_price) in pending_requests.items():
                symbol_key = f"{symbol}_{exchange}"
                self.request_update(symbol_key, tick, comp, book, center_price)
        
        # Clear dirty flags for all windows
        for window_ref in self._registered_windows:
            window = window_ref()
            if window:
                for ex in window._buckets_dirty:
                    window._buckets_dirty[ex] = False

    def run(self):
        """Bridges Multiprocessing Queue -> Qt Signals."""
        while self._running:
            try:
                results = self.out_q.get(timeout=0.1)
                # DEBUG
                # print(f"DEBUG: results keys: {list(results.keys())}")
                self.buckets_ready.emit(results)
            except queue.Empty: continue
            except Exception as e:
                print(f"[GlobalBucketManager] Bridge Error: {e}")

    def request_update(self, id_key, tick, comp, book, center_price=None):
        """Passes order book via Shared Memory to zero out pickling overhead.
        Implements intelligent deduplication to process identical books only once.
        
        Now uses symbol-based keys to enable broadcast distribution to multiple windows."""
        now = time.perf_counter()
        
        # 1. Symbol-Based Deduplication
        # Extract the symbol/exchange from id_key (format: "BTC_USDT_mexc")
        symbol_key = id_key if isinstance(id_key, str) else f"win_{id(id_key)}"
        
        step = tick * comp
        q_center = round(center_price / step) * step if center_price is not None else None
        
        # Use symbol as the dedup key, not window ID
        dedup_key = (symbol_key, tick, comp, q_center)
        last_t = self._last_req_times.get(dedup_key, 0)
        
        # If requested < 10ms ago, skip. The earlier result will satisfy all windows.
        if now - last_t < 0.010:
            return

        # 2. Change Detection
        asks = book.get('asks', {})
        bids = book.get('bids', {})
        ask_count = len(asks)
        bid_count = len(bids)
        
        version_hint = (ask_count, bid_count) 
        if self._last_data_versions.get(dedup_key) == version_hint and now - last_t < 0.050:
            return

        self._last_req_times[dedup_key] = now
        self._last_data_versions[dedup_key] = version_hint

        # 3. Optimized Shared Memory Sync 
        # Only copy levels that are likely to be visible (+/- 1500 levels from center)
        shm_name = f"grinder_book_{hash(symbol_key) & 0xFFFFFFFF}"
        
        if symbol_key not in self.shm_pool:
            size = 10000 * 16
            try:
                self.shm_pool[symbol_key] = shared_memory.SharedMemory(name=shm_name, create=True, size=size)
            except FileExistsError:
                self.shm_pool[symbol_key] = shared_memory.SharedMemory(name=shm_name)
        
        shm = self.shm_pool[symbol_key]
        
        # Filtering for speed: Only take levels near center
        # If center is unknown, take all up to limit
        if center_price:
            limit_range = step * 1500 # 1500 rows up/down
            filtered_asks = {p: v for p, v in asks.items() if p < center_price + limit_range}
            filtered_bids = {p: v for p, v in bids.items() if p > center_price - limit_range}
        else:
            filtered_asks = asks
            filtered_bids = bids

        ask_count = len(filtered_asks)
        bid_count = len(filtered_bids)
        safe_count = min(ask_count + bid_count, 10000)
        
        data_arr = np.ndarray((safe_count, 2), dtype=np.float64, buffer=shm.buf)
        
        # Optimized writes
        for i, (p, v) in enumerate(filtered_asks.items()):
            if i >= ask_count or i >= 5000: break
            data_arr[i, 0] = p; data_arr[i, 1] = v
        
        offset = min(ask_count, 5000)
        for i, (p, v) in enumerate(filtered_bids.items()):
            if i >= bid_count or (offset + i) >= safe_count: break
            data_arr[offset + i, 0] = p; data_arr[offset + i, 1] = v
        
        ask_count = offset # Correct actual count sent
        bid_count = min(bid_count, safe_count - offset)
                 
        # Use symbol_key as the id so all windows of the same symbol get the same result
        self.in_q.put((symbol_key, tick, comp, center_price, shm_name, ask_count, bid_count))

    def stop(self):
        self._running = False
        for _ in self.workers:
            self.in_q.put("STOP")
        for p in self.workers:
            p.join(timeout=1.0)
        for shm in self.shm_pool.values():
            shm.close()
            shm.unlink()
        self.wait()

def parse_proxy_url(proxy_url):
    """
    Parses a proxy URL string into components for websocket-client.
    Supports: http://host:port, http://user:pass@host:port, etc.
    Returns: (host, port, auth, proxy_type)
    """
    if not proxy_url:
        return None, None, None, None
    
    try:
        from urllib.parse import urlparse
        parsed = urlparse(proxy_url)
        
        proxy_host = parsed.hostname
        proxy_port = parsed.port
        proxy_auth = None
        
        if parsed.username and parsed.password:
            proxy_auth = (parsed.username, parsed.password)
        elif parsed.username:
            proxy_auth = (parsed.username, "")
            
        proxy_type = parsed.scheme if parsed.scheme in ["http", "https", "socks4", "socks5"] else "http"
        return proxy_host, proxy_port, proxy_auth, proxy_type
    except:
        return None, None, None, None
