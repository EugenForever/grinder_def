import hmac
import hashlib
import time
import json
import math
from urllib.parse import urlencode
from curl_cffi import requests as curl_requests

class MexcFuturesOfficialTrader:
    """MEXC Futures trader using official Open-API (HMAC-SHA256, no u_id required)."""
    
    def __init__(self, api_key=None, secret_key=None):
        self.api_key = api_key or ""
        self.secret_key = secret_key or ""
        self.base_url = "https://api.mexc.com"
        self.time_offset = 0
        self.rules = {}  # symbol -> {tickSize, stepSize, minQty, pricePrec, qtyPrec, contractSize}
        
        self.session = curl_requests.Session(
            impersonate="chrome120",
            http_version=2,
            verify=False,
            trust_env=False
        )
        self.session.headers.update({
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        })

    def _get_sign(self, payload_str):
        """HMAC-SHA256 signature: ApiKey + timestamp + payloadString"""
        return hmac.new(
            self.secret_key.encode('utf-8'),
            payload_str.encode('utf-8'),
            hashlib.sha256
        ).hexdigest()

    def _request(self, method, path, params=None, signed=False):
        """Make authenticated or public request."""
        t_start = time.perf_counter()
        timestamp = int(time.time() * 1000 + self.time_offset)
        
        headers = {}
        if self.api_key:
            headers["ApiKey"] = self.api_key
        headers["Request-Time"] = str(timestamp)
        headers["Content-Type"] = "application/json"
        
        if signed and self.secret_key:
            if method == "POST":
                body_str = json.dumps(params, separators=(',', ':')) if params else ""
                sign_str = self.api_key + str(timestamp) + body_str
                url = f"{self.base_url}{path}"
            else:
                clean_params = {k: v for k, v in (params or {}).items() if v is not None}
                clean_params['timestamp'] = timestamp
                query_string = urlencode(sorted(clean_params.items()))
                sign_str = self.api_key + str(timestamp) + query_string
                url = f"{self.base_url}{path}?{query_string}"
            
            headers["Signature"] = self._get_sign(sign_str)
        else:
            if method == "POST":
                url = f"{self.base_url}{path}"
            else:
                clean_params = {k: v for k, v in (params or {}).items() if v is not None}
                query_string = urlencode(sorted(clean_params.items()))
                url = f"{self.base_url}{path}?{query_string}" if query_string else f"{self.base_url}{path}"
        
        try:
            if method == "POST":
                body = json.dumps(params, separators=(',', ':')) if params else ""
                response = self.session.post(url, data=body, headers=headers, timeout=3)
            elif method == "DELETE":
                response = self.session.delete(url, headers=headers, timeout=3)
            else:
                response = self.session.get(url, headers=headers, timeout=3)
            
            total_ms = (time.perf_counter() - t_start) * 1000
            resp_text = response.text
            
            try:
                data = response.json()
            except Exception:
                data = {"success": False, "message": resp_text}
            
            return {
                "success": data.get("success", False) or response.status_code == 200,
                "data": data,
                "status": response.status_code,
                "profile": {"total_ms": total_ms, "net_ms": total_ms}
            }
        except Exception as e:
            total_ms = (time.perf_counter() - t_start) * 1000
            return {"success": False, "error": str(e), "profile": {"total_ms": total_ms}}

    def sync_time(self):
        """Sync with server time."""
        try:
            r = self.session.get(f"{self.base_url}/api/v1/contract/ticker", timeout=3)
            if r.status_code == 200:
                self.time_offset = 0
                return True
        except Exception:
            pass
        return False

    def load_exchange_info(self, symbol=None):
        """Fetch contract metadata (tickSize, contractSize, etc.)."""
        try:
            r = self.session.get(f"{self.base_url}/api/v1/contract/detail", timeout=5)
            if r.status_code == 200:
                data = r.json()
                if data.get("success") and data.get("data"):
                    for c in data["data"]:
                        sym = c.get("symbol", "")
                        if symbol and sym != symbol:
                            continue
                        # priceScale is decimal places, not tick size
                        price_prec = int(c.get("priceScale", 4))
                        qty_prec = int(c.get("volScale", 0))
                        contract_size = float(c.get("contractSize", 1))
                        
                        tick_size = 10 ** (-price_prec) if price_prec > 0 else 0.01
                        vol_scale = 10 ** (-qty_prec) if qty_prec > 0 else 1
                        
                        self.rules[sym] = {
                            'tickSize': tick_size,
                            'stepSize': vol_scale,
                            'minQty': 1,
                            'pricePrec': price_prec,
                            'qtyPrec': qty_prec,
                            'contractSize': contract_size
                        }
                    return True
        except Exception:
            pass
        return False

    def format_price(self, symbol, price):
        sym = symbol
        if sym not in self.rules:
            self.load_exchange_info(sym)
        r = self.rules.get(sym, {})
        prec = r.get('pricePrec', 4)
        p = round(float(price), prec)
        return f"%.{prec}f" % p

    def format_quantity(self, symbol, quantity):
        sym = symbol
        if sym not in self.rules:
            self.load_exchange_info(sym)
        r = self.rules.get(sym, {})
        step = r.get('stepSize', 1)
        prec = r.get('qtyPrec', 0)
        qty = max(float(quantity), r.get('minQty', 1))
        if step > 0:
            qty = round(round(qty / step) * step, prec)
        return int(qty) if prec == 0 else round(qty, prec)

    def warmup(self, symbol="BTC_USDT"):
        """Pre-fetch exchange info and sync time."""
        self.sync_time()
        self.load_exchange_info(symbol)

    def place_order(self, symbol, price, vol, side, leverage=20):
        """Place limit order.
        side: 1=open long, 2=close short, 3=open short, 4=close long
        """
        t_start = time.perf_counter()
        params = {
            "symbol": symbol,
            "price": float(self.format_price(symbol, price)),
            "vol": int(self.format_quantity(symbol, vol)),
            "leverage": int(leverage),
            "side": int(side),
            "type": 1,
            "openType": 1,
            "positionMode": 2,
            "reduceOnly": False
        }
        
        result = self._request("POST", "/api/v1/private/order/create", params, signed=True)
        total_ms = (time.perf_counter() - t_start) * 1000
        result["profile"]["total_ms"] = total_ms
        return result

    def place_market_order(self, symbol, vol, side, leverage=20, reduce_only=False, flash_close=False, position_id=None):
        """Place market order."""
        t_start = time.perf_counter()
        params = {
            "symbol": symbol,
            "vol": int(self.format_quantity(symbol, vol)),
            "side": int(side),
            "type": 5,
            "openType": 1,
            "leverage": int(leverage),
            "positionMode": 2,
            "reduceOnly": bool(reduce_only)
        }
        if flash_close:
            params["flashClose"] = True
            if position_id:
                params["positionId"] = position_id
        
        result = self._request("POST", "/api/v1/private/order/create", params, signed=True)
        total_ms = (time.perf_counter() - t_start) * 1000
        result["profile"]["total_ms"] = total_ms
        return result

    def cancel_all(self, symbol):
        """Cancel all open orders for a symbol."""
        t_start = time.perf_counter()
        params = {"symbol": symbol}
        result = self._request("POST", "/api/v1/private/order/cancel_all", params, signed=True)
        total_ms = (time.perf_counter() - t_start) * 1000
        result["profile"]["total_ms"] = total_ms
        return result

    def get_open_orders(self, symbol=None):
        """Get open orders."""
        params = {}
        if symbol:
            params["symbol"] = symbol
        return self._request("GET", "/api/v1/private/order/list/open_orders", params, signed=True)

    def get_positions(self, symbol=None):
        """Get open positions."""
        params = {}
        if symbol:
            params["symbol"] = symbol
        return self._request("GET", "/api/v1/private/position/open_positions", params, signed=True)

    def get_assets(self):
        """Get account assets."""
        return self._request("GET", "/api/v1/private/account/assets", signed=True)

    def place_plan_order(self, symbol, trigger_price, vol, side, order_type=5, leverage=20,
                         price=None, reduce_only=False, stop_loss_price=None, take_profit_price=None,
                         trigger_type=None):
        """Place plan order (SL/TP, pending/breakout).
        order_type: 1=limit, 5=market
        side: 1=open long, 2=close short, 3=open short, 4=close long
        triggerType: 1=greater than or equal, 2=less than or equal
        """
        t_start = time.perf_counter()
        
        if trigger_type is None:
            if price:
                trigger_type = 1 if trigger_price >= price else 2
            else:
                trigger_type = 2
        
        params = {
            "symbol": symbol,
            "vol": int(self.format_quantity(symbol, vol)),
            "leverage": int(leverage),
            "side": int(side),
            "triggerPrice": float(self.format_price(symbol, trigger_price)),
            "triggerType": int(trigger_type),
            "executeCycle": 1,  # 24 hours
            "orderType": int(order_type),
            "trend": 1,  # latest price
            "openType": 1,
            "positionMode": 2,
            "reduceOnly": bool(reduce_only)
        }
        
        if price and order_type == 1:
            params["price"] = float(self.format_price(symbol, price))
        
        if stop_loss_price:
            params["stopLossPrice"] = float(self.format_price(symbol, stop_loss_price))
        if take_profit_price:
            params["takeProfitPrice"] = float(self.format_price(symbol, take_profit_price))
        
        result = self._request("POST", "/api/v1/private/planorder/place/v2", params, signed=True)
        total_ms = (time.perf_counter() - t_start) * 1000
        result["profile"]["total_ms"] = total_ms
        return result

    def get_plan_orders(self, symbol=None):
        """Get open plan orders."""
        params = {"page_num": 1, "page_size": 100}
        if symbol:
            params["symbol"] = symbol
        return self._request("GET", "/api/v1/private/planorder/list/orders", params, signed=True)

    def cancel_plan_order(self, symbol, order_id):
        """Cancel a plan order."""
        t_start = time.perf_counter()
        params = {"symbol": symbol, "orderId": str(order_id)}
        result = self._request("POST", "/api/v1/private/planorder/cancel", params, signed=True)
        total_ms = (time.perf_counter() - t_start) * 1000
        result["profile"]["total_ms"] = total_ms
        return result

    def cancel_all_plan_orders(self, symbol=None):
        """Cancel all plan orders."""
        t_start = time.perf_counter()
        params = {}
        if symbol:
            params["symbol"] = symbol
        result = self._request("POST", "/api/v1/private/planorder/cancel_all", params, signed=True)
        total_ms = (time.perf_counter() - t_start) * 1000
        result["profile"]["total_ms"] = total_ms
        return result

    def place_stop_order(self, symbol, position_id, vol, stop_loss_price=None, take_profit_price=None):
        """Place TP/SL order bound to a position.
        Uses /api/v1/private/stoporder/place — separate from plan orders.
        At least one of stop_loss_price or take_profit_price must be provided.
        """
        t_start = time.perf_counter()
        params = {
            "positionId": int(position_id),
            "vol": float(self.format_quantity(symbol, vol)),
            "lossTrend": 1,  # latest price
            "profitTrend": 1,  # latest price
        }
        if stop_loss_price:
            params["stopLossPrice"] = float(self.format_price(symbol, stop_loss_price))
        if take_profit_price:
            params["takeProfitPrice"] = float(self.format_price(symbol, take_profit_price))
        
        result = self._request("POST", "/api/v1/private/stoporder/place", params, signed=True)
        total_ms = (time.perf_counter() - t_start) * 1000
        result["profile"]["total_ms"] = total_ms
        return result

    def cancel_stop_order(self, position_id=None, symbol=None, order_id=None):
        """Cancel TP/SL planned order(s)."""
        t_start = time.perf_counter()
        params = {}
        if position_id:
            params["positionId"] = int(position_id)
        if symbol:
            params["symbol"] = symbol
        if order_id:
            params["stopPlanOrderId"] = int(order_id)
        
        result = self._request("POST", "/api/v1/private/stoporder/cancel", params, signed=True)
        total_ms = (time.perf_counter() - t_start) * 1000
        result["profile"]["total_ms"] = total_ms
        return result

    def cancel_all_stop_orders(self, symbol=None, position_id=None):
        """Cancel all TP/SL planned orders."""
        t_start = time.perf_counter()
        params = {}
        if symbol:
            params["symbol"] = symbol
        if position_id:
            params["positionId"] = int(position_id)
        
        result = self._request("POST", "/api/v1/private/stoporder/cancel_all", params, signed=True)
        total_ms = (time.perf_counter() - t_start) * 1000
        result["profile"]["total_ms"] = total_ms
        return result

    def place_algo_order(self, symbol, trigger_price, quantity, side, type="STOP_MARKET",
                         limit_price=None, reduce_only=True, leverage=20, position_id=None):
        """Unified algo order interface (compatible with Binance-style API).
        type: STOP_MARKET, TAKE_PROFIT_MARKET, STOP, TAKE_PROFIT
        
        For MEXC: uses /api/v1/private/stoporder/place when reduce_only and position_id provided.
        """
        # For MEXC SL/TP: use dedicated stoporder endpoint
        if reduce_only and position_id:
            is_tp = "TAKE_PROFIT" in type.upper()
            if is_tp:
                return self.place_stop_order(
                    symbol=symbol,
                    position_id=position_id,
                    vol=quantity,
                    take_profit_price=trigger_price
                )
            else:
                return self.place_stop_order(
                    symbol=symbol,
                    position_id=position_id,
                    vol=quantity,
                    stop_loss_price=trigger_price
                )
        
        # Fallback to plan order for pending/breakout orders
        is_limit = type.upper() in ["STOP", "TAKE_PROFIT"]
        order_type = 5 if not is_limit else 1
        price = float(self.format_price(symbol, limit_price)) if is_limit and limit_price else None
        
        mexc_side = side
        if reduce_only:
            if side == 1:
                mexc_side = 2
            elif side == 3:
                mexc_side = 4
        
        if not is_tp:
            trigger_type = 2 if mexc_side == 4 else 1
        else:
            trigger_type = 1 if mexc_side == 4 else 2
        
        return self.place_plan_order(
            symbol=symbol,
            trigger_price=trigger_price,
            vol=quantity,
            side=mexc_side,
            order_type=order_type,
            leverage=leverage,
            price=price,
            reduce_only=reduce_only,
            trigger_type=trigger_type
        )
