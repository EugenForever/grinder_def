import hmac
import hashlib
import time
import json
import base64
from urllib.parse import urlencode
from curl_cffi import requests as curl_requests
from datetime import datetime

class OKXTrader:
    def __init__(self, api_key=None, secret_key=None, passphrase=None, market_type="futures", use_demo=False):
        self.api_key = api_key
        self.secret_key = secret_key
        self.passphrase = passphrase
        self.market_type = market_type.lower()
        self.use_demo = use_demo
        self.base_url = "https://www.okx.com"
        
        self.session = curl_requests.Session(
            impersonate="chrome120",
            http_version=2,
            verify=False,
            trust_env=False
        )
        
    def _generate_signature(self, timestamp, method, request_path, body=""):
        if not self.secret_key:
            return ""
        message = timestamp + method.upper() + request_path + body
        mac = hmac.new(bytes(self.secret_key, encoding='utf8'), bytes(message, encoding='utf8'), digestmod='sha256')
        d = mac.digest()
        return base64.b64encode(d).decode('utf8')

    def _get_headers(self, timestamp, method, request_path, body=""):
        sign = self._generate_signature(timestamp, method, request_path, body)
        headers = {
            'Content-Type': 'application/json',
            'OK-ACCESS-KEY': self.api_key or "",
            'OK-ACCESS-SIGN': sign,
            'OK-ACCESS-TIMESTAMP': timestamp,
            'OK-ACCESS-PASSPHRASE': self.passphrase or "",
        }
        if self.use_demo:
            headers['x-simulated-trading'] = '1'
        return headers

    def _request(self, method, path, params=None, body=None):
        # Precise ISO8601 with milliseconds as expected by OKX
        timestamp = datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'
        
        full_path = path
        if params:
            query = urlencode(params)
            full_path += f"?{query}"
            
        body_str = ""
        if body:
            # Compact separators are critical for OKX signatures
            body_str = json.dumps(body, separators=(',', ':'))
            
        headers = self._get_headers(timestamp, method, full_path, body_str)
        url = self.base_url + full_path
        
        try:
            if method == "POST":
                response = self.session.post(url, data=body_str, headers=headers, timeout=5)
            else:
                response = self.session.get(url, headers=headers, timeout=5)
            return response.json()
        except Exception as e:
            return {"code": "-1", "msg": str(e)}

    def get_inst_id(self, symbol):
        # OKX format: BTC-USDT or BTC-USDT-SWAP
        if "_" in symbol:
            base, quote = symbol.split("_")
            if self.market_type == "futures":
                return f"{base}-{quote}-SWAP"
            else:
                return f"{base}-{quote}"
        return symbol

    def place_order(self, symbol, price, quantity, side):
        """Place Limit Order"""
        t_start = time.perf_counter()
        inst_id = self.get_inst_id(symbol)
            
        body = {
            "instId": inst_id,
            "tdMode": "cross" if self.market_type == "futures" else "cash",
            "side": "buy" if side == 1 else "sell",
            "ordType": "limit",
            "sz": str(quantity),
            "px": str(price)
        }
        
        res = self._request("POST", "/api/v5/trade/order", body=body)
        total_ms = (time.perf_counter() - t_start) * 1000
        
        success = res.get("code") == "0"
        return {
            "success": success,
            "data": res,
            "profile": {"total_ms": total_ms}
        }

    def place_market_order(self, symbol, quantity, side, reduce_only=False):
        """Place Market Order"""
        t_start = time.perf_counter()
        inst_id = self.get_inst_id(symbol)
            
        body = {
            "instId": inst_id,
            "tdMode": "cross" if self.market_type == "futures" else "cash",
            "side": "buy" if side == 1 else "sell",
            "ordType": "market",
            "sz": str(quantity)
        }
        if reduce_only and self.market_type == "futures":
            body["reduceOnly"] = True
        
        res = self._request("POST", "/api/v5/trade/order", body=body)
        total_ms = (time.perf_counter() - t_start) * 1000
        
        success = res.get("code") == "0"
        return {
            "success": success,
            "data": res,
            "profile": {"total_ms": total_ms}
        }

    def cancel_all(self, symbol):
        """Cancel all open orders for a symbol"""
        inst_id = self.get_inst_id(symbol)
            
        # First fetch open orders
        orders_res = self._request("GET", "/api/v5/trade/orders-pending", params={"instId": inst_id})
        if orders_res.get("code") != "0":
            return {"success": False, "data": orders_res}
            
        orders = orders_res.get("data", [])
        if not orders:
            return {"success": True, "data": "No orders to cancel"}
            
        # Prepare batch cancel
        cancel_list = [{"instId": inst_id, "ordId": o["ordId"]} for o in orders]
        res = self._request("POST", "/api/v5/trade/cancel-batch-orders", body=cancel_list)
        
        return {
            "success": res.get("code") == "0",
            "data": res,
            "profile": {"total_ms": 0}
        }

