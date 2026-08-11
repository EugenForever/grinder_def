import time
import hashlib
import hmac
import json
import base64
from urllib.parse import urlencode
from curl_cffi import requests as curl_requests

class BitgetTrader:
    def __init__(self, api_key="", secret_key="", passphrase="", market_type="futures"):
        self.api_key = api_key
        self.secret_key = secret_key
        self.passphrase = passphrase
        self.market_type = market_type.lower()
        self.base_url = "https://api.bitget.com"
        
        self.session = curl_requests.Session(
            impersonate="chrome120",
            http_version=2,
            verify=False,
            trust_env=False
        )
        self.rules = {} # symbol -> {pricePrec, qtyPrec, minQty, minNotional}

    def _generate_signature(self, timestamp, method, request_path, body=""):
        # Bitget V2 Signature
        message = str(timestamp) + method.upper() + request_path + body
        mac = hmac.new(bytes(self.secret_key, encoding='utf8'), bytes(message, encoding='utf8'), digestmod=hashlib.sha256)
        return base64.b64encode(mac.digest()).decode('utf8')

    def _request(self, method, path, params=None, body=None):
        timestamp = str(int(time.time() * 1000))
        
        full_path = path
        if params:
            query = urlencode(params)
            full_path += f"?{query}"
            
        body_str = ""
        if body:
            body_str = json.dumps(body, separators=(',', ':'))
            
        headers = {
            'ACCESS-KEY': self.api_key,
            'ACCESS-SIGN': self._generate_signature(timestamp, method, full_path, body_str),
            'ACCESS-TIMESTAMP': timestamp,
            'ACCESS-PASSPHRASE': self.passphrase,
            'Content-Type': 'application/json',
            'locale': 'en-US'
        }
        
        url = self.base_url + full_path
        if self.market_type == "futures":
            print(f"[Bitget-REST] {method} {url} | Params: {params} | Body: {body}")
        
        try:
            if method == "POST":
                response = self.session.post(url, data=body_str, headers=headers, timeout=5)
            elif method == "DELETE":
                response = self.session.delete(url, data=body_str, headers=headers, timeout=5)
            else:
                response = self.session.get(url, headers=headers, timeout=5)
            
            return response.json()
        except Exception as e:
            return {"code": "-1", "msg": str(e)}

    def load_exchange_info(self, symbol):
        """Fetch symbol rules from Bitget V2 API"""
        bsym = symbol.replace("_", "").replace("-", "").upper()
        if bsym in self.rules: return self.rules[bsym]

        try:
            if self.market_type == "futures":
                # For Futures, we fetch all contracts once or for specific productType
                # Bitget V2 Futures: productType=USDT-FUTURES
                path = "/api/v2/mix/market/contracts"
                params = {"productType": "USDT-FUTURES"}
                res = self._request("GET", path, params=params)
                if res.get("code") == "00000":
                    for item in res.get("data", []):
                        s = item.get("symbol")
                        self.rules[s] = {
                            "pricePrec": int(item.get("pricePlace", 2)),
                            "qtyPrec": int(item.get("volumePlace", 0)),
                            "minQty": float(item.get("minTradeNum", 1.0)),
                            "minNotional": float(item.get("minTradeUSDT", 0.0)),
                            "multiplier": float(item.get("sizeMultiplier", 1.0))
                        }
            else:
                # For Spot, we fetch symbol info
                path = "/api/v2/spot/public/symbols"
                params = {"symbol": bsym}
                res = self._request("GET", path, params=params)
                if res.get("code") == "00000":
                    data = res.get("data", [])
                    if data and isinstance(data, list):
                        item = data[0]
                        self.rules[bsym] = {
                            "pricePrec": int(item.get("pricePrecision", 2)),
                            "qtyPrec": int(item.get("quantityPrecision", 2)),
                            "minQty": float(item.get("minTradeAmount", 0.0001)),
                            "minNotional": float(item.get("minTradeUSDT", 0.0))
                        }
            
            return self.rules.get(bsym, {})
        except Exception as e:
            print(f"[BitgetTrader] load_exchange_info error: {e}")
            return {}

    def format_price(self, symbol, price):
        bsym = symbol.replace("_", "").replace("-", "").upper()
        r = self.rules.get(bsym)
        if not r: 
            # Try to load if not present
            r = self.load_exchange_info(bsym)
            if not r: return str(price)
            
        prec = r.get("pricePrec", 2)
        return f"%.{prec}f" % round(float(price), prec)

    def format_quantity(self, symbol, quantity):
        bsym = symbol.replace("_", "").replace("-", "").upper()
        r = self.rules.get(bsym)
        if not r:
            r = self.load_exchange_info(bsym)
            if not r: return str(quantity)
            
        prec = r.get("qtyPrec", 2)
        qty = max(float(quantity), r.get("minQty", 0))
        return f"%.{prec}f" % round(qty, prec)

    def place_order(self, symbol, price, quantity, side):
        """Place Limit Order"""
        t_start = time.perf_counter()
        bsym = symbol.replace("_", "").upper()
        
        # Load rules if missing
        if bsym not in self.rules:
            self.load_exchange_info(bsym)
            
        q_str = self.format_quantity(bsym, quantity)
        p_str = self.format_price(bsym, price)
        
        if self.market_type == "futures":
            body = {
                "symbol": bsym,
                "productType": "USDT-FUTURES",
                "marginCoin": "USDT",
                "marginMode": "crossed",
                "side": "buy" if side == 1 else "sell",
                "orderType": "limit",
                "price": p_str,
                "size": q_str
            }
            path = "/api/v2/mix/order/place-order"
        else:
            body = {
                "symbol": bsym,
                "side": "buy" if side == 1 else "sell",
                "orderType": "limit",
                "force": "gtc",
                "price": p_str,
                "size": q_str
            }
            path = "/api/v2/spot/trade/place-order"
        
        res = self._request("POST", path, body=body)
        total_ms = (time.perf_counter() - t_start) * 1000
        
        return {
            "success": res.get("code") == "00000",
            "data": res,
            "profile": {"total_ms": total_ms}
        }

    def place_market_order(self, symbol, quantity, side, reduce_only=False):
        """Place Market Order"""
        t_start = time.perf_counter()
        bsym = symbol.replace("_", "").upper()
        
        if bsym not in self.rules:
            self.load_exchange_info(bsym)
            
        q_str = self.format_quantity(bsym, quantity)
        
        if self.market_type == "futures":
            body = {
                "symbol": bsym,
                "productType": "USDT-FUTURES",
                "marginCoin": "USDT",
                "marginMode": "crossed",
                "side": "buy" if side == 1 else "sell",
                "orderType": "market",
                "size": q_str
            }
            if reduce_only:
                body["reduceOnly"] = "YES"
            path = "/api/v2/mix/order/place-order"
        else:
            body = {
                "symbol": bsym,
                "side": "buy" if side == 1 else "sell",
                "orderType": "market",
                "size": q_str
            }
            path = "/api/v2/spot/trade/place-order"
        
        res = self._request("POST", path, body=body)
        total_ms = (time.perf_counter() - t_start) * 1000
        
        return {
            "success": res.get("code") == "00000",
            "data": res,
            "profile": {"total_ms": total_ms}
        }

    def cancel_order(self, symbol, order_id):
        """Cancel a single order"""
        t_start = time.perf_counter()
        bsym = symbol.replace("_", "").upper()
        
        if self.market_type == "futures":
            body = {
                "symbol": bsym,
                "productType": "USDT-FUTURES",
                "marginCoin": "USDT",
                "orderId": str(order_id)
            }
            path = "/api/v2/mix/order/cancel-order"
        else:
            body = {
                "symbol": bsym,
                "orderId": str(order_id)
            }
            path = "/api/v2/spot/trade/cancel-order"
            
        res = self._request("POST", path, body=body)
        total_ms = (time.perf_counter() - t_start) * 1000
        
        return {
            "success": res.get("code") == "00000",
            "data": res,
            "profile": {"total_ms": total_ms}
        }

    def cancel_all(self, symbol):
        """Cancel all open orders for a symbol"""
        bsym = symbol.replace("_", "").upper()
        
        if self.market_type == "futures":
            body = {
                "symbol": bsym,
                "productType": "USDT-FUTURES"
            }
            path = "/api/v2/mix/order/cancel-all-orders"
            res = self._request("POST", path, body=body)
        else:
            # Spot: Fetch open orders first, then batch cancel
            orders = self.get_open_orders(symbol)
            if not orders:
                return {"success": True, "data": "No orders to cancel"}
            
            # Batch cancel (up to 50 orders per request for V2 Spot)
            order_ids = [str(o['orderId']) for o in orders]
            
            # Bitget V2 Spot: batch-cancel-order expects "orderList" as list of objects
            # e.g. {"symbol": "BTCUSDT", "orderList": [{"orderId": "123"}, {"orderId": "456"}]}
            order_list_objects = [{"orderId": oid} for oid in order_ids]
            
            body = {
                "symbol": bsym,
                "orderList": order_list_objects 
            }
            path = "/api/v2/spot/trade/batch-cancel-order"
            res = self._request("POST", path, body=body)
            
        return {
            "success": res.get("code") == "00000",
            "data": res,
            "profile": {"total_ms": 0}
        }

    def get_balance(self):
        """Fetch balance"""
        if self.market_type == "futures":
            res = self._request("GET", "/api/v2/mix/account/accounts", params={"productType": "USDT-FUTURES"})
        else:
            res = self._request("GET", "/api/v2/spot/account/assets")
            
        if res.get('code') == '00000':
            data = res.get('data', [])
            if isinstance(data, list):
                for acc in data:
                    coin_key = 'marginCoin' if self.market_type == "futures" else 'coin'
                    if acc.get(coin_key) == 'USDT' or acc.get('coin') == 'USDT':
                        val_key = 'available' if self.market_type == "futures" else 'available'
                        return float(acc.get(val_key, 0))
        return 0.0

    def get_position(self, symbol):
        if self.market_type == "futures":
            bsym = symbol.replace("_", "").upper()
            res = self._request("GET", "/api/v2/mix/account/positions", params={
                "productType": "USDT-FUTURES",
                "symbol": bsym
            })
            if res.get('code') == '00000':
                data = res.get('data', [])
                if data:
                    for pos in data:
                        try:
                            total = float(pos.get('total', 0))
                            if total > 0:
                                return {
                                    'entryPrice': float(pos.get('openPriceAvg', 0)),
                                    'size': abs(total),
                                    'side': 1 if pos.get('holdSide') == 'long' else 2,
                                    'pnl': float(pos.get('unrealizedPL', 0))
                                }
                        except: continue
        return {}

    def get_open_orders(self, symbol=None):
        """Fetch all open orders for a symbol. If symbol is None/empty, fetch ALL items."""
        if self.market_type == "futures":
            if not symbol or symbol == "DEFAULT" or symbol == "":
                params = {"productType": "USDT-FUTURES"}
                path = "/api/v2/mix/order/orders-pending"
            else:
                bsym = symbol.replace("_", "").upper()
                params = {"productType": "USDT-FUTURES", "symbol": bsym}
                path = "/api/v2/mix/order/orders-pending"
        else:
            # Spot: try without symbol first (returns all orders on Bitget V2)
            # If that fails, fall back to symbol-specific request
            path = "/api/v2/spot/trade/unfilled-orders"
            res_all = self._request("GET", path, params={})
            if res_all.get('code') == '00000':
                data = res_all.get('data', [])
                if isinstance(data, dict):
                    data = data.get('entrustedList') or data.get('list') or []
                if not isinstance(data, list):
                    data = []
                print(f"[BitgetTrader] get_open_orders (spot, all symbols) fetched {len(data)} orders")
                return data
            # Fallback: try with specific symbol if provided
            if not symbol or symbol == "DEFAULT" or symbol == "":
                return []
            bsym = symbol.replace("_", "").upper()
            params = {"symbol": bsym}
            
        res = self._request("GET", path, params=params)
        if res.get('code') == '00000' or res.get('code') == '0':
            data = res.get('data', [])
            if isinstance(data, dict):
                # Try common list fields for Bitget V2
                data = data.get('entrustedList') or data.get('list') or []
            
            if not isinstance(data, list):
                print(f"[BitgetTrader] get_open_orders ERROR: data is not a list: {type(data)} | {data}")
                data = []

            if self.market_type == "futures":
                print(f"[BitgetTrader] get_open_orders (futures) fetched {len(data)} orders")
            return data
        else:
            if self.market_type == "futures":
                print(f"[BitgetTrader] get_open_orders (futures) ERROR: {res}")
        return []

