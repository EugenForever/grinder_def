import json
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
try:
    from mexc_proto import PushDataV3ApiWrapper_pb2
except ImportError:
    PushDataV3ApiWrapper_pb2 = None
from urllib.parse import urlencode
import base64
from PyQt5.QtCore import QObject, QThread, pyqtSignal
from utils.helpers import parse_proxy_url

class DataSignals(QObject):
    depth_updated = pyqtSignal(dict)
    trade_received = pyqtSignal(dict)
    open_orders_updated = pyqtSignal(list)
    balance_updated = pyqtSignal(dict)
    # New signals for secondary exchange
    sec_depth_updated = pyqtSignal(dict)
    sec_trade_received = pyqtSignal(dict)
    avg_vol_updated = pyqtSignal(float)

class FastOrderWorker(QThread):
    order_done = pyqtSignal(str, int)
    
    def __init__(self, u_id, api_method="metascalp"):
        super().__init__()
        self.u_id = u_id
        self.api_method = api_method
        self.queue = queue.Queue()
        self.running = True
        self.trader = None

    def run(self):
        from universal_ladder.mexc_metascalp_trader import MetaScalpTrader
        from universal_ladder.mexc_futures_official_trader import MexcFuturesOfficialTrader
        from universal_ladder.binance_trader import BinanceFuturesTrader
        from universal_ladder.okx_trader import OKXTrader
        from universal_ladder.bybit_trader import BybitTrader
        from universal_ladder.gate_trader import GateTrader
        from universal_ladder.bitget_trader import BitgetTrader
        
        # Initialize traders
        print(f"[FastOrderWorker] api_method={self.api_method}")
        if self.api_method == 'official':
            self.mexc_trader = MexcFuturesOfficialTrader()
            print(f"[FastOrderWorker] Using MexcFuturesOfficialTrader (no u_id)")
        else:
            self.mexc_trader = MetaScalpTrader(self.u_id)
            print(f"[FastOrderWorker] Using MetaScalpTrader (u_id required)")
        self.mexc_trader.warmup() 
        
        self.binance_trader = BinanceFuturesTrader()
        if hasattr(self.binance_trader, 'warmup'): self.binance_trader.warmup()
        self.okx_trader = OKXTrader()
        if hasattr(self.okx_trader, 'warmup'): self.okx_trader.warmup()
        self.bybit_trader = BybitTrader()
        if hasattr(self.bybit_trader, 'warmup'): self.bybit_trader.warmup()
        
        self.gate_trader = GateTrader()
        self.bitget_trader = BitgetTrader()
        
        while self.running:
            try:
                task = self.queue.get(timeout=0.1)
                if not task: continue
                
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
                if hasattr(self, 'parent_win') and hasattr(self.parent_win, f"{exchange.lower()}_proxy_url"):
                    p_url = getattr(self.parent_win, f"{exchange.lower()}_proxy_url", "")
                    p_mode = getattr(self.parent_win, f"{exchange.lower()}_proxy_mode", "Disabled")
                    if p_url and p_mode in ["Private Only", "All Connections"]:
                        px = {"http": p_url, "https": p_url}
                        if hasattr(trader, 'session'): trader.session.proxies.update(px)
                        trader.proxies = px 
                    else:
                        if hasattr(trader, 'session'): trader.session.proxies = {}
                        trader.proxies = None

                # Update keys if needed
                if (exchange == 'BINANCE' or exchange == 'BINANCE_SPOT') and hasattr(self, 'parent_win'):
                    self.binance_trader.api_key = getattr(self.parent_win, 'binance_api_key', '')
                    self.binance_trader.secret_key = getattr(self.parent_win, 'binance_secret_key', '')
                elif exchange == 'OKX' and hasattr(self, 'parent_win'):
                    self.okx_trader.api_key = self.parent_win.okx_api_key
                    self.okx_trader.secret_key = self.parent_win.okx_secret_key
                    self.okx_trader.passphrase = self.parent_win.okx_passphrase
                elif exchange == 'BYBIT' and hasattr(self, 'parent_win'):
                    self.bybit_trader.api_key = self.parent_win.bybit_api_key
                    self.bybit_trader.secret_key = self.parent_win.bybit_secret_key
                elif exchange == 'GATE' and hasattr(self, 'parent_win'):
                    self.gate_trader.api_key = self.parent_win.gate_api_key
                    self.gate_trader.secret_key = self.parent_win.gate_secret_key
                elif exchange == 'BITGET' and hasattr(self, 'parent_win'):
                    self.bitget_trader.api_key = self.parent_win.bitget_api_key
                    self.bitget_trader.secret_key = self.parent_win.bitget_secret_key
                    self.bitget_trader.passphrase = self.parent_win.bitget_passphrase
                
                if t_type == 'LIMIT':
                    qty = task['vol']
                    if exchange in ['BINANCE', 'BITGET'] and hasattr(self, 'parent_win'):
                        qty = qty * self.parent_win.contract_multiplier
                    
                    # For Gate Spot/Futures, we allow fractional amounts in some contexts,
                    # but root core/workers.py is often used for Futures.
                    # HOWEVER, since we're fixing the "Not enough balance" in Spot,
                    # and Gate Futures also accepts fractional sizes in some cases,
                    # we'll remove the forced int(qty) here too.
                    pass
                        
                    res = trader.place_order(task['symbol'], task['price'], qty, task['side'])
                elif t_type == 'MARKET':
                    qty = task['vol']
                    if exchange in ['BINANCE', 'BITGET'] and hasattr(self, 'parent_win'):
                        qty = qty * self.parent_win.contract_multiplier
                    
                    # (Removed int(qty) cast)
                    pass
                        
                    res = trader.place_market_order(task['symbol'], qty, task['side'])
                elif t_type == 'CANCEL_ALL':
                    res = trader.cancel_all(task['symbol'])
                    # Gate.io returns a list, wrap it for consistency
                    if isinstance(res, list):
                        res = {'success': True, 'data': res, 'profile': {'total_ms': 0}}
                elif t_type == 'WARMUP':
                    if hasattr(trader, 'warmup'): trader.warmup()
                    continue 
                else: continue
                
                dt = res.get('profile', {}).get('total_ms', 0)
                self.order_done.emit(json.dumps(res), int(dt))
            except queue.Empty:
                continue
            except Exception as e:
                print(f"[FastOrderWorker] Error: {e}")

    def stop(self):
        self.running = False
        self.wait()



class PrivateWSWorker(QObject):
    balance_updated = pyqtSignal(float)
    orders_updated = pyqtSignal(list)
    order_activated = pyqtSignal(str, float, int)
    order_removed = pyqtSignal(str)
    position_updated = pyqtSignal(dict)
    msg_signal = pyqtSignal(str)
    
    def __init__(self, api_key, secret_key, symbol):
        super().__init__()
        self.api_key = api_key
        self.secret_key = secret_key
        self.symbol = symbol
        self.running = False
        self.ws = None
        self.orders_map = {}
        
    def log(self, text):
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        # print(f"[{now}] [PrivateWS] {text}")
        
    def start(self):
        self.running = True
        threading.Thread(target=self._run, daemon=True).start()
        threading.Thread(target=self._ping_loop, daemon=True, name="PrivateWS-Ping").start()

    def _ping_loop(self):
        while self.running:
            time.sleep(15) 
            if self.ws and getattr(self.ws, 'sock', None) and self.ws.sock.connected:
                try:
                    self.ws.send(json.dumps({"id": int(time.time()), "method": "ping"}))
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
            if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                    proxies = {"http": self.proxy_url, "https": self.proxy_url}

            base_url = "https://api.mexc.com"

            # Orders
            ts = int(time.time() * 1000)
            params = {"symbol": self.symbol}
            query_string = urlencode(sorted(params.items()))
            payload = f"{self.api_key}{ts}{query_string}"
            sign = hmac.new(self.secret_key.encode(), payload.encode(), hashlib.sha256).hexdigest()
            
            headers = {
               "ApiKey": self.api_key, 
               "Request-Time": str(ts), 
               "Signature": sign,
               "Content-Type": "application/json",
               "User-Agent": "Mozilla/5.0"
            }

            try:
                r = requests.get(f"{base_url}/api/v1/private/order/list/open_orders", params=params, headers=headers, timeout=5, proxies=proxies)
                if r.status_code == 200:
                    data = r.json()
                    if data.get("success"):
                        orders = data.get("data", [])
                        for o in orders:
                            o['symbol'] = o.get('symbol', o.get('s', self.symbol))
                            o['type'] = 'limit'
                            self.orders_map[str(o.get('orderId', o.get('id', '')))] = o
            except Exception as e:
                self.log(f"Snapshot Open Orders error: {e}")

            # Plan Orders
            try:
                params_plan = {"symbol": self.symbol, "states": 1, "page_num": 1, "page_size": 100}
                ts = int(time.time() * 1000)
                query_string = urlencode(sorted(params_plan.items()))
                payload = f"{self.api_key}{ts}{query_string}"
                headers["Request-Time"] = str(ts)
                headers["Signature"] = hmac.new(self.secret_key.encode(), payload.encode(), hashlib.sha256).hexdigest()
                r_plan = requests.get(f"{base_url}/api/v1/private/planorder/list/orders", params=params_plan, headers=headers, timeout=5, proxies=proxies)
                if r_plan.status_code == 200:
                    data = r_plan.json()
                    if data.get("success"):
                        for o in data.get("data", []):
                            o['symbol'] = o.get('symbol', o.get('s', self.symbol))
                            trigger_price = o.get('triggerPrice')
                            if trigger_price is not None and float(trigger_price) > 0:
                                o['price'] = float(trigger_price)
                                side = o.get('side', 0)
                                trigger_type = o.get('triggerType', 2)
                                is_market = o.get('orderType', 5) == 5
                                if side in [2, 4]:
                                    # 4=Close Short, 2=Close Long
                                    # For Short (4), trigger_type=1 (>=) is Stop Loss.
                                    # For Long (2), trigger_type=2 (<=) is Stop Loss.
                                    if (side == 4 and trigger_type == 1) or (side == 2 and trigger_type == 2):
                                        o['type'] = 'stop_market' if is_market else 'stop'
                                    else:
                                        o['type'] = 'take_profit_market' if is_market else 'take_profit'
                                else:
                                    o['type'] = 'plan_order'
                            else:
                                o['type'] = 'plan_order'
                            self.orders_map[str(o.get('orderId', o.get('id', '')))] = o
            except Exception as e:
                self.log(f"Snapshot Plan Orders error: {e}")

            # Stop Orders
            try:
                params_stop = {"symbol": self.symbol, "isFinished": 0, "page_num": 1, "page_size": 100}
                ts = int(time.time() * 1000)
                query_string = urlencode(sorted(params_stop.items()))
                payload = f"{self.api_key}{ts}{query_string}"
                headers["Request-Time"] = str(ts)
                headers["Signature"] = hmac.new(self.secret_key.encode(), payload.encode(), hashlib.sha256).hexdigest()
                r_stop = requests.get(f"{base_url}/api/v1/private/stoporder/list/orders", params=params_stop, headers=headers, timeout=5, proxies=proxies)
                if r_stop.status_code == 200:
                    data = r_stop.json()
                    if data.get("success"):
                        for o in data.get("data", []):
                            o['symbol'] = o.get('symbol', o.get('s', self.symbol))
                            tp_price = o.get('takeProfitPrice')
                            sl_price = o.get('stopLossPrice')
                            
                            if tp_price is not None and float(tp_price) > 0:
                                o['price'] = float(tp_price)
                                o['type'] = 'take_profit'
                            elif sl_price is not None and float(sl_price) > 0:
                                o['price'] = float(sl_price)
                                o['type'] = 'stop'
                            else:
                                o['price'] = float(o.get('triggerPrice', o.get('stopPrice', 0)))
                                o['type'] = 'stop'
                                
                            pos_type = o.get('positionType', 1)
                            # Long position closing order -> Sell (3), Short -> Buy (1)
                            # Sometimes MEXC just gives 'side'. If 'side' exists, use it mapping: (2->3, 4->1, 1->1, 3->3)
                            if 'side' in o:
                                s = o.get('side')
                                o['side'] = 3 if s in [2, 3] else 1
                            else:
                                o['side'] = 3 if pos_type == 1 else 1
                            
                            oid = str(o.get('id', o.get('stopPlanOrderId', o.get('orderId', ''))))
                            self.orders_map[oid] = o
            except Exception as e:
                self.log(f"Snapshot Stop Orders error: {e}")

            self.orders_updated.emit(list(self.orders_map.values()))
            
            # Asset
            ts = int(time.time() * 1000)
            params_bal = {"currency": "USDT"}
            query_string = urlencode(sorted(params_bal.items()))
            payload = f"{self.api_key}{ts}{query_string}"
            sign = hmac.new(self.secret_key.encode(), payload.encode(), hashlib.sha256).hexdigest()
            headers["Request-Time"] = str(ts)
            headers["Signature"] = sign
            r = requests.get(f"{base_url}/api/v1/private/account/assets", params=params_bal, headers=headers, timeout=5, proxies=proxies)
            if r.status_code == 200:
                data = r.json()
                if data.get("success") and data.get("data"):
                    for asset in data["data"]:
                         if asset.get("currency") == "USDT":
                             self.balance_updated.emit(float(asset.get("availableBalance", 0)))
                             break
            # Position — fetch ALL positions (no symbol filter)
            ts = int(time.time() * 1000)
            params_pos = {}  # No symbol = all positions
            query_string = urlencode(sorted(params_pos.items()))
            payload = f"{self.api_key}{ts}{query_string}"
            sign = hmac.new(self.secret_key.encode(), payload.encode(), hashlib.sha256).hexdigest()
            headers["Request-Time"] = str(ts)
            headers["Signature"] = sign
            r = requests.get(f"{base_url}/api/v1/private/position/open_positions", params=params_pos, headers=headers, timeout=5, proxies=proxies)
            if r.status_code == 200:
                data = r.json()
                if data.get("success") and data.get("data"):
                    for p in data["data"]:
                        # Emit ALL positions — the receiver will filter by symbol
                        self.position_updated.emit(p)
        except Exception as e:
            self.log(f"Snapshot error: {e}")

    def _run(self):
        self._fetch_snapshot()
        while self.running:
            try:
                self.ws = websocket.WebSocketApp(
                    "wss://contract.mexc.com/edge",
                    on_open=self.on_open,
                    on_message=self.on_message,
                    on_error=self.on_error,
                    on_close=self.on_close
                )
                phost, pport, pauth, ptype = None, None, None, None
                if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                    if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                        phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws.run_forever(
                    ping_interval=15, ping_timeout=5,
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e:
                self.log(f"WS Error: {e}")
            time.sleep(3)

    def on_open(self, ws):
        req_time = int(time.time() * 1000)
        signature = self._get_sign(req_time)
        login_msg = {
            "method": "login",
            "param": {"apiKey": self.api_key, "reqTime": req_time, "signature": signature}
        }
        ws.send(json.dumps(login_msg))

    def on_message(self, ws, message):
        if not self.running: return
        try:
            msg = json.loads(message)
            channel = msg.get("channel", "")
            data = msg.get("data", {})
            
            if channel == "rs.login":
                if data == "success":
                    ws.send(json.dumps({
                        "method": "personal.filter",
                        "param": {"filters": [{"filter": "position"}, {"filter": "order"}, {"filter": "asset"}, {"filter": "plan.order"}, {"filter": "stop.order"}]}
                    }))

            if channel in ["push.personal.order", "push.personal.plan.order", "push.personal.stop.order"]:
                if isinstance(data, dict):
                    oid = str(data.get('orderId', data.get('id', '')))
                    state = data.get('state')
                    
                    if state in [3, 4, 5]:
                         if oid in self.orders_map: 
                             del self.orders_map[oid]
                             self.order_removed.emit(str(oid))
                         self.orders_updated.emit(list(self.orders_map.values()))
                         # Skip further processing for cancelled/finished
                         pass
                    else:
                        data['symbol'] = data.get('symbol', data.get('s', self.symbol))
                        
                        tp_price = data.get('takeProfitPrice')
                        sl_price = data.get('stopLossPrice')
                        trigger_price = data.get('triggerPrice', data.get('stopPrice'))
                        
                        o_price = 0.0
                        o_type = 'limit'
                        o_side = data.get('side')
                        
                        if tp_price is not None and float(tp_price) > 0:
                            o_price = float(tp_price)
                            o_type = 'take_profit'
                            pos_type = data.get('positionType', 1)
                            o_side = 3 if pos_type == 1 else 1
                        elif sl_price is not None and float(sl_price) > 0:
                            o_price = float(sl_price)
                            o_type = 'stop'
                            pos_type = data.get('positionType', 1)
                            o_side = 3 if pos_type == 1 else 1
                        elif trigger_price is not None and float(trigger_price) > 0:
                            o_price = float(trigger_price)
                            trigger_type = data.get('triggerType', 2)
                            is_market = data.get('orderType', 5) == 5
                            
                            if channel == "push.personal.stop.order":
                                stop_type = data.get('stopType', 1)
                                o_type = 'stop_market' if is_market and stop_type == 1 else ('take_profit_market' if is_market else ('stop' if stop_type == 1 else 'take_profit'))
                            else:
                                if o_side in [2, 4]:
                                    if (o_side == 4 and trigger_type == 1) or (o_side == 2 and trigger_type == 2):
                                        o_type = 'stop_market' if is_market else 'stop'
                                    else:
                                        o_type = 'take_profit_market' if is_market else 'take_profit'
                                else:
                                    o_type = 'plan_order'
                        
                        if o_price > 0:
                            data['type'] = o_type
                            data['price'] = o_price
                            if o_side is not None:
                                # Map MEXC side (1 OpenL, 2 CloseL, 3 OpenS, 4 CloseS) -> local (1 Buy, 3 Sell)
                                data['side'] = 3 if o_side in [2, 3] else 1
                            else:
                                pos_type = data.get('positionType', 1)
                                data['side'] = 3 if pos_type == 1 else 1
                            
                            self.orders_map[oid] = data
                        elif state == 2:
                            if 'symbol' not in data:
                                data['symbol'] = data.get('s', self.symbol)
                            data['type'] = 'limit'
                            self.orders_map[oid] = data
                            try:
                                px = float(data.get('price', 0))
                                sd = int(data.get('side', 0))
                                self.order_activated.emit(str(oid), px, sd)
                            except Exception as e:
                                print(f"[MEXCPrivateWS(core)] order_activated emit error: {e}")
                        self.orders_updated.emit(list(self.orders_map.values()))

            if channel == "push.personal.asset":
                if "currency" in data and data["currency"] == "USDT" and "availableBalance" in data:
                    self.balance_updated.emit(float(data["availableBalance"]))
            
            if "position" in channel:
                if 'symbol' not in data:
                    data['symbol'] = data.get('s', self.symbol)
                if 'v' in data: # Common MEXC Futures field for size
                    data['size'] = abs(float(data.get('v', 0)))
                elif 'pos' in data: # OKX or other possible generic use
                    data['size'] = abs(float(data.get('pos', 0)))
                self.position_updated.emit(data)
                
        except Exception as e:
            self.log(f"Msg error: {e}")

    def on_error(self, ws, error): self.log(f"WS Error: {error}")
    def on_close(self, ws, code, msg): self.log(f"WS Closed: {code} {msg}")
    def stop(self):
        self.running = False
        if self.ws:
            import threading
            threading.Thread(target=self.ws.close, daemon=True).start()

    def set_symbol(self, symbol):
        """Update symbol and re-fetch position snapshot."""
        self.symbol = symbol
        threading.Thread(target=self._fetch_snapshot, daemon=True).start()

class MexcSpotPrivateWSWorker(QObject):
    balance_updated = pyqtSignal(float)
    orders_updated = pyqtSignal(list)
    order_activated = pyqtSignal(str, float, int)
    order_removed = pyqtSignal(str)
    position_updated = pyqtSignal(dict)
    
    def __init__(self, api_key, secret_key, symbol):
        super().__init__()
        self.api_key = api_key
        self.secret_key = secret_key
        self.symbol = symbol.replace('_', '')
        self.running = False
        self.ws = None
        self.orders_map = {}
        
    def log(self, text):
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        print(f"[{now}] [SpotPrivateWS] {text}")
        
    def start(self):
        self.running = True
        threading.Thread(target=self._run, daemon=True).start()
        threading.Thread(target=self._ping_loop, daemon=True, name="SpotPrivateWS-Ping").start()

    def _ping_loop(self):
        while self.running:
            time.sleep(20) 
            if self.ws and getattr(self.ws, 'sock', None) and self.ws.sock.connected:
                try:
                    self.ws.send(json.dumps({"method": "PING"}))
                except Exception as e:
                    self.log(f"Ping send error: {e}")

    def _get_sign(self, req_time):
        sign_str = f"{self.api_key}{req_time}"
        return hmac.new(self.secret_key.encode(), sign_str.encode(), hashlib.sha256).hexdigest()

    def _fetch_snapshot(self):
        if not self.api_key or not self.secret_key: return
        try:
            # 1. Open Orders
            ts = int(time.time() * 1000)
            params = {"symbol": self.symbol, "timestamp": ts, "recvWindow": 5000}
            query_string = urlencode(sorted(params.items()))
            signature = hmac.new(self.secret_key.encode('utf-8'), query_string.encode('utf-8'), hashlib.sha256).hexdigest()
            headers = {"X-MEXC-APIKEY": self.api_key}
            
            # Apply proxies to snapshots
            proxies = None
            if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                    proxies = {"http": self.proxy_url, "https": self.proxy_url}

            url = f"https://api.mexc.com/api/v3/openOrders?{query_string}&signature={signature}"
            r = requests.get(url, headers=headers, timeout=5, proxies=proxies)
            
            if r.status_code == 200:
                orders = r.json()
                if isinstance(orders, list):
                    self.orders_map = {}
                    for o in orders:
                        oid = str(o['orderId'])
                        self.orders_map[oid] = {
                            'orderId': oid,
                            'price': float(o['price']),
                            'vol': float(o['origQty']),
                            'side': 1 if o['side'] == 'BUY' else 3,
                            'type': o['type']
                        }
                    self.orders_updated.emit(list(self.orders_map.values()))

            # 2. Account (Balance)
            ts = int(time.time() * 1000)
            params = {"timestamp": ts, "recvWindow": 5000}
            query_string = urlencode(sorted(params.items()))
            signature = hmac.new(self.secret_key.encode('utf-8'), query_string.encode('utf-8'), hashlib.sha256).hexdigest()
            url = f"https://api.mexc.com/api/v3/account?{query_string}&signature={signature}"
            r = requests.get(url, headers=headers, timeout=5, proxies=proxies)
            if r.status_code == 200:
                data = r.json()
                for b in data.get("balances", []):
                    if b.get("asset") == "USDT":
                        self.balance_updated.emit(float(b.get("free", 0)))
                        break
            
            # Spot doesn't have positions
            self.position_updated.emit({})
        except Exception as e:
            self.log(f"Snapshot error: {e}")

    def _run(self):
        self._fetch_snapshot()
        url = "wss://wbs-api.mexc.com/ws"
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                    if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                        phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(url, on_open=self.on_open, on_message=self.on_message, on_error=self.on_error, on_close=self.on_close)
                self.ws.run_forever(
                    ping_interval=15, ping_timeout=5,
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e:
                self.log(f"WS Error: {e}")
            time.sleep(3)

    def on_open(self, ws):
        req_time = int(time.time() * 1000)
        signature = self._get_sign(req_time)
        sub_msg = {
            "method": "SUBSCRIPTION",
            "params": ["spot@private.account.v3.api", "spot@private.orders.v3.api"],
            "apiKey": self.api_key,
            "reqTime": req_time,
            "signature": signature
        }
        ws.send(json.dumps(sub_msg))

    def on_message(self, ws, message):
        if not self.running: return
        try:
            msg = json.loads(message)
            channel = msg.get("c", "")
            data = msg.get("d", {})
            
            if channel == "spot@private.account.v3.api":
                if data.get("a") == "USDT":
                    self.balance_updated.emit(float(data.get("f", 0)))
            elif channel == "spot@private.orders.v3.api":
                oid = str(data.get("i"))
                status = int(data.get("s", 0))
                if status in [2, 4, 5]:
                    if oid in self.orders_map:
                        del self.orders_map[oid]
                        self.order_removed.emit(str(oid))
                elif status in [1, 3]:
                    side_code = data.get("S")
                    px = float(data.get("p", 0))
                    vol = float(data.get("v", 0))
                    self.orders_map[oid] = {
                        'orderId': oid, 
                        'price': px, 
                        'vol': vol, 
                        'side': 1 if side_code == 1 else 3,
                        'symbol': data.get('s'),
                        'type': 'limit'
                    }
                    self.order_activated.emit(str(oid), px, 1 if side_code == 1 else 3)
                self.orders_updated.emit(list(self.orders_map.values()))
        except Exception as e:
            self.log(f"Msg error: {e}")

    def on_error(self, ws, error): self.log(f"WS Error: {error}")
    def on_close(self, ws, code, msg): self.log(f"WS Closed: {code} {msg}")
    def stop(self):
        self.running = False
        if self.ws:
            threading.Thread(target=self.ws.close, daemon=True).start()


class OKXSpotPrivateWSWorker(QObject):
    balance_updated = pyqtSignal(float)
    orders_updated = pyqtSignal(list)
    position_updated = pyqtSignal(dict)
    
    def __init__(self, api_key, secret_key, passphrase, symbol):
        super().__init__()
        self.api_key = api_key
        self.secret_key = secret_key
        self.passphrase = passphrase
        self.symbol = symbol.replace('_', '-').upper()
        self.running = False
        self.ws = None
        self.orders_map = {}
        
    def log(self, text):
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        print(f"[{now}] [OKXSpotWS] {text}")

    def _generate_signature(self, timestamp, method, request_path):
        message = str(timestamp) + method + request_path
        mac = hmac.new(bytes(self.secret_key, encoding='utf8'), bytes(message, encoding='utf8'), digestmod=hashlib.sha256)
        return base64.b64encode(mac.digest()).decode('utf8')

    def start(self):
        self.running = True
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        self.running = False
        if self.ws: self.ws.close()

    def _fetch_snapshot(self):
        if not self.api_key or not self.secret_key: return
        self.log(f"Fetching SPOT snapshot for all symbols via REST...")
        try:
            timestamp = datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'
            method = "GET"
            request_path = "/api/v5/trade/orders-pending?instType=SPOT"
            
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
            self.log(f"SPOT snapshot response status: {r.status_code}")
            if r.status_code == 200:
                data = r.json()
                self.log(f"SPOT snapshot data code: {data.get('code')}")
                if data.get("code") == "0":
                    items = data.get("data", [])
                    self.log(f"Found {len(items)} open SPOT orders")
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
                if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                    if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                        phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(url, on_open=self.on_open, on_message=self.on_message)
                self.ws.run_forever(
                    ping_interval=20, ping_timeout=5,
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e:
                self.log(f"WS Error: {e}")
            if self.running: time.sleep(5)

    def on_open(self, ws):
        timestamp = str(int(time.time()))
        signature = self._generate_signature(timestamp, "GET", "/users/self/verify")
        login_msg = {
            "op": "login",
            "args": [{"apiKey": self.api_key, "passphrase": self.passphrase, "timestamp": timestamp, "sign": signature}]
        }
        ws.send(json.dumps(login_msg))

    def on_message(self, ws, message):
        if not self.running: return
        try:
            data = json.loads(message)
            event = data.get('event')
            if event == 'login':
                if data.get('code') == '0':
                    ws.send(json.dumps({"op": "subscribe", "args": [{"channel": "account"}, {"channel": "orders", "instType": "SPOT"}]}))
                return
            
            arg = data.get('arg', {})
            channel = arg.get('channel')
            items = data.get('data', [])
            
            if channel == 'account':
                for item in items:
                    for bal in item.get('details', []):
                        if bal.get('ccy') == 'USDT':
                            self.balance_updated.emit(float(bal.get('availEquiv', 0) or bal.get('availBal', 0)))
            elif channel == 'orders':
                for o in items:
                    if o.get('instType') != 'SPOT': continue
                    oid = o.get('ordId')
                    state = o.get('state')
                    if state in ['filled', 'canceled']:
                        if oid in self.orders_map:
                            del self.orders_map[oid]
                    else:
                        self.orders_map[oid] = {
                            'orderId': oid, 'price': float(o.get('px', 0)), 'vol': float(o.get('sz', 0)),
                            'side': 1 if o.get('side') == 'buy' else 3
                        }
                self.orders_updated.emit(list(self.orders_map.values()))
        except Exception as e:
            self.log(f"Msg error: {e}")

class GateSpotPrivateWSWorker(QObject):
    balance_updated = pyqtSignal(float)
    orders_updated = pyqtSignal(list)
    order_removed = pyqtSignal()
    position_updated = pyqtSignal(dict)
    
    def __init__(self, api_key, secret_key, symbol):
        super().__init__()
        self.api_key = api_key
        self.secret_key = secret_key
        # Gate symbol cleaning: enforce underscore for Spot
        clean_symbol = symbol.upper()
        for suffix in ["_SPOT", "_FUTURES", "_PERP"]:
            if clean_symbol.endswith(suffix):
                clean_symbol = clean_symbol.replace(suffix, "")
        
        if '_' not in clean_symbol and clean_symbol.endswith('USDT'):
            self.symbol = clean_symbol[:-4] + '_' + clean_symbol[-4:]
        else:
            self.symbol = clean_symbol
            
        self.running = False
        self.ws = None
        self.orders_map = {}
        
    def log(self, text):
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        print(f"[{now}] [GateSpotWS] {text}")

    def start(self):
        self.log(f"start() called. Key present: {bool(self.api_key)}. Symbol: {self.symbol}")
        if not self.api_key: 
            self.log("API Key missing, cannot start.")
            return
        self.running = True
        # 1. Fetch initial balance and orders via REST
        threading.Thread(target=self._fetch_rest_snapshot, daemon=True).start()
        # 2. Start WebSocket thread
        threading.Thread(target=self._run, daemon=True).start()

    def _fetch_rest_snapshot(self):
        """Fetch initial balance and open orders via REST to show state immediately"""
        self.log(f"REST Snapshot: Starting for {self.symbol}...")
        try:
            proxies = None
            if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                    proxies = {"http": self.proxy_url, "https": self.proxy_url}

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
                # Response is a list of groups: [{"currency_pair": "BTC_USDT", "orders": [...]}, ...]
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
            import traceback
            traceback.print_exc()

    def stop(self):
        self.running = False
        if self.ws: self.ws.close()

    def _run(self):
        url = "wss://api.gateio.ws/ws/v4/"
        self.log(f"Starting WS Thread, URL: {url}")
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                    if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                        phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(url, on_open=self.on_open, on_message=self.on_message, on_error=self.on_ws_error)
                self.ws.run_forever(
                    ping_interval=20, ping_timeout=5,
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e:
                self.log(f"WS Exception in run loop: {e}")
            if self.running: 
                self.log("WS Reconnecting in 5s...")
                time.sleep(5)

    def on_ws_error(self, ws, error):
        self.log(f"WS Error Event: {error}")

    def on_open(self, ws):
        try:
            self.log("WebSocket Connected. Sending subscriptions...")
            # Use 2s offset to avoid 'timestamp too new' errors on Gate V4
            ts = int(time.time()) - 2
            # Gate Spot Auth
            def send_sub(channel, payload):
                msg_str = f"channel={channel}&event=subscribe&time={ts}"
                sign = hmac.new(self.secret_key.encode('utf-8'), msg_str.encode('utf-8'), hashlib.sha512).hexdigest()
                msg = {
                    "time": ts, "channel": channel, "event": "subscribe", "payload": payload,
                    "auth": {"method": "api_key", "KEY": self.api_key, "SIGN": sign}
                }
                self.log(f"Subscription for {channel}: {payload}")
                ws.send(json.dumps(msg))

            # Sub orders and balances
            self.log("Subscribing to spot.orders for ['!all'] and spot.balances for ['USDT']")
            send_sub("spot.orders", ["!all"])
            send_sub("spot.balances", ["USDT"])
        except Exception as e:
            self.log(f"on_open Error: {e}")

    def on_message(self, ws, message):
        if not self.running: return
        try:
            self.log(f"RAW Msg: {message[:150]}")
            data = json.loads(message)
            channel = data.get('channel')
            event = data.get('event')
            result = data.get('result')
            
            # Subscriptions usually have result but no 'update' event initially
            if not result: return
            if event == 'subscribe':
                self.log(f"Subscription Success for {channel}")
                return
            
            if channel == 'spot.balances':
                items = result if isinstance(result, list) else [result]
                for b in items:
                    if b.get('currency') == 'USDT':
                        # Spot balance update uses 'available' and 'locked'
                        val = float(b.get('available', 0))
                        self.balance_updated.emit(val)
            elif channel == 'spot.orders':
                items = result if isinstance(result, list) else [result]
                updated = False
                for o in items:
                    # Removed local filter for centralized operation
                    # if sym != self.symbol: continue
                    
                    oid = str(o.get('id'))
                    status = o.get('status') # closed/open/cancelled
                    event = o.get('event', '') # put/update/finish
                    
                    # self.log(f"Order Event: {event}, status: {status}, id: {oid}")

                    # Logic for removing finished orders
                    if status in ['closed', 'cancelled', 'expired'] or event == 'finish':
                        if oid in self.orders_map:
                            del self.orders_map[oid]
                            self.order_removed.emit()
                            updated = True
                            # self.log(f"Order {oid} REMOVED")
                    else:
                        # Logic for adding or updating orders
                        sz = float(o.get('amount', 0))
                        price = float(o.get('price', 0))
                        self.orders_map[oid] = {
                            'orderId': oid, 'price': price, 'vol': sz,
                            'side': 1 if o.get('side') == 'buy' else 3,
                            'symbol': o.get('currency_pair'),
                            'type': 'limit'
                        }
                        updated = True
                        # self.log(f"Order {oid} ADDED/UPDATED at {price}")
                
                if updated or channel == 'spot.orders': # Always emit for the channel to sync
                    self.log(f"Emitting {len(self.orders_map)} active orders for {self.symbol}")
                    self.orders_updated.emit(list(self.orders_map.values()))
        except Exception as e:
            self.log(f"Msg error: {e}. Message: {message[:200]}")

class BinancePrivateWSWorker(QObject):
    balance_updated = pyqtSignal(float)
    orders_updated = pyqtSignal(list)
    order_removed = pyqtSignal()
    position_updated = pyqtSignal(dict)
    
    def __init__(self, api_key, secret_key, symbol):
        super().__init__()
        self.api_key = api_key
        self.secret_key = secret_key
        self.symbol = symbol.replace("_", "")
        self.running = False
        self.ws = None
        self.orders_map = {}
        self.session = self._init_session()

    def _init_session(self):
        if curl_requests:
            try:
                s = curl_requests.Session(impersonate="chrome120", http_version=2, verify=False, trust_env=False)
                s.headers.update({"X-MBX-APIKEY": self.api_key or "", "Content-Type": "application/x-www-form-urlencoded"})
                return s
            except Exception as e:
                print(f"[BinanceWS] Session init error: {e}")
        s = requests.Session()
        s.headers.update({"X-MBX-APIKEY": self.api_key or ""})
        return s

    def log(self, text):
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        # print(f"[{now}] [BinanceWS] {text}")
        
    def _get_listen_key(self):
        base_urls = ["https://fapi.binance.com", "https://api1.binance.com", "https://api2.binance.com", "https://api3.binance.com"]
        for base_url in base_urls:
            try:
                url = f"{base_url}/fapi/v1/listenKey"
                proxies = None
                if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                    if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                        proxies = {"http": self.proxy_url, "https": self.proxy_url}
                
                # Use the session for consistency
                if proxies: self.session.proxies = proxies
                r = self.session.post(url, timeout=5, data="")
                    
                if r.status_code == 200: 
                    self.log(f"ListenKey success from {base_url}")
                    return r.json().get("listenKey")
                self.log(f"ListenKey failed from {base_url}. Status: {r.status_code}")
            except Exception as e:
                self.log(f"ListenKey error from {base_url}: {e}")
        return None

    def set_symbol(self, symbol):
        if not symbol: return
        new_symbol = symbol.replace("_", "").replace("-", "").upper()
        if self.symbol != new_symbol:
            self.symbol = new_symbol
            print(f"[BinancePrivateWS(core)] Symbol set to: {self.symbol}")
            if self.running:
                threading.Thread(target=self._fetch_initial_data, daemon=True).start()

    def _sync_binance_time(self):
        try:
            if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                self.session.proxies = {"http": self.proxy_url, "https": self.proxy_url}
            r = self.session.get("https://api.binance.com/api/v3/time", timeout=5)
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
                    self.session.put("https://fapi.binance.com/fapi/v1/listenKey", timeout=5)
                except Exception as e:
                    print(f"[BinancePrivateWS(core)] keep_alive error: {e}")

    def stop(self):
        self.running = False
        if self.ws: self.ws.close()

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
            # Apply proxies
            proxies = None
            if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                    proxies = {"http": self.proxy_url, "https": self.proxy_url}
                    self.session.proxies = proxies

            r = self.session.get("https://fapi.binance.com/fapi/v2/account", params=params, timeout=5)
            if r.status_code == 200:
                data = r.json()
                for b in data.get('assets', []):
                    if b.get('asset') == 'USDT':
                        val = float(b.get('walletBalance', 0))
                        self.balance_updated.emit(val)
                        self.log(f"Balance updated: {val} USDT")
                
                for p in data.get('positions', []):
                    size = float(p.get('positionAmt', 0))
                    if size != 0:
                        self.position_updated.emit({
                            'symbol': p.get('symbol'),
                            'entryPrice': float(p.get('entryPrice', 0)),
                            'size': abs(size),
                            'side': 1 if size > 0 else 2,
                            'pnl': float(p.get('unrealizedProfit', 0))
                        })
            else:
                self.log(f"Account fetch failed! Status: {r.status_code}, Body: {r.text}")
            
            # Open Orders Snapshot (Fetch ALL symbols) - Moved OUTSIDE the account else block
            r_orders = self.session.get("https://fapi.binance.com/fapi/v1/openOrders", params=params, timeout=5)
            if r_orders.status_code == 200:
                orders = r_orders.json()
                self.orders_map = {}
                for o in orders:
                    oid = str(o['orderId'])
                    self.orders_map[oid] = {
                        'orderId': oid, 'price': float(o['price']), 'vol': float(o['origQty']), 
                        'side': 1 if o['side'] == 'BUY' else 3,
                        'symbol': o.get('symbol'),
                        'type': 'limit'
                    }
                
                # Fetch ALGO orders as well
                params_algo = {'timestamp': params['timestamp'], 'algoType': 'CONDITIONAL'}
                params_algo['signature'] = self._get_signature(urlencode(params_algo))
                r_algo = self.session.get("https://fapi.binance.com/fapi/v1/openAlgoOrders", params=params_algo, timeout=5)
                if r_algo.status_code == 200:
                    algo_res = r_algo.json()
                    algo_orders = algo_res if isinstance(algo_res, list) else algo_res.get('orders', [])
                    for o in algo_orders:
                        oid = str(o['algoId'])
                        self.orders_map[oid] = {
                            'orderId': oid,
                            'price': float(o.get('triggerPrice', 0)),
                            'vol': float(o.get('origQty', o.get('quantity', 0))),
                            'side': 1 if o.get('side') == 'BUY' else 3,
                            'symbol': o.get('symbol'),
                            'type': o.get('orderType', 'stop').lower()
                        }
                
                if self.orders_map:
                    self.orders_updated.emit(list(self.orders_map.values()))
                self.log(f"Fetched {len(self.orders_map)} initial orders (limit + conditional).")
            else:
                self.log(f"Open orders fetch failed! Status: {r_orders.status_code}, Body: {r_orders.text}")
        except Exception as e:
            print(f"[BinancePrivateWS(core)] fetch_initial_data error: {e}")

    def _run(self):
        self._fetch_initial_data()
        self.listen_key = self._get_listen_key()
        if not self.listen_key:
            print("[BinancePrivateWS(core)] No listen_key, skipping WS")
            return
        ws_url = f"wss://fstream.binance.com/ws/{self.listen_key}"
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                    if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                        phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(ws_url,
                    on_message=self.on_message,
                    on_error=self.on_error,
                    on_close=self.on_close)
                self.ws.run_forever(
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e:
                print(f"[BinancePrivateWS(core)] WS loop error: {e}")
            if self.running: time.sleep(2)

    def on_message(self, ws, message):
        if not self.running: return
        try:
            data = json.loads(message)
            e = data.get('e')
            if e == 'ORDER_TRADE_UPDATE':
                o = data.get('o', {})
                oid = str(o.get('i'))
                status = o.get('X')
                if status in ['FILLED', 'CANCELED', 'EXPIRED', 'REJECTED']:
                    if oid in self.orders_map:
                        del self.orders_map[oid]
                        self.order_removed.emit()
                else:
                    self.orders_map[oid] = {
                        'orderId': oid, 
                        'price': float(o.get('p', 0)), 
                        'vol': float(o.get('q', 0)), 
                        'side': 1 if o.get('S') == 'BUY' else 3,
                        'symbol': o.get('s'),
                        'type': 'limit'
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
                        del self.orders_map[oid]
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
                    size = float(p.get('pa', 0))
                    msg = {'symbol': p.get('s'), 'entryPrice': float(p.get('ep', 0)), 'size': abs(size), 'side': 1 if size > 0 else 2, 'pnl': float(p.get('up', 0))}
                    if size == 0:
                        msg['size'] = 0
                    self.position_updated.emit(msg)
        except Exception as ex:
            self.log(f"on_message error: {ex}")

    def on_error(self, ws, error):
        print(f"[BinancePrivateWS(core)] WS Error: {error}")

    def on_close(self, ws, code, msg):
        print(f"[BinancePrivateWS(core)] WS Closed: {code} {msg}")

class BinanceSpotPrivateWSWorker(QObject):
    balance_updated = pyqtSignal(float)
    orders_updated = pyqtSignal(list)
    order_removed = pyqtSignal(str)
    position_updated = pyqtSignal(dict)
    
    def __init__(self, api_key, secret_key, symbol):
        super().__init__()
        self.api_key = api_key
        self.secret_key = secret_key
        self.symbol = symbol.replace("_", "")
        self.running = False
        self.ws = None
        self.listen_key = None
        self.time_offset = 0
        self.orders_map = {}
        self.proxy_url = None
        self.proxy_mode = None
        self.session = self._init_session()

    def _init_session(self):
        if curl_requests:
            try:
                s = curl_requests.Session(impersonate="chrome120", http_version=2, verify=False, trust_env=False)
                s.headers.update({"X-MBX-APIKEY": self.api_key or "", "Content-Type": "application/x-www-form-urlencoded"})
                return s
            except Exception as e:
                print(f"[BinanceSpotWS] Session init error: {e}")
        s = requests.Session()
        s.headers.update({"X-MBX-APIKEY": self.api_key or ""})
        return s
        
    def log(self, text):
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        print(f"[{now}] [BinanceSpotWS] {text}")
        
    def _get_listen_key(self):
        base_urls = ["https://api.binance.com", "https://api1.binance.com", "https://api2.binance.com", "https://api3.binance.com"]
        for base_url in base_urls:
            try:
                url = f"{base_url}/api/v3/userDataStream"
                proxies = None
                if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                    proxies = {"http": self.proxy_url, "https": self.proxy_url}
                
                if proxies: self.session.proxies = proxies
                r = self.session.post(url, timeout=5, data="")
                
                if r.status_code == 200: 
                    self.log(f"ListenKey success from {base_url}")
                    return r.json().get("listenKey")
                self.log(f"ListenKey failed from {base_url}. Status: {r.status_code}, Body: {r.text[:200]}")
            except Exception as e:
                self.log(f"ListenKey error from {base_url}: {e}")
        return None

    def set_symbol(self, symbol):
        if not symbol: return
        new_symbol = symbol.replace("_", "").replace("-", "").upper()
        if self.symbol != new_symbol:
            self.symbol = new_symbol
            self.log(f"Symbol set to: {self.symbol}")
            if self.running:
                threading.Thread(target=self._fetch_initial_data, daemon=True).start()

    def set_proxy(self, url, mode):
        self.proxy_url = url
        self.proxy_mode = mode
        self.log(f"Proxy set: {mode} ({url})")

    def _sync_binance_time(self):
        try:
            proxies = None
            if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                proxies = {"http": self.proxy_url, "https": self.proxy_url}
            r = requests.get("https://api.binance.com/api/v3/time", timeout=5, proxies=proxies)
            if r.status_code == 200:
                server_time = int(r.json().get("serverTime"))
                local_time = int(time.time() * 1000)
                self.time_offset = server_time - local_time
                self.log(f"Time Sync: Offset = {self.time_offset}ms")
        except Exception as e:
            self.log(f"Time Sync Error: {e}")

    def start(self):
        if not self.api_key: 
            print("[BinanceSpotWS] Start aborted: No API Key")
            return
        self.log("Starting Binance Spot Private Worker...")
        self.running = True
        threading.Thread(target=self._run, daemon=True).start()
        threading.Thread(target=self._keep_alive, daemon=True).start()

    def _keep_alive(self):
        while self.running:
            time.sleep(1800)
            if self.listen_key:
                try:
                    params = {"listenKey": self.listen_key}
                    self.session.put("https://api.binance.com/api/v3/userDataStream", params=params, timeout=5)
                except Exception as e:
                    print(f"[BinanceSpotWS] keep_alive error: {e}")

    def stop(self):
        self.running = False
        if self.ws:
            import threading
            threading.Thread(target=self.ws.close, daemon=True).start()

    def _get_signature(self, query_string):
        return hmac.new(self.secret_key.encode('utf-8'), query_string.encode('utf-8'), hashlib.sha256).hexdigest()

    def _fetch_initial_data(self):
        try:
            self.log(f"Fetching initial data for {self.symbol or 'ALL'}...")
            self._sync_binance_time()
            params = {'timestamp': int(time.time() * 1000 + self.time_offset)}
            if self.symbol: params['symbol'] = self.symbol
            query_string = urlencode(params)
            params['signature'] = self._get_signature(query_string)
            headers = {"X-MBX-APIKEY": self.api_key}
            
            proxies = None
            if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                proxies = {"http": self.proxy_url, "https": self.proxy_url}
                self.session.proxies = proxies

            # 1. Account / Balance (Spot account does NOT take symbol)
            acc_params = {'timestamp': params['timestamp']}
            acc_params['signature'] = self._get_signature(urlencode(acc_params))
            r = self.session.get("https://api.binance.com/api/v3/account", params=acc_params, timeout=5)
            if r.status_code == 200:
                data = r.json()
                for b in data.get('balances', []):
                    if b.get('asset') == 'USDT':
                        val = float(b.get('free', 0))
                        self.balance_updated.emit(val)
                        self.log(f"Balance updated: {val} USDT")
                        break
            else:
                self.log(f"Account info failed! Status: {r.status_code}, Body: {r.text}")

            # 2. Open Orders (Snapshot)
            r_orders = self.session.get("https://api.binance.com/api/v3/openOrders", params=params, timeout=5)
            if r_orders.status_code == 200:
                orders = r_orders.json()
                self.orders_map = {}
                for o in orders:
                    oid = str(o['orderId'])
                    self.orders_map[oid] = {
                        'orderId': oid, 
                        'price': float(o['price']), 
                        'vol': float(o['origQty']), 
                        'side': 1 if o['side'] == 'BUY' else 3,
                        'symbol': o.get('symbol')
                    }
                self.orders_updated.emit(list(self.orders_map.values()))
                self.log(f"Fetched {len(self.orders_map)} initial open orders.")
            else:
                self.log(f"Open orders fetch failed! Status: {r_orders.status_code}, Body: {r_orders.text}")
            
            self.position_updated.emit({})
        except Exception as e:
            self.log(f"fetch_initial_data error: {e}")

    def _run(self):
        self.log("Worker thread started.")
        self._fetch_initial_data()
        self.listen_key = self._get_listen_key()
        if not self.listen_key: 
            self.log("Failed to get listenKey, WS will not start.")
            return
        ws_url = f"wss://stream.binance.com:9443/ws/{self.listen_key}"
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                    phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(ws_url, on_message=self.on_message, on_error=self.on_error, on_close=self.on_close)
                self.ws.run_forever(
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e:
                self.log(f"WS loop error: {e}")
            if self.running: time.sleep(2)

    def on_message(self, ws, message):
        if not self.running: return
        try:
            data = json.loads(message)
            e = data.get('e')
            if e == 'executionReport':
                oid = str(data.get('i'))
                status = data.get('X')
                if status in ['FILLED', 'CANCELED', 'REJECTED', 'EXPIRED']:
                    if oid in self.orders_map:
                        del self.orders_map[oid]
                        self.order_removed.emit(oid)
                else:
                    self.orders_map[oid] = {
                        'orderId': oid, 
                        'price': float(data.get('p', 0)), 
                        'vol': float(data.get('q', 0)), 
                        'side': 1 if data.get('S') == 'BUY' else 3,
                        'symbol': data.get('s')
                    }
                self.orders_updated.emit(list(self.orders_map.values()))
            elif e == 'outboundAccountPosition':
                for b in data.get('B', []):
                    if b.get('a') == 'USDT':
                        val = float(b.get('f', 0))
                        self.balance_updated.emit(val)
                        self.log(f"Balance updated via WS: {val} USDT")
        except Exception as ex:
            self.log(f"on_message error: {ex}")

    def on_error(self, ws, error): self.log(f"WS Error: {error}")
    def on_close(self, ws, code, msg): self.log(f"WS Closed: {code} {msg}")


class OKXPrivateWSWorker(QObject):
    balance_updated = pyqtSignal(float)
    orders_updated = pyqtSignal(list)
    order_removed = pyqtSignal()
    position_updated = pyqtSignal(dict)
    
    def __init__(self, api_key, secret_key, passphrase, symbol):
        super().__init__()
        self.api_key = api_key
        self.secret_key = secret_key
        self.passphrase = passphrase
        if '_' in symbol:
            base, quote = symbol.split('_')
            self.symbol = f"{base}-{quote}-SWAP"
        else:
            self.symbol = symbol
        self.running = False
        self.ws = None
        self.orders_map = {}
        self.log(f"Initialized for {self.symbol}")

    def log(self, text):
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        print(f"[{now}] [OKXPrivateWS] {text}")

    def set_symbol(self, symbol):
        if not symbol: return
        if '_' in symbol:
            base, quote = symbol.split('_')
            new_sym = f"{base}-{quote}-SWAP"
        else:
            new_sym = symbol
        
        if self.symbol != new_sym:
            self.symbol = new_sym
            self.log(f"Symbol set to: {self.symbol}")
            if self.running:
                threading.Thread(target=self._fetch_snapshot, daemon=True).start()
        
    def log(self, text):
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        print(f"[{now}] [OKXPrivateWS] {text}")

    def _generate_signature(self, timestamp, method, request_path):
        message = timestamp + method.upper() + request_path
        mac = hmac.new(bytes(self.secret_key, encoding='utf8'), bytes(message, encoding='utf8'), digestmod='sha256')
        d = mac.digest()
        return base64.b64encode(d).decode('utf8')

    def start(self):
        if not self.api_key: 
            self.log("Start failed: No API Key")
            return
        self.log("Starting thread...")
        self.running = True
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        self.running = False
        if self.ws: self.ws.close()

    def _fetch_snapshot(self):
        if not self.api_key or not self.secret_key: return
        self.log(f"Fetching snapshot for instType=SWAP via REST...")
        try:
            timestamp = datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'
            method = "GET"
            request_path = "/api/v5/trade/orders-pending?instType=SWAP"
            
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
        self.log(f"Connecting to {url}")
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                    if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                        phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(
                    url, 
                    on_open=self.on_open,
                    on_message=self.on_message, 
                    on_error=self.on_error, 
                    on_close=self.on_close
                )
                self.ws.run_forever(
                    ping_interval=20, ping_timeout=5,
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e:
                self.log(f"WS Runtime Error: {e}")
            self.log("WS Close Loop - Reconnecting in 5s...")
            time.sleep(5)

    def on_open(self, ws):
        # 1. Login - OKX WebSocket uses Unix timestamp (seconds), not ISO8601
        timestamp = str(int(time.time()))
        sign = self._generate_signature(timestamp, "GET", "/users/self/verify")
        
        self.log(f"Login attempt - Timestamp: {timestamp}")
        self.log(f"API Key (first 10): {self.api_key[:10]}...")
        self.log(f"Passphrase (first 5): {self.passphrase[:5]}...")
        self.log(f"Signature (first 20): {sign[:20]}...")
        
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

    def on_message(self, ws, message):
        if not self.running: return
        data = json.loads(message)
        
        # Log all non-ping messages for debugging
        # if data.get('event') != 'ping':
        #     self.log(f"Raw WS Message: {json.dumps(data)[:200]}...")
        
        event = data.get('event')
        if event == 'login':
            if data.get('code') == '0':
                self.log("Login Success")
                # 2. Subscribe
                sub_msg = {
                    "op": "subscribe",
                    "args": [
                        {"channel": "account"},
                        {"channel": "positions", "instType": "SWAP"},
                        {"channel": "orders", "instType": "SWAP"}
                    ]
                }
                ws.send(json.dumps(sub_msg))
            else:
                self.log(f"Login Failed: {data.get('msg')} (Code: {data.get('code')})")
                self.log(f"Raw Login Response: {message}")
            return

        arg = data.get('arg', {})
        channel = arg.get('channel')
        items = data.get('data', [])
        
        if channel == 'account':
            for item in items:
                for detail in item.get('details', []):
                    ccy = detail.get('ccy')
                    bal = float(detail.get('availBal', detail.get('availEq', 0)))
                    # self.log(f"Account Update: {ccy} -> {bal}")
                    if ccy == 'USDT':
                        self.balance_updated.emit(bal)
        elif channel == 'positions':
            for item in items:
                # Removed symbol filtering for global signal persistence
                size = float(item.get('pos', 0))
                # self.log(f"Position Update: {size}")
                if size != 0:
                    self.position_updated.emit({
                        'symbol': item.get('instId'), # Categorical symbol for filtering
                        'entryPrice': float(item.get('avgPx', 0)),
                        'size': abs(size),
                        'side': 1 if size > 0 else 2,
                        'pnl': float(item.get('upl', 0))
                    })
                else:
                    self.position_updated.emit({'symbol': item.get('instId'), 'size': 0})
        elif channel == 'orders':
            for item in items:
                # Show all SWAP orders, not just current symbol
                # This allows orders to display even when switching symbols
                oid = item.get('ordId')
                state = item.get('state')
                px = float(item.get('px', 0))
                sz = float(item.get('sz', 0))
                side = item.get('side')
                inst_id = item.get('instId', '')
                
                self.log(f"Order Update [{inst_id}]: {oid} -> {state} | Price: {px} | Size: {sz} | Side: {side}")
                
                if state in ['filled', 'canceled']:
                    if oid in self.orders_map:
                        del self.orders_map[oid]
                        self.order_removed.emit()
                else:
                    self.orders_map[oid] = {
                        'orderId': oid,
                        'price': px,
                        'vol': sz,
                        'side': 1 if side == 'buy' else 3,
                        'symbol': inst_id, # Crucial for UI filtering
                        'type': 'limit'
                    }
                
                self.log(f"Orders Map: {len(self.orders_map)} orders -> {list(self.orders_map.values())}")
                self.orders_updated.emit(list(self.orders_map.values()))

    def on_error(self, ws, error): self.log(f"WS Error: {error}")
    def on_close(self, ws, status, msg): self.log("WS Closed")

    def on_error(self, ws, error): self.log(f"WS Error: {error}")
    def on_close(self, ws, status, msg): self.log("WS Closed")

class OKXSpotPrivateWSWorker(QObject):
    balance_updated = pyqtSignal(float)
    orders_updated = pyqtSignal(list)
    order_removed = pyqtSignal()
    position_updated = pyqtSignal(dict)
    
    def __init__(self, api_key, secret_key, passphrase, symbol):
        super().__init__()
        self.api_key = api_key
        self.secret_key = secret_key
        self.passphrase = passphrase
        self.symbol = symbol.replace('_', '-')
        self.running = False
        self.ws = None
        self.orders_map = {}
        
    def set_symbol(self, symbol):
        if not symbol: return
        new_sym = symbol.replace('_', '-')
        if self.symbol != new_sym:
            self.symbol = new_sym
            self.log(f"Symbol set to: {self.symbol}")
            if self.running:
                threading.Thread(target=self._fetch_snapshot, daemon=True).start()
        
    def log(self, text):
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        print(f"[{now}] [OKXSpotWS] {text}")

    def _generate_signature(self, timestamp, method, request_path):
        message = timestamp + method.upper() + request_path
        mac = hmac.new(bytes(self.secret_key, encoding='utf8'), bytes(message, encoding='utf8'), digestmod='sha256')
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

    def _fetch_snapshot(self):
        if not self.api_key or not self.secret_key: return
        inst_type = "SPOT"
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
                    self.log(f"Found {len(items)} open OKX Spot orders")
                    # Atomic update using temporary map
                    temp_map = {}
                    for o in items:
                        oid = o.get('ordId')
                        str_px = o.get('px') or '0'
                        str_sz = o.get('sz') or '0'
                        temp_map[oid] = {
                            'orderId': oid,
                            'price': float(str_px),
                            'vol': float(str_sz),
                            'side': 1 if o.get('side') == 'buy' else 3,
                            'symbol': o.get('instId'),
                            'type': 'limit'
                        }
                    
                    self.orders_map = temp_map
                    self.orders_updated.emit(list(self.orders_map.values()))
        except Exception as e:
            self.log(f"Snapshot error: {e}")

    def _run(self):
        self._fetch_snapshot()
        url = "wss://ws.okx.com:8443/ws/v5/private"
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                    if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                        phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(url, on_open=self.on_open, on_message=self.on_message, on_error=self.on_error, on_close=self.on_close)
                self.ws.run_forever(
                    ping_interval=20, ping_timeout=5,
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e:
                self.log(f"WS Runtime Error: {e}")
            if self.running: time.sleep(5)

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
        data = json.loads(message)
        event = data.get('event')
        if event == 'login':
            if data.get('code') == '0':
                ws.send(json.dumps({"op": "subscribe", "args": [{"channel": "account"}, {"channel": "orders", "instType": "SPOT"}]}))
            return
        arg = data.get('arg', {})
        channel = arg.get('channel')
        items = data.get('data', [])
        if channel == 'account':
            for item in items:
                for detail in item.get('details', []):
                    if detail.get('ccy') == 'USDT':
                        self.balance_updated.emit(float(detail.get('availBal', 0)))
        elif channel == 'orders':
            for item in items:
                oid = item.get('ordId')
                status = item.get('state')
                if status in ['filled', 'canceled']:
                    if oid in self.orders_map:
                        del self.orders_map[oid]
                        self.order_removed.emit()
                else:
                    self.orders_map[oid] = {
                        'orderId': oid,
                        'price': float(item.get('px', 0)),
                        'vol': float(item.get('sz', 0)),
                        'side': 1 if item.get('side') == 'buy' else 3,
                        'symbol': item.get('instId'),
                        'type': 'limit'
                    }
                self.orders_updated.emit(list(self.orders_map.values()))

    def on_error(self, ws, error): self.log(f"WS Error: {error}")
    def on_close(self, ws, status, msg): self.log("WS Closed")

class BinanceWorker(QThread):
    def __init__(self, symbol, signals):
        super().__init__()
        self.symbol = symbol.replace('_', '')
        self.signals = signals
        self.running = True
        self.ws = None

    def on_message(self, ws, message):
        if not self.running: return
        try:
            if not self.signals: return
            data = json.loads(message)
            if "bids" in data or "b" in data:
                bids = data.get("b", data.get("bids", []))
                asks = data.get("a", data.get("asks", []))
                try: self.signals.sec_depth_updated.emit({"bids": bids, "asks": asks, "exchange": "BINANCE"})
                except Exception as e:
                    print(f"[BinanceWorker(core)] depth emit error: {e}")
            elif data.get("e") == "aggTrade":
                try:
                    self.signals.sec_trade_received.emit({
                        "p": data["p"], "v": data["q"], "S": 1 if not data["m"] else 2, "t": data["T"], "exchange": "BINANCE"
                    })
                except (RuntimeError, AttributeError): pass
        except Exception as e: print(f"[BinanceWorker] Msg Error: {e}")

    def on_open(self, ws):
        ws.send(json.dumps({
            "method": "SUBSCRIBE",
            "params": [f"{self.symbol.lower()}@aggTrade", f"{self.symbol.lower()}@depth@100ms"],
            "id": 1
        }))

    def run(self):
        url = f"wss://fstream.binance.com/ws/{self.symbol.lower()}@depth@100ms/{self.symbol.lower()}@aggTrade"
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                    if self.proxy_url and self.proxy_mode == "All Connections":
                        phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(url, on_message=self.on_message, on_open=self.on_open)
                self.ws.run_forever(
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e:
                print(f"[BinanceWorker] Error: {e}")
            if self.running: time.sleep(2)

    def stop(self):
        self.running = False
        if self.ws: self.ws.close()

class OKXWorker(QThread):
    def __init__(self, symbol, signals):
        super().__init__()
        if '_' in symbol:
            base, quote = symbol.split('_')
            self.symbol = f"{base}-{quote}-SWAP"
        else: self.symbol = f"{symbol}-USDT-SWAP"
        self.signals = signals
        self.running = True
        self.ws = None

    def on_message(self, ws, message):
        if not self.running: return
        try:
            if not self.signals: return
            data = json.loads(message)
            arg = data.get('arg', {})
            channel = arg.get('channel')
            if channel == 'books':
                action = data.get("action", "update")
                for d in data.get('data', []):
                    bids = [[x[0], x[1]] for x in d.get('bids', [])]
                    asks = [[x[0], x[1]] for x in d.get('asks', [])]
                    try: self.signals.sec_depth_updated.emit({"bids": bids, "asks": asks, "exchange": "OKX", "action": action})
                    except (RuntimeError, AttributeError): pass
            elif channel == 'trades':
                for t in data.get('data', []):
                    try:
                        try: self.signals.sec_trade_received.emit({
                            "p": t['px'], "v": t['sz'], "S": 1 if t['side'] == 'buy' else 2, "t": int(t['ts']), "exchange": "OKX"
                        })
                        except (RuntimeError, AttributeError): pass
                    except Exception as e:
                            print(f"[OKXWorker(core)] trade emit error: {e}")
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
                if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                    if self.proxy_url and self.proxy_mode == "All Connections":
                        phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(url, on_message=self.on_message, on_open=self.on_open)
                self.ws.run_forever(
                    ping_interval=20, ping_timeout=5,
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e:
                print(f"[OKXWorker] Error: {e}")
            if self.running: time.sleep(2)

    def stop(self):
        self.running = False
        if self.ws: self.ws.close()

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
            self.symbol = clean_symbol
        self.signals = signals
        self.daemon = True
        self.running = True
        self.ws = None

    def log(self, text):
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        print(f"[{now}] [PublicWS] {text}")

    def on_message(self, ws, message):
        if not self.running: return
        try:
            if not self.signals: return

            if self.market_type == "spot" and isinstance(message, bytes) and PushDataV3ApiWrapper_pb2:
                # Protobuf logic (same as universal_ladder and standalone versions)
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
                    deals = push_data.publicAggreDeals
                    for t in deals.deals:
                        trade = {
                            "p": float(t.price),
                            "v": float(t.quantity),
                            "S": int(t.tradeType), # 1=Buy, 2=Sell
                            "t": t.time,
                            "exchange": "MEXC"
                        }
                        self.signals.trade_received.emit(trade)
                return

            # JSON decoding for Futures or text messages
            msg_str = message.decode('utf-8') if isinstance(message, bytes) else message
            data = json.loads(msg_str)
            
            # Futures uses "channel" and "data"
            # Spot uses "c" and "d"
            channel = data.get("channel") or data.get("c", "")
            payload = data.get("data") or data.get("d")
            
            if payload is None: return
            
            if isinstance(payload, str):
                try: payload = json.loads(payload)
                except Exception as e: self.log(f"payload parse error: {e}")

            if "depth" in channel:
                # Normalize Spot depth if needed
                if self.market_type == "spot" and "bids" in payload:
                    bids = [[float(x['p']), float(x['v'])] for x in payload.get("bids", [])]
                    asks = [[float(x['p']), float(x['v'])] for x in payload.get("asks", [])]
                    payload = {"bids": bids, "asks": asks, "exchange": "MEXC", "symbol": self.symbol}
                
                self.signals.depth_updated.emit(payload)

            elif "deal" in channel:
                # Normalize Spot deals
                if self.market_type == "spot":
                    items = payload if isinstance(payload, list) else [payload]
                    for t in items:
                        trade = {
                            "p": float(t.get("p", 0)),
                            "v": float(t.get("v", 0)),
                            "S": 1 if t.get("S") == 1 else 2, # 1=Buy, 2=Sell
                            "t": int(t.get("t", 0)),
                            "exchange": "MEXC"
                        }
                        self.signals.trade_received.emit(trade)
                else:
                    # Futures
                    if isinstance(payload, list):
                        for t in payload: self.signals.trade_received.emit(t)
                    else:
                        self.signals.trade_received.emit(payload)
        except Exception as e:
            if not isinstance(message, bytes): # Don't log binary as JSON error
                self.log(f"on_message processing error: {e}")

    def on_open(self, ws):
        if self.market_type == "futures":
            msgs = [{"method": "sub.depth", "param": {"symbol": self.symbol}}, {"method": "sub.deal", "param": {"symbol": self.symbol}}]
        else:
            # Spot Protobuf version (v1.4.4.2)
            sym = self.symbol.upper()
            params = [
                f"spot@public.aggre.depth.v3.api.pb@100ms@{sym}",
                f"spot@public.aggre.deals.v3.api.pb@100ms@{sym}"
            ]
            msgs = [{"method": "SUBSCRIPTION", "params": params}]
        for m in msgs: ws.send(json.dumps(m))

    def on_error(self, ws, error): self.log(f"WS Error: {error}")
    def on_close(self, ws, code, msg): # self.log(f"WS Closed: {code} {msg}")
        pass
    def stop(self):
        self.running = False
        if self.ws: self.ws.close()

    def _ping_loop(self):
        while self.running:
            time.sleep(15)
            if self.ws and getattr(self.ws, 'sock', None) and self.ws.sock.connected:
                try: self.ws.send(json.dumps({"method": "ping"}))
                except Exception as e: print(f"[MEXCWorker(core)] ping error: {e}")

    def run(self):
        threading.Thread(target=self._ping_loop, daemon=True).start()
        url = "wss://contract.mexc.com/edge" if self.market_type == "futures" else "wss://wbs-api.mexc.com/ws?binary=true"
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                    if self.proxy_url and self.proxy_mode == "All Connections":
                        phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(url, on_open=self.on_open, on_message=self.on_message, on_error=self.on_error, on_close=self.on_close)
                self.ws.run_forever(
                    ping_interval=15, ping_timeout=5,
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e:
                self.log(f"WS Runtime Error: {e}")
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
    
    def __init__(self, api_key, secret_key, symbol):
        super().__init__()
        self.api_key = api_key
        self.secret_key = secret_key
        self.symbol = symbol.replace('_', '')
        self.running = False
        self.ws = None
        self.orders_map = {}
        
    def set_symbol(self, symbol):
        if not symbol: return
        new_sym = symbol.replace('_', '').upper()
        if self.symbol != new_sym:
            self.symbol = new_sym
            self.log(f"Symbol set to: {self.symbol}")
            if self.running:
                # Trigger snapshot update
                threading.Thread(target=self._fetch_rest_snapshot, daemon=True).start()
        
    def log(self, text):
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        print(f"[{now}] [BybitPrivateWS] {text}")

    def start(self):
        if not self.api_key: return
        self.running = True
        threading.Thread(target=self._run, daemon=True).start()
        threading.Thread(target=self._fetch_rest_snapshot, daemon=True).start()

    def _fetch_rest_snapshot(self):
        """Initial balance snapshot via REST for immediate display"""
        try:
            import sys as _sys, os as _os
            _bybit_trader_path = _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), 'universal_ladder')
            if _bybit_trader_path not in _sys.path:
                _sys.path.insert(0, _bybit_trader_path)
            from bybit_trader import BybitTrader
            bt = BybitTrader(self.api_key, self.secret_key)
            if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                    px = {"http": self.proxy_url, "https": self.proxy_url}
                    if hasattr(bt, 'session'): bt.session.proxies.update(px)
                    bt.proxies = px 
            self.log("Syncing time for Bybit REST...")
            bt.sync_time()
            # Use v5/account/wallet-balance
            self.log("Fetching REST balance snapshot...")
            res = bt._request("GET", "/v5/account/wallet-balance", params={"accountType": "UNIFIED"}, signed=True)
            if res.get('retCode') != 0:
                self.log(f"UNIFIED balance fetch failed: {res.get('retMsg')}. Trying CONTRACT...")
                res = bt._request("GET", "/v5/account/wallet-balance", params={"accountType": "CONTRACT"}, signed=True)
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
                            # self.log(f"REST Balance Snapshot: {bal}")
                            break
                
                # Also fetch open orders
                self.log("Fetching open orders for Bybit Futures via REST...")
                res_orders = bt._request("GET", "/v5/order/realtime", params={"category": "linear", "settleCoin": "USDT"}, signed=True)
                self.log(f"Orders response: {res_orders.get('retCode')} {res_orders.get('retMsg')}")
                if res_orders.get('retCode') == 0:
                    items = res_orders.get('result', {}).get('list', [])
                    self.log(f"Found {len(items)} open Bybit Futures orders")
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
                else:
                    self.log(f"Failed to fetch open orders: {res_orders}")
                return
        except Exception as e:
            self.log(f"REST Balance Error: {e}")
            self.running = False

    def stop(self):
        self.running = False
        if self.ws: self.ws.close()

    def _run(self):
        url = "wss://stream.bybit.com/v5/private"
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                    if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                        phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(url, on_open=self.on_open, on_message=self.on_message)
                self.ws.run_forever(
                    ping_interval=20, ping_timeout=5,
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e:
                self.log(f"WS Error: {e}")
            if self.running: time.sleep(5)

    def on_open(self, ws):
        # Fix time sync: use a generous 10s window
        expires = int((time.time() + 10) * 1000)
        signature = hmac.new(self.secret_key.encode(), f"GET/realtime{expires}".encode(), hashlib.sha256).hexdigest()
        ws.send(json.dumps({"op": "auth", "args": [self.api_key, expires, signature]}))
        # V5 standard topics are just 'order' and 'position' (covers all categories if UMA)
        ws.send(json.dumps({"op": "subscribe", "args": ["wallet", "position", "order"]}))

    def on_message(self, ws, message):
        if not self.running: return
        try:
            data = json.loads(message)
            
            # Auth Response
            if data.get('op') == 'auth':
                if data.get('success'):
                    self.log("Auth Success")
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
            elif topic in ['position', 'position.linear']:
                for item in items:
                    # Allow linear or unspecified (v5 often implies it)
                    if item.get('category', 'linear') == 'linear':
                        size = float(item.get('size', 0))
                        if size != 0:
                            self.position_updated.emit({
                                'symbol': item.get('symbol'),
                                'entryPrice': float(item.get('entryPrice', 0)),
                                'size': abs(size),
                                'side': 1 if item.get('side') == 'Buy' else 2,
                                'pnl': float(item.get('unrealisedPnl', 0))
                            })
                        else:
                            self.position_updated.emit({'symbol': item.get('symbol'), 'size': 0})
            elif topic in ['order', 'order.linear']:
                for item in items:
                    # Allow linear or unspecified
                    if item.get('category', 'linear') != 'linear': continue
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
                            'symbol': item.get('symbol'),
                            'type': 'limit'
                        }
                self.orders_updated.emit(list(self.orders_map.values()))
        except Exception as e:
            print(f"[BybitPrivateWS(core)] on_message error: {e}")

class BybitSpotPrivateWSWorker(QObject):
    balance_updated = pyqtSignal(float)
    orders_updated = pyqtSignal(list)
    order_removed = pyqtSignal()
    position_updated = pyqtSignal(dict)
    
    def __init__(self, api_key, secret_key, symbol):
        super().__init__()
        self.api_key = api_key
        self.secret_key = secret_key
        self.symbol = symbol.replace('_', '').upper()
        self.running = False
        self.ws = None
        self.orders_map = {}
        
    def set_symbol(self, symbol):
        if not symbol: return
        new_sym = symbol.replace('_', '').upper()
        if self.symbol != new_sym:
            self.symbol = new_sym
            self.log(f"Symbol set to: {self.symbol}")
            if self.running:
                threading.Thread(target=self._fetch_rest_snapshot, daemon=True).start()
        
    def log(self, text):
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        print(f"[{now}] [BybitSpotWS] {text}")

    def start(self):
        if not self.api_key or self.api_key == "":
            self.log("No API key provided, skipping worker.")
            return
        self.running = True
        self.log(f"Starting Bybit Spot Private Worker for {self.symbol}")
        
        # 1. Start WebSocket in a thread
        threading.Thread(target=self._run, daemon=True).start()
        
        # 2. Start REST snapshot in a thread for immediate balance and connection notification
        threading.Thread(target=self._fetch_rest_snapshot, daemon=True).start()

    def _fetch_rest_snapshot(self):
        """Initial balance snapshot via REST for immediate display and connection tracking"""
        self.log("Fetching REST balance snapshot...")
        try:
            import sys as _sys, os as _os
            # Ensure path to traders is correct
            root_dir = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
            for folder in ['mexc_spot_ladder', 'universal_ladder']:
                p = _os.path.join(root_dir, folder)
                if p not in _sys.path:
                    _sys.path.insert(0, p)
            
            from bybit_trader import BybitTrader
            bt = BybitTrader(self.api_key, self.secret_key)
            if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                    px = {"http": self.proxy_url, "https": self.proxy_url}
                    if hasattr(bt, 'session'): bt.session.proxies.update(px)
                    bt.proxies = px 
            self.log("Syncing time for Bybit Spot REST...")
            bt.sync_time()
            # Try UNIFIED first, then SPOT
            self.log("Fetching REST balance snapshot for SPOT...")
            res = bt._request("GET", "/v5/account/wallet-balance", params={"accountType": "UNIFIED"}, signed=True)
            if res.get('retCode') != 0:
                self.log(f"UNIFIED balance fetch failed: {res.get('retMsg')}. Trying SPOT...")
                res = bt._request("GET", "/v5/account/wallet-balance", params={"accountType": "SPOT"}, signed=True)
            self.log(f"Balance response: {res.get('retCode')} {res.get('retMsg')}")
            
            if res.get('retCode') == 0:
                for item in res.get('result', {}).get('list', []):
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
                            self.log(f"REST balance snapshot: {bal} USDT. Emitting.")
                            self.balance_updated.emit(bal)
                            break
                
                # Also fetch open orders for SPOT
                self.log("Fetching open orders for Bybit Spot via REST...")
                res_orders = bt._request("GET", "/v5/order/realtime", params={"category": "spot"}, signed=True)
                self.log(f"Orders response: {res_orders.get('retCode')} {res_orders.get('retMsg')}")
                if res_orders.get('retCode') == 0:
                    items = res_orders.get('result', {}).get('list', [])
                    self.log(f"Found {len(items)} open Bybit Spot orders")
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
                else:
                    self.log(f"Failed to fetch open orders: {res_orders}")
                return
            self.log(f"REST snapshot result: {res}")
            # If REST fails, emit 0.0 after a delay to at least show 'Connected'
            time.sleep(2)
            self.balance_updated.emit(0.0)
        except Exception as e:
            self.log(f"REST Balance snapshot error: {e}")
            self.balance_updated.emit(0.0)

    def stop(self):
        self.running = False
        if self.ws:
            try: threading.Thread(target=self.ws.close, daemon=True).start()
            except: pass

    def _run(self):
        url = "wss://stream.bybit.com/v5/private"
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                    if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                        phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.log(f"Connecting to {url}")
                self.ws = websocket.WebSocketApp(
                    url, 
                    on_open=self.on_open, 
                    on_message=self.on_message,
                    on_error=lambda ws, e: self.log(f"WS Error: {e}"),
                    on_close=lambda ws, c, m: self.log(f"WS Closed: {c} {m}")
                )
                self.ws.run_forever(
                    ping_interval=20, ping_timeout=5,
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e:
                self.log(f"WebSocket Loop Error: {e}")
            if self.running: time.sleep(5)

    def on_open(self, ws):
        self.log("WebSocket opened. Authenticating...")
        expires = int((time.time() + 10) * 1000) - 1000 
        signature = hmac.new(self.secret_key.encode(), f"GET/realtime{expires}".encode(), hashlib.sha256).hexdigest()
        ws.send(json.dumps({"op": "auth", "args": [self.api_key, expires, signature]}))
        
        # Subscribe to wallet (balance) and order (execution/order updates)
        # Bybit V5 often needs explicit 'order.spot' for spot orders
        ws.send(json.dumps({"op": "subscribe", "args": ["wallet", "order", "order.spot"]}))
        
        # Signal connected immediately so UI updates - real balance will follow
        self.log("Subscription sent. Emitting dummy 0.0 for initial connection status.")
        self.balance_updated.emit(0.0)

    def on_message(self, ws, message):
        if not self.running: return
        try:
            data = json.loads(message)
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
            elif topic in ['order', 'order.spot']:
                for item in items:
                    if item.get('category') != 'spot': continue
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
                            'status': status,
                            'symbol': item.get('symbol'),
                            'type': 'limit'
                        }
                self.orders_updated.emit(list(self.orders_map.values()))
        except Exception as e:
            self.log(f"Msg Parsing Error: {e}")


class BybitWorker(QThread):
    def __init__(self, symbol, signals, market_type="futures"):
        super().__init__()
        # Bybit symbol cleaning
        clean_symbol = symbol.upper()
        for suffix in ["_SPOT", "_FUTURES", "_PERP"]:
            if clean_symbol.endswith(suffix):
                clean_symbol = clean_symbol.replace(suffix, "")
        self.symbol = clean_symbol.replace('_', '')
        self.market_type = market_type.lower()
        self.signals = signals
        self.running = True
        self.ws = None

    def on_message(self, ws, message):
        if not self.running: return
        try:
            data = json.loads(message)
            topic = data.get("topic", "")
            payload = data.get("data")
            if not payload: return
            
            if "orderbook" in topic:
                # Bybit v5 orderbook data is a dict with 'b' and 'a' lists
                # But it can be a list in some cases? No, v5 is a dict.
                # error "list indices must be integers or slices, not str" 
                # might happen if we do payload['bids'] but payload is a list.
                if isinstance(payload, list):
                    # Snapshot/delta might be a list of dicts or just a dict
                    # Actually v5 orderbook 'data' is a dict.
                    return

                bids = payload.get("b", [])
                asks = payload.get("a", [])
                if bids or asks:
                    try:
                        self.signals.sec_depth_updated.emit({
                            "bids": bids, "asks": asks, "exchange": "BYBIT", 
                            "action": "update" if data.get("type") == "delta" else "snapshot"
                        })
                    except (RuntimeError, AttributeError): pass
            elif "publicTrade" in topic:
                # payload is a list of trades
                for t in payload:
                    try:
                        self.signals.sec_trade_received.emit({
                            "p": t['p'], "v": t['v'], "S": 1 if t['S'] == 'Buy' else 2, 
                            "t": int(t['T']), "exchange": "BYBIT"
                        })
                    except (RuntimeError, AttributeError): pass
        except Exception as e: 
            print(f"[BybitWorker] Msg Error: {e}")

    def on_open(self, ws):
        ws.send(json.dumps({
            "op": "subscribe",
            "args": [f"orderbook.200.{self.symbol}", f"publicTrade.{self.symbol}"]
        }))

    def run(self):
        url = "wss://stream.bybit.com/v5/public/linear"
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                    if self.proxy_url and self.proxy_mode == "All Connections":
                        phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(url, on_message=self.on_message, on_open=self.on_open)
                self.ws.run_forever(
                    ping_interval=20, ping_timeout=5,
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e:
                print(f"[BybitWorker] Error: {e}")
            if self.running: time.sleep(2)

    def stop(self):
        self.running = False
        if self.ws: self.ws.close()

class GateWorker(QThread):
    def __init__(self, symbol, signals, market_type="futures"):
        super().__init__()
        self.market_type = market_type.lower()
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
        self.running = True
        self.ws = None

    def on_message(self, ws, message):
        if not self.running: return
        try:
            data = json.loads(message)
            channel = data.get("channel")
            event = data.get("event")
            result = data.get("result")
            if not result: return

            if channel in ["futures.obu", "spot.order_book"]:
                # Order Book V2 (400 levels) or Spot Order Book
                # Format: {"b": [[p, s], ...], "a": [[p, s], ...]} or {"bids": [...], "asks": [...]}
                b_key = "b" if "futures" in channel else "bids"
                a_key = "a" if "futures" in channel else "asks"
                bids = [[float(x[0]), float(x[1])] for x in result.get(b_key, [])]
                asks = [[float(x[0]), float(x[1])] for x in result.get(a_key, [])]
                if bids or asks:
                    self.signals.sec_depth_updated.emit({
                        "bids": bids, "asks": asks, "exchange": "GATE",
                        "action": "snapshot" 
                    })
            elif channel in ["futures.trades", "spot.trades"]:
                # result is a list of trades
                if isinstance(result, list):
                    for t in result:
                        if "futures" in channel:
                            price = t['price']
                            vol = abs(float(t['size']))
                            side = 1 if float(t['size']) > 0 else 2
                            ts = int(t['create_time'])
                        else:
                            # Spot
                            price = t.get('price')
                            vol = float(t.get('amount', 0))
                            side = 1 if t.get('side') == 'buy' else 2
                            ts = int(t.get('create_time', 0))
                            
                        self.signals.sec_trade_received.emit({
                            "p": price, 
                            "v": vol,
                            "S": side, 
                            "t": ts, 
                            "exchange": "GATE"
                        })
        except Exception as e:
            print(f"[GateWorker] Msg Error: {e}")

    def on_open(self, ws):
        # Subscribe to depth and trades
        prefix = "futures" if self.market_type == "futures" else "spot"
        depth_channel = f"{prefix}.obu" if prefix == "futures" else "spot.order_book"
        depth_payload = f"ob.{self.symbol}.400" if prefix == "futures" else [self.symbol, "20", "100ms"]
        
        if prefix == "spot":
            # Spot payload format is different
            sub_depth = {
                "time": int(time.time()),
                "channel": "spot.order_book",
                "event": "subscribe",
                "payload": [self.symbol, "20", "100ms"]
            }
        else:
            sub_depth = {
                "time": int(time.time()),
                "channel": "futures.obu",
                "event": "subscribe",
                "payload": [f"ob.{self.symbol}.400"]
            }
            
        sub_trades = {
            "time": int(time.time()),
            "channel": f"{prefix}.trades",
            "event": "subscribe",
            "payload": [self.symbol]
        }
        ws.send(json.dumps(sub_depth))
        ws.send(json.dumps(sub_trades))

    def run(self):
        url = "wss://fx-ws.gateio.ws/v4/ws/usdt" if self.market_type == "futures" else "wss://api.gateio.ws/ws/v4/"
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                    if self.proxy_url and self.proxy_mode == "All Connections":
                        phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(url, on_message=self.on_message, on_open=self.on_open)
                self.ws.run_forever(
                    ping_interval=20, ping_timeout=5,
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e:
                print(f"[GateWorker(core)] WS loop error: {e}")
            if self.running: time.sleep(2)

    def stop(self):
        self.running = False
        if self.ws: self.ws.close()
    def on_close(self, ws, code, msg): # self.log(f"WS Closed: {code} {msg}")
        pass
class GatePrivateWSWorker(QThread):
    balance_updated = pyqtSignal(float)
    orders_updated = pyqtSignal(list)
    position_updated = pyqtSignal(dict)
    
    def __init__(self, api_key, secret_key, symbol):
        super().__init__()
        self.api_key = api_key
        self.secret_key = secret_key
        # Gate symbol usually like BTC_USDT
        if '_' not in symbol and symbol.upper().endswith('USDT'):
            self.symbol = symbol[:-4].upper() + '_' + symbol[-4:].upper()
        else:
            self.symbol = symbol.upper()
        self.running = True
        self.ws = None
        self.orders_map = {}
        # Live balance tracking for futures (Gate doesn't push available margin via WS)
        self._total_balance = 0.0
        self._order_margins = {}  # {order_id: margin_frozen}
        self._contract_multipliers = {}

    def set_symbol(self, symbol):
        if not symbol: return
        if '_' not in symbol and symbol.upper().endswith('USDT'):
            new_sym = symbol[:-4].upper() + '_' + symbol[-4:].upper()
        else:
            new_sym = symbol.upper()
        
        if self.symbol != new_sym:
            self.symbol = new_sym
            self.log(f"Symbol set to: {self.symbol}")
            if self.running:
                import threading
                threading.Thread(target=self._fetch_rest_snapshot, daemon=True).start()

    def log(self, text):
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        print(f"[{now}] [GatePrivateWS] {text}")

    def on_message(self, ws, message):
        if not self.running: return
        try:
            data = json.loads(message)
            # self.log(f"RAW MSG: {message}") # Silent unless needed 
            if "error" in data:
                print(f"[GatePrivateWS] WS ERROR: {data['error']}")
                return

            channel = data.get("channel")
            event = data.get("event")
            
            if event == "subscribe":
                self.log(f"GATE WS Subscribed successfully to {channel}")
                return
            
            # Log periodic presence to confirm we're alive
            # if channel == "futures.balances": self.log("Heartbeat: received balance update")

            result = data.get("result")
            if not result: return
            
            # 1. Orders
            if channel == "futures.orders":
                self.log(f"GATE Orders update received: {len(result)} items")
                for o in result:
                    oid = str(o.get('id'))
                    status = o.get('status') # open, finished
                    contract = o.get('contract')
                    if status == "finished":
                        self.log(f"GATE Order finished: {oid} ({contract})")
                        if oid in self.orders_map:
                            del self.orders_map[oid]
                        # Return frozen margin and emit updated available
                        if oid in self._order_margins:
                            margin_frozen = self._order_margins[oid]
                            del self._order_margins[oid]
                            avail = self._total_balance - sum(self._order_margins.values())
                            self.log(f"GATE Restored {margin_frozen:.4f} for {oid}, new avail: {avail:.4f}")
                            self.balance_updated.emit(avail)
                    else:
                        sz = float(o.get('size', 0))
                        side = 1 if sz > 0 else 3
                        self.orders_map[oid] = {
                            'orderId': oid,
                            'price': float(o.get('price', 0)),
                            'vol': abs(sz),
                            'side': side,
                            'symbol': contract,
                            'origQty': abs(sz),
                            'type': 'limit'
                        }
                        self.log(f"GATE Order update: {oid} | {contract} | {side} | {sz}")
                        # Freeze margin for this order
                        if oid not in self._order_margins:
                            price = float(o.get('price', 0))
                            size = abs(sz)
                            leverage = float(o.get('leverage') or 1) or 1
                            if contract not in self._contract_multipliers:
                                self._contract_multipliers[contract] = self._fetch_multiplier(contract)
                            mult = self._contract_multipliers[contract]
                            tkfr = float(o.get('tkfr') or 0)
                            
                            pos_margin = (price * size * mult) / leverage
                            # Gate.io freezes fee for entry (taker) + exit (taker) + liquidation penalty = 3x tkfr
                            fee_margin = price * size * mult * tkfr * 3
                            margin = pos_margin + fee_margin
                            
                            self._order_margins[oid] = margin
                            avail = self._total_balance - sum(self._order_margins.values())
                            self.log(f"GATE Frozen {margin:.4f} for {oid} (px:{price} sz:{size} mult:{mult} lev:{leverage}). New avail: {avail:.4f}")
                            self.balance_updated.emit(avail)
                self.orders_updated.emit(list(self.orders_map.values()))
            
            # 2. Positions
            elif channel == "futures.positions":
                # result is a list handling multiple positions
                for p in result:
                    # Broadcasting all symbols, UI will filter
                    sz = float(p.get('size', 0))
                    if sz == 0:
                        self.position_updated.emit({'symbol': p.get('contract'), 'size': 0})
                    else:
                        self.position_updated.emit({
                            'symbol': p.get('contract'),
                            'entryPrice': float(p.get('entry_price', 0)),
                            'size': abs(sz),
                            'side': 1 if sz > 0 else 2,
                            'pnl': float(p.get('realised_pnl', 0)) + float(p.get('unrealised_pnl', 0))
                        })
                            
            # 3. Balance (futures.balances)
            elif channel == "futures.balances":
                items = result if isinstance(result, list) else [result]
                for b in items:
                    # Gate Futures sends total balance only – calculate available ourselves
                    raw_bal = float(b.get('balance') or b.get('total') or 0)
                    if raw_bal:
                        self._total_balance = raw_bal
                        avail = self._total_balance - sum(self._order_margins.values())
                        self.log(f"GATE WS Balance update: total={raw_bal} avail={avail}")
                        self.balance_updated.emit(avail)
        except Exception as e:
            import traceback
            print(f"[GatePrivateWS] CRITICAL ERROR in on_message: {e}")
            traceback.print_exc()

    def on_open(self, ws):
        # Fix time sync: subtract 2s
        
        def send_auth_sub(channel, payload=None):
            ts = int(time.time()) - 2
            msg_str = f"channel={channel}&event=subscribe&time={ts}"
            sign = hmac.new(self.secret_key.encode('utf-8'), msg_str.encode('utf-8'), hashlib.sha512).hexdigest()
            req = {
                "time": ts,
                "channel": channel,
                "event": "subscribe",
                "auth": { "method": "api_key", "KEY": self.api_key, "SIGN": sign }
            }
            if payload is not None:
                req["payload"] = payload
            self.log(f"Subscribing to {channel} (Payload: {payload})")
            ws.send(json.dumps(req))

        # Gate.io V4 Futures WebSocket subscriptions
        # Using ["!all"] as the payload to subscribe to all markets on a single connection
        time.sleep(0.1) 
        send_auth_sub("futures.orders", ["!all"]) 
        send_auth_sub("futures.positions", ["!all"])
        send_auth_sub("futures.balances", ["USDT"]) 

    def _fetch_multiplier(self, contract):
        try:
            url_info = f"https://api.gateio.ws/api/v4/futures/usdt/contracts/{contract}"
            proxies = None
            if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                    proxies = {"http": self.proxy_url, "https": self.proxy_url}
            r_info = requests.get(url_info, timeout=5, proxies=proxies)
            if r_info.status_code == 200:
                mult = float(r_info.json().get('quanto_multiplier', 1.0))
                self.log(f"Fetched contract multiplier for {contract}: {mult}")
                return mult
        except Exception as e:
            self.log(f"Failed to fetch contract info for {contract}: {e}")
        return 1.0

    def _fetch_rest_snapshot(self):
        """Fetch balance and open orders via REST to populate initial UI state."""
        try:
            # 0. Fetch initial contract multiplier
            self._contract_multipliers[self.symbol] = self._fetch_multiplier(self.symbol)

            proxies = None
            if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                    proxies = {"http": self.proxy_url, "https": self.proxy_url}

            # 1. Balance
            path_bal = "/api/v4/futures/usdt/accounts"
            url_bal = f"https://api.gateio.ws{path_bal}"
            ts_bal = str(int(time.time()))
            body_hash_bal = hashlib.sha512(b'').hexdigest()
            msg_bal = f"GET\n{path_bal}\n\n{body_hash_bal}\n{ts_bal}"
            sign_bal = hmac.new(self.secret_key.encode('utf-8'), msg_bal.encode('utf-8'), hashlib.sha512).hexdigest()
            headers = {"KEY": self.api_key, "Timestamp": ts_bal, "SIGN": sign_bal, "Accept": "application/json"}
            
            r_bal = requests.get(url_bal, headers=headers, timeout=10, proxies=proxies)
            data_bal = r_bal.json()
            # If it's a list, find the one with currency=USDT if applicable, but Gate futures returns a single dict for usdt
            bal_val = data_bal.get('available') or data_bal.get('total')
            if bal_val is not None:
                # Use 'available' as base (excludes position margin already)
                total = float(bal_val)
                self._total_balance = total
                avail = total - sum(self._order_margins.values())
                self.balance_updated.emit(avail)
            
            # 2. Orders (All open orders)
            path_ord = "/api/v4/futures/usdt/orders"
            query_ord = "status=open"
            url_ord = f"https://api.gateio.ws{path_ord}?{query_ord}"
            ts_ord = str(int(time.time()))
            body_hash_ord = hashlib.sha512(b'').hexdigest()
            msg_ord = f"GET\n{path_ord}\n{query_ord}\n{body_hash_ord}\n{ts_ord}"
            sign_ord = hmac.new(self.secret_key.encode('utf-8'), msg_ord.encode('utf-8'), hashlib.sha512).hexdigest()
            headers["Timestamp"] = ts_ord
            headers["SIGN"] = sign_ord
            
            r_ord = requests.get(url_ord, headers=headers, timeout=10, proxies=proxies)
            orders_raw = r_ord.json()
            if isinstance(orders_raw, list):
                for o in orders_raw:
                    oid = str(o.get('id'))
                    sz = float(o.get('size', 0))
                    self.orders_map[oid] = {
                        'orderId': oid,
                        'price': float(o.get('price', 0)),
                        'vol': abs(sz),
                        'side': 1 if sz > 0 else 3,
                        'symbol': o.get('contract'),
                        'origQty': abs(sz)
                    }
                self.orders_updated.emit(list(self.orders_map.values()))
                self.log(f"Fetched {len(orders_raw)} open orders via REST. Symbols: {[o.get('contract') for o in orders_raw]}")
        except Exception as e:
            self.log(f"REST Snapshot Error: {e}")
            self.running = False

    def run(self):
        # Fetch snapshot via REST immediately to signal 'connected' status and populate data
        self._fetch_rest_snapshot()
        # WebSocket Loop for real-time updates
        url = "wss://fx-ws.gateio.ws/v4/ws/usdt"
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                    if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                        phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(url, on_message=self.on_message, on_open=self.on_open)
                self.ws.run_forever(
                    ping_interval=20, ping_timeout=5,
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e:
                print(f"[GatePrivateWS(core)] WS loop error: {e}")
            if self.running: time.sleep(2)

    def stop(self):
        self.running = False
        if self.ws: self.ws.close()

class BitgetWorker(QThread):
    def __init__(self, symbol, signals, market_type="futures"):
        super().__init__()
        # Bitget symbol cleaning
        clean_symbol = symbol.upper()
        for suffix in ["_SPOT", "_FUTURES", "_PERP"]:
            if clean_symbol.endswith(suffix):
                clean_symbol = clean_symbol.replace(suffix, "")
        self.symbol = clean_symbol.replace('_', '')
        self.market_type = market_type.lower()
        self.signals = signals
        self.running = True
        self.ws = None

    def on_message(self, ws, message):
        if not self.running: return
        try:
            data = json.loads(message)
            if data.get("event") == "subscribe":
                # print(f"[Bitget] Subscribed Successfully: {data.get('arg')}")
                return
            if data.get("event") == "error":
                print(f"[Bitget] WS ERROR: {data}")
                return
                
            channel = data.get("arg", {}).get("channel")
            action = data.get("action")
            events = data.get("data", [])
            if not events: return

            if channel == "books":
                for event in events:
                    bids = [[float(x[0]), float(x[1])] for x in event.get("bids", [])]
                    asks = [[float(x[0]), float(x[1])] for x in event.get("asks", [])]
                    if bids or asks:
                        self.signals.sec_depth_updated.emit({
                            "bids": bids, "asks": asks, "exchange": "BITGET",
                            "action": "snapshot" if action == "snapshot" else "update"
                        })
            elif channel == "trade":
                for t in events:
                    # Bitget trade: {"ts": "...", "price": "...", "size": "...", "side": "buy/sell"}
                    self.signals.sec_trade_received.emit({
                        "p": t['price'],
                        "v": abs(float(t['size'])),
                        "S": 1 if t['side'] == 'buy' else 2,
                        "t": int(t['ts']),
                        "exchange": "BITGET"
                    })
        except Exception as e:
            print(f"[BitgetWorker] Msg Error: {e}")

    def on_open(self, ws):
        # Subscribe to depth (books) and trades
        sub_data = {
            "op": "subscribe",
            "args": [
                {
                    "instType": "USDT-FUTURES",
                    "channel": "books",
                    "instId": self.symbol
                },
                {
                    "instType": "USDT-FUTURES",
                    "channel": "trade",
                    "instId": self.symbol
                }
            ]
        }
        # print(f"[BitgetWorker] Subscribing: {self.symbol}")
        ws.send(json.dumps(sub_data))

    def run(self):
        url = "wss://ws.bitget.com/v2/ws/public"
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                    if self.proxy_url and self.proxy_mode == "All Connections":
                        phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(url, on_message=self.on_message, on_open=self.on_open)
                self.ws.run_forever(
                    ping_interval=20, ping_timeout=5,
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e:
                print(f"[BitgetWorker(core)] WS loop error: {e}")
            if self.running: time.sleep(2)

    def stop(self):
        self.running = False
        if self.ws: self.ws.close()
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
        
    def log(self, text):
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        print(f"[{now}] [BitgetPrivateWS] {text}")

    def _generate_signature(self, timestamp):
        # Bitget WS Auth Signature: Base64(HMAC-SHA256(secret, timestamp + "GET" + "/user/verify"))
        message = str(timestamp) + "GET" + "/user/verify"
        mac = hmac.new(bytes(self.secret_key, encoding='utf8'), bytes(message, encoding='utf8'), digestmod=hashlib.sha256)
        return base64.b64encode(mac.digest()).decode('utf8')

    def start(self):
        if not self.api_key: return
        self.running = True
        threading.Thread(target=self._run, daemon=True).start()

    def set_symbol(self, symbol):
        new_sym = symbol.replace('_', '').upper()
        if self.symbol != new_sym:
            self.log(f"Symbol changed: {self.symbol} -> {new_sym}. Re-syncing...")
            self.symbol = new_sym
            if self.running:
                import threading
                threading.Thread(target=self.fetch_initial_data, daemon=True).start()

    def stop(self):
        self.running = False
        if self.ws: self.ws.close()

    def _run(self):
        url = "wss://ws.bitget.com/v2/ws/private"
        while self.running:
            try:
                phost, pport, pauth, ptype = None, None, None, None
                if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                    if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                        phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(
                    url, 
                    on_open=self.on_open, 
                    on_message=self.on_message,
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
        # Login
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

    def on_message(self, ws, message):
        if not self.running: return
        try:
            # self.log(f"RAW: {message}") # Uncomment for deep debug
            data = json.loads(message)
            event = data.get('event')
            
            if event == 'login':
                if str(data.get('code')) == '0':
                    self.log("Login Success")
                    # REST Fallback for initial data
                    self.fetch_initial_data()
                    
                    subs = [
                        {"instType": "USDT-FUTURES", "channel": "account", "coin": "default"},
                        {"instType": "USDT-FUTURES", "channel": "positions", "instId": "default"},
                        {"instType": "USDT-FUTURES", "channel": "orders", "instId": "default"}
                    ]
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
            
            if channel == 'account':
                self.log(f"BITGET Account Push: {message}")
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
                            # self.log(f"BITGET Equity: {base_bal} | Local Free: {avail}")
                            self.balance_updated.emit(avail)
                        except Exception as e:
                            self.log(f"BITGET Balance parsing error: {e}")
            elif channel == 'positions':
                # self.log(f"RAW Position Update: {json.dumps(data)}") # DEEP DEBUG
                if not items:
                    self.position_updated.emit({})
                    return
                    
                for item in items:
                    item_sym = item.get('symbol', item.get('instId', ''))
                    # Removed strict filtering by self.symbol (global worker manages all symbols)
                    try:
                        size = float(item.get('total', 0))
                        # For global counts, we always emit symbol and abs size
                        side_raw = item.get('holdSide', '').lower()
                        pos_obj = {
                            'entryPrice': float(item.get('openPriceAvg', 0)),
                            'size': abs(size),
                            'side': 1 if side_raw == 'long' else 2,
                            'pnl': float(item.get('unrealizedPL', 0)),
                            'symbol': item_sym
                        }
                        self.position_updated.emit(pos_obj)
                    except Exception as e:
                        self.log(f"Position parsing error: {e}")
                
            elif channel == 'orders':
                if items:
                    # self.log(f"Orders update: {len(items)} items")
                    for item in items:
                        item_sym = item.get('symbol', item.get('instId', ''))
                        # Removed symbol filtering for global signal persistence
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
                                self.log(f"Order {oid} removed (Status: {status})")
                        else:
                            # 1=Buy, 3=Sell
                            btn_side = item.get('side', '').lower()
                            price = float(item.get('price', 0))
                            size = float(item.get('size', 0))
                            
                            # Track local frozen margin 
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
                    
                    # NOTE: Removed proactive refresh to prevent UI flicker
        except Exception as e:
            self.log(f"on_message processing error: {e} | Raw: {message[:300]}")

    def fetch_initial_data(self):
        try:
            from universal_ladder.bitget_trader import BitgetTrader
            temp_trader = BitgetTrader(self.api_key, self.secret_key, self.passphrase, market_type=self.market_type)
            
            # Reset map to avoid ghost orders
            self.orders_map = {}
            self._order_margins = {}
            
            # 1. Balance
            bal = temp_trader.get_balance()
            if bal > 0:
                self._total_balance = bal
                avail = self._total_balance - sum(self._order_margins.values())
                self.balance_updated.emit(avail)
                
            # 2. Open Orders (Fetch filtered by symbol for Spot compatibility if needed)
            self.log(f"Fetching open orders ({self.symbol if self.market_type=='spot' else 'All'}) via REST...")
            # Bitget V2 Spot requires a symbol, Mix (Futures) can take empty string for all.
            fetch_sym = self.symbol if self.market_type == "spot" else ""
            orders = temp_trader.get_open_orders(fetch_sym)
            if orders:
                self.log(f"Found {len(orders)} open Bitget Futures orders via REST")
                for o in orders:
                    if not isinstance(o, dict):
                        continue
                    oid = o.get('orderId')
                    btn_side = o.get('side', '').lower()
                    osym = o.get('symbol', o.get('instId', self.symbol)) 
                    price = float(o.get('price', 0))
                    size = float(o.get('size', 0))
                    
                    if oid not in self._order_margins:
                        try:
                            lev = float(o.get('leverage') or 10)
                            if lev <= 0: lev = 10
                            notional = float(o.get('notionalUsd') or (price * size))
                            margin = (notional / lev) + (notional * 0.002)
                            self._order_margins[oid] = margin
                        except: pass
                        
                    self.log(f"  Order: {oid} | Symbol: {osym} | Side: {btn_side} | Price: {price} | Qty: {size}")
                    self.orders_map[oid] = {
                        'orderId': oid,
                        'price': price,
                        'vol': size,
                        'side': 1 if btn_side == 'buy' else 3,
                        'symbol': osym
                    }
                avail = self._total_balance - sum(self._order_margins.values())
                self.balance_updated.emit(avail)
            
            self.orders_updated.emit(list(self.orders_map.values()))

            # 3. Position
            pos = temp_trader.get_position(self.symbol)
            if pos and pos.get('size', 0) > 0:
                self.log(f"Fetched initial position via REST: {pos}")
                self.position_updated.emit(pos)
            else:
                self.position_updated.emit({})
        except Exception as e:
            self.log(f"fetch_initial_data error: {e}")



class BitgetSpotPrivateWSWorker(QObject):
    balance_updated = pyqtSignal(float)
    orders_updated = pyqtSignal(list)
    order_removed = pyqtSignal()
    position_updated = pyqtSignal(dict)
    
    def __init__(self, api_key, secret_key, passphrase, symbol):
        super().__init__()
        self.api_key = api_key
        self.secret_key = secret_key
        self.passphrase = passphrase
        self.symbol = symbol.replace('_', '').upper()
        self.running = False
        self.ws = None
        self.orders_map = {}
        
    def log(self, text):
        now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        print(f"[{now}] [BitgetSpotWS] {text}")

    def _generate_signature(self, timestamp):
        message = str(timestamp) + "GET" + "/user/verify"
        mac = hmac.new(bytes(self.secret_key, encoding='utf8'), bytes(message, encoding='utf8'), digestmod=hashlib.sha256)
        return base64.b64encode(mac.digest()).decode('utf8')

    def set_symbol(self, symbol):
        new_sym = symbol.replace('_', '').upper()
        if self.symbol != new_sym:
            self.log(f"Symbol changed: {self.symbol} -> {new_sym}. Re-syncing...")
            self.symbol = new_sym
            # Trigger fresh fetch for the new symbol
            if self.running:
                threading.Thread(target=self.fetch_initial_data, daemon=True).start()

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
                if hasattr(self, 'proxy_url') and hasattr(self, 'proxy_mode'):
                    if self.proxy_url and self.proxy_mode in ["Private Only", "All Connections"]:
                        phost, pport, pauth, ptype = parse_proxy_url(self.proxy_url)

                self.ws = websocket.WebSocketApp(url, on_open=self.on_open, on_message=self.on_message)
                self.ws.run_forever(
                    ping_interval=20, ping_timeout=5,
                    http_proxy_host=phost, http_proxy_port=pport, 
                    http_proxy_auth=pauth, proxy_type=ptype
                )
            except Exception as e: self.log(f"WS Runtime Error: {e}")
            if self.running: time.sleep(5)

    def on_open(self, ws):
        timestamp = str(int(time.time() * 1000))
        sign = self._generate_signature(timestamp)
        ws.send(json.dumps({"op": "login", "args": [{"apiKey": self.api_key, "passphrase": self.passphrase, "timestamp": timestamp, "sign": sign}]}))

    def on_message(self, ws, message):
        if not self.running: return
        try:
            data = json.loads(message)
            if data.get('event') == 'login':
                if str(data.get('code')) == '0':
                    self.log("Login Success")
                    self.fetch_initial_data()
                    ws.send(json.dumps({"op": "subscribe", "args": [{"instType": "SPOT", "channel": "account", "coin": "default"}, {"instType": "SPOT", "channel": "orders", "instId": "default"}]}))
                return
            arg = data.get('arg', {})
            channel = arg.get('channel')
            items = data.get('data', [])
            if channel == 'account':
                for item in items:
                    if (item.get('coin') or '').upper() == 'USDT':
                        self.balance_updated.emit(float(item.get('available') or item.get('equity') or 0))
            elif channel == 'orders':
                for item in items:
                    oid = item.get('orderId')
                    status = item.get('status', '').lower()
                    
                    if status in ['filled', 'cancelled', 'canceled']:
                        if oid in self.orders_map:
                            del self.orders_map[oid]
                            self.order_removed.emit()
                            self.orders_updated.emit(list(self.orders_map.values()))
                    else:
                        # Extract fields handling both v1/v2 possible formats
                        sym = item.get('instId') or item.get('symbol') or self.symbol
                        btn_price = item.get('price') or item.get('priceAvg') or '0'
                        price = float(btn_price)
                        
                        # Bitget Spot: 'size' is USDT amount, token qty = size / price
                        usdt_amount = float(item.get('size') or 0)
                        vol = (usdt_amount / price) if price > 0 else usdt_amount
                        
                        side_str = item.get('side', '').lower()
                        side_code = 1 if side_str == 'buy' else 3
                        
                        self.orders_map[oid] = {
                            'orderId': oid, 
                            'price': price, 
                            'vol': vol, 
                            'side': side_code,
                            'symbol': sym,
                            'type': 'limit'
                        }
                self.orders_updated.emit(list(self.orders_map.values()))
        except Exception as e: self.log(f"Msg Error: {e}")


    def fetch_initial_data(self):
        try:
            from universal_ladder.bitget_trader import BitgetTrader
            temp_trader = BitgetTrader(self.api_key, self.secret_key, self.passphrase, market_type="spot")
            
            # 1. Balance
            bal = temp_trader.get_balance()
            if bal > 0:
                self.balance_updated.emit(bal)
                
            # 2. Open Orders - pass None to fetch ALL symbols (not just current)
            self.log(f"Fetching open orders (all symbols) via REST...")
            orders = temp_trader.get_open_orders(None)
            
            new_orders_map = {} # Use local map to avoid clearing production data during wait
            if orders:
                self.log(f"Found {len(orders)} open Bitget Spot orders via REST")
                for o in orders:
                    oid = o.get('orderId')
                    btn_side = o.get('side', '').lower()
                    osym = o.get('symbol', o.get('instId', self.symbol)) 
                    
                    # Bitget V2 Spot API returns the limit price in 'priceAvg' instead of 'price' for unfilled orders
                    str_price = o.get('price') or o.get('priceAvg') or o.get('presetPrice') or '0'
                    price = float(str_price if str_price else 0)
                    
                    # Bitget Spot: 'size' is USDT amount, token qty = size / price
                    usdt_amount = float(o.get('size') or 0)
                    size = (usdt_amount / price) if price > 0 else usdt_amount
                    
                    self.orders_map[oid] = {
                        'orderId': oid,
                        'price': price,
                        'vol': size,
                        'side': 1 if btn_side == 'buy' else 3,
                        'symbol': osym,
                        'type': 'limit'
                    }
            else:
                self.log(f"No open Bitget Spot orders found via REST")
            self.orders_updated.emit(list(self.orders_map.values()))
        except Exception as e:
            self.log(f"fetch_initial_data error: {e}")

