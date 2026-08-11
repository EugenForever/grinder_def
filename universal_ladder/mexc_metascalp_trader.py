import json
import time
import hashlib
import uuid
import threading
from curl_cffi import requests as curl_requests

class MetaScalpTrader:
    def __init__(self, u_id=None, market_type="futures"):
        # 1. Инициализация параметров
        self._u_id = u_id or "WEBe27ee6861a2e63cf92cb91746a6613c43f559d8b030bf1e90067fb4499081a0a"
        self.api_key = ""
        self.secret_key = ""
        self.market_type = market_type.lower() # "spot" or "futures"
        
        # 2. Настройка сессии (impersonate важен для обхода Akamai)
        self.session = curl_requests.Session(
            impersonate="chrome120",
            http_version=2,
            verify=False,
            trust_env=False,
            proxies={"http": "", "https": ""}
        )
        
        # Мимикрия под браузер (для Akamai) + MetaScalp заголовки
        self.session.headers.update({
            "Accept": "application/json, text/plain, */*",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept-Encoding": "gzip, deflate, br",
            "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
            "Origin": "https://www.mexc.com"
        })
        
        self.update_referer("BTC_USDT")
        
        # Keep-Alive
        self._ping_thread = None
        self._running = True

    def update_referer(self, symbol):
        sym = symbol.replace("/", "_")
        if self.market_type == "spot":
            self.session.headers["Referer"] = f"https://www.mexc.com/ru-RU/exchange/{sym}"
        else:
            self.session.headers["Referer"] = f"https://www.mexc.com/ru-RU/futures/{sym}"

    @property
    def u_id(self):
        return self._u_id

    @u_id.setter
    def u_id(self, new_u_id):
        if self._u_id != new_u_id:
            self._u_id = new_u_id

    def _get_sign(self, nonce_str, body_str):
        u_id_str = str(self.u_id)
        u_nonce = (u_id_str + nonce_str).encode()
        step1 = str(hashlib.md5(u_nonce).hexdigest())[7:]
        final_input = (nonce_str + body_str + step1).encode()
        sign = str(hashlib.md5(final_input).hexdigest())
        return sign

    def warmup(self, symbol="BTC_USDT"):
        """Прогрев канала и запуск Keep-Alive."""
        try:
            nonce = str(int(time.time() * 1000))
            body = '{"symbol":"%s"}' % symbol
            headers = {
                "x-mxc-sign": self._get_sign(nonce, body),
                "x-mxc-nonce": nonce,
                "Authorization": self.u_id,
                "source": "KINGLAB",
                "Content-Type": "application/json"
            }
            
            if self.market_type == "futures":
                self.session.get("https://futures.mexc.com/api/v1/private/account/assets", headers=headers, timeout=3)
            else:
                # Spot warmup logic could be different, but assets is a good start
                self.session.get("https://www.mexc.com/api/v3/account", headers=headers, timeout=3)
            
            if not self._ping_thread:
                self._ping_thread = threading.Thread(target=self._keep_alive_loop, daemon=True)
                self._ping_thread.start()
            return True
        except Exception:
            return False

    def _keep_alive_loop(self):
        """Поддерживает соединение 'горячим' с рандомным интервалом (Jitter)."""
        import random
        while self._running:
            try:
                if self.market_type == "futures":
                    self.session.get("https://contract.mexc.com/api/v1/contract/ping", timeout=3)
                else:
                    self.session.get("https://api.mexc.com/api/v3/ping", timeout=3)
            except Exception as e:
                pass

            time.sleep(random.randint(45, 90))

    def stop(self):
        self._running = False

    def place_order(self, symbol, price, vol, side, leverage=20):
        t_start = time.perf_counter()
        nonce = str(int(time.time() * 1000))
        ext_oid = f"gs_{nonce}_{int(t_start*1000000) % 1000}"
        
        if self.market_type == "futures":
            url = "https://futures.mexc.com/api/v1/private/order/create"
            body_str = (
                '{"symbol":"%s","price":%s,"vol":%d,"leverage":%d,"side":%d,"type":1,"openType":1,'
                '"externalOid":"%s","positionMode":2,"reduceOnly":false,'
                '"chash":"4a0a730255f5288495d92b9128943081","ts":"%s"}'
            ) % (symbol, price, int(vol), int(leverage), int(side), ext_oid, nonce)
        else:
            # Spot Order logic
            url = "https://www.mexc.com/api/v3/order"
            # Mapping side: 1=BUY, 3=SELL (matches futures)
            spot_side = "BUY" if side == 1 else "SELL"
            body_str = (
                '{"symbol":"%s","side":"%s","type":"LIMIT","quantity":"%s","price":"%s",'
                '"timeInForce":"GTC","newClientOrderId":"%s"}'
            ) % (symbol.replace("_", ""), spot_side, str(vol), str(price), ext_oid)

        headers = {
            "x-mxc-sign": self._get_sign(nonce, body_str),
            "x-mxc-nonce": nonce,
            "Authorization": self.u_id,
            "Content-Type": "application/json"
        }
        
        try:
            t1 = time.perf_counter()
            response = self.session.post(url, data=body_str, headers=headers, timeout=1.5)
            resp_text = response.text
            t_net = (time.perf_counter() - t1) * 1000
            total = (time.perf_counter() - t_start) * 1000
            
            return {
                "success": response.status_code == 200 and ('"success":true' in resp_text or '"orderId"' in resp_text),
                "status": response.status_code,
                "data": resp_text,
                "profile": {"net_ms": t_net, "total_ms": total}
            }
        except Exception as e:
            return {"success": False, "error": str(e)}

    def place_market_order(self, symbol, vol, side, leverage=20, reduce_only=False, flash_close=False, position_id=None):
        t_start = time.perf_counter()
        nonce = str(int(time.time() * 1000))
        ext_oid = f"gs_mkt_{nonce}_{int(t_start*1000000) % 1000}"
        
        if self.market_type == "futures":
            url = "https://futures.mexc.com/api/v1/private/order/create"
            reduce_only_str = "true" if reduce_only else "false"
            flash_part = ""
            if flash_close:
                flash_part = ',"flashClose":true'
                if position_id:
                    flash_part += ',"positionId":%s' % str(position_id)

            body_str = (
                '{"symbol":"%s","vol":%d,"side":%d,"type":5,"openType":1,'
                '"externalOid":"%s","leverage":%d,"positionMode":2,"reduceOnly":%s,'
                '"chash":"4a0a730255f5288495d92b9128943081","ts":"%s"%s}'
            ) % (symbol, int(vol), int(side), ext_oid, int(leverage), reduce_only_str, nonce, flash_part)
        else:
            url = "https://www.mexc.com/api/v3/order"
            spot_side = "BUY" if side == 1 else "SELL"
            body_str = (
                '{"symbol":"%s","side":"%s","type":"MARKET","quantity":"%s",'
                '"newClientOrderId":"%s"}'
            ) % (symbol.replace("_", ""), spot_side, str(vol), ext_oid)

        headers = {
            "x-mxc-sign": self._get_sign(nonce, body_str),
            "x-mxc-nonce": nonce,
            "Authorization": self.u_id,
            "Content-Type": "application/json"
        }
        
        try:
            r = self.session.post(url, data=body_str, headers=headers, timeout=1.5)
            # MEXC Spot Marketplace returns 200 and JSON with orderId
            # MEXC Futures returns 200 and {"success":true, "data":...}
            success = r.status_code == 200 and ('"success":true' in r.text or '"orderId"' in r.text)
            return {"success": success, "data": r.text, "profile": {"total_ms": (time.perf_counter() - t_start) * 1000}}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def cancel_all(self, symbol):
        t_start = time.perf_counter()
        nonce = str(int(time.time() * 1000))
        
        if self.market_type == "futures":
            url = "https://futures.mexc.com/api/v1/private/order/cancel_all"
            body_str = '{"symbol":"%s"}' % symbol
            method = "POST"
        else:
            # Spot doesn't have a single "cancel all" for one symbol easily in V3? 
            # Actually, DELETE /api/v3/openOrders cancels all for a symbol.
            url = "https://www.mexc.com/api/v3/openOrders"
            body_str = 'symbol=%s&timestamp=%s' % (symbol.replace("_", ""), nonce)
            method = "DELETE"
            # Note: Spot sign is different (HMAC SHA256), but MetaScalp might be using a bypass?
            # Actually, MetaScalp uses x-mxc-sign which is MD5 based on u_id.
            # Let's hope it works for Spot DELETE too if KingLab supports it.
            # If not, we might need a standard API trader.
            
        headers = {
            "x-mxc-sign": self._get_sign(nonce, body_str),
            "x-mxc-nonce": nonce,
            "Authorization": self.u_id,
            "source": "KINGLAB",
            "Content-Type": "application/json" if self.market_type == "futures" else "application/x-www-form-urlencoded"
        }
        
        try:
            if method == "POST":
                r = self.session.post(url, data=body_str, headers=headers, timeout=2.0)
                if r.status_code == 405:
                    r = self.session.delete(url, data=body_str, headers=headers, timeout=2.0)
            else:
                r = self.session.delete(url, data=body_str, headers=headers, timeout=2.0)
            return {"success": r.status_code == 200, "data": r.text, "profile": {"total_ms": (time.perf_counter() - t_start) * 1000}}
        except Exception as e:
            return {"success": False, "error": str(e)}
