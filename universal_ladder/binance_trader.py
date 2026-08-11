import hmac
import hashlib
import time
import json
import math
from urllib.parse import urlencode
from curl_cffi import requests as curl_requests

class BinanceTrader:
    def __init__(self, api_key=None, secret_key=None, market_type="futures"):
        self.api_key = api_key
        self.secret_key = secret_key
        self.market_type = market_type.lower()
        
        if self.market_type == "futures":
            self.base_url = "https://fapi.binance.com"
            self.api_path = "/fapi/v1"
        else:
            self.base_url = "https://api.binance.com"
            self.api_path = "/api/v3"
            
        self.time_offset = 0
        self.rules = {} # symbol -> {tickSize, stepSize, minQty, pricePrec, qtyPrec}
        
        self.session = curl_requests.Session(
            impersonate="chrome120",
            http_version=2,
            verify=False,
            trust_env=False
        )
        
        if self.api_key:
            self.session.headers.update({
                "X-MBX-APIKEY": self.api_key,
                "Content-Type": "application/x-www-form-urlencoded"
            })

    def load_exchange_info(self, symbol=None):
        """Fetch trading rules from Binance"""
        try:
            path = f"{self.api_path}/exchangeInfo"
            res = self.session.get(f"{self.base_url}{path}", timeout=5).json()
            if 'symbols' in res:
                for s in res['symbols']:
                    sym = s['symbol']
                    if symbol and sym != symbol.replace("_", "").replace("-", ""): continue
                    
                    filters = {f['filterType']: f for f in s['filters']}
                    pf = filters.get('PRICE_FILTER', {})
                    ls = filters.get('LOT_SIZE', {})
                    
                    tick = float(pf.get('tickSize', 0.1))
                    step = float(ls.get('stepSize', 0.001))
                    
                    rule = {
                        'tickSize': tick,
                        'stepSize': step,
                        'minQty': float(ls.get('minQty', 0.001)),
                        'pricePrec': max(0, -int(math.log10(tick))) if tick > 0 else 8,
                        'qtyPrec': max(0, -int(math.log10(step))) if step > 0 else 8
                    }
                    
                    if self.market_type == "futures":
                        mn = filters.get('MIN_NOTIONAL', {})
                        rule['minNotional'] = float(mn.get('notional', 5.0))
                    else:
                        mn = filters.get('NOTIONAL', filters.get('MIN_NOTIONAL', {}))
                        rule['minNotional'] = float(mn.get('minNotional', 10.0))
                    
                    self.rules[sym] = rule
                return True
        except Exception as e:
            pass
        return False

    def sync_time(self):
        """Fetch server time and calculate offset to local time"""
        try:
            path = f"{self.api_path}/time"
            res = self.session.get(f"{self.base_url}{path}", timeout=5).json()
            if 'serverTime' in res:
                server_time = int(res['serverTime'])
                local_time = int(time.time() * 1000)
                self.time_offset = server_time - local_time
                return True
        except Exception as e:
            pass
        return False

    def _get_sign(self, query_string):
        return hmac.new(
            self.secret_key.encode('utf-8'),
            query_string.encode('utf-8'),
            hashlib.sha256
        ).hexdigest()

    def _request(self, method, path, params=None, signed=False):
        if not params:
            params = {}
        
        if signed:
            params['timestamp'] = int(time.time() * 1000 + self.time_offset)
            query_string = urlencode(params)
            params['signature'] = self._get_sign(query_string)
        
        self.session.headers.update({
            "X-MBX-APIKEY": self.api_key or "",
            "Content-Type": "application/x-www-form-urlencoded"
        })
        
        url = f"{self.base_url}{path}"
        
        try:
            if method == "POST":
                response = self.session.post(url, data=urlencode(params), timeout=5)
            elif method == "DELETE":
                response = self.session.delete(url, data=urlencode(params), timeout=5)
            else:
                response = self.session.get(url, params=params, timeout=5)
            
            return response.json()
        except Exception as e:
            return {"success": False, "msg": str(e)}

    def format_price(self, symbol, price):
        bsym = symbol.replace("_", "").replace("-", "")
        if bsym not in self.rules: return str(price)
        r = self.rules[bsym]
        p = round(round(price / r['tickSize']) * r['tickSize'], r['pricePrec'])
        return f"%.{r['pricePrec']}f" % p

    def format_quantity(self, symbol, quantity):
        bsym = symbol.replace("_", "").replace("-", "")
        if bsym not in self.rules: return str(quantity)
        r = self.rules[bsym]
        qty = max(quantity, r['minQty'])
        qty = round(round(qty / r['stepSize']) * r['stepSize'], r['qtyPrec'])
        return f"%.{r['qtyPrec']}f" % qty

    def place_order(self, symbol, price, quantity, side):
        """Place Limit Order"""
        t_start = time.perf_counter()
        bsym = symbol.replace("_", "").replace("-", "")
        if bsym not in self.rules: self.load_exchange_info(bsym)
        
        r = self.rules.get(bsym, {})
        notional = float(price) * float(quantity)
        min_notional = r.get('minNotional', 0)
        
        if min_notional > 0 and notional < min_notional:
            msg = f"Order notional {notional:.2f} < min {min_notional:.2f}"
            return {"success": False, "data": {"msg": msg, "code": -4164}}
            
        params = {
            "symbol": bsym,
            "side": "BUY" if side == 1 else "SELL",
            "type": "LIMIT",
            "quantity": self.format_quantity(bsym, quantity),
            "price": self.format_price(bsym, price),
            "timeInForce": "GTC"
        }
        
        order_path = f"{self.api_path}/order"
        res = self._request("POST", order_path, params, signed=True)
        total_ms = (time.perf_counter() - t_start) * 1000
        return {
            "success": "orderId" in res,
            "data": res,
            "profile": {"total_ms": total_ms}
        }

    def place_market_order(self, symbol, quantity, side, reduce_only=False):
        """Place Market Order"""
        t_start = time.perf_counter()
        bsym = symbol.replace("_", "").replace("-", "")
        if bsym not in self.rules: self.load_exchange_info(bsym)
        
        params = {
            "symbol": bsym,
            "side": "BUY" if side == 1 else "SELL",
            "type": "MARKET",
            "quantity": self.format_quantity(bsym, quantity)
        }
        if reduce_only and self.market_type == "futures":
            params["reduceOnly"] = "true"
        
        order_path = f"{self.api_path}/order"
        res = self._request("POST", order_path, params, signed=True)
        total_ms = (time.perf_counter() - t_start) * 1000
        return {
            "success": "orderId" in res,
            "data": res,
            "profile": {"total_ms": total_ms}
        }

    def get_open_algo_orders(self, symbol):
        """Get all open CONDITIONAL algo orders for a symbol (REST format)"""
        bsym = symbol.replace("_", "").replace("-", "")
        params = {"symbol": bsym, "algoType": "CONDITIONAL"}
        res = self._request("GET", f"{self.api_path}/openAlgoOrders", params, signed=True)
        print(f"[BinanceTrader] openAlgoOrders raw response: {res}")
        # REST response uses fields: algoId, orderType, side, closePosition
        if isinstance(res, list):
            return res
        elif isinstance(res, dict):
            return res.get("orders", [])
        return []

    def cancel_algo_order(self, algo_id):
        """Cancel a specific algo order by algoId"""
        params = {"algoId": algo_id}
        return self._request("DELETE", f"{self.api_path}/algoOrder", params, signed=True)

    def place_algo_order(self, symbol, trigger_price, quantity, side, type="STOP_MARKET", limit_price=None, reduce_only=True):
        """Place Algorithm Order using /fapi/v1/algoOrder with closePosition=true.
        Auto-cancels existing order of the same type to allow moving SL/TP."""
        t_start = time.perf_counter()
        bsym = symbol.replace("_", "").replace("-", "")
        if bsym not in self.rules: self.load_exchange_info(bsym)

        side_str = "BUY" if side == 1 else "SELL"

        # Auto-cancel existing algo order of the same type+side (to allow moving SL/TP)
        try:
            existing = self.get_open_algo_orders(symbol)
            for o in existing:
                if o.get("orderType") == type and o.get("side") == side_str and o.get("closePosition"):
                    aid = o.get("algoId")
                    print(f"[BinanceTrader] Cancelling existing {type} algoId={aid} to move it")
                    self.cancel_algo_order(aid)
        except Exception as e:
            print(f"[BinanceTrader] Warning: could not cancel existing algo orders: {e}")

        params = {
            "symbol": bsym,
            "side": side_str,
            "algoType": "CONDITIONAL",
            "type": type,
            "triggerPrice": self.format_price(bsym, trigger_price),
            "workingType": "CONTRACT_PRICE",
        }
        
        if reduce_only:
            params["closePosition"] = "true"
        else:
            params["closePosition"] = "false"
            params["quantity"] = self.format_quantity(bsym, quantity)
            # For standalone breakout orders, we use GTC
            params["timeInForce"] = "GTC"
            
            # If the type is 'STOP' or 'TAKE_PROFIT' (Limit variants), we must provide the limit price
            if limit_price is not None:
                params["price"] = self.format_price(bsym, limit_price)

        print(f"[BinanceTrader] Sending Algo Order: {params}")

        order_path = f"{self.api_path}/algoOrder"
        res = self._request("POST", order_path, params, signed=True)

        print(f"[BinanceTrader] Algo Order Response: {res}")

        total_ms = (time.perf_counter() - t_start) * 1000
        return {
            "success": "algoId" in res or "aid" in res or "orderId" in res,
            "data": res,
            "profile": {"total_ms": total_ms}
        }

    def cancel_all(self, symbol):
        """Cancel all open orders for a symbol (limit orders + algo conditional orders)"""
        bsym = symbol.replace("_", "").replace("-", "")
        
        # 1. Cancel regular (limit/stop) orders
        params = {"symbol": bsym}
        if self.market_type == "futures":
            path = f"{self.api_path}/allOpenOrders"
        else:
            path = f"{self.api_path}/openOrders"
        res = self._request("DELETE", path, params, signed=True)
        
        # 2. Cancel all open CONDITIONAL algo orders (STOP_MARKET / TAKE_PROFIT_MARKET)
        if self.market_type == "futures":
            try:
                algo_orders = self.get_open_algo_orders(symbol)
                for o in algo_orders:
                    aid = o.get("algoId")
                    if aid:
                        cancel_res = self.cancel_algo_order(aid)
                        print(f"[BinanceTrader] Cancelled algo order {aid}: {cancel_res.get('algoStatus', cancel_res)}")
            except Exception as e:
                print(f"[BinanceTrader] Warning: cancel algo orders failed: {e}")
        
        return {
            "success": isinstance(res, list) or (isinstance(res, dict) and res.get('code') == 200),
            "data": res,
            "profile": {"total_ms": 0}
        }
    
    def warmup(self):
        """Pre-fetch exchange info and sync time"""
        self.sync_time()
        self.load_exchange_info()

