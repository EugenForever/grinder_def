import time
import hashlib
import hmac
import requests
import json
from urllib.parse import urlencode

class GateTrader:
    def __init__(self, api_key="", secret_key="", market_type="futures"):
        self.api_key = api_key
        self.secret_key = secret_key
        self.market_type = market_type.lower()
        self.host = "https://api.gateio.ws"
        self.prefix = "/api/v4"
        
        if self.market_type == "futures":
            self.market_prefix = "/futures/usdt"
        else:
            self.market_prefix = "/spot"
            
        self.session = requests.Session()
        self.session.headers.update({
            "Accept": "application/json",
            "Content-Type": "application/json"
        })
        
    def _sign(self, method, url, query_string, payload_string):
        t = str(int(time.time()))
        m_payload = hashlib.sha512(payload_string.encode('utf-8')).hexdigest()
        string_to_sign = method + "\n" + url + "\n" + query_string + "\n" + m_payload + "\n" + t
        s = hmac.new(self.secret_key.encode('utf-8'), string_to_sign.encode('utf-8'), hashlib.sha512).hexdigest()
        
        return {
            "KEY": self.api_key,
            "Timestamp": t,
            "SIGN": s
        }

    def _request(self, method, url, query_params=None, payload=None):
        if query_params is None: query_params = {}
        if payload is None: payload = {}
        
        t0 = time.time()
        query_string = urlencode(query_params)
        payload_string = json.dumps(payload, separators=(',', ':')) if payload else ""
        
        full_url = self.host + self.prefix + url
        if query_string: full_url += "?" + query_string
            
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json"
        }
        
        if self.api_key and self.secret_key:
            headers.update(self._sign(method, self.prefix + url, query_string, payload_string))
        
        try:
            if method == "GET":
                response = self.session.get(full_url, headers=headers, timeout=5)
            elif method == "POST":
                response = self.session.post(full_url, headers=headers, data=payload_string, timeout=5)
            elif method == "DELETE":
                response = self.session.delete(full_url, headers=headers, timeout=5)
            else:
                return {"error": "Invalid method"}
            
            result = response.json()
            dt_ms = (time.time() - t0) * 1000
            if isinstance(result, dict):
                result['profile'] = {'total_ms': dt_ms}
            else:
                result = {'success': True, 'data': result, 'profile': {'total_ms': dt_ms}}
            return result
        except Exception as e:
            return {"error": str(e)}

    def place_order(self, symbol, price, vol, side):
        if self.market_type == "futures":
            size = int(vol) if side == 1 else -int(vol)
            payload = {
                "contract": symbol,
                "size": size,
                "iceberg": 0,
                "price": str(price),
                "tif": "gtc",
                "text": "t-my-custom-id"
            }
            url = f"{self.market_prefix}/orders"
        else:
            # Spot order
            payload = {
                "currency_pair": symbol,
                "side": "buy" if side == 1 else "sell",
                "amount": str(vol),
                "price": str(price),
                "time_in_force": "gtc",
                "text": "t-my-custom-id"
            }
            url = f"{self.market_prefix}/orders"
            
        return self._request("POST", url, payload=payload)

    def place_market_order(self, symbol, vol, side, reduce_only=False):
        if self.market_type == "futures":
            payload = {
                "contract": symbol,
                "iceberg": 0,
                "price": "0",
                "tif": "ioc",
                "text": "t-my-custom-id"
            }
            if reduce_only:
                payload["size"] = 0
                payload["close"] = True
            else:
                payload["size"] = int(vol) if side == 1 else -int(vol)
            url = f"{self.market_prefix}/orders"
        else:
            # Spot market order
            # Note: amount is in quote currency for BUY MARKET in some APIs, 
            # but Gate Spot V4 uses base currency for amount even for MARKET if specified?
            # Actually Gate Spot MARKET order uses "amount" (base currency) but for BUY we might need "price"="0"
            payload = {
                "currency_pair": symbol,
                "side": "buy" if side == 1 else "sell",
                "amount": str(vol),
                "price": "0",
                "time_in_force": "ioc",
                "text": "t-my-custom-id"
            }
            url = f"{self.market_prefix}/orders"
            
        return self._request("POST", url, payload=payload)

    def cancel_all(self, symbol):
        if self.market_type == "futures":
            url = f"{self.market_prefix}/orders"
            params = {"contract": symbol}
        else:
            url = f"{self.market_prefix}/orders"
            params = {"currency_pair": symbol}
            
        return self._request("DELETE", url, query_params=params)
    
    def get_position(self, symbol):
        if self.market_type == "futures":
            return self._request("GET", f"{self.market_prefix}/positions/{symbol}")
        return {"error": "Positions not applicable for spot"}

    def get_balance(self):
        if self.market_type == "futures":
            return self._request("GET", f"{self.market_prefix}/accounts")
        else:
            return self._request("GET", f"{self.market_prefix}/accounts")
    
    def get_open_orders(self, symbol=None):
        params = {"status": "open"}
        url = f"{self.market_prefix}/orders"
        if symbol:
            if self.market_type == "futures":
                params["contract"] = symbol
            else:
                params["currency_pair"] = symbol
        return self._request("GET", url, query_params=params)
    
    def warmup(self):
        try:
            if self.market_type == "futures":
                self._request("GET", f"{self.market_prefix}/contracts/BTC_USDT")
            else:
                self._request("GET", f"{self.market_prefix}/currency_pairs/BTC_USDT")
        except:
            pass


if __name__ == "__main__":
    # Test block
    params = "contract=BTC_USDT&side=0"
    t = GateTrader()
    # print(t._sign("DELETE", "/api/v4/futures/usdt/orders", params, ""))
