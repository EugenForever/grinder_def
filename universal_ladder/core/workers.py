import orjson
class _OrjsonBypass:
    @staticmethod
    def loads(s): return orjson.loads(s)
    @staticmethod
    def dumps(obj, **kwargs): return orjson.dumps(obj).decode('utf-8')
json = _OrjsonBypass()
import time
import threading
import queue
import hashlib
import hmac
import requests
try:
    from curl_cffi import requests as curl_requests
except ImportError:
    curl_requests = None
import websocket
from datetime import datetime
from urllib.parse import urlencode
import base64
from utils.helpers import parse_proxy_url
import os, sys as _sys
from concurrent.futures import ThreadPoolExecutor
_ul_core_dir = os.path.dirname(os.path.abspath(__file__))
_ul_dir = os.path.dirname(_ul_core_dir)
_root_dir = os.path.dirname(_ul_dir)
_mexc_proto_dir = os.path.join(_root_dir, "mexc_proto")
for _p in [_root_dir, _ul_dir, _mexc_proto_dir]:
    if _p not in _sys.path:
        _sys.path.insert(0, _p)

try:
    from mexc_proto import PushDataV3ApiWrapper_pb2
    print("[MEXCWorker] mexc_proto loaded OK")
except ImportError as _e:
    print(f"[MEXCWorker] mexc_proto import FAILED: {_e} — MEXC Spot will not work!")
    PushDataV3ApiWrapper_pb2 = None
from PyQt5.QtCore import QObject, QThread, pyqtSignal

class DataSignals(QObject):
    depth_updated = pyqtSignal(dict)
    trade_received = pyqtSignal(dict)
    open_orders_updated = pyqtSignal(list)
    balance_updated = pyqtSignal(dict)
    # New signals for secondary exchange
    sec_depth_updated = pyqtSignal(dict)
    sec_trade_received = pyqtSignal(dict)
    
    # 100Hz Batch signals (Zero data loss, high performance)
    trades_batch_received = pyqtSignal(list)
    sec_trades_batch_received = pyqtSignal(list)

    avg_vol_updated = pyqtSignal(float)

class FastOrderWorker(QThread):
    order_done = pyqtSignal(str, int)
    
    def __init__(self, u_id, market_type="futures", api_method="metascalp"):
        super().__init__()
        self.u_id = u_id
        self.market_type = market_type.lower()
        self.api_method = api_method
        self.queue = queue.Queue()
        self.running = True
        self.trader = None
        self.executor = ThreadPoolExecutor(max_workers=10, thread_name_prefix="OrderWorker")
        print(f"[FastOrderWorker.__init__] api_method={api_method}, market_type={market_type}")

    def run(self):
        from universal_ladder.mexc_metascalp_trader import MetaScalpTrader
        from universal_ladder.mexc_futures_official_trader import MexcFuturesOfficialTrader
        from universal_ladder.binance_trader import BinanceTrader
        from universal_ladder.okx_trader import OKXTrader
        from universal_ladder.bybit_trader import BybitTrader
        from universal_ladder.gate_trader import GateTrader
        from universal_ladder.bitget_trader import BitgetTrader
        
        # Initialize traders with market_type
        api_method = getattr(self, 'api_method', 'metascalp')
        print(f"[FastOrderWorker] api_method={api_method}")
        if api_method == 'official':
            self.mexc_trader = MexcFuturesOfficialTrader()
            print(f"[FastOrderWorker] Using MexcFuturesOfficialTrader (no u_id)")
        else:
            self.mexc_trader = MetaScalpTrader(self.u_id, market_type=self.market_type)
            print(f"[FastOrderWorker] Using MetaScalpTrader (u_id required)")
        self.mexc_trader.warmup() 
        
        self.binance_trader = BinanceTrader(market_type=self.market_type)
        if hasattr(self.binance_trader, 'warmup'): self.binance_trader.warmup()
        
        self.okx_trader = OKXTrader(market_type=self.market_type)
        if hasattr(self.okx_trader, 'warmup'): self.okx_trader.warmup()
        
        self.bybit_trader = BybitTrader(market_type=self.market_type)
        if hasattr(self.bybit_trader, 'warmup'): self.bybit_trader.warmup()
        
        self.gate_trader = GateTrader(market_type=self.market_type)
        self.bitget_trader = BitgetTrader(market_type=self.market_type)
        
        while self.running:
            try:
                task = self.queue.get(timeout=0.1)
                if not task: continue
                
                # Submit task to executor for parallel processing
                self.executor.submit(self._execute_task, task)
                
            except queue.Empty:
                continue
            except Exception as e:
                print(f"[FastOrderWorker] Queue Error: {e}")

    def _execute_task(self, task):
        """Processes a single order task. Thread-safe for the same window settings."""
        try:
            t_type = task.get('type')
            exchange = task.get('exchange', 'MEXC').upper()
            
            # Select trader
            if exchange == 'BINANCE':
                trader = self.binance_trader
            elif exchange == 'OKX':
                trader = self.okx_trader
            elif exchange == 'BYBIT':
                trader = self.bybit_trader
            elif exchange == 'GATE':
                trader = self.gate_trader
            elif exchange == 'BITGET':
                trader = self.bitget_trader
            else:
                trader = self.mexc_trader
            
            # Apply proxies if parent window has them
            if hasattr(self, 'parent_win'):
                # For MEXC, keys are stored as proxy_url/proxy_mode (not mexc_proxy_url)
                if exchange == 'MEXC':
                    p_url = getattr(self.parent_win, 'proxy_url', '')
                    p_mode = getattr(self.parent_win, 'proxy_mode', 'Disabled')
                else:
                    p_url = getattr(self.parent_win, f"{exchange.lower()}_proxy_url", '')
                    p_mode = getattr(self.parent_win, f"{exchange.lower()}_proxy_mode", 'Disabled')
                if p_url and p_mode in ["Private Only", "All Connections"]:
                    px = {"http": p_url, "https": p_url}
                    if hasattr(trader, 'session'): trader.session.proxies.update(px)
                    trader.proxies = px 
                else:
                    if hasattr(trader, 'session'): trader.session.proxies = {}
                    trader.proxies = None

            # Update keys if needed
            if exchange == 'BINANCE' and hasattr(self, 'parent_win'):
                trader.api_key = self.parent_win.binance_api_key
                trader.secret_key = self.parent_win.binance_secret_key
            elif exchange == 'OKX' and hasattr(self, 'parent_win'):
                trader.api_key = self.parent_win.okx_api_key
                trader.secret_key = self.parent_win.okx_secret_key
                trader.passphrase = self.parent_win.okx_passphrase
            elif exchange == 'BYBIT' and hasattr(self, 'parent_win'):
                trader.api_key = self.parent_win.bybit_api_key
                trader.secret_key = self.parent_win.bybit_secret_key
            elif exchange == 'GATE' and hasattr(self, 'parent_win'):
                trader.api_key = self.parent_win.gate_api_key
                trader.secret_key = self.parent_win.gate_secret_key
            elif exchange == 'BITGET' and hasattr(self, 'parent_win'):
                trader.api_key = self.parent_win.bitget_api_key
                trader.secret_key = self.parent_win.bitget_secret_key
                trader.passphrase = self.parent_win.bitget_passphrase
            elif (exchange == 'MEXC' or not exchange) and hasattr(self, 'parent_win'):
                trader.api_key = self.parent_win.api_key
                trader.secret_key = self.parent_win.secret_key
                if hasattr(trader, 'u_id'):
                    trader.u_id = getattr(self.parent_win, 'u_id', self.u_id)

            if t_type == 'LIMIT':
                qty = task['vol']
                if exchange in ['BINANCE', 'BYBIT', 'BITGET'] and hasattr(self, 'parent_win'):
                    qty = qty * getattr(self.parent_win, 'contract_multiplier', 1.0)
                if exchange == 'GATE': qty = int(qty)
                res = trader.place_order(task['symbol'], task['price'], qty, task['side'])
            elif t_type == 'MARKET':
                qty = task['vol']
                if exchange in ['BINANCE', 'BYBIT', 'BITGET'] and hasattr(self, 'parent_win'):
                    qty = qty * getattr(self.parent_win, 'contract_multiplier', 1.0)
                if exchange == 'GATE': qty = int(qty)
                reduce_only = task.get('reduce_only', False)
                if hasattr(trader, 'place_market_order'):
                    if exchange == 'BYBIT':
                        res = trader.place_market_order(task['symbol'], qty, task['side'], reduce_only=reduce_only, position_idx=task.get('position_idx', 0))
                    else:
                        res = trader.place_market_order(task['symbol'], qty, task['side'], reduce_only=reduce_only)
                else:
                    res = {'success': False, 'error': f'Trader {exchange} has no place_market_order'}
            elif t_type in ['STOP_MARKET', 'TAKE_PROFIT_MARKET', 'STOP', 'TAKE_PROFIT']:
                qty = task['vol']
                if exchange in ['BINANCE', 'BYBIT', 'BITGET'] and hasattr(self, 'parent_win'):
                    qty = qty * getattr(self.parent_win, 'contract_multiplier', 1.0)
                if hasattr(trader, 'place_algo_order'):
                    position_id = task.get('position_id')
                    kwargs = {
                        'symbol': task['symbol'],
                        'trigger_price': task.get('trigger_p', task.get('p')),
                        'quantity': qty,
                        'side': task['side'],
                        'type': t_type,
                        'limit_price': task.get('limit_p'),
                        'reduce_only': task.get('reduce_only', True)
                    }
                    if position_id: kwargs['position_id'] = position_id
                    res = trader.place_algo_order(**kwargs)
                else: res = {'success': False, 'error': f'Trader {exchange} has no place_algo_order'}
            elif t_type == 'CLOSE_POSITION':
                if not hasattr(self, 'parent_win'):
                    res = {'success': False, 'error': 'No parent window for position info'}
                else:
                    pos = getattr(self.parent_win, 'current_position', None)
                    if not pos or pos.get('size', 0) == 0:
                        res = {'success': False, 'error': 'No open position to close'}
                    else:
                        qty = pos['size']
                        target_side = 3 if pos.get('side', 1) == 1 else 1 
                        if exchange == 'MEXC' and self.market_type == "futures":
                            res = trader.place_market_order(task['symbol'], qty, target_side, reduce_only=True, flash_close=True, position_id=pos.get('positionId'))
                        elif self.market_type == "futures":
                            if exchange == "BYBIT":
                                res = trader.place_market_order(task['symbol'], qty, target_side, reduce_only=True, position_idx=pos.get('positionIdx', 0))
                            else: res = trader.place_market_order(task['symbol'], qty, target_side, reduce_only=True)
                        else: res = trader.place_market_order(task['symbol'], qty, target_side)
            elif t_type == 'CANCEL_ALL':
                res = trader.cancel_all(task['symbol'])
                if hasattr(trader, 'cancel_all_stop_orders'):
                    try: trader.cancel_all_stop_orders(symbol=task['symbol'])
                    except Exception: pass
                if isinstance(res, list): res = {'success': True, 'data': res, 'profile': {'total_ms': 0}}
            elif t_type == 'WARMUP':
                if hasattr(trader, 'warmup'): trader.warmup()
                return
            else: return

            dt = res.get('profile', {}).get('total_ms', 0) if isinstance(res, dict) else 0
            self.order_done.emit(json.dumps(res), int(dt))
        except Exception as e:
            print(f"[FastOrderWorker] Task execution error: {e}")

    def stop(self):
        self.running = False
        self.executor.shutdown(wait=False)

class PrivateWSWorker(QObject):
    balance_updated = pyqtSignal(float)
    orders_updated = pyqtSignal(list)
    order_activated = pyqtSignal(str, float, int)
    order_removed = pyqtSignal(str)
    position_updated = pyqtSignal(dict)
    msg_signal = pyqtSignal(str)
    
    def __init__(self, api_key, secret_key, symbol, market_type="futures"):
        super().__init__()
        self.api_key = api_key
        self.secret_key = secret_key
        self.symbol = symbol
        self.market_type = market_type.lower()
        self.running = False
        self.ws = None
        self.orders_map = {}
        self.proxy_url = None
        self.proxy_mode = None
        
        if self.market_type == "futures":
            self.base_url = "https://contract.mexc.com"
            self.ws_url = "wss://contract.mexc.com/edge"
        else:
            self.base_url = "https://api.mexc.com"
            self.ws_url = "wss://wbs.mexc.com/ws"
            
    def log(self, text):
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        print(f"[{now}] [MEXC-PrivateWS-{self.market_type}] {text}")
        
    def start(self):
        self.running = True
        threading.Thread(target=self._run, daemon=True).start()
        threading.Thread(target=self._ping_loop, daemon=True, name="PrivateWS-Ping").start()

    def _ping_loop(self):
        while self.running:
            time.sleep(15) 
            if self.ws and getattr(self.ws, 'sock', None) and self.ws.sock.connected:
                try:
                    if self.market_type == "futures":
                        self.ws.send(json.dumps({"id": int(time.time()), "method": "ping"}))
                    else:
                        self.ws.send(json.dumps({"method": "PING"}))
                except Exception as e:
                    self.log(f"Ping send error: {e}")

    def _get_sign(self, req_time):
        sign_str = f"{self.api_key}{req_time}"
        return hmac.new(self.secret_key.encode(), sign_str.encode(), hashlib.sha256).hexdigest()

    def _fetch_snapshot(self):
        if not self.api_key or not self.secret_key: return
        self.log("Fetching snapshot via REST...")
        try:
            proxies = None
            if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                proxies = {"http": self.proxy_url, "https": self.proxy_url}

            if self.market_type == "futures":
                ts = int(time.time() * 1000)
                params = {"symbol": self.symbol}
                query_string = urlencode(sorted(params.items()))
                payload = f"{self.api_key}{ts}{query_string}"
                sign = hmac.new(self.secret_key.encode(), payload.encode(), hashlib.sha256).hexdigest()
                
                headers = {
                   "ApiKey": self.api_key, 
                   "Request-Time": str(ts), 
                   "Signature": sign,
                   "Content-Type": "application/json"
                }

                # Orders
                r = requests.get(f"{self.base_url}/api/v1/private/order/list/open_orders", params=params, headers=headers, timeout=5, proxies=proxies)
                if r.status_code == 200:
                    data = r.json()
                    if data.get("success"):
                        orders = data.get("data", [])
                        self.orders_map = {o['orderId']: o for o in orders}
                        self.orders_updated.emit(list(self.orders_map.values()))
                
                # Balance
                ts = int(time.time() * 1000)
                params_bal = {"currency": "USDT"}
                query_string = urlencode(sorted(params_bal.items()))
                payload = f"{self.api_key}{ts}{query_string}"
                sign = hmac.new(self.secret_key.encode(), payload.encode(), hashlib.sha256).hexdigest()
                headers["Request-Time"] = str(ts)
                headers["Signature"] = sign
                r = requests.get(f"{self.base_url}/api/v1/private/account/assets", params=params_bal, headers=headers, timeout=5, proxies=proxies)
                if r.status_code == 200:
                    data = r.json()
                    if data.get("success") and data.get("data"):
                        for asset in data["data"]:
                             if asset.get("currency") == "USDT":
                                 self.balance_updated.emit(float(asset.get("availableBalance", 0)))
                                 break
                # Position
                ts = int(time.time() * 1000)
                query_string = urlencode(sorted(params.items()))
                payload = f"{self.api_key}{ts}{query_string}"
                sign = hmac.new(self.secret_key.encode(), payload.encode(), hashlib.sha256).hexdigest()
                headers["Request-Time"] = str(ts)
                headers["Signature"] = sign
                r = requests.get(f"{self.base_url}/api/v1/private/position/open_positions", params=params, headers=headers, timeout=5, proxies=proxies)
                print(f"[MEXC-PrivateWS] Position snapshot: status={r.status_code}, body={r.text[:300]}")
                if r.status_code == 200:
                    data = r.json()
                    print(f"[MEXC-PrivateWS] Position data: success={data.get('success')}, data={data.get('data')}")
                    if data.get("success") and data.get("data"):
                        for p in data["data"]:
                            print(f"[MEXC-PrivateWS] Position symbol={p.get('symbol')}, self.symbol={self.symbol}, match={p.get('symbol') == self.symbol}")
                            if p.get('symbol') == self.symbol:
                                self.position_updated.emit(p)
                                print(f"[MEXC-PrivateWS] Position emitted: {p}")
                                break
            else:
                # SPOT SNAPSHOT
                ts = int(time.time() * 1000)
                # Spot uses params + signature in query
                params = {"timestamp": ts}
                query = urlencode(sorted(params.items()))
                signature = hmac.new(self.secret_key.encode(), query.encode(), hashlib.sha256).hexdigest()
                headers = {"X-MEXC-APIKEY": self.api_key}
                
                # Balance
                r = requests.get(f"{self.base_url}/api/v3/account", params=f"{query}&signature={signature}", headers=headers, timeout=5, proxies=proxies)
                if r.status_code == 200:
                    data = r.json()
                    for b in data.get('balances', []):
                        if b.get('asset') == 'USDT':
                            self.balance_updated.emit(float(b.get('free', 0)))
                            break
                
                # Open Orders
                params_ord = {"symbol": self.symbol, "timestamp": ts}
                query_ord = urlencode(sorted(params_ord.items()))
                signature_ord = hmac.new(self.secret_key.encode(), query_ord.encode(), hashlib.sha256).hexdigest()
                r = requests.get(f"{self.base_url}/api/v3/openOrders", params=f"{query_ord}&signature={signature_ord}", headers=headers, timeout=5, proxies=proxies)
                if r.status_code == 200:
                    orders = r.json()
                    self.orders_map = {o['orderId']: o for o in orders}
                    # Map to common format if needed (Spot uses 'side': 'BUY'/'SELL')
                    self.orders_updated.emit(list(self.orders_map.values()))

        except Exception as e:
            self.log(f"Snapshot error: {e}")

    def _run(self):
        self._fetch_snapshot()
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                    phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(
                    self.ws_url,
                    on_open=self.on_open,
                    on_message=self.on_message,
                    on_error=self.on_error,
                    on_close=self.on_close
                )
                self.ws.run_forever(
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e:
                self.log(f"WS Error: {e}")
            time.sleep(3)

    def on_open(self, ws):
        if self.market_type == "futures":
            req_time = int(time.time() * 1000)
            signature = self._get_sign(req_time)
            login_msg = {
                "method": "login",
                "param": {"apiKey": self.api_key, "reqTime": req_time, "signature": signature}
            }
            ws.send(json.dumps(login_msg))
        else:
            # SPOT AUTH v3
            ts = int(time.time() * 1000)
            sign_str = f"method=sub.personal&params[timestamp]={ts}"
            # Actually MEXC Spot v3 is different:
            # { "method": "SUBSCRIPTION", "params": ["spot@private.account.v3.api", "spot@private.orders.v3.api"] }
            # But you need to LISTEN first? No, spot requires listenKey usually?
            # Actually MEXC Spot v3 Private WS uses "listenKey"
            pass 

    def on_message(self, ws, message):
        if not self.running: return
        try:
            msg = json.loads(message)
            if self.market_type == "futures":
                channel = msg.get("channel", "")
                data = msg.get("data", {})
                
                if channel == "rs.login":
                    if data == "success":
                        ws.send(json.dumps({
                            "method": "personal.filter",
                            "param": {"filters": [{"filter": "position"}, {"filter": "order"}, {"filter": "asset"}]}
                        }))

                if channel == "push.personal.order":
                    if isinstance(data, dict):
                        oid = data.get('orderId')
                        state = data.get('state')
                        if state in [3, 4, 5]:
                             if oid in self.orders_map: 
                                 self.orders_map.pop(oid, None)
                                 self.order_removed.emit(str(oid))
                        elif state == 2:
                            self.orders_map[oid] = data
                            try:
                                px = float(data.get('price', 0))
                                sd = int(data.get('side', 0))
                                self.order_activated.emit(str(oid), px, sd)
                            except Exception as e:
                                print(f"[PrivateWS] order_activated emit error: {e}")
                        self.orders_updated.emit(list(self.orders_map.values()))

                if channel == "push.personal.asset":
                    if "currency" in data and data["currency"] == "USDT" and "availableBalance" in data:
                        self.balance_updated.emit(float(data["availableBalance"]))
                
                if "position" in channel:
                    self.position_updated.emit(data)
            else:
                # SPOT MESSAGE HANDLING
                c = msg.get('c')
                d = msg.get('d')
                if c == 'spot@private.account.v3.api':
                    # Balance update
                    pass 
                elif c == 'spot@private.orders.v3.api':
                    # Order update
                    pass
                    
        except Exception as e:
            self.log(f"Msg error: {e}")

    def on_error(self, ws, error): self.log(f"WS Error: {error}")
    def on_close(self, ws, code, msg): self.log(f"WS Closed: {code} {msg}")
    def stop(self):
        self.running = False
        if self.ws:
            import threading
            threading.Thread(target=self.ws.close, daemon=True).start()

class BinancePrivateWSWorker(QObject):
    balance_updated = pyqtSignal(float)
    orders_updated = pyqtSignal(list)
    order_removed = pyqtSignal()
    position_updated = pyqtSignal(dict)
    
    def __init__(self, api_key, secret_key, symbol, market_type="futures"):
        super().__init__()
        self.api_key = api_key
        self.secret_key = secret_key
        self.symbol = symbol.replace("_", "").upper()
        self.market_type = market_type.lower()
        self.running = False
        self.ws = None
        self.listen_key = None
        self.time_offset = 0
        self.orders_map = {}
        self.proxy_url = None
        self.proxy_mode = None
        
        if self.market_type == "futures":
            self.base_url = "https://fapi.binance.com"
            self.ws_base = "wss://fstream.binance.com/ws"
        else:
            self.base_url = "https://api.binance.com"
            self.ws_base = "wss://stream.binance.com:9443/ws"
        self.session = self._init_session()

    def _init_session(self):
        if curl_requests:
            try:
                s = curl_requests.Session(impersonate="chrome120", http_version=2, verify=False, trust_env=False)
                s.headers.update({"X-MBX-APIKEY": self.api_key or "", "Content-Type": "application/x-www-form-urlencoded"})
                return s
            except Exception as e:
                print(f"[BinancePrivateWS-{self.market_type}] Session init error: {e}")
        s = requests.Session()
        s.headers.update({"X-MBX-APIKEY": self.api_key or ""})
        return s
            
    def log(self, text):
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        print(f"[{now}] [BinancePrivateWS-{self.market_type}] {text}")

    def _get_listen_key(self):
        # Fallback domains
        domains = ["https://fapi.binance.com", "https://api1.binance.com", "https://api2.binance.com", "https://api3.binance.com"]
        if self.market_type == "spot":
            domains = ["https://api.binance.com", "https://api1.binance.com", "https://api2.binance.com", "https://api3.binance.com"]
            
        for base_url in domains:
            try:
                endpoint = "/fapi/v1/listenKey" if self.market_type == "futures" else "/api/v3/userDataStream"
                url = f"{base_url}{endpoint}"
                
                if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                    self.session.proxies = {"http": self.proxy_url, "https": self.proxy_url}
                
                # Use the session for consistency (HTTP/2 + Impersonate)
                r = self.session.post(url, timeout=5, data="")
                    
                if r.status_code == 200: 
                    self.log(f"ListenKey success from {base_url}")
                    return r.json().get("listenKey")
                self.log(f"ListenKey failed from {base_url}. Status: {r.status_code}")
            except Exception as e:
                self.log(f"ListenKey error from {base_url}: {e}")
        return None

    def _sync_binance_time(self):
        try:
            if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                self.session.proxies = {"http": self.proxy_url, "https": self.proxy_url}
            endpoint = "/fapi/v1/time" if self.market_type == "futures" else "/api/v3/time"
            r = self.session.get(f"{self.base_url}{endpoint}", timeout=5)
            if r.status_code == 200:
                server_time = int(r.json().get("serverTime"))
                local_time = int(time.time() * 1000)
                self.time_offset = server_time - local_time
                self.log(f"Time Sync: Offset = {self.time_offset}ms")
        except Exception as e:
            self.log(f"Time Sync Error: {e}")

    def start(self):
        if not self.api_key: return
        self.running = True
        threading.Thread(target=self._run, daemon=True).start()
        threading.Thread(target=self._keep_alive, daemon=True).start()

    def _keep_alive(self):
        while self.running:
            time.sleep(1800)
            if self.listen_key:
                try:
                    endpoint = "/fapi/v1/listenKey" if self.market_type == "futures" else "/api/v3/userDataStream"
                    params = {"listenKey": self.listen_key}
                    self.session.put(f"{self.base_url}{endpoint}", params=params, timeout=5)
                except Exception as e:
                    print(f"[BinancePrivateWS({self.market_type})] keep_alive error: {e}")

    def stop(self):
        self.running = False
        if self.ws:
            import threading
            threading.Thread(target=self.ws.close, daemon=True).start()

    def set_symbol(self, symbol):
        if not symbol: return
        new_symbol = symbol.replace("_", "").replace("-", "").upper()
        if self.symbol != new_symbol:
            self.symbol = new_symbol
            self.log(f"Symbol set to: {self.symbol}")
            if self.running:
                import threading
                threading.Thread(target=self._fetch_initial_data, daemon=True).start()

    def _get_signature(self, query_string):
        return hmac.new(self.secret_key.encode('utf-8'), query_string.encode('utf-8'), hashlib.sha256).hexdigest()

    def _fetch_initial_data(self):
        try:
            self._sync_binance_time()
            params = {'timestamp': int(time.time() * 1000 + self.time_offset)}
            query_string = urlencode(params)
            params['signature'] = self._get_signature(query_string)
            headers = {"X-MBX-APIKEY": self.api_key}
            if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                self.session.proxies = {"http": self.proxy_url, "https": self.proxy_url}
            
            # Account info
            acc_params = {'timestamp': int(time.time() * 1000 + self.time_offset)}
            acc_params['signature'] = self._get_signature(urlencode(acc_params))

            if self.market_type == "futures":
                r = self.session.get(f"{self.base_url}/fapi/v2/account", params=acc_params, timeout=5)
                if r.status_code == 200:
                    data = r.json()
                    for b in data.get('assets', []):
                        if b.get('asset') == 'USDT':
                            self.balance_updated.emit(float(b.get('walletBalance', 0)))
                    
                    for p in data.get('positions', []):
                        if p.get('symbol') == self.symbol:
                            size = float(p.get('positionAmt', 0))
                            if size != 0:
                                self.position_updated.emit({
                                    'entryPrice': float(p.get('entryPrice', 0)),
                                    'size': abs(size),
                                    'side': 1 if size > 0 else 2,
                                    'pnl': float(p.get('unrealizedProfit', 0))
                                })
                                break
                    else: self.position_updated.emit({})

                # Open Orders Snapshot
                r_orders = self.session.get(f"{self.base_url}/fapi/v1/openOrders", params=params, timeout=5)
                if r_orders.status_code == 200:
                    orders = r_orders.json()
                    self.orders_map = {}
                    for o in orders:
                        if o.get('symbol') == self.symbol:
                            oid = str(o['orderId'])
                            self.orders_map[oid] = {
                                'orderId': oid, 'price': float(o['price']), 'vol': float(o['origQty']), 
                                'side': 1 if o['side'] == 'BUY' else 3,
                                'symbol': o.get('symbol'),
                                'type': 'limit'
                            }
                    
                    # ALGO Orders Snapshot
                    params_algo = {'timestamp': params['timestamp'], 'algoType': 'CONDITIONAL'}
                    params_algo['signature'] = self._get_signature(urlencode(params_algo))
                    r_algo = self.session.get(f"{self.base_url}/fapi/v1/openAlgoOrders", params=params_algo, timeout=5)
                    if r_algo.status_code == 200:
                        algo_res = r_algo.json()
                        algo_orders = algo_res if isinstance(algo_res, list) else algo_res.get('orders', [])
                        for o in algo_orders:
                            if o.get('symbol') == self.symbol:
                                oid = str(o['algoId'])
                                self.orders_map[oid] = {
                                    'orderId': oid,
                                    'price': float(o.get('triggerPrice', 0)),
                                    'vol': float(o.get('origQty', o.get('quantity', 0))),
                                    'side': 1 if o.get('side') == 'BUY' else 3,
                                    'symbol': o.get('symbol'),
                                    'type': o.get('orderType', 'stop').lower()
                                }

                    self.orders_updated.emit(list(self.orders_map.values()))
            else:
                # SPOT
                acc_params = {'timestamp': params['timestamp']}
                acc_params['signature'] = self._get_signature(urlencode(acc_params))
                r = self.session.get(f"{self.base_url}/api/v3/account", params=acc_params, timeout=5)
                if r.status_code == 200:
                    data = r.json()
                    for b in data.get('balances', []):
                        if b.get('asset') == 'USDT':
                            self.balance_updated.emit(float(b.get('free', 0)))
                            break
                # Open Orders Snapshot
                r_orders = self.session.get(f"{self.base_url}/api/v3/openOrders", params=params, timeout=5)
                if r_orders.status_code == 200:
                    orders = r_orders.json()
                    self.orders_map = {}
                    for o in orders:
                        if o.get('symbol') == self.symbol:
                            oid = str(o['orderId'])
                            self.orders_map[oid] = {
                                'orderId': oid, 'price': float(o['price']), 'vol': float(o['origQty']), 
                                'side': 1 if o['side'] == 'BUY' else 3,
                                'symbol': o.get('symbol')
                            }
                    self.orders_updated.emit(list(self.orders_map.values()))

        except Exception as e:
            print(f"[BinancePrivateWS({self.market_type})] fetch_initial_data error: {e}")

    def _run(self):
        self._fetch_initial_data()
        # Retry loop for listen_key - don't silently fail if Binance is slow at startup
        while self.running and not self.listen_key:
            self.listen_key = self._get_listen_key()
            if not self.listen_key:
                self.log("No listen_key yet, retrying in 10s...")
                time.sleep(10)
        
        if not self.running:
            return
            
        if self.market_type == "futures":
            ws_url = f"wss://fstream.binance.com/ws/{self.listen_key}"
        else:
            ws_url = f"wss://stream.binance.com:9443/ws/{self.listen_key}"

        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None

                if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                    phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(ws_url,
                    on_message=self.on_message,
                    on_error=self.on_error,
                    on_close=self.on_close)
                if self.ws:
                    self.ws.run_forever(
                        http_proxy_host=phost, http_proxy_port=pport, 
                        http_proxy_auth=pauth, proxy_type=ptype
                    )
            except Exception as e:
                print(f"[BinancePrivateWS(futures)] WS loop error: {e}")
            if self.running:
                # Refresh listen_key on reconnect
                new_key = self._get_listen_key()
                if new_key:
                    self.listen_key = new_key
                    ws_url = f"wss://fstream.binance.com/ws/{self.listen_key}"
                time.sleep(2)

    def on_message(self, ws, message):
        if not self.running: return
        try:
            data = json.loads(message)
            e = data.get('e')
            if self.market_type == "futures":
                if e == 'ORDER_TRADE_UPDATE':
                    o = data.get('o', {})
                    oid = str(o.get('i'))
                    status = o.get('X')
                    if status in ['FILLED', 'CANCELED', 'EXPIRED', 'REJECTED']:
                        if oid in self.orders_map:
                            self.orders_map.pop(oid, None)
                            self.order_removed.emit()
                    else:
                        self.orders_map[oid] = {
                            'orderId': oid, 'price': float(o.get('p', 0)), 'vol': float(o.get('q', 0)), 
                            'side': 1 if o.get('S') == 'BUY' else 3, 'symbol': o.get('s'), 'type': 'limit'
                        }
                    self.orders_updated.emit(list(self.orders_map.values()))
                elif e == 'ALGO_UPDATE':
                    o = data.get('o', {})
                    oid = str(o.get('aid'))
                    status = o.get('X')  # 'NEW', 'CANCELED', 'EXPIRED', 'TRIGGERED'
                    # self.log(f"[ALGO_UPDATE] Status: {status} ID: {oid}")
                    
                    # Terminal statuses that should remove the algo order from our map
                    if status in ['CANCELED', 'EXPIRED', 'TRIGGERED', 'FILLED', 'REJECTED', 'PARTIALLY_FILLED']:
                        if oid in self.orders_map:
                            self.orders_map.pop(oid, None)
                            self.order_removed.emit()
                    elif status == 'NEW':
                        self.orders_map[oid] = {
                            'orderId': oid,
                            'price': float(o.get('tp', 0)),  # triggerPrice
                            'vol': float(o.get('q', 0)),     # quantity
                            'side': 1 if o.get('S') == 'BUY' else 3,
                            'symbol': o.get('s'),
                            'type': str(o.get('o', 'stop')).lower()
                        }
                    # Always emit to ensure UI reflects the current map
                    self.orders_updated.emit(list(self.orders_map.values()))
                elif e == 'ACCOUNT_UPDATE':
                    acc = data.get('a', {})
                    for b in acc.get('B', []):
                        if b.get('a') == 'USDT': self.balance_updated.emit(float(b.get('wb', 0)))
                    for p in acc.get('P', []):
                        if p.get('s') == self.symbol:
                            size = float(p.get('pa', 0))
                            if size != 0:
                                self.position_updated.emit({'entryPrice': float(p.get('ep', 0)), 'size': abs(size), 'side': 1 if size > 0 else 2, 'pnl': float(p.get('up', 0))})
                            else: self.position_updated.emit({})
            else:
                # SPOT
                if e == "outboundAccountPosition":
                    for asset in data.get('B', []):
                        if asset['a'] == 'USDT': self.balance_updated.emit(float(asset['f']))
                elif e == "executionReport":
                    if data.get('s') == self.symbol:
                        oid = str(data.get('i'))
                        status = data.get('X')
                        if status in ['FILLED', 'CANCELED', 'EXPIRED', 'REJECTED']:
                            if oid in self.orders_map:
                                del self.orders_map[oid]
                                self.order_removed.emit()
                        else:
                            self.orders_map[oid] = {
                                'orderId': oid, 'price': float(data.get('p', 0)), 'vol': float(data.get('q', 0)), 
                                'side': 1 if data.get('S') == 'BUY' else 3, 'symbol': data.get('s')
                            }
                        self.orders_updated.emit(list(self.orders_map.values()))
        except Exception as ex:
            self.log(f"on_message error: {ex}")

    def on_error(self, ws, error): self.log(f"WS Error: {error}")
    def on_close(self, ws, code, msg): self.log(f"WS Closed: {code} {msg}")

class OKXPrivateWSWorker(QObject):
    balance_updated = pyqtSignal(float)
    orders_updated = pyqtSignal(list)
    order_removed = pyqtSignal()
    position_updated = pyqtSignal(dict)
    
    def __init__(self, api_key, secret_key, passphrase, symbol, market_type="futures"):
        super().__init__()
        self.api_key = api_key
        self.secret_key = secret_key
        self.passphrase = passphrase
        self.market_type = market_type.lower()
        
        if self.market_type == "futures":
            if '_' in symbol:
                base, quote = symbol.split('_')
                self.symbol = f"{base}-{quote}-SWAP"
            else:
                self.symbol = symbol
        else:
            # SPOT
            self.symbol = symbol.replace('_', '-')
            
        self.running = False
        self.ws = None
        self.orders_map = {}
        self.proxy_url = None
        self.proxy_mode = None
        self.log(f"Initialized for {self.symbol} ({self.market_type})")
        
    def log(self, text):
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        print(f"[{now}] [OKX-PrivateWS-{self.market_type}] {text}")

    def _generate_signature(self, timestamp, method, request_path):
        message = timestamp + method.upper() + request_path
        mac = hmac.new(bytes(self.secret_key, encoding='utf8'), bytes(message, encoding='utf8'), digestmod='sha256')
        d = mac.digest()
        return base64.b64encode(d).decode('utf8')

    def start(self):
        if not self.api_key: return
        self.running = True
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        self.running = False
        if self.ws:
            import threading
            threading.Thread(target=self.ws.close, daemon=True).start()

    def _fetch_snapshot(self):
        if not self.api_key or not self.secret_key: return
        inst_type = "SWAP" if self.market_type == "futures" else "SPOT"
        self.log(f"Fetching snapshot for instType={inst_type} via REST...")
        try:
            timestamp = datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'
            method = "GET"
            request_path = f"/api/v5/trade/orders-pending?instType={inst_type}"
            
            sign = self._generate_signature(timestamp, method, request_path)
            
            headers = {
                'OK-ACCESS-KEY': self.api_key,
                'OK-ACCESS-SIGN': sign,
                'OK-ACCESS-TIMESTAMP': timestamp,
                'OK-ACCESS-PASSPHRASE': self.passphrase,
                'Content-Type': 'application/json'
            }
            
            proxies = None
            if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                    proxies = {"http": self.proxy_url, "https": self.proxy_url}

            url = "https://www.okx.com" + request_path
            r = requests.get(url, headers=headers, timeout=5, proxies=proxies)
            self.log(f"Snapshot response status: {r.status_code}")
            if r.status_code == 200:
                data = r.json()
                self.log(f"Snapshot data code: {data.get('code')}")
                if data.get("code") == "0":
                    items = data.get("data", [])
                    self.log(f"Found {len(items)} open orders")
                    for o in items:
                        oid = o.get('ordId')
                        self.orders_map[oid] = {
                            'orderId': oid,
                            'price': float(o.get('px', 0)),
                            'vol': float(o.get('sz', 0)),
                            'side': 1 if o.get('side') == 'buy' else 3,
                            'symbol': o.get('instId'),
                            'type': 'limit'
                        }
                    if items:
                        self.orders_updated.emit(list(self.orders_map.values()))
        except Exception as e:
            self.log(f"Snapshot error: {e}")

    def _run(self):
        self._fetch_snapshot()
        url = "wss://ws.okx.com:8443/ws/v5/private"
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                    phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(
                    url, on_open=self.on_open, on_message=self.on_message, 
                    on_error=self.on_error, on_close=self.on_close
                )
                self.ws.run_forever(
                    ping_interval=20, ping_timeout=5,
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e:
                self.log(f"WS Error: {e}")
            time.sleep(5)

    def on_open(self, ws):
        timestamp = str(int(time.time()))
        sign = self._generate_signature(timestamp, "GET", "/users/self/verify")
        login_msg = {
            "op": "login",
            "args": [{"apiKey": self.api_key, "passphrase": self.passphrase, "timestamp": timestamp, "sign": sign}]
        }
        ws.send(json.dumps(login_msg))

    def on_message(self, ws, message):
        if not self.running: return
        try:
            data = json.loads(message)
            event = data.get('event')
            if event == 'login':
                if data.get('code') == '0':
                    self.log("Login Success")
                    inst_type = "SWAP" if self.market_type == "futures" else "SPOT"
                    sub_args = [{"channel": "account"}]
                    if self.market_type == "futures":
                        sub_args.append({"channel": "positions", "instType": inst_type})
                    sub_args.append({"channel": "orders", "instType": inst_type})
                    ws.send(json.dumps({"op": "subscribe", "args": sub_args}))
                else:
                    self.log(f"Login Failed: {data.get('msg')}")
                return

            arg = data.get('arg', {})
            channel = arg.get('channel')
            items = data.get('data', [])
            
            if channel == 'account':
                for item in items:
                    for detail in item.get('details', []):
                        if detail.get('ccy') == 'USDT':
                            bal = float(detail.get('availBal', detail.get('availEq', 0)))
                            self.balance_updated.emit(bal)
            elif channel == 'positions':
                for item in items:
                    if item.get('instId') == self.symbol:
                        size = float(item.get('pos', 0))
                        if size != 0:
                            self.position_updated.emit({
                                'entryPrice': float(item.get('avgPx', 0)),
                                'size': abs(size),
                                'side': 1 if size > 0 else 2,
                                'pnl': float(item.get('upl', 0))
                            })
                        else:
                            self.position_updated.emit({})
            elif channel == 'orders':
                for item in items:
                    oid = item.get('ordId')
                    state = item.get('state')
                    if state in ['filled', 'canceled', 'order_failed']:
                        if oid in self.orders_map:
                            self.orders_map.pop(oid, None)
                            self.order_removed.emit()
                    else:
                        self.orders_map[oid] = {
                            'orderId': oid,
                            'price': float(item.get('px', 0)),
                            'vol': float(item.get('sz', 0)),
                            'side': 1 if item.get('side') == 'buy' else 3,
                            'symbol': item.get('instId')
                        }
                    self.orders_updated.emit(list(self.orders_map.values()))
        except Exception as e:
            self.log(f"Msg error: {e}")

    def on_error(self, ws, error): self.log(f"WS Error: {error}")
    def on_close(self, ws, code, msg): self.log(f"WS Closed: {code} {msg}")

class BinanceWorker(QThread):
    def __init__(self, symbol, signals, market_type="futures"):
        super().__init__()
        # Binance symbol cleaning
        clean_symbol = symbol.upper()
        for suffix in ["_SPOT", "_FUTURES", "_PERP"]:
            if clean_symbol.endswith(suffix):
                clean_symbol = clean_symbol.replace(suffix, "")
        self.symbol = clean_symbol.replace('_', '')
        self.signals = signals
        self.market_type = market_type.lower()
        self.running = True
        self.ws = None
        self.proxy_url = None
        self.proxy_mode = None

    def on_message(self, ws, message):
        if not self.running: return
        try:
            if not self.signals: return
            data = json.loads(message)
            
            # --- Depth Throttling ---
            if "bids" in data or "b" in data:
                now = time.time()
                if not hasattr(self, '_last_depth_time'): self._last_depth_time = 0
                if now - self._last_depth_time < 0.01: return # 100Hz max for depth
                self._last_depth_time = now
                
                bids = data.get("b", data.get("bids", []))
                asks = data.get("a", data.get("asks", []))
                try: self.signals.sec_depth_updated.emit({
                    "bids": bids, "asks": asks, "exchange": "BINANCE", "action": "update"
                })
                except Exception as e: print(f"[BinanceWorker] emit depth error: {e}")
            
            # --- Trade Batching ---
            elif data.get("e") == "aggTrade":
                if not hasattr(self, '_trade_buffer'): self._trade_buffer = []
                if not hasattr(self, '_last_trade_emit'): self._last_trade_emit = 0
                
                p = data.get("p")
                q = data.get("q")
                if p is not None and q is not None:
                    self._trade_buffer.append({
                        "p": p, "v": q, "S": 1 if not data.get("m") else 2, "t": data.get("T", int(time.time()*1000)), "exchange": "BINANCE"
                    })
                
                now = time.time()
                if now - self._last_trade_emit >= 0.01: # 100Hz
                    if self._trade_buffer:
                        self.signals.sec_trades_batch_received.emit(self._trade_buffer)
                        self._trade_buffer = []
                    self._last_trade_emit = now
        except Exception as e: print(f"[BinanceWorker] Msg Error: {e}")

    def on_open(self, ws):
        ws.send(json.dumps({
            "method": "SUBSCRIBE",
            "params": [f"{self.symbol.lower()}@aggTrade", f"{self.symbol.lower()}@depth@100ms"],
            "id": 1
        }))

    def run(self):
        if self.market_type == "futures":
            url = "wss://fstream.binance.com/ws"
        else:
            url = "wss://stream.binance.com:9443/ws"
            
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if self.proxy_url and self.proxy_mode in ["All Connections"]:
                    phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(url, on_message=self.on_message, on_open=self.on_open)
                self.ws.run_forever(
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype,
                    ping_interval=20, ping_timeout=5
                )
            except Exception as e:
                print(f"[BinanceWorker({self.market_type})] WS loop error: {e}")
            if self.running: time.sleep(2)

    def stop(self):
        self.running = False
        if self.ws:
            import threading
            threading.Thread(target=self.ws.close, daemon=True).start()

class AsterDexWorker(QThread):
    def __init__(self, symbol, signals, market_type="futures"):
        super().__init__()
        # Symbol cleaning (Binance format)
        clean_symbol = symbol.upper()
        for suffix in ["_SPOT", "_FUTURES", "_PERP"]:
            if clean_symbol.endswith(suffix):
                clean_symbol = clean_symbol.replace(suffix, "")
        self.symbol = clean_symbol.replace('_', '')
        self.signals = signals
        self.market_type = market_type.lower()
        self.running = True
        self.ws = None
        self.proxy_url = None
        self.proxy_mode = None

    def on_message(self, ws, message):
        if not self.running: return
        try:
            if not self.signals: return
            data = json.loads(message)
            if "b" in data or "asks" in data or "bids" in data:
                now = time.time()
                if not hasattr(self, '_last_depth_time'): self._last_depth_time = 0
                if now - self._last_depth_time >= 0.01:
                    bids = data.get("b", data.get("bids", []))
                    asks = data.get("a", data.get("asks", []))
                    try: self.signals.sec_depth_updated.emit({
                        "bids": bids, "asks": asks, "exchange": "ASTER", "action": "update"
                    })
                    except Exception as e: print(f"[AsterDexWorker] emit depth error: {e}")
                    self._last_depth_time = now
            elif data.get("e") == "aggTrade":
                if not hasattr(self, '_trade_buffer'): self._trade_buffer = []
                if not hasattr(self, '_last_trade_emit'): self._last_trade_emit = 0
                
                p = data.get("p")
                q = data.get("q")
                if p is not None and q is not None:
                    self._trade_buffer.append({
                        "p": p, "v": q, "S": 1 if not data.get("m") else 2, "t": data.get("T", int(time.time()*1000)), "exchange": "ASTER"
                    })
                
                now = time.time()
                if now - self._last_trade_emit >= 0.01:
                    if self._trade_buffer:
                        self.signals.sec_trades_batch_received.emit(self._trade_buffer)
                        self._trade_buffer = []
                    self._last_trade_emit = now
        except Exception as e: print(f"[AsterDexWorker] Msg Error: {e}")

    def on_open(self, ws):
        ws.send(json.dumps({
            "method": "SUBSCRIBE",
            "params": [f"{self.symbol.lower()}@aggTrade", f"{self.symbol.lower()}@depth@100ms"],
            "id": 1
        }))

    def run(self):
        if self.market_type == "futures":
            url = "wss://fstream.asterdex.com/ws"
        else:
            url = "wss://sstream.asterdex.com/ws"
            
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if self.proxy_url and self.proxy_mode in ["All Connections"]:
                    phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(url, on_message=self.on_message, on_open=self.on_open)
                self.ws.run_forever(
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype,
                    ping_interval=20, ping_timeout=5
                )
            except Exception as e:
                print(f"[AsterDexWorker({self.market_type})] WS loop error: {e}")
            if self.running: time.sleep(2)

    def stop(self):
        self.running = False
        if self.ws:
            import threading
            threading.Thread(target=self.ws.close, daemon=True).start()

class OKXWorker(QThread):
    def __init__(self, symbol, signals, market_type="futures"):
        super().__init__()
        self.market_type = market_type.lower()
        # OKX symbol cleaning
        clean_symbol = symbol.upper()
        for suffix in ["_SPOT", "_FUTURES", "_PERP"]:
            if clean_symbol.endswith(suffix):
                clean_symbol = clean_symbol.replace(suffix, "")
        
        if self.market_type == "futures":
            if '_' in clean_symbol:
                self.symbol = clean_symbol.replace('_', '-') + "-SWAP"
            else:
                self.symbol = clean_symbol + "-SWAP"
        else:
            self.symbol = clean_symbol.replace('_', '-')
            
        self.signals = signals
        self.running = True
        self.ws = None
        self.proxy_url = None
        self.proxy_mode = None

    def on_message(self, ws, message):
        if not self.running: return
        try:
            if not self.signals: return
            data = json.loads(message)
            arg = data.get('arg', {})
            channel = arg.get('channel')
            if channel == 'books':
                now = time.time()
                if not hasattr(self, '_last_depth_time'): self._last_depth_time = 0
                if now - self._last_depth_time < 0.01: return 
                self._last_depth_time = now
                
                action = data.get("action", "update")
                for d in data.get('data', []):
                    bids = [[x[0], x[1]] for x in d.get('bids', [])]
                    asks = [[x[0], x[1]] for x in d.get('asks', [])]
                    self.signals.sec_depth_updated.emit({"bids": bids, "asks": asks, "exchange": "OKX", "action": action})
            elif channel == 'trades':
                if not hasattr(self, '_trade_buffer'): self._trade_buffer = []
                if not hasattr(self, '_last_trade_emit'): self._last_trade_emit = 0
                
                for t in data.get('data', []):
                    p = t.get('px')
                    sz = t.get('sz')
                    if p is not None and sz is not None:
                        self._trade_buffer.append({
                            "p": p, "v": sz, "S": 1 if t.get('side') == 'buy' else 2, "t": int(t.get('ts', time.time()*1000)), "exchange": "OKX"
                        })
                
                now = time.time()
                if now - self._last_trade_emit >= 0.01:
                    if self._trade_buffer:
                        self.signals.sec_trades_batch_received.emit(self._trade_buffer)
                        self._trade_buffer = []
                    self._last_trade_emit = now
        except Exception as e: print(f"[OKXWorker] Msg Error: {e}")

    def on_open(self, ws):
        ws.send(json.dumps({
            "op": "subscribe",
            "args": [{"channel": "books", "instId": self.symbol}, {"channel": "trades", "instId": self.symbol}]
        }))

    def run(self):
        url = "wss://ws.okx.com:8443/ws/v5/public"
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if self.proxy_url and self.proxy_mode in ["All Connections"]:
                    phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(url, on_message=self.on_message, on_open=self.on_open)
                self.ws.run_forever(
                    ping_interval=20, ping_timeout=5,
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e:
                print(f"[OKXWorker] WS loop error: {e}")
            if self.running: time.sleep(2)

    def stop(self):
        self.running = False
        if self.ws:
            import threading
            threading.Thread(target=self.ws.close, daemon=True).start()

class MEXCWorker(QThread):
    def __init__(self, symbol, signals, market_type="futures"):
        super().__init__()
        self.market_type = market_type.lower()
        # MEXC symbol cleaning
        clean_symbol = symbol.upper()
        for suffix in ["_SPOT", "_FUTURES", "_PERP"]:
            if clean_symbol.endswith(suffix):
                clean_symbol = clean_symbol.replace(suffix, "")
        
        if self.market_type == "spot":
            self.symbol = clean_symbol.replace('_', '')
        else:
            # MEXC Futures often uses BTC_USDT
            if '_' not in clean_symbol and clean_symbol.endswith('USDT'):
                self.symbol = clean_symbol[:-4] + '_' + clean_symbol[-4:]
            else:
                self.symbol = clean_symbol
        
        self.signals = signals
        self.daemon = True
        self.running = True
        self.ws = None
        self.proxy_url = None
        self.proxy_mode = None

    def log(self, text):
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        print(f"[{now}] [MEXC-PublicWS-{self.market_type}] {text}")

    def on_message(self, ws, message):
        if not self.running: return
        try:
            if not self.signals: return
            
            if self.market_type == "spot" and isinstance(message, bytes) and PushDataV3ApiWrapper_pb2:
                # Protobuf decoding for MEXC Spot
                push_data = PushDataV3ApiWrapper_pb2.PushDataV3ApiWrapper()
                push_data.ParseFromString(message)
                
                if push_data.HasField("publicLimitDepths"):
                    depth = push_data.publicLimitDepths
                    asks = [[float(x.price), float(x.quantity)] for x in depth.asks]
                    bids = [[float(x.price), float(x.quantity)] for x in depth.bids]
                    self.signals.depth_updated.emit({"asks": asks, "bids": bids})
                    
                elif push_data.HasField("publicAggreDepths"):
                    depth = push_data.publicAggreDepths
                    asks = [[float(x.price), float(x.quantity)] for x in depth.asks]
                    bids = [[float(x.price), float(x.quantity)] for x in depth.bids]
                    self.signals.depth_updated.emit({"asks": asks, "bids": bids})
                    
                elif push_data.HasField("publicAggreDeals"):
                    if not hasattr(self, '_trade_buffer'): self._trade_buffer = []
                    if not hasattr(self, '_last_trade_emit'): self._last_trade_emit = 0
                    
                    deals = push_data.publicAggreDeals
                    for t in deals.deals:
                        self._trade_buffer.append({
                            "p": float(t.price),
                            "v": float(t.quantity),
                            "S": int(t.tradeType), # 1=Buy, 2=Sell
                            "t": t.time,
                            "source": "MEXC"
                        })
                    
                    now = time.time()
                    if now - self._last_trade_emit >= 0.01:
                        if self._trade_buffer:
                            self.signals.trades_batch_received.emit(self._trade_buffer)
                            self._trade_buffer = []
                        self._last_trade_emit = now
                return

            # JSON decoding for Futures or text messages
            msg_str = message.decode('utf-8') if isinstance(message, bytes) else message
            data = json.loads(msg_str)
            
            if self.market_type == "futures":
                channel = data.get("channel", "")
                payload = data.get("data")
                if payload is None: return
                if isinstance(payload, str):
                    try: payload = json.loads(payload)
                    except: pass
                if "depth" in channel:
                    if isinstance(payload, dict):
                        now = time.time()
                        if not hasattr(self, '_last_depth_time'): self._last_depth_time = 0
                        if now - self._last_depth_time >= 0.01:
                            self.signals.depth_updated.emit(payload)
                            self._last_depth_time = now
                elif "deal" in channel:
                    if not hasattr(self, '_trade_buffer'): self._trade_buffer = []
                    if not hasattr(self, '_last_trade_emit'): self._last_trade_emit = 0
                    
                    if isinstance(payload, list):
                        for t in payload: 
                            if isinstance(t, dict):
                                p = t.get('p')
                                v = t.get('v')
                                if p is not None and v is not None:
                                    self._trade_buffer.append({
                                        "p": float(p),
                                        "v": float(v),
                                        "S": int(t.get('T', 1)),
                                        "t": t.get('t', int(time.time() * 1000)),
                                        "source": "MEXC"
                                    })
                    
                    now = time.time()
                    if now - self._last_trade_emit >= 0.01:
                        if self._trade_buffer:
                            self.signals.trades_batch_received.emit(self._trade_buffer)
                            self._trade_buffer = []
                        self._last_trade_emit = now
            else:
                # SPOT JSON (fallback or response messages)
                c = data.get('c', '')
                d = data.get('d', {})
                if 'spot@public.limit.depth.v3.api' in c:
                    now = time.time()
                    if not hasattr(self, '_last_depth_time'): self._last_depth_time = 0
                    if now - self._last_depth_time >= 0.01:
                        bids = [[float(x['p']), float(x['v'])] for x in d.get("bids", [])]
                        asks = [[float(x['p']), float(x['v'])] for x in d.get("asks", [])]
                        self.signals.depth_updated.emit({'asks': asks, 'bids': bids})
                        self._last_depth_time = now
                elif 'spot@public.deals.v3.api' in c:
                    if not hasattr(self, '_trade_buffer'): self._trade_buffer = []
                    if not hasattr(self, '_last_trade_emit'): self._last_trade_emit = 0
                    
                    for t in d.get('deals', []):
                        p = t.get('p')
                        v = t.get('v')
                        if p is not None and v is not None:
                            self._trade_buffer.append({
                                "p": float(p),
                                "v": float(v),
                                "S": 1 if t.get('S') == 1 else 2,
                                "t": t.get('t', int(time.time() * 1000)),
                                "source": "MEXC"
                            })
                    
                    now = time.time()
                    if now - self._last_trade_emit >= 0.01:
                        if self._trade_buffer:
                            self.signals.trades_batch_received.emit(self._trade_buffer)
                            self._trade_buffer = []
                        self._last_trade_emit = now
        except Exception as e:
            if not isinstance(message, bytes): # Don't log binary noise as JSON error
                print(f"[MEXCWorker({self.market_type})] on_message error: {e}")

    def on_open(self, ws):
        if self.market_type == "futures":
            msgs = [
                {"method": "sub.depth", "param": {"symbol": self.symbol}},
                {"method": "sub.deal", "param": {"symbol": self.symbol}}
            ]
        else:
            sym = self.symbol.upper()
            if PushDataV3ApiWrapper_pb2 is not None:
                # Protobuf channels (binary=true endpoint)
                params = [
                    f"spot@public.aggre.depth.v3.api.pb@100ms@{sym}",
                    f"spot@public.aggre.deals.v3.api.pb@100ms@{sym}"
                ]
                msgs = [{"method": "SUBSCRIPTION", "params": params, "id": 1}]
                self.log(f"Subscribing Spot (Protobuf): {params}")
            else:
                # JSON fallback (если proto не загрузился)
                params = [
                    f"spot@public.limit.depth.v3.api@{sym}@20",
                    f"spot@public.deals.v3.api@{sym}"
                ]
                msgs = [{"method": "SUBSCRIPTION", "params": params, "id": 1}]
                self.log(f"Subscribing Spot (JSON fallback): {params}")
        for m in msgs:
            ws.send(json.dumps(m))

    def on_error(self, ws, error): self.log(f"WS Error: {error}")
    def on_close(self, ws, code, msg): self.log(f"WS Closed: {code} {msg}")

    def stop(self):
        self.running = False
        if self.ws:
            import threading
            threading.Thread(target=self.ws.close, daemon=True).start()

    def _ping_loop(self):
        while self.running:
            time.sleep(15)
            if self.ws and getattr(self.ws, 'sock', None) and self.ws.sock.connected:
                try: 
                    msg = {"method": "ping"} if self.market_type == "futures" else {"method": "PING"}
                    self.ws.send(json.dumps(msg))
                except Exception as e: print(f"[MEXCWorker({self.market_type})] ping error: {e}")

    def run(self):
        threading.Thread(target=self._ping_loop, daemon=True).start()
        url = "wss://contract.mexc.com/edge" if self.market_type == "futures" else "wss://wbs-api.mexc.com/ws?binary=true"
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if self.proxy_url and self.proxy_mode in ["All Connections"]:
                    phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(url, on_open=self.on_open, on_message=self.on_message, on_error=self.on_error, on_close=self.on_close)
                self.ws.run_forever(
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype,
                    ping_interval=20, ping_timeout=5
                )
            except Exception as e:
                print(f"[MEXCWorker({self.market_type})] WS loop error: {e}")
            if self.running: time.sleep(2)

class MexcTrader:
    def __init__(self, api_key, secret_key):
        self.api_key = api_key
        self.secret_key = secret_key
        self.base_url = "https://contract.mexc.com"

    def _get_signature(self, timestamp, query_string="", body_string=""):
        payload = f"{self.api_key}{timestamp}{query_string}{body_string}"
        return hmac.new(self.secret_key.encode('utf-8'), payload.encode('utf-8'), hashlib.sha256).hexdigest()

class BybitPrivateWSWorker(QObject):
    balance_updated = pyqtSignal(float)
    orders_updated = pyqtSignal(list)
    order_removed = pyqtSignal()
    position_updated = pyqtSignal(dict)
    
    def __init__(self, api_key, secret_key, symbol, market_type="futures"):
        super().__init__()
        self.api_key = api_key
        self.secret_key = secret_key
        self.symbol = symbol.replace('_', '').upper()
        self.market_type = market_type.lower()
        self.running = False
        self.ws = None
        self.orders_map = {}
        self.proxy_url = None
        self.proxy_mode = None
        
        # Bybit V5 Private URLs
        if self.market_type == "futures":
            self.ws_url = "wss://stream.bybit.com/v5/private/linear"
        else:
            self.ws_url = "wss://stream.bybit.com/v5/private/spot"
        
    def log(self, text):
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        print(f"[{now}] [Bybit-PrivateWS-{self.market_type}] {text}")

    def start(self):
        if not self.api_key: return
        self.running = True
        threading.Thread(target=self._run, daemon=True).start()
        threading.Thread(target=self._fetch_rest_snapshot, daemon=True).start()

    def _fetch_rest_snapshot(self):
        proxies = None
        if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
            proxies = {"http": self.proxy_url, "https": self.proxy_url}
        try:
            from universal_ladder.bybit_trader import BybitTrader
            bt = BybitTrader(self.api_key, self.secret_key, market_type=self.market_type)
            self.log("Syncing time for Bybit REST...")
            bt.sync_time()
            
            # Use v5/account/wallet-balance
            account_type = "UNIFIED" if self.market_type == "futures" else "SPOT"
            self.log(f"Fetching {account_type} balance snapshot...")
            res = bt._request("GET", "/v5/account/wallet-balance", params={"accountType": account_type}, signed=True, proxies=proxies)
            self.log(f"Balance response: {res.get('retCode')} {res.get('retMsg')}")
            
            if res.get('retCode') == 0:
                list_data = res.get('result', {}).get('list', [])
                for item in list_data:
                    for coin in item.get('coin', []):
                        if coin.get('coin') == 'USDT':
                            aw = coin.get('availableToWithdraw')
                            if aw:
                                bal = float(aw)
                            else:
                                wb = float(coin.get('walletBalance') or coin.get('equity') or 0)
                                o_im = float(coin.get('totalOrderIM') or 0)
                                p_im = float(coin.get('totalPositionIM') or 0)
                                bal = wb - o_im - p_im
                            self.balance_updated.emit(bal)
                            break
                
                # Also fetch open orders
                category = "linear" if self.market_type == "futures" else "spot"
                params = {"category": category}
                if category == "linear":
                    params["settleCoin"] = "USDT"
                res_orders = bt._request("GET", "/v5/order/realtime", params=params, signed=True, proxies=proxies)
                if res_orders.get('retCode') == 0:
                    items = res_orders.get('result', {}).get('list', [])
                    self.log(f"Found {len(items)} open Bybit {self.market_type} orders")
                    for item in items:
                        oid = item.get('orderId')
                        self.orders_map[oid] = {
                            'orderId': oid,
                            'price': float(item.get('price', 0)),
                            'vol': float(item.get('qty', 0)),
                            'side': 1 if item.get('side') == 'Buy' else 3,
                            'symbol': item.get('symbol'),
                            'type': 'limit'
                        }
                    if items:
                        self.orders_updated.emit(list(self.orders_map.values()))
                return
        except Exception as e:
            self.log(f"REST Balance Error: {e}")

    def stop(self):
        self.running = False
        if self.ws:
            import threading
            threading.Thread(target=self.ws.close, daemon=True).start()

    def _run(self):
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                    phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(self.ws_url, on_open=self.on_open, on_message=self.on_message, on_error=self.on_error, on_close=self.on_close)
                self.ws.run_forever(
                    ping_interval=20, ping_timeout=5,
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e:
                self.log(f"WS Error: {e}")
            if self.running: time.sleep(5)

    def on_open(self, ws):
        expires = int((time.time() + 10) * 1000)
        signature = hmac.new(self.secret_key.encode(), f"GET/realtime{expires}".encode(), hashlib.sha256).hexdigest()
        ws.send(json.dumps({"op": "auth", "args": [self.api_key, expires, signature]}))

    def on_message(self, ws, message):
        if not self.running: return
        try:
            data = json.loads(message)
            op = data.get("op")
            if op == "auth":
                if data.get("success"):
                    self.log("Auth Success")
                    topics = ["wallet", "order"]
                    if self.market_type == "futures":
                        topics.append("position")
                    ws.send(json.dumps({"op": "subscribe", "args": topics}))
                else:
                    self.log(f"Auth Failed: {data.get('ret_msg')}")
                return

            topic = data.get('topic')
            items = data.get('data', [])
            
            if topic == 'wallet':
                for item in items:
                    for coin in item.get('coin', []):
                        if coin.get('coin') == 'USDT':
                            aw = coin.get('availableToWithdraw')
                            if aw:
                                bal = float(aw)
                            else:
                                wb = float(coin.get('walletBalance') or coin.get('equity') or 0)
                                o_im = float(coin.get('totalOrderIM') or 0)
                                p_im = float(coin.get('totalPositionIM') or 0)
                                bal = wb - o_im - p_im
                            self.balance_updated.emit(bal)
            elif topic == 'position':
                for item in items:
                    if item.get('symbol') == self.symbol:
                        size = float(item.get('size', 0))
                        if size != 0:
                            self.position_updated.emit({
                                'entryPrice': float(item.get('avgPrice', item.get('entryPrice', 0))),
                                'size': abs(size),
                                'side': 1 if item.get('side') == 'Buy' else 2,
                                'positionIdx': int(item.get('positionIdx', 0)),
                                'pnl': float(item.get('unrealisedPnl', 0))
                            })
                        else:
                            self.position_updated.emit({})
            elif topic == 'order':
                for item in items:
                    if item.get('symbol') == self.symbol:
                        oid = item.get('orderId')
                        status = item.get('orderStatus')
                        if status in ['Filled', 'Cancelled', 'Deactivated', 'Rejected']:
                            if oid in self.orders_map:
                                del self.orders_map[oid]
                                self.order_removed.emit()
                        else:
                            self.orders_map[oid] = {
                                'orderId': oid, 
                                'price': float(item.get('price', 0)), 
                                'vol': float(item.get('qty', 0)), 
                                'side': 1 if item.get('side') == 'Buy' else 3,
                                'symbol': item.get('symbol')
                            }
                self.orders_updated.emit(list(self.orders_map.values()))
        except Exception as e:
            self.log(f"Msg error: {e}")

    def on_error(self, ws, error): self.log(f"WS Error: {error}")
    def on_close(self, ws, code, msg): self.log(f"WS Closed: {code} {msg}")

class BybitWorker(QThread):
    def __init__(self, symbol, signals, market_type="futures"):
        super().__init__()
        # Bybit symbol cleaning
        clean_symbol = symbol.upper()
        for suffix in ["_SPOT", "_FUTURES", "_PERP"]:
            if clean_symbol.endswith(suffix):
                clean_symbol = clean_symbol.replace(suffix, "")
        self.symbol = clean_symbol.replace('_', '')
        self.signals = signals
        self.market_type = market_type.lower()
        self.running = True
        self.ws = None
        self.proxy_url = None
        self.proxy_mode = None

    def on_message(self, ws, message):
        if not self.running: return
        try:
            data = json.loads(message)
            topic = data.get("topic", "")
            payload = data.get("data")
            if not payload: return
            
            if "orderbook" in topic:
                now = time.time()
                if not hasattr(self, '_last_depth_time'): self._last_depth_time = 0
                if now - self._last_depth_time >= 0.01:
                    bids = payload.get("b", [])
                    asks = payload.get("a", [])
                    if bids or asks:
                        self.signals.sec_depth_updated.emit({
                            "bids": bids, "asks": asks, "exchange": "BYBIT", 
                            "action": "update" if data.get("type") == "delta" else "snapshot"
                        })
                    self._last_depth_time = now
            elif "publicTrade" in topic:
                if not hasattr(self, '_trade_buffer'): self._trade_buffer = []
                if not hasattr(self, '_last_trade_emit'): self._last_trade_emit = 0
                
                for t in payload:
                    p = t.get('p')
                    v_raw = t.get('v')
                    if p is not None and v_raw is not None:
                        self._trade_buffer.append({
                            "p": p, "v": v_raw, "S": 1 if t.get('S') == 'Buy' else 2, 
                            "t": int(t.get('T', time.time()*1000)), "exchange": "BYBIT"
                        })
                
                now = time.time()
                if now - self._last_trade_emit >= 0.01:
                    if self._trade_buffer:
                        self.signals.sec_trades_batch_received.emit(self._trade_buffer)
                        self._trade_buffer = []
                    self._last_trade_emit = now
        except Exception as e: 
            print(f"[BybitWorker({self.market_type})] Msg Error: {e}")

    def on_open(self, ws):
        ws.send(json.dumps({
            "op": "subscribe",
            "args": [f"orderbook.200.{self.symbol}", f"publicTrade.{self.symbol}"]
        }))

    def run(self):
        if self.market_type == "futures":
            url = "wss://stream.bybit.com/v5/public/linear"
        else:
            url = "wss://stream.bybit.com/v5/public/spot"
            
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if self.proxy_url and self.proxy_mode in ["All Connections"]:
                    phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(url, on_message=self.on_message, on_open=self.on_open)
                self.ws.run_forever(
                    ping_interval=20, ping_timeout=5,
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e:
                print(f"[BybitWorker({self.market_type})] WS loop error: {e}")
            if self.running: time.sleep(2)

    def stop(self):
        self.running = False
        if self.ws:
            import threading
            threading.Thread(target=self.ws.close, daemon=True).start()

class GateWorker(QThread):
    def __init__(self, symbol, signals, market_type="futures"):
        super().__init__()
        # Gate symbol cleaning
        clean_symbol = symbol.upper()
        for suffix in ["_SPOT", "_FUTURES", "_PERP"]:
            if clean_symbol.endswith(suffix):
                clean_symbol = clean_symbol.replace(suffix, "")
        
        if '_' not in clean_symbol and clean_symbol.endswith('USDT'):
            self.symbol = clean_symbol[:-4] + '_' + clean_symbol[-4:]
        else:
            self.symbol = clean_symbol

        self.signals = signals
        self.market_type = market_type.lower()
        self.running = True
        self.ws = None
        self.proxy_url = None
        self.proxy_mode = None

    def on_message(self, ws, message):
        if not self.running: return
        try:
            data = json.loads(message)
            channel = data.get("channel")
            result = data.get("result")
            if not result: return

            if channel in ["futures.obu", "spot.order_book"]:
                now = time.time()
                if not hasattr(self, '_last_depth_time'): self._last_depth_time = 0
                if now - self._last_depth_time >= 0.01:
                    b_key = "b" if "futures" in channel else "bids"
                    a_key = "a" if "futures" in channel else "asks"
                    bids = [[float(x[0]), float(x[1])] for x in result.get(b_key, [])]
                    asks = [[float(x[0]), float(x[1])] for x in result.get(a_key, [])]
                    if bids or asks:
                        self.signals.sec_depth_updated.emit({
                            "bids": bids, "asks": asks, "exchange": "GATE",
                            "action": "snapshot"
                        })
                    self._last_depth_time = now
            elif channel in ["futures.trades", "spot.trades"]:
                if not hasattr(self, '_trade_buffer'): self._trade_buffer = []
                if not hasattr(self, '_last_trade_emit'): self._last_trade_emit = 0
                
                trades_to_process = result if isinstance(result, list) else [result]
                for t in trades_to_process:
                    if "futures" in channel:
                        price = t.get('price', t.get('p'))
                        size = t.get('size', t.get('v'))
                        if price is None or size is None: continue
                        v = abs(float(size))
                        p = float(price)
                        s = 1 if float(size) > 0 else 2
                    else:
                        price = t.get('price')
                        v = float(t.get('amount', 0))
                        s = 1 if t.get('side') == 'buy' else 2
                        p = float(price) if price else 0
                    
                    self._trade_buffer.append({
                        "p": p, "v": v, "S": s, 
                        "t": int(t.get('create_time', t.get('t', time.time()))), 
                        "exchange": "GATE"
                    })
                
                now = time.time()
                if now - self._last_trade_emit >= 0.01:
                    if self._trade_buffer:
                        self.signals.sec_trades_batch_received.emit(self._trade_buffer)
                        self._trade_buffer = []
                    self._last_trade_emit = now
        except Exception as e:
            print(f"[GateWorker({self.market_type})] Msg Error: {e}")

    def on_open(self, ws):
        if self.market_type == "futures":
            sub_depth = {
                "time": int(time.time()),
                "channel": "futures.obu",
                "event": "subscribe",
                "payload": [f"ob.{self.symbol}.400"]
            }
            sub_trades = {
                "time": int(time.time()),
                "channel": "futures.trades",
                "event": "subscribe",
                "payload": [self.symbol]
            }
        else:
            sub_depth = {
                "time": int(time.time()),
                "channel": "spot.order_book",
                "event": "subscribe",
                "payload": [self.symbol, "20", "100ms"]
            }
            sub_trades = {
                "time": int(time.time()),
                "channel": "spot.trades",
                "event": "subscribe",
                "payload": [self.symbol]
            }
        ws.send(json.dumps(sub_depth))
        ws.send(json.dumps(sub_trades))

    def run(self):
        if self.market_type == "futures":
            url = "wss://fx-ws.gateio.ws/v4/ws/usdt"
        else:
            url = "wss://api.gateio.ws/ws/v4/"
            
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if self.proxy_url and self.proxy_mode in ["All Connections"]:
                    phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(url, on_message=self.on_message, on_open=self.on_open)
                self.ws.run_forever(
                    ping_interval=20, ping_timeout=5,
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e:
                print(f"[GateWorker({self.market_type})] WS loop error: {e}")
            if self.running: time.sleep(2)

    def stop(self):
        self.running = False
        if self.ws:
            import threading
            threading.Thread(target=self.ws.close, daemon=True).start()

class GatePrivateWSWorker(QThread):
    balance_updated = pyqtSignal(float)
    orders_updated = pyqtSignal(list)
    position_updated = pyqtSignal(dict)
    
    def __init__(self, api_key, secret_key, symbol, market_type="futures"):
        super().__init__()
        self.api_key = api_key
        self.secret_key = secret_key
        # Gate always uses BTC_USDT format
        if '_' not in symbol and symbol.upper().endswith('USDT'):
            self.symbol = symbol[:-4].upper() + '_' + symbol[-4:].upper()
        else:
            self.symbol = symbol.upper()
        self.market_type = market_type.lower()
        self.running = True
        self.ws = None
        self.orders_map = {}
        self.proxy_url = None
        self.proxy_mode = None
        # Live balance tracking for futures (Gate doesn't push available margin via WS)
        self._total_balance = 0.0
        self._order_margins = {}  # {order_id: margin_frozen}
        self._contract_multipliers = {}

    def log(self, text):
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        print(f"[{now}] [Gate-PrivateWS-{self.market_type}] {text}")

    def on_message(self, ws, message):
        if not self.running: return
        try:
            data = json.loads(message)
            if "error" in data:
                self.log(f"WS ERROR: {data['error']}")
                return

            channel = data.get("channel")
            event = data.get("event")
            if event == "subscribe":
                self.log(f"Subscribed to {channel}")
                return

            result = data.get("result")
            if not result: return
            
            # 1. Orders
            if channel in ["futures.orders", "spot.orders"]:
                for o in result:
                    oid = str(o.get('id'))
                    status = o.get('status') # futures: open/finished, spot: put/closed
                    is_finished = (status == "finished") if self.market_type == "futures" else (status in ["closed", "finish"])
                    
                    if is_finished:
                        if oid in self.orders_map:
                            del self.orders_map[oid]
                        # Futures: return frozen margin back and emit updated available
                        if self.market_type == "futures" and oid in self._order_margins:
                            del self._order_margins[oid]
                            avail = self._total_balance - sum(self._order_margins.values())
                            self.balance_updated.emit(avail)
                    else:
                        sz = float(o.get('size', o.get('amount', 0)))
                        side = 1 if (sz > 0 if self.market_type == "futures" else o.get('side') == 'buy') else 3
                        self.orders_map[oid] = {
                            'orderId': oid,
                            'price': float(o.get('price', 0)),
                            'vol': abs(sz),
                            'side': side,
                            'symbol': o.get('contract', o.get('currency_pair')),
                        }
                        # Futures: freeze margin for this order
                        if self.market_type == "futures":
                            price = float(o.get('price', 0))
                            size = abs(float(o.get('size', 0)))
                            leverage = float(o.get('leverage') or 1) or 1
                            contract = o.get('contract')
                            if contract not in self._contract_multipliers:
                                self._contract_multipliers[contract] = self._fetch_multiplier(contract)
                            mult = self._contract_multipliers[contract]
                            tkfr = float(o.get('tkfr') or 0)
                            
                            pos_margin = (price * size * mult) / leverage
                            # Gate.io freezes fee for entry (taker) + exit (taker) + liquidation penalty = 3x tkfr
                            fee_margin = price * size * mult * tkfr * 3
                            margin = pos_margin + fee_margin
                            if oid not in self._order_margins:  # only on first 'open'
                                self._order_margins[oid] = margin
                                avail = self._total_balance - sum(self._order_margins.values())
                                self.balance_updated.emit(avail)
                self.orders_updated.emit(list(self.orders_map.values()))
            
            # 2. Positions (Futures only)
            elif channel == "futures.positions":
                for p in result:
                    if p.get('contract') == self.symbol:
                        sz = float(p.get('size', 0))
                        if sz == 0: self.position_updated.emit({})
                        else:
                            self.position_updated.emit({
                                'entryPrice': float(p.get('entry_price', 0)),
                                'size': abs(sz),
                                'side': 1 if sz > 0 else 2,
                                'pnl': float(p.get('unrealised_pnl', 0))
                            })
                            
            # 3. Balance
            elif channel in ["futures.balances", "spot.balances"]:
                items = result if isinstance(result, list) else [result]
                for b in items:
                    if self.market_type == "futures":
                        # Gate Futures sends total balance only – we calculate available ourselves
                        raw_bal = float(b.get('balance', 0))
                        if raw_bal:
                            self._total_balance = raw_bal
                            avail = self._total_balance - sum(self._order_margins.values())
                            self.balance_updated.emit(avail)
                    else:
                        # Spot balance update returns 'available' directly
                        if b.get('currency') == 'USDT':
                            self.balance_updated.emit(float(b.get('available', 0)))
        except Exception as e:
            self.log(f"on_message error: {e}")

    def on_open(self, ws):
        def send_auth_sub(channel, payload=None):
            ts = int(time.time())
            msg_str = f"channel={channel}&event=subscribe&time={ts}"
            sign = hmac.new(self.secret_key.encode('utf-8'), msg_str.encode('utf-8'), hashlib.sha512).hexdigest()
            req = {
                "time": ts, "channel": channel, "event": "subscribe",
                "auth": { "method": "api_key", "KEY": self.api_key, "SIGN": sign }
            }
            if payload is not None: req["payload"] = payload
            ws.send(json.dumps(req))

        if self.market_type == "futures":
            send_auth_sub("futures.orders", ["!all"]) 
            send_auth_sub("futures.positions", ["!all"])
            send_auth_sub("futures.balances", ["USDT"])
        else:
            send_auth_sub("spot.orders", ["!all"])
            send_auth_sub("spot.balances", ["USDT"])

    def _fetch_multiplier(self, contract):
        try:
            proxies = None
            if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                proxies = {"http": self.proxy_url, "https": self.proxy_url}
            url_info = f"https://api.gateio.ws/api/v4/futures/usdt/contracts/{contract}"
            import requests
            r_info = requests.get(url_info, timeout=5, proxies=proxies)
            if r_info.status_code == 200:
                mult = float(r_info.json().get('quanto_multiplier', 1.0))
                self.log(f"Fetched contract multiplier for {contract}: {mult}")
                return mult
        except Exception as e:
            self.log(f"Failed to fetch contract info for {contract}: {e}")
        return 1.0

    def _fetch_rest_snapshot(self):
        try:
            proxies = None
            if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                proxies = {"http": self.proxy_url, "https": self.proxy_url}
            
            import requests
            # Using v4/futures/usdt/accounts or v4/spot/accounts
            if self.market_type == "futures":
                self._contract_multipliers[self.symbol] = self._fetch_multiplier(self.symbol)

                path_bal = "/api/v4/futures/usdt/accounts"
                url_bal = f"https://api.gateio.ws{path_bal}"
                ts = str(int(time.time()))
                msg = f"GET\n{path_bal}\n\n{hashlib.sha512(b'').hexdigest()}\n{ts}"
                sign = hmac.new(self.secret_key.encode('utf-8'), msg.encode('utf-8'), hashlib.sha512).hexdigest()
                r = requests.get(url_bal, headers={"KEY": self.api_key, "Timestamp": ts, "SIGN": sign}, timeout=5, proxies=proxies)
                if r.status_code == 200:
                    data = r.json()
                    # Use 'available' as base (excludes position margin already)
                    # 'total' would include position margin and give wrong result
                    total = float(data.get('available') or data.get('total', 0))
                    self._total_balance = total
                    avail = total - sum(self._order_margins.values())
                    self.balance_updated.emit(avail)
            else:
                path_bal = "/api/v4/spot/accounts"
                url_bal = f"https://api.gateio.ws{path_bal}"
                ts = str(int(time.time()))
                msg = f"GET\n{path_bal}\n\n{hashlib.sha512(b'').hexdigest()}\n{ts}"
                sign = hmac.new(self.secret_key.encode('utf-8'), msg.encode('utf-8'), hashlib.sha512).hexdigest()
                r = requests.get(url_bal, headers={"KEY": self.api_key, "Timestamp": ts, "SIGN": sign}, timeout=5, proxies=proxies)
                if r.status_code == 200:
                    for acc in r.json():
                        if acc.get('currency') == 'USDT':
                            self.balance_updated.emit(float(acc.get('available', 0)))
                            break
                    
                # 1. Fetch Balance
                path_bal = "/api/v4/spot/accounts"
                ts = str(int(time.time()))
                msg_b = f"GET\n{path_bal}\n\n{hashlib.sha512(b'').hexdigest()}\n{ts}"
                sign_b = hmac.new(self.secret_key.encode('utf-8'), msg_b.encode('utf-8'), hashlib.sha512).hexdigest()
                headers_b = {"KEY": self.api_key, "Timestamp": ts, "SIGN": sign_b, "Accept": "application/json", "Content-Type": "application/json"}
                
                self.log(f"REST Snapshot: Fetching balance from {path_bal}...")
                r_b = requests.get(f"https://api.gateio.ws{path_bal}", headers=headers_b, timeout=10, proxies=proxies)
                if r_b.status_code == 200:
                    accounts = r_b.json()
                    for acc in accounts:
                        if acc.get('currency') == 'USDT':
                            val = float(acc.get('available', 0))
                            self.log(f"REST Snapshot: USDT Balance: {val}")
                            self.balance_updated.emit(val)
                            break
                else:
                    self.log(f"REST Balance Error: {r_b.status_code} {r_b.text}")

                # 2. Fetch ALL Open Orders across all pairs
                path_orders = "/api/v4/spot/open_orders"
                ts = str(int(time.time()))
                msg_o = f"GET\n{path_orders}\n\n{hashlib.sha512(b'').hexdigest()}\n{ts}"
                sign_o = hmac.new(self.secret_key.encode('utf-8'), msg_o.encode('utf-8'), hashlib.sha512).hexdigest()
                headers_o = {"KEY": self.api_key, "Timestamp": ts, "SIGN": sign_o, "Accept": "application/json", "Content-Type": "application/json"}
                
                self.log(f"REST Snapshot: Fetching ALL open orders from {path_orders}...")
                r_o = requests.get(f"https://api.gateio.ws{path_orders}", headers=headers_o, timeout=10, proxies=proxies)
                
                if r_o.status_code == 200:
                    data = r_o.json()
                    total_found = 0
                    for group in data:
                        pair = group.get('currency_pair')
                        orders_list = group.get('orders', [])
                        if orders_list:
                            self.log(f"REST Snapshot: Found {len(orders_list)} orders for {pair}")
                        total_found += len(orders_list)
                        for o in orders_list:
                            oid = str(o.get('id'))
                            self.orders_map[oid] = {
                                'orderId': oid,
                                'price': float(o.get('price', 0)),
                                'vol': float(o.get('amount', 0)),
                                'side': 1 if o.get('side') == 'buy' else 3,
                                'symbol': pair,
                                'type': 'limit'
                            }
                    
                    if self.orders_map:
                        self.log(f"REST Snapshot: SUCCESS. Total {total_found} orders found across {len(data)} pairs.")
                        self.orders_updated.emit(list(self.orders_map.values()))
                    else:
                        self.log("REST Snapshot: No open orders found on account.")
                else:
                    self.log(f"REST Global Orders Error: {r_o.status_code} {r_o.text}")
        except Exception as e:
            self.log(f"REST Snapshot Error: {e}")

    def run(self):
        self._fetch_rest_snapshot()
        url = "wss://fx-ws.gateio.ws/v4/ws/usdt" if self.market_type == "futures" else "wss://api.gateio.ws/ws/v4/"
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                    phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)
                self.ws = websocket.WebSocketApp(url, on_message=self.on_message, on_open=self.on_open)
                self.ws.run_forever(ping_interval=20, ping_timeout=5, http_proxy_host=phost, http_proxy_port=pport, http_proxy_auth=pauth, proxy_type=ptype)
            except Exception as e:
                self.log(f"WS Loop error: {e}")
            if self.running: time.sleep(5)

    def stop(self):
        self.running = False
        if self.ws:
            import threading
            threading.Thread(target=self.ws.close, daemon=True).start()

class BitgetWorker(QThread):
    def __init__(self, symbol, signals, market_type="futures"):
        super().__init__()
        # Bitget symbol: BTCUSDT. Remove suffixes if present
        clean_symbol = symbol.upper()
        for suffix in ["_SPOT", "_FUTURES", "_PERP"]:
            if clean_symbol.endswith(suffix):
                clean_symbol = clean_symbol.replace(suffix, "")
        self.symbol = clean_symbol.replace("_", "")
        self.signals = signals
        self.market_type = market_type.lower()
        self.running = True
        self.ws = None
        self.proxy_url = None
        self.proxy_mode = None

    def on_message(self, ws, message):
        if not self.running: return
        try:
            data = json.loads(message)
            if data.get("event") == "subscribe": return
            if data.get("event") == "error":
                print(f"[BitgetWorker] WS ERROR: {data}")
                return
                
            arg = data.get("arg", {})
            channel = arg.get("channel")
            events = data.get("data", [])
            if not events: return

            if channel == "books":
                now = time.time()
                if not hasattr(self, '_last_depth_time'): self._last_depth_time = 0
                if now - self._last_depth_time >= 0.01:
                    for event in events:
                        bids = [[float(x[0]), float(x[1])] for x in event.get("bids", [])]
                        asks = [[float(x[0]), float(x[1])] for x in event.get("asks", [])]
                        if bids or asks:
                            self.signals.sec_depth_updated.emit({
                                "bids": bids, "asks": asks, "exchange": "BITGET",
                                "action": "update"
                            })
                    self._last_depth_time = now
            elif channel == "trade":
                if not hasattr(self, '_trade_buffer'): self._trade_buffer = []
                if not hasattr(self, '_last_trade_emit'): self._last_trade_emit = 0
                
                for t in events:
                    p = t.get('price')
                    sz = t.get('size')
                    if p is not None and sz is not None:
                        self._trade_buffer.append({
                            "p": p,
                            "v": abs(float(sz)),
                            "S": 1 if t.get('side') == 'buy' else 2,
                            "t": int(t.get('ts', time.time()*1000)),
                            "exchange": "BITGET"
                        })
                
                now = time.time()
                if now - self._last_trade_emit >= 0.01:
                    if self._trade_buffer:
                        self.signals.sec_trades_batch_received.emit(self._trade_buffer)
                        self._trade_buffer = []
                    self._last_trade_emit = now
        except Exception as e:
            print(f"[BitgetWorker] Msg Error: {e}")

    def on_open(self, ws):
        # Bitget V2 instType: USDT-FUTURES, SPOT
        inst_type = "USDT-FUTURES" if self.market_type == "futures" else "SPOT"
        sub_data = {
            "op": "subscribe",
            "args": [
                {"instType": inst_type, "channel": "books", "instId": self.symbol},
                {"instType": inst_type, "channel": "trade", "instId": self.symbol}
            ]
        }
        ws.send(json.dumps(sub_data))

    def run(self):
        url = "wss://ws.bitget.com/v2/ws/public"
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if self.proxy_url and self.proxy_mode in ["All Connections"]:
                    phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(url, on_message=self.on_message, on_open=self.on_open)
                self.ws.run_forever(
                    ping_interval=20, ping_timeout=5,
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e:
                print(f"[BitgetWorker] WS loop error: {e}")
            if self.running: time.sleep(2)

    def stop(self):
        self.running = False
        if self.ws:
            import threading
            threading.Thread(target=self.ws.close, daemon=True).start()
class BitgetPrivateWSWorker(QObject):
    balance_updated = pyqtSignal(float)
    orders_updated = pyqtSignal(list)
    order_removed = pyqtSignal()
    position_updated = pyqtSignal(dict)
    
    def __init__(self, api_key, secret_key, passphrase, symbol, market_type="futures"):
        super().__init__()
        self.api_key = api_key
        self.secret_key = secret_key
        self.passphrase = passphrase
        self.symbol = symbol.replace('_', '').upper()
        self.market_type = market_type.lower()
        self.running = False
        self.ws = None
        self.orders_map = {}
        self._total_balance = 0.0
        self._order_margins = {}
        self.proxy_url = None
        self.proxy_mode = None
        
    def log(self, text):
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        print(f"[{now}] [Bitget-PrivateWS-{self.market_type}] {text}")

    def _generate_signature(self, timestamp):
        message = str(timestamp) + "GET" + "/user/verify"
        mac = hmac.new(bytes(self.secret_key, encoding='utf8'), bytes(message, encoding='utf8'), digestmod=hashlib.sha256)
        return base64.b64encode(mac.digest()).decode('utf8')

    def start(self):
        if not self.api_key: return
        self.running = True
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        self.running = False
        if self.ws:
            import threading
            threading.Thread(target=self.ws.close, daemon=True).start()

    def _run(self):
        url = "wss://ws.bitget.com/v2/ws/private"
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                    phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(
                    url, on_open=self.on_open, on_message=self.on_message,
                    on_error=lambda ws, e: self.log(f"WS Error: {e}"),
                    on_close=lambda ws, c, m: self.log("WS Closed")
                )
                self.ws.run_forever(
                    ping_interval=20, ping_timeout=5,
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e:
                self.log(f"WS Runtime Error: {e}")
            if self.running: time.sleep(5)

    def on_open(self, ws):
        self.log("WS Connected, sending login...")
        timestamp = str(int(time.time() * 1000))
        sign = self._generate_signature(timestamp)
        login_msg = {
            "op": "login",
            "args": [{
                "apiKey": self.api_key,
                "passphrase": self.passphrase,
                "timestamp": timestamp,
                "sign": sign
            }]
        }
        ws.send(json.dumps(login_msg))
        
        # Start initial sync
        self.log("Starting initial REST data sync...")
        threading.Thread(target=self.fetch_initial_data, daemon=True).start()

    def on_message(self, ws, message):
        if not self.running: return
        try:
            data = json.loads(message)
            event = data.get('event')
            
            if event == 'login':
                if str(data.get('code')) == '0':
                    self.log("Login Success")
                    self.fetch_initial_data()
                    
                    inst_type = "USDT-FUTURES" if self.market_type == "futures" else "SPOT"
                    subs = [
                        {"instType": inst_type, "channel": "account", "coin": "default"},
                        {"instType": inst_type, "channel": "orders", "instId": "default"}
                    ]
                    if self.market_type == "futures":
                        subs.append({"instType": inst_type, "channel": "positions", "instId": "default"})
                    
                    self.log(f"Subscribing to private channels: {subs}")
                    ws.send(json.dumps({"op": "subscribe", "args": subs}))
                else:
                    self.log(f"Login Failed: {message}")
                return

            if event == 'subscribe':
                self.log(f"Subscribed Successfully: {data.get('arg', {})}")
                return
                
            if event == 'error':
                self.log(f"WS Error Event: {message}")
                return

            arg = data.get('arg', {})
            channel = arg.get('channel')
            items = data.get('data', [])
            if not items: return
            
            if channel == 'account':
                for item in items:
                    m_coin = (item.get('marginCoin') or item.get('coin') or '').upper()
                    if m_coin == 'USDT':
                        try:
                            # Use 'equity' as the solid base balance (stable total)
                            equity = item.get('equity') or item.get('usdtEquity') or item.get('available')
                            base_bal = float(equity or 0)
                            self._total_balance = base_bal
                            
                            # Local available = Equity - sum of our locally tracked order margins
                            avail = self._total_balance - sum(self._order_margins.values())
                            self.balance_updated.emit(avail)
                        except Exception as e:
                            self.log(f"Balance parsing error: {e}")
            elif channel == 'positions':
                for item in items:
                    item_sym = item.get('symbol', item.get('instId', ''))
                    if item_sym == self.symbol or not self.symbol or self.symbol == "DEFAULT":
                        try:
                            size = float(item.get('total', 0))
                            if size == 0:
                                self.position_updated.emit({})
                            else:
                                side_raw = item.get('holdSide', '').lower()
                                self.position_updated.emit({
                                    'entryPrice': float(item.get('openPriceAvg', 0)),
                                    'size': abs(size),
                                    'side': 1 if side_raw == 'long' else 2,
                                    'pnl': float(item.get('unrealizedPL', 0))
                                })
                        except Exception as e:
                            self.log(f"Position parsing error: {e}")
            elif channel == 'orders':
                for item in items:
                    item_sym = item.get('symbol', item.get('instId', ''))
                    if item_sym == self.symbol or not self.symbol or self.symbol == "DEFAULT":
                        oid = item.get('orderId')
                        status = item.get('status', '').lower()
                        if status in ['filled', 'cancelled', 'canceled']:
                            if oid in self._order_margins:
                                del self._order_margins[oid]
                                avail = self._total_balance - sum(self._order_margins.values())
                                self.balance_updated.emit(avail)
                            if oid in self.orders_map:
                                del self.orders_map[oid]
                                self.order_removed.emit()
                        else:
                            # Extract fields handling both v1/v2 possible formats
                            item_sym = item.get('instId') or item.get('symbol') or self.symbol
                            btn_side = item.get('side', '').lower()
                            # Bitget Spot V2: price might be in priceAvg
                            str_price = item.get('price') or item.get('priceAvg') or '0'
                            price = float(str_price)
                            # Bitget Spot: 'size' is USDT amount, token qty = size / price
                            usdt_amount = float(item.get('size') or 0)
                            size = (usdt_amount / price) if price > 0 else usdt_amount
                            
                            if oid not in self._order_margins and status in ['live', 'new', 'partially_filled']:
                                try:
                                    lev = float(item.get('leverage') or 10)
                                    if lev <= 0: lev = 10
                                    # Use 'notionalUsd' from RAW log for precision
                                    notional = float(item.get('notionalUsd') or (price * size))
                                    # Bitget margin formula: (Price*Size/Lev) + 0.2% fee reservation
                                    margin = (notional / lev) + (notional * 0.002)
                                    self._order_margins[oid] = margin
                                    avail = self._total_balance - sum(self._order_margins.values())
                                    self.balance_updated.emit(avail)
                                except: pass

                            self.orders_map[oid] = {
                                'orderId': oid,
                                'price': price,
                                'vol': size,
                                'side': 1 if btn_side == 'buy' else 3,
                                'symbol': item_sym,
                                'type': 'limit'
                            }
                self.orders_updated.emit(list(self.orders_map.values()))
        except Exception as e:
            self.log(f"on_message processing error: {e}")

    def fetch_initial_data(self):
        try:
            from universal_ladder.bitget_trader import BitgetTrader
            temp_trader = BitgetTrader(self.api_key, self.secret_key, self.passphrase, market_type=self.market_type)
            
            self.orders_map = {}
            
            # 1. Balance
            bal = temp_trader.get_balance()
            if bal > 0:
                self._total_balance = bal
                avail = self._total_balance - sum(self._order_margins.values())
                self.balance_updated.emit(avail)
                
            # 2. Open Orders
            # For Spot: pass None to try all-symbols fetch (see bitget_trader.get_open_orders)
            # For Futures: pass empty string to get all symbols
            fetch_sym = "" if self.market_type == "futures" else None
            orders = temp_trader.get_open_orders(fetch_sym)
            new_orders_map = {}
            if orders:
                self.log(f"Found {len(orders)} open Bitget {self.market_type} orders via REST")
                for o in orders:
                    if not isinstance(o, dict):
                        continue
                    oid = o.get('orderId')
                    btn_side = o.get('side', '').lower()
                    osym = o.get('symbol', o.get('instId', self.symbol))
                    
                    # Same logic: Bitget Spot V2 uses priceAvg for limit price, Futures uses price, fallback to presetPrice
                    str_price = o.get('price') or o.get('priceAvg') or o.get('presetPrice') or '0'
                    price = float(str_price if str_price else 0)
                    
                    # Bitget Spot: 'size' is USDT amount, token qty = size / price
                    usdt_amount = float(o.get('size') or 0)
                    size = (usdt_amount / price) if price > 0 else usdt_amount
                    
                    if oid not in self._order_margins:
                        try:
                            # Try to get leverage from order details if possible
                            lev = float(o.get('leverage') or 10)
                            if lev <= 0: lev = 10
                            notional = float(o.get('notionalUsd') or (price * size))
                            margin = (notional / lev) + (notional * 0.002)
                            self._order_margins[oid] = margin
                        except: pass
                        
                    self.log(f"  Order: {oid} | Symbol: {osym} | Side: {btn_side} | Price: {price} | Qty: {size}")
                    new_orders_map[oid] = {
                        'orderId': oid,
                        'price': price,
                        'vol': size,
                        'side': 1 if btn_side == 'buy' else 3,
                        'symbol': osym
                    }
                # Update map and notify UI
                self.orders_map = new_orders_map
                self.orders_updated.emit(list(self.orders_map.values()))
                avail = self._total_balance - sum(self._order_margins.values())
                self.balance_updated.emit(avail)
            self.orders_updated.emit(list(self.orders_map.values()))

            # 3. Position (Futures only)
            if self.market_type == "futures":
                pos = temp_trader.get_position(self.symbol)
                if pos and pos.get('size', 0) > 0:
                    self.position_updated.emit(pos)
                else:
                    self.position_updated.emit({})
        except Exception as e:
            self.log(f"fetch_initial_data error: {e}")

