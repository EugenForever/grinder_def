import hmac
import hashlib
import time
import json
import math
from urllib.parse import urlencode
from curl_cffi import requests as curl_requests

class BybitTrader:
    def __init__(self, api_key=None, secret_key=None, market_type="futures"):
        self.api_key = api_key
        self.secret_key = secret_key
        self.market_type = market_type.lower()
        self.base_url = "https://api.bybit.com"
        self.category = "linear" if self.market_type == "futures" else "spot"
        self.rules = {}  # symbol -> {tickSize, lotSize, minQty, pricePrec, qtyPrec}
        
        self.time_offset = -1000 # Default fallback
        self.session = curl_requests.Session(
            impersonate="chrome120",
            http_version=2,
            verify=False,
            trust_env=False
        )
        
    def _get_sign(self, timestamp, params_str, recv_window="5000"):
        if not self.secret_key:
            return ""
        # Bybit v5 signing: timestamp + api_key + recv_window + params_str
        val = str(timestamp) + self.api_key + str(recv_window) + params_str
        return hmac.new(self.secret_key.encode('utf-8'), val.encode('utf-8'), hashlib.sha256).hexdigest()

    def sync_time(self):
        """Fetch server time and calculate offset to local time"""
        try:
            # Bybit V5 market time endpoint
            res = self._request("GET", "/v5/market/time")
            if res.get('retCode') == 0:
                server_time = int(res['result']['timeNano']) // 1000000
                local_time = int(time.time() * 1000)
                self.time_offset = server_time - local_time
                # print(f"[BybitTrader] Time synchronized. Offset: {self.time_offset}ms")
                return True
        except Exception as e:
            # print(f"[BybitTrader] Time sync error: {e}")
            pass
        return False

    def _request(self, method, path, params=None, body=None, signed=False):
        timestamp = str(int(time.time() * 1000 + self.time_offset))
        recv_window = "10000"
        
        full_path = path
        query_string = ""
        if params:
            query_string = urlencode(params)
            full_path += f"?{query_string}"
            
        body_str = ""
        if body:
            body_str = json.dumps(body, separators=(',', ':'))
            
        headers = {"Content-Type": "application/json"}
        
        if signed:
            headers.update({
                "X-BAPI-API-KEY": self.api_key,
                "X-BAPI-TIMESTAMP": timestamp,
                "X-BAPI-RECV-WINDOW": recv_window,
                "X-BAPI-SIGN": self._get_sign(timestamp, query_string if method == "GET" else body_str, recv_window)
            })
            
        url = self.base_url + full_path
        
        try:
            if method == "POST":
                response = self.session.post(url, data=body_str, headers=headers, timeout=5)
            else:
                response = self.session.get(url, headers=headers, timeout=5)
            return response.json()
        except Exception as e:
            return {"retCode": -1, "retMsg": str(e)}

    def load_exchange_info(self, symbol=None):
        """Fetch trading rules from Bybit V5"""
        try:
            params = {"category": self.category}
            if symbol:
                params["symbol"] = symbol.replace("_", "")
            
            res = self._request("GET", "/v5/market/instruments-info", params=params)
            if res.get('retCode') == 0:
                for s in res['result']['list']:
                    sym = s['symbol']
                    price_filter = s.get('priceFilter', {})
                    lot_size_filter = s.get('lotSizeFilter', {})
                    
                    tick = float(price_filter.get('tickSize', 0.1))
                    if self.category == "spot":
                        step = float(lot_size_filter.get('basePrecision', 0.000001))
                    else:
                        step = float(lot_size_filter.get('qtyStep', 0.001))
                    
                    self.rules[sym] = {
                        'tickSize': tick,
                        'stepSize': step,
                        'minQty': float(lot_size_filter.get('minOrderQty', 0.001)),
                        'pricePrec': max(0, -int(math.log10(tick))) if tick > 0 else 2,
                        'qtyPrec': max(0, -int(math.log10(step))) if step > 0 else 3
                    }
                return True
        except Exception as e:
            pass
        return False

    def format_price(self, symbol, price):
        bsym = symbol.replace("_", "")
        if bsym not in self.rules: return str(price)
        r = self.rules[bsym]
        p = round(round(price / r['tickSize']) * r['tickSize'], r['pricePrec'])
        return f"%.{r['pricePrec']}f" % p

    def format_quantity(self, symbol, quantity):
        bsym = symbol.replace("_", "")
        if bsym not in self.rules: return f"{quantity:.8f}".rstrip('0').rstrip('.')
        r = self.rules[bsym]
        # Remove automatic minQty clamping to prevent surprising volume increases.
        # Let the server reject it if it's truly below minimum.
        qty = round(round(quantity / r['stepSize']) * r['stepSize'], r['qtyPrec'])
        if qty <= 0 and quantity > 0:
            # If rounding to step results in 0, return raw (to let exchange handle it)
            return f"{quantity:.8f}".rstrip('0').rstrip('.')
        return f"%.{r['qtyPrec']}f" % qty

    def place_order(self, symbol, price, quantity, side, position_idx=0):
        """Place Limit Order V5"""
        t_start = time.perf_counter()
        bsym = symbol.replace("_", "")
        if bsym not in self.rules: self.load_exchange_info(bsym)
        
        body = {
            "category": self.category,
            "symbol": bsym,
            "side": "Buy" if side == 1 else "Sell",
            "positionIdx": position_idx,
            "orderType": "Limit",
            "qty": self.format_quantity(bsym, quantity),
            "price": self.format_price(bsym, price),
            "timeInForce": "GTC"
        }
        
        res = self._request("POST", "/v5/order/create", body=body, signed=True)
        total_ms = (time.perf_counter() - t_start) * 1000
        return {
            "success": res.get("retCode") == 0,
            "data": res,
            "profile": {"total_ms": total_ms}
        }

    def place_market_order(self, symbol, quantity, side, reduce_only=False, position_idx=0):
        """Place Market Order V5"""
        t_start = time.perf_counter()
        bsym = symbol.replace("_", "")
        if bsym not in self.rules: self.load_exchange_info(bsym)
        
        body = {
            "category": self.category,
            "symbol": bsym,
            "side": "Buy" if side == 1 else "Sell",
            "positionIdx": position_idx,
            "orderType": "Market",
            "qty": self.format_quantity(bsym, quantity)
        }
        
        if reduce_only and self.category == "linear":
            body["reduceOnly"] = True
            
        res = self._request("POST", "/v5/order/create", body=body, signed=True)
        total_ms = (time.perf_counter() - t_start) * 1000
        return {
            "success": res.get("retCode") == 0,
            "data": res,
            "profile": {"total_ms": total_ms}
        }

    def cancel_all(self, symbol):
        """Cancel all open orders for a symbol V5"""
        bsym = symbol.replace("_", "")
        body = {
            "category": self.category,
            "symbol": bsym
        }
        res = self._request("POST", "/v5/order/cancel-all", body=body, signed=True)
        return {
            "success": res.get("retCode") == 0,
            "data": res,
            "profile": {"total_ms": 0}
        }
    
    def warmup(self):
        self.sync_time()
        self.load_exchange_info()

