import json
import math
import queue
import random
import sys
import threading
import time
from typing import Optional, Dict, Any, Callable, List, Iterable
from charts.chart_engine import PriceSnapshot, VisibilityUpdate, HistoryMarker, ActivationCommand, sanitize_prices

try:
    import websocket
except ImportError:
    websocket = None

try:
    import requests as _requests
except ImportError:
    _requests = None

import struct

# --- Custom MEXC Protobuf Decoder (Pure Python) ---

def read_varint(buffer, offset):
    """Reads a varint from buffer starting at offset."""
    result = 0
    shift = 0
    while True:
        if offset >= len(buffer):
            raise ValueError("Buffer underflow while reading varint")
        byte = buffer[offset]
        offset += 1
        result |= (byte & 0x7f) << shift
        if not (byte & 0x80):
            return result, offset
        shift += 7
        if shift >= 64:
            raise ValueError("Varint too long")

def read_length_delimited(buffer, offset):
    """Reads a length-delimited field (string, bytes, embedded message)."""
    length, offset = read_varint(buffer, offset)
    if offset + length > len(buffer):
        raise ValueError("Buffer underflow while reading length-delimited field")
    data = buffer[offset : offset + length]
    return data, offset + length

def decode_deal_item(msg):
    """Decodes a single DealApiV3 message."""
    offset = 0
    deal = {}
    while offset < len(msg):
        try:
            tag, offset = read_varint(msg, offset)
            field_number = tag >> 3
            wire_type = tag & 0x07
            if field_number == 1: # p (string)
                val, offset = read_length_delimited(msg, offset)
                deal['p'] = val.decode('utf-8')
            elif field_number == 2: # v (string)
                val, offset = read_length_delimited(msg, offset)
                deal['v'] = val.decode('utf-8')
            elif field_number == 3: # T (int64)
                val, offset = read_varint(msg, offset)
                deal['deal_type'] = val
            elif field_number == 4: # t (int64)
                val, offset = read_varint(msg, offset)
                deal['timestamp'] = val
            else:
                if wire_type == 0: _, offset = read_varint(msg, offset)
                elif wire_type == 2: _, offset = read_length_delimited(msg, offset)
                elif wire_type == 1: offset += 8
                elif wire_type == 5: offset += 4
                else: break
        except: break
    return deal

def decode_aggre_deals(msg):
    """Decodes PublicAggreDealsV3Api message (contains repeated deals)."""
    offset = 0
    result = {'deals': []}
    while offset < len(msg):
        try:
            tag, offset = read_varint(msg, offset)
            field_number = tag >> 3
            wire_type = tag & 0x07
            if field_number == 1: # deals (repeated DealApiV3)
                deal_data, offset = read_length_delimited(msg, offset)
                deal = decode_deal_item(deal_data)
                result['deals'].append(deal)
            else:
                if wire_type == 0: _, offset = read_varint(msg, offset)
                elif wire_type == 2: _, offset = read_length_delimited(msg, offset)
                elif wire_type == 1: offset += 8
                elif wire_type == 5: offset += 4
                else: break
        except: break
    return result

def decode_mexc_wrapper(msg):
    """Decodes the top-level PushDataV3ApiWrapper."""
    offset = 0
    wrapper = {}
    while offset < len(msg):
        try:
            tag, offset = read_varint(msg, offset)
            field_number = tag >> 3
            wire_type = tag & 0x07
            if field_number == 1: # c (string) - channel
                val, offset = read_length_delimited(msg, offset)
                wrapper['channel'] = val.decode('utf-8')
            elif field_number == 3: # s (string) - symbol (e.g. BTCUSDT)
                val, offset = read_length_delimited(msg, offset)
                wrapper['symbol'] = val.decode('utf-8')
            elif field_number == 314: # d (PublicAggreDealsV3Api) - payload for aggre.deals
                val, offset = read_length_delimited(msg, offset)
                wrapper['data'] = val
            else:
                if wire_type == 0: _, offset = read_varint(msg, offset)
                elif wire_type == 2: _, offset = read_length_delimited(msg, offset)
                elif wire_type == 1: offset += 8
                elif wire_type == 5: offset += 4
                else: break
        except: break
    return wrapper

class StdInJsonStream:
    """Reads newline-delimited JSON messages from stdin in a background thread."""
    def __init__(self, token_filter: Optional[str] = None):
        self._queue: queue.Queue[PriceSnapshot | VisibilityUpdate | HistoryMarker | ActivationCommand] = queue.Queue(maxsize=10_000)
        self._stop_event = threading.Event()
        self._thread = threading.Thread(
            target=self._reader, args=(token_filter,), name="stdin-json-stream", daemon=True
        )

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._thread.join(timeout=1.0)

    def get_snapshot(self, timeout: float = 0.0) -> Optional[PriceSnapshot | VisibilityUpdate | HistoryMarker | ActivationCommand]:
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def _reader(self, token_filter: Optional[str]) -> None:
        stream = sys.stdin
        while not self._stop_event.is_set():
            line = stream.readline()
            if not line:
                time.sleep(0.05)
                continue
            line = line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue

            if payload.get("type") == "visibility":
                visibility = payload.get("visibility")
                if isinstance(visibility, dict):
                    update = VisibilityUpdate(visibility=visibility)
                    try: self._queue.put(update, timeout=0.1)
                    except queue.Full: pass
                continue

            if payload.get("type") == "history_start":
                self._queue.put(HistoryMarker(type="start"))
                continue
            if payload.get("type") == "history_end":
                self._queue.put(HistoryMarker(type="end"))
                continue

            if payload.get("type") == "activate":
                token = payload.get("token")
                params = payload.get("params", {})
                if token:
                    self._queue.put(ActivationCommand(token=token, params=params))
                continue

            token = payload.get("token")
            if token_filter and token != token_filter:
                continue

            ts = payload.get("timestamp") or time.time()
            prices = payload.get("prices")
            dex_liq = payload.get("dex_liquidity")
            dex_vol = payload.get("dex_volume")
            
            # If 'prices' is not present, the payload itself might be the prices dict
            # (used by forward_chart_tick in sharded node mode)
            if prices is None:
                prices = {}
                for k, v in payload.items():
                    if k in ["token", "timestamp", "type", "dex_liquidity", "dex_volume"]:
                        continue
                    if k.endswith("_liquidity"): # format: dex_liquidity, etc.
                        if k == "dex_liquidity": dex_liq = v
                        continue
                    if k.endswith("_volume"): # format: dex_volume, etc.
                        if k == "dex_volume": dex_vol = v
                        continue
                    prices[k] = v

            if not isinstance(ts, (int, float)) or not isinstance(prices, dict):
                continue

            snapshot = PriceSnapshot(timestamp=ts, prices=sanitize_prices(prices), dex_liquidity=dex_liq, dex_volume=dex_vol)
            try:
                self._queue.put(snapshot, timeout=0.1)
            except queue.Full:
                try: _ = self._queue.get_nowait()
                except queue.Empty: pass
                try: self._queue.put_nowait(snapshot)
                except queue.Full: pass

class DirectMexcStream:
    def __init__(self, token_name: str, symbol: str, queue: queue.Queue, proxy_url: str = "", proxy_mode: str = "Private Only"):
        self.token_name, self.symbol, self.queue = token_name, symbol, queue
        self.proxy_url, self.proxy_mode = proxy_url, proxy_mode
        self._running, self._thread, self._ws = False, None, None


    def start(self) -> None:
        if self._running: return
        self._running = True
        self._thread = threading.Thread(target=self._run, name=f"mexc-direct-{self.token_name}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._ws:
            try: self._ws.keep_running = False; self._ws.close()
            except: pass
        if self._thread: self._thread.join(timeout=1.5)

    def _run(self) -> None:
        while self._running:
            try:
                def on_message(ws, msg): self._handle_message(msg)
                def on_open(ws):
                    # ws.send(json.dumps({"method": "sub.ticker", "param": {"symbol": self.symbol}}))
                    ws.send(json.dumps({"method": "sub.deal", "param": {"symbol": self.symbol}}))
                    ws.send(json.dumps({"method": "sub.fair.price", "param": {"symbol": self.symbol}}))
                self._ws = websocket.WebSocketApp("wss://contract.mexc.com/edge", on_message=on_message, on_open=on_open)
                self._ws.run_forever(ping_interval=20, ping_timeout=10)
            except:
                if self._running: time.sleep(2.0)
            finally: self._ws = None

    def _handle_message(self, message: str) -> None:
        try: data = json.loads(message)
        except: return
        
        if data.get("method") == "ping":
            if self._ws:
                self._ws.send(json.dumps({"method": "pong"}))
            return

        ch, p, ts_raw = data.get("channel"), data.get("data"), data.get("t")
        # Global message timestamp fallback
        msg_ts = float(ts_raw) / 1000.0 if ts_raw else time.time()

        if ch == "push.ticker" and isinstance(p, dict):
            self._push('mexc', p.get("lastPrice") or p.get("last"), msg_ts)
            if p.get("fairPrice"): self._push('mexc_fair', p.get("fairPrice"), msg_ts)
        elif ch == "push.fair.price" and isinstance(p, dict):
            self._push('mexc_fair', p.get("price"), msg_ts)
        elif ch == "push.deal" and isinstance(p, list) and p:
            # Process ALL trades in the batch using their original timestamps
            for t in p:
                trade_ts = float(t.get('t', 0)) / 1000.0
                if trade_ts >= time.time() - 5.0:
                    self._push('mexc', t.get("price") or t.get("p"), trade_ts)

    def _push(self, ex: str, val: Any, ts: Optional[float] = None) -> None:
        try:
            v = float(val)
            if v > 0 and math.isfinite(v):
                timestamp = time.time()
                snap = PriceSnapshot(timestamp=timestamp, prices={ex: v})
                try: self.queue.put_nowait(snap)
                except queue.Full:
                    try: self.queue.get_nowait()
                    except queue.Empty: pass
                    try: self.queue.put_nowait(snap)
                    except queue.Full: pass
        except: pass

class DirectMexcSpotStream:
    """Connection to MEXC SPOT via binary WebSocket + Protobuf."""
    def __init__(self, token_name: str, symbol: str, queue: queue.Queue, proxy_url: str = "", proxy_mode: str = "Private Only"):
        self.token_name, self.symbol, self.queue = token_name, symbol, queue
        self.proxy_url, self.proxy_mode = proxy_url, proxy_mode
        self._running, self._thread, self._ws = False, None, None

    def start(self) -> None:
        if self._running: return
        self._running = True
        self._thread = threading.Thread(target=self._run, name=f"mexc-spot-direct-{self.token_name}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._ws:
            try: self._ws.keep_running = False; self._ws.close()
            except: pass
        if self._thread: self._thread.join(timeout=1.5)

    def _run(self) -> None:
        while self._running:
            try:
                def on_msg(ws, msg): self._handle(msg)
                def on_open(ws):
                    sub = f"spot@public.aggre.deals.v3.api.pb@100ms@{self.symbol}"
                    ws.send(json.dumps({"method": "SUBSCRIPTION", "params": [sub]}))
                # Note: Spot uses wbs-api.mexc.com for binary v3
                self._ws = websocket.WebSocketApp("wss://wbs-api.mexc.com/ws", on_message=on_msg, on_open=on_open)
                self._ws.run_forever(ping_interval=20, ping_timeout=10)
            except:
                if self._running: time.sleep(2.0)
            finally: self._ws = None

    def _handle(self, msg) -> None:
        if isinstance(msg, str):
            try:
                data = json.loads(msg)
                if data.get("method") == "ping":
                    if self._ws: self._ws.send(json.dumps({"method": "pong"}))
                    return
            except: pass
            return

        if not isinstance(msg, bytes): return
        try:
            wrapper = decode_mexc_wrapper(msg)
            if 'data' in wrapper:
                deals_data = wrapper['data']
                deals_result = decode_aggre_deals(deals_data)
                deals_list = deals_result.get('deals', [])
                # Process ALL trades from the binary protobuf feed
                for deal in deals_list:
                    price = deal.get('p')
                    ts = deal.get('timestamp') # In ms format for MEXC Spot
                    if price:
                        trade_ts = float(ts) / 1000.0 if ts else time.time()
                        self._push('mexc_spot', price, trade_ts)
        except: pass

    def _push(self, ex: str, val: Any, ts: Optional[float] = None) -> None:
        try:
            v = float(val)
            if v > 0 and math.isfinite(v):
                timestamp = time.time()
                snap = PriceSnapshot(timestamp=timestamp, prices={ex: v})
                try: self.queue.put_nowait(snap)
                except queue.Full:
                    try: self.queue.get_nowait()
                    except queue.Empty: pass
                    try: self.queue.put_nowait(snap)
                    except queue.Full: pass
        except: pass

class DirectBinanceStream:
    def __init__(self, token_name: str, symbol: str, queue: queue.Queue, proxy_url: str = "", proxy_mode: str = "Private Only"):
        self.token_name, self.symbol, self.queue = token_name, symbol.lower(), queue
        self.proxy_url, self.proxy_mode = proxy_url, proxy_mode
        self._running, self._thread, self._ws = False, None, None

    def start(self) -> None:
        if self._running: return
        self._running = True
        self._thread = threading.Thread(target=self._run, name=f"binance-direct-{self.token_name}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._ws:
            try: self._ws.keep_running = False; self._ws.close()
            except: pass
        if self._thread: self._thread.join(timeout=1.5)

    def _run(self) -> None:
        while self._running:
            try:
                def on_msg(ws, msg): self._handle(msg)
                def on_open(ws):
                    ws.send(json.dumps({"method": "SUBSCRIBE", "params": [f"{self.symbol}usdt@ticker", f"{self.symbol}usdt@markPrice@1s", f"{self.symbol}usdt@trade"], "id": 1}))
                self._ws = websocket.WebSocketApp("wss://fstream.binance.com/ws", on_message=on_msg, on_open=on_open)
                self._ws.run_forever(ping_interval=20, ping_timeout=10)
            except:
                if self._running: time.sleep(2.0)

    def _handle(self, msg: str) -> None:
        try: data = json.loads(msg)
        except: return
        e, ts = data.get('e'), float(data.get('E', 0)) / 1000.0
        if e == '24hrTicker': self._push('binance', data.get('c'), ts)
        elif e == 'markPriceUpdate': self._push('binance_fair', data.get('p'), ts)
        elif e == 'trade' and ts >= time.time() - 5.0: self._push('binance', data.get('p'), ts)

    def _push(self, ex: str, val: Any, ts: Optional[float] = None) -> None:
        try:
            v = float(val)
            if v > 0 and math.isfinite(v):
                timestamp = time.time()
                snap = PriceSnapshot(timestamp=timestamp, prices={ex: v})
                try: self.queue.put_nowait(snap)
                except queue.Full:
                    try: self.queue.get_nowait()
                    except queue.Empty: pass
                    try: self.queue.put_nowait(snap)
                    except queue.Full: pass
        except: pass

class DirectBinanceSpotStream:
    """Connection to Binance SPOT via WebSocket (stream.binance.com)."""
    def __init__(self, token_name: str, symbol: str, queue: queue.Queue, proxy_url: str = "", proxy_mode: str = "Private Only"):
        self.token_name, self.symbol, self.queue = token_name, symbol.lower(), queue
        self.proxy_url, self.proxy_mode = proxy_url, proxy_mode
        self._running, self._thread, self._ws = False, None, None

    def start(self) -> None:
        if self._running: return
        self._running = True
        self._thread = threading.Thread(target=self._run, name=f"binance-spot-direct-{self.token_name}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._ws:
            try: self._ws.keep_running = False; self._ws.close()
            except: pass
        if self._thread: self._thread.join(timeout=1.5)

    def _run(self) -> None:
        while self._running:
            try:
                def on_msg(ws, msg): self._handle(msg)
                def on_open(ws):
                    ws.send(json.dumps({
                        "method": "SUBSCRIBE",
                        "params": [f"{self.symbol}usdt@trade", f"{self.symbol}usdt@ticker"],
                        "id": 1
                    }))
                self._ws = websocket.WebSocketApp("wss://stream.binance.com:9443/ws", on_message=on_msg, on_open=on_open)
                self._ws.run_forever(ping_interval=20, ping_timeout=10)
            except:
                if self._running: time.sleep(2.0)
            finally: self._ws = None

    def _handle(self, msg: str) -> None:
        try: data = json.loads(msg)
        except: return
        e, ts = data.get('e'), float(data.get('E', 0)) / 1000.0
        if e == '24hrTicker':
            self._push('binance_spot', data.get('c'), ts)
        elif e == 'trade' and ts >= time.time() - 5.0:
            self._push('binance_spot', data.get('p'), ts)

    def _push(self, ex: str, val: Any, ts: Optional[float] = None) -> None:
        try:
            v = float(val)
            if v > 0 and math.isfinite(v):
                timestamp = time.time()
                snap = PriceSnapshot(timestamp=timestamp, prices={ex: v})
                try: self.queue.put_nowait(snap)
                except queue.Full:
                    try: self.queue.get_nowait()
                    except queue.Empty: pass
                    try: self.queue.put_nowait(snap)
                    except queue.Full: pass
        except: pass

class DirectBybitStream:
    def __init__(self, token_name: str, symbol: str, queue: queue.Queue, proxy_url: str = "", proxy_mode: str = "Private Only"):
        self.token_name, self.symbol, self.queue = token_name, symbol.upper(), queue
        self.proxy_url, self.proxy_mode = proxy_url, proxy_mode
        self._running, self._thread, self._ws = False, None, None
    def start(self) -> None:
        if self._running: return
        self._running = True
        self._thread = threading.Thread(target=self._run, name=f"bybit-direct-{self.token_name}", daemon=True)
        self._thread.start()
    def stop(self) -> None:
        self._running = False
        if self._ws:
            try: self._ws.keep_running = False; self._ws.close()
            except: pass
        if self._thread: self._thread.join(timeout=1.5)
    def _run(self) -> None:
        while self._running:
            try:
                def on_msg(ws, msg): self._handle(msg)
                def on_open(ws):
                    ws.send(json.dumps({"op": "subscribe", "args": [f"tickers.{self.symbol}USDT", f"publicTrade.{self.symbol}USDT"]}))
                self._ws = websocket.WebSocketApp("wss://stream.bybit.com/v5/public/linear", on_message=on_msg, on_open=on_open)
                self._ws.run_forever(ping_interval=20, ping_timeout=10)
            except:
                if self._running: time.sleep(2.0)
    def _handle(self, msg: str) -> None:
        try: data = json.loads(msg)
        except: return
        t, p, ts_raw = data.get('topic', ''), data.get('data'), data.get('ts')
        msg_ts = float(ts_raw) / 1000.0 if ts_raw else time.time()
        if 'tickers' in t and p:
            tick = p[0] if isinstance(p, list) else p
            self._push('bybit', tick.get('lastPrice'), msg_ts)
            if tick.get('markPrice'): self._push('bybit_fair', tick.get('markPrice'), msg_ts)
        elif 'publicTrade' in t and isinstance(p, list):
            for tr in p:
                trade_ts = float(tr.get('T', 0)) / 1000.0
                self._push('bybit', tr.get('p'), trade_ts)
    def _push(self, ex: str, val: Any, ts: Optional[float] = None) -> None:
        try:
            v = float(val)
            if v > 0 and math.isfinite(v):
                timestamp = time.time()
                snap = PriceSnapshot(timestamp=timestamp, prices={ex: v})
                try: self.queue.put_nowait(snap)
                except queue.Full:
                    try: self.queue.get_nowait()
                    except queue.Empty: pass
                    try: self.queue.put_nowait(snap)
                    except queue.Full: pass
        except: pass


class DirectBybitSpotStream:
    def __init__(self, token_name: str, symbol: str, queue: queue.Queue, proxy_url: str = "", proxy_mode: str = "Private Only"):
        self.token_name, self.symbol, self.queue = token_name, symbol.upper(), queue
        self.proxy_url, self.proxy_mode = proxy_url, proxy_mode
        self._running, self._thread, self._ws = False, None, None
    def start(self) -> None:
        if self._running: return
        self._running = True
        self._thread = threading.Thread(target=self._run, name=f"bybit-spot-direct-{self.token_name}", daemon=True)
        self._thread.start()
    def stop(self) -> None:
        self._running = False
        if self._ws:
            try: self._ws.keep_running = False; self._ws.close()
            except: pass
        if self._thread: self._thread.join(timeout=1.5)
    def _run(self) -> None:
        while self._running:
            try:
                def on_msg(ws, msg): self._handle(msg)
                def on_open(ws):
                    ws.send(json.dumps({"op": "subscribe", "args": [f"tickers.{self.symbol}USDT", f"publicTrade.{self.symbol}USDT"]}))
                self._ws = websocket.WebSocketApp("wss://stream.bybit.com/v5/public/spot", on_message=on_msg, on_open=on_open)
                self._ws.run_forever(ping_interval=20, ping_timeout=10)
            except:
                if self._running: time.sleep(2.0)
    def _handle(self, msg: str) -> None:
        try: data = json.loads(msg)
        except: return
        t, p, ts_raw = data.get('topic', ''), data.get('data'), data.get('ts')
        msg_ts = float(ts_raw) / 1000.0 if ts_raw else time.time()
        if 'tickers' in t and p:
            self._push('bybit_spot', p.get('lastPrice'), msg_ts)
        elif 'publicTrade' in t and isinstance(p, list):
            for tr in p:
                trade_ts = float(tr.get('T', 0)) / 1000.0
                self._push('bybit_spot', tr.get('p'), trade_ts)
    def _push(self, ex: str, val: Any, ts: Optional[float] = None) -> None:
        try:
            v = float(val)
            if v > 0 and math.isfinite(v):
                timestamp = time.time()
                snap = PriceSnapshot(timestamp=timestamp, prices={ex: v})
                try: self.queue.put_nowait(snap)
                except queue.Full:
                    try: self.queue.get_nowait()
                    except queue.Empty: pass
                    try: self.queue.put_nowait(snap)
                    except queue.Full: pass
        except: pass

class DirectOkxStream:
    def __init__(self, token_name: str, symbol: str, queue: queue.Queue, proxy_url: str = "", proxy_mode: str = "Private Only"):
        self.token_name, self.symbol, self.queue = token_name, symbol.upper(), queue
        self.proxy_url, self.proxy_mode = proxy_url, proxy_mode
        self._running, self._thread, self._ws = False, None, None
    def start(self) -> None:
        if self._running: return
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
    def stop(self) -> None:
        self._running = False
        if self._ws:
            try: self._ws.keep_running = False; self._ws.close()
            except: pass
    def _run(self) -> None:
        while self._running:
            try:
                def on_msg(ws, m): self._handle(m)
                def on_open(ws):
                    s = f"{self.symbol}-USDT-SWAP"
                    ws.send(json.dumps({"op": "subscribe", "args": [{"channel": "tickers", "instId": s}, {"channel": "trades", "instId": s}, {"channel": "mark-price", "instId": s}]}))
                self._ws = websocket.WebSocketApp("wss://ws.okx.com:8443/ws/v5/public", on_message=on_msg, on_open=on_open)
                self._ws.run_forever(ping_interval=20, ping_timeout=10)
            except:
                if self._running: time.sleep(2.0)
    def _handle(self, m: str) -> None:
        try: data = json.loads(m)
        except: return
        ch, p = data.get('arg', {}).get('channel'), data.get('data')
        if not p: return
        for item in p:
            ts = float(item.get('ts', time.time()*1000)) / 1000.0
            if ch == 'tickers': self._push('okx', item.get('last'), ts)
            elif ch == 'mark-price': self._push('okx_fair', item.get('markPx'), ts)
            elif ch == 'trades': self._push('okx', item.get('px'), ts)
    def _push(self, ex: str, val: Any, ts: Optional[float] = None) -> None:
        try:
            v = float(val)
            if v > 0 and math.isfinite(v):
                timestamp = time.time()
                snap = PriceSnapshot(timestamp=timestamp, prices={ex: v})
                try: self.queue.put_nowait(snap)
                except queue.Full:
                    try: self.queue.get_nowait()
                    except queue.Empty: pass
                    try: self.queue.put_nowait(snap)
                    except queue.Full: pass
        except: pass

class DirectOkxSpotStream:
    def __init__(self, token_name: str, symbol: str, queue: queue.Queue, proxy_url: str = "", proxy_mode: str = "Private Only"):
        self.token_name, self.symbol, self.queue = token_name, symbol.upper(), queue
        self.proxy_url, self.proxy_mode = proxy_url, proxy_mode
        self._running, self._thread, self._ws = False, None, None
    def start(self):
        if self._running: return
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
    def stop(self) -> None:
        self._running = False
        if self._ws:
            try: self._ws.keep_running = False; self._ws.close()
            except: pass
    def _run(self) -> None:
        while self._running:
            try:
                def on_msg(ws, m): self._handle(m)
                def on_open(ws):
                    s = f"{self.symbol}-USDT"
                    ws.send(json.dumps({"op": "subscribe", "args": [{"channel": "tickers", "instId": s}, {"channel": "trades", "instId": s}]}))
                self._ws = websocket.WebSocketApp("wss://ws.okx.com:8443/ws/v5/public", on_message=on_msg, on_open=on_open)
                self._ws.run_forever(ping_interval=20, ping_timeout=10)
            except:
                if self._running: time.sleep(2.0)
    def _handle(self, m: str) -> None:
        try: data = json.loads(m)
        except: return
        ch, p = data.get('arg', {}).get('channel'), data.get('data')
        if not p: return
        for item in p:
            ts = float(item.get('ts', time.time()*1000)) / 1000.0
            if ch == 'tickers': self._push('okx_spot', item.get('last'), ts)
            elif ch == 'trades': self._push('okx_spot', item.get('px'), ts)
    def _push(self, ex: str, val: Any, ts: Optional[float] = None) -> None:
        try:
            v = float(val)
            if v > 0 and math.isfinite(v):
                timestamp = time.time()
                snap = PriceSnapshot(timestamp=timestamp, prices={ex: v})
                try: self.queue.put_nowait(snap)
                except queue.Full:
                    try: self.queue.get_nowait()
                    except queue.Empty: pass
                    try: self.queue.put_nowait(snap)
                    except queue.Full: pass
        except: pass

class DirectBitgetStream:
    def __init__(self, token_name: str, symbol: str, queue: queue.Queue, proxy_url: str = "", proxy_mode: str = "Private Only"):
        self.token_name, self.symbol, self.queue = token_name, symbol.upper(), queue
        self.proxy_url, self.proxy_mode = proxy_url, proxy_mode
        self._running, self._thread, self._ws = False, None, None
    def start(self):
        if self._running: return
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
    def stop(self):
        self._running = False
        if self._ws:
            try: self._ws.keep_running = False; self._ws.close()
            except: pass
    def _run(self):
        while self._running:
            try:
                def on_msg(ws, m): self._handle(m)
                def on_open(ws):
                    ws.send(json.dumps({"op": "subscribe", "args": [{"instType": "USDT-FUTURES", "channel": "ticker", "instId": f"{self.symbol}USDT"}, {"instType": "USDT-FUTURES", "channel": "trade", "instId": f"{self.symbol}USDT"}]}))
                self._ws = websocket.WebSocketApp("wss://ws.bitget.com/v2/ws/public", on_message=on_msg, on_open=on_open)
                self._ws.run_forever(ping_interval=20, ping_timeout=10)
            except:
                if self._running: time.sleep(2.0)
    def _handle(self, m):
        try: data = json.loads(m)
        except: return
        ch, p = data.get('arg', {}).get('channel'), data.get('data')
        if not p: return
        if ch == 'ticker':
            ts = float(data.get('ts', time.time()*1000)) / 1000.0
            self._push('bitget', p[0].get('lastPr'), ts)
            if p[0].get('markPrice'): self._push('bitget_fair', p[0].get('markPrice'), ts)
        elif ch == 'trade':
            for i in p:
                ts = float(i.get('ts', 0)) / 1000.0
                if ts >= time.time() - 5.0: self._push('bitget', i.get('price') or i.get('p'), ts)
    def _push(self, ex, val, ts=None):
        try:
            v = float(val)
            if v > 0 and math.isfinite(v):
                timestamp = time.time()
                snap = PriceSnapshot(timestamp=timestamp, prices={ex: v})
                try: self.queue.put_nowait(snap)
                except queue.Full:
                    try: self.queue.get_nowait()
                    except queue.Empty: pass
                    try: self.queue.put_nowait(snap)
                    except queue.Full: pass
        except: pass

class DirectBitgetSpotStream:
    def __init__(self, token_name: str, symbol: str, queue: queue.Queue, proxy_url: str = "", proxy_mode: str = "Private Only"):
        self.token_name, self.symbol, self.queue = token_name, symbol.upper(), queue
        self.proxy_url, self.proxy_mode = proxy_url, proxy_mode
        self._running, self._thread, self._ws = False, None, None
    def start(self):
        if self._running: return
        self._running = True
        self._thread = threading.Thread(target=self._run, name=f"bitget-spot-direct-{self.token_name}", daemon=True)
        self._thread.start()
    def stop(self):
        self._running = False
        if self._ws:
            try: self._ws.keep_running = False; self._ws.close()
            except: pass
    def _run(self):
        while self._running:
            try:
                def on_msg(ws, m): self._handle(m)
                def on_open(ws):
                    req = {"op": "subscribe", "args": [
                        {"instType": "SPOT", "channel": "ticker", "instId": f"{self.symbol}USDT"},
                        {"instType": "SPOT", "channel": "trade", "instId": f"{self.symbol}USDT"}
                    ]}
                    ws.send(json.dumps(req))
                
                kwargs = {"ping_interval": 20, "ping_timeout": 10}
                if self.proxy_url and self.proxy_mode == "All Connections":
                    if ":" in self.proxy_url:
                        kwargs["http_proxy_host"] = self.proxy_url.split(":")[0]
                        kwargs["http_proxy_port"] = int(self.proxy_url.split(":")[1])
                        
                self._ws = websocket.WebSocketApp("wss://ws.bitget.com/v2/ws/public", on_message=on_msg, on_open=on_open)
                self._ws.run_forever(**kwargs)
            except:
                if self._running: time.sleep(2.0)
    def _handle(self, m):
        try: data = json.loads(m)
        except: return
        ch, p = data.get('arg', {}).get('channel'), data.get('data')
        if not p: return
        if ch == 'ticker':
            ts = float(data.get('ts', time.time()*1000)) / 1000.0
            self._push('bitget_spot', p[0].get('lastPr') or p[0].get('last'), ts)
        elif ch == 'trade':
            for i in p:
                ts = float(i.get('ts', 0)) / 1000.0
                if ts >= time.time() - 5.0: self._push('bitget_spot', i.get('price') or i.get('p'), ts)
    def _push(self, ex, val, ts=None):
        try:
            v = float(val)
            if v > 0 and math.isfinite(v):
                timestamp = time.time()
                snap = PriceSnapshot(timestamp=timestamp, prices={ex: v})
                try: self.queue.put_nowait(snap)
                except queue.Full:
                    try: self.queue.get_nowait()
                    except queue.Empty: pass
                    try: self.queue.put_nowait(snap)
                    except queue.Full: pass
        except: pass

class DirectGateStream:
    def __init__(self, token_name: str, symbol: str, queue: queue.Queue, proxy_url: str = "", proxy_mode: str = "Private Only"):
        self.token_name, self.symbol, self.queue = token_name, symbol.upper(), queue
        self.proxy_url, self.proxy_mode = proxy_url, proxy_mode
        self._running, self._thread, self._ws = False, None, None
    def start(self):
        if self._running: return
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
    def stop(self):
        self._running = False
        if self._ws:
            try: self._ws.keep_running = False; self._ws.close()
            except: pass
    def _run(self):
        while self._running:
            try:
                def on_msg(ws, m): self._handle(m)
                def on_open(ws):
                    ws.send(json.dumps({"time": int(time.time()), "channel": "futures.tickers", "event": "subscribe", "payload": [f"{self.symbol}_USDT"]}))
                    ws.send(json.dumps({"time": int(time.time()), "channel": "futures.trades", "event": "subscribe", "payload": [f"{self.symbol}_USDT"]}))
                
                kwargs = {"ping_interval": 20, "ping_timeout": 10}
                if self.proxy_url and self.proxy_mode == "All Connections":
                    if ":" in self.proxy_url:
                        kwargs["http_proxy_host"] = self.proxy_url.split(":")[0]
                        kwargs["http_proxy_port"] = int(self.proxy_url.split(":")[1])
                        
                self._ws = websocket.WebSocketApp("wss://fx-ws.gateio.ws/v4/ws/usdt", on_message=on_msg, on_open=on_open)
                self._ws.run_forever(**kwargs)
            except:
                if self._running: time.sleep(2.0)
    def _handle(self, m):
        try: data = json.loads(m)
        except: return
        ch, p, ts_raw = data.get('channel'), data.get('result') or data.get('data'), data.get('time')
        msg_ts = time.time()
        if not p: return
        if ch == 'futures.trades':
            tr = p if isinstance(p, list) else [p]
            for t in tr:
                if (t.get('contract') or t.get('symbol')) == f"{self.symbol}_USDT":
                    trade_ts = float(t.get('create_time_ms', msg_ts * 1000.0)) / 1000.0
                    self._push('gate', t.get('price') or t.get('p'), trade_ts)
        else:
            it = p if isinstance(p, list) else [p]
            for t in it:
                if (t.get('contract') or '') == f"{self.symbol}_USDT":
                    # Remove the 1-second ticker update for the main price to avoid the "timer" stair-step effect
                    # self._push('gate', t.get('last') or t.get('last_price'), msg_ts)
                    if t.get('mark_price'): self._push('gate_fair', t.get('mark_price'), msg_ts)
    def _push(self, ex, val, ts=None):
        try:
            v = float(val)
            if v > 0 and math.isfinite(v):
                timestamp = time.time()
                snap = PriceSnapshot(timestamp=timestamp, prices={ex: v})
                try: self.queue.put_nowait(snap)
                except queue.Full:
                    try: self.queue.get_nowait()
                    except queue.Empty: pass
                    try: self.queue.put_nowait(snap)
                    except queue.Full: pass
        except: pass

class DirectDexStream:
    def __init__(self, token_name: str, address: str, chain_id: str, queue: queue.Queue, proxy_url: str = "", proxy_mode: str = "Private Only"):
        self.token_name, self.address, self.chain_id, self.queue = token_name, address.lower() if address.startswith("0x") else address, chain_id, queue
        self.proxy_url, self.proxy_mode = proxy_url, proxy_mode
        self._running, self._thread, self._ws = False, None, None
    def start(self):
        if self._running: return
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
    def stop(self):
        self._running = False
        if self._ws:
            try: self._ws.keep_running = False; self._ws.close()
            except: pass
    def _run(self):
        # Using verified OKX Web3 DEX API URL
        url = "wss://wsdexpri.okx.com/ws/v5/ipublic"
        
        while self._running:
            try:
                def on_msg(ws, m): self._handle(m)
                def on_open(ws):
                    # Subscribe to market data only, remove 1-second candles to avoid stair-step effect
                    subs = [
                        {"chainId": self.chain_id, "channel": "dex-market-v3", "tokenAddress": self.address}
                    ]
                    msg = {"op": "subscribe", "args": subs}
                    ws.send(json.dumps(msg))
                
                # Suppress verbose websocket logs
                self._ws = websocket.WebSocketApp(url, on_message=on_msg, on_open=on_open)
                self._ws.run_forever(ping_interval=20, ping_timeout=10)
            except Exception:
                if self._running: time.sleep(2.0)
    def _handle(self, m):
        try: data = json.loads(m)
        except: return
        p = data.get("data")
        if not p: return
        pr = None
        if isinstance(p, list) and len(p) > 0:
            i = p[0]
            if isinstance(i, dict): pr = i.get("lastPrice") or i.get("price") or i.get("closePrice")
            elif isinstance(i, list) and len(i) > 4: pr = i[4]
        if pr:
            try:
                v = float(pr)
                if v > 0 and math.isfinite(v):
                    liq = None
                    vol = None
                    if isinstance(p, list) and len(p) > 0:
                        i = p[0]
                        if isinstance(i, dict):
                            # Try multiple keys used by OKX DEX in different regions/versions
                            liq_raw = i.get("liquidity") or i.get("liq")
                            vol_raw = i.get("volume") or i.get("volume24h") or i.get("vol24h") or i.get("vol") or i.get("v24h")
                            
                            try:
                                if liq_raw is not None and liq_raw != "":
                                    liq = float(liq_raw)
                            except: pass
                            
                            try:
                                if vol_raw is not None and vol_raw != "":
                                    vol = float(vol_raw)
                            except: pass
                    
                    # Dex trades often come with a block timestamp if available
                    dex_ts = time.time()

                    snap = PriceSnapshot(timestamp=dex_ts, prices={"dex": v}, dex_liquidity=liq, dex_volume=vol)
                    try: self.queue.put_nowait(snap)
                    except queue.Full:
                        try: self.queue.get_nowait()
                        except queue.Empty: pass
                        try: self.queue.put_nowait(snap)
                        except queue.Full: pass
            except: pass

class DirectBingxStream:
    def __init__(self, token_name: str, symbol: str, queue: queue.Queue, proxy_url: str = "", proxy_mode: str = "Private Only"):
        self.token_name, self.symbol, self.queue = token_name, symbol.upper(), queue
        self.proxy_url, self.proxy_mode = proxy_url, proxy_mode
        self._running, self._thread, self._ws = False, None, None
    def start(self):
        if self._running: return
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
    def stop(self):
        self._running = False
        if self._ws:
            try: self._ws.keep_running = False; self._ws.close()
            except: pass
    def _run(self):
        while self._running:
            try:
                def on_msg(ws, m): self._handle(m)
                def on_open(ws):
                    s = f"{self.symbol}-USDT"
                    for c in ['trade', 'markPrice']:
                        ws.send(json.dumps({"id": f"bingx_{c}", "reqType": "sub", "dataType": f"{s}@{c}"}))
                
                kwargs = {"ping_interval": 20, "ping_timeout": 10}
                if self.proxy_url and self.proxy_mode == "All Connections":
                    if ":" in self.proxy_url:
                        kwargs["http_proxy_host"] = self.proxy_url.split(":")[0]
                        kwargs["http_proxy_port"] = int(self.proxy_url.split(":")[1])
                        
                self._ws = websocket.WebSocketApp("wss://open-api-swap.bingx.com/swap-market", on_message=on_msg, on_open=on_open)
                self._ws.run_forever(**kwargs)
            except:
                if self._running: time.sleep(2.0)
    def _handle(self, m):
        try:
            import gzip
            if isinstance(m, bytes): m = gzip.decompress(m).decode('utf-8')
            data = json.loads(m)
        except: return
        dt, p = data.get('dataType', ''), data.get('data')
        if not p: return
        if dt.endswith('@markPrice'): self._push('bingx_fair', p.get('p'))
        elif dt.endswith('@trade') and isinstance(p, list):
            for t in p:
                trade_ts = float(t.get('T', 0)) / 1000.0
                self._push('bingx', t.get('p'), trade_ts)
    def _push(self, ex, val, ts=None):
        try:
            v = float(val)
            if v > 0 and math.isfinite(v):
                timestamp = time.time()
                snap = PriceSnapshot(timestamp=timestamp, prices={ex: v})
                try: self.queue.put_nowait(snap)
                except queue.Full:
                    try: self.queue.get_nowait()
                    except queue.Empty: pass
                    try: self.queue.put_nowait(snap)
                    except queue.Full: pass
        except: pass

class DemoFeed(threading.Thread):
    def __init__(self, target: Callable[[PriceSnapshot], None], token: str, interval: float = 0.1):
        super().__init__(name="demo-feed", daemon=True)
        self._target, self._token, self._interval = target, token, interval
        self._running = threading.Event()
        self._running.set()
    def run(self):
        base = 23000.0
        while self._running.is_set():
            ts = time.time()
            ph = ts / 3.0
            px = {
                "mexc": base + math.sin(ph)*120 + (random.random()-0.5)*25,
                "mexc_fair": base + math.sin(ph)*120 + (random.random()-0.5)*25 + (random.random()-0.5)*5,
                "binance": base + math.cos(ph/1.5)*100 + (random.random()-0.5)*20,
                "binance_fair": base + math.cos(ph/1.5)*100 + (random.random()-0.5)*24,
                "okx": base + math.sin(ph/2.3)*80 + (random.random()-0.5)*18,
                "okx_fair": base + math.sin(ph/2.3)*80 + (random.random()-0.5)*21,
                "dex": base + math.sin(ph/4.0)*160 + (random.random()-0.5)*30,
                "bybit": base + math.cos(ph/2.0)*70 + (random.random()-0.5)*15,
                "bybit_fair": base + math.cos(ph/2.0)*70 + (random.random()-0.5)*18,
                "bitget": base + math.sin(ph/1.3)*60 + (random.random()-0.5)*12,
                "bitget_fair": base + math.sin(ph/1.3)*60 + (random.random()-0.5)*14,
                "gate": base + math.cos(ph/1.8)*55 + (random.random()-0.5)*10,
                "gate_fair": base + math.cos(ph/1.8)*55 + (random.random()-0.5)*12,
                "bingx": base + math.sin(ph/1.1)*45 + (random.random()-0.5)*9,
                "bingx_fair": base + math.sin(ph/1.1)*45 + (random.random()-0.5)*11,
            }
            self._target(PriceSnapshot(timestamp=time.time(), prices=px))
            time.sleep(self._interval)
    def stop(self): self._running.clear()

class DirectGateSpotStream:
    def __init__(self, token_name: str, symbol: str, queue: queue.Queue, proxy_url: str = "", proxy_mode: str = "Private Only"):
        self.token_name, self.symbol, self.queue = token_name, symbol.upper(), queue
        self.proxy_url, self.proxy_mode = proxy_url, proxy_mode
        self._running, self._thread, self._ws = False, None, None
    def start(self):
        if self._running: return
        self._running = True
        self._thread = threading.Thread(target=self._run, name=f"gate-spot-direct-{self.token_name}", daemon=True)
        self._thread.start()
    def stop(self):
        self._running = False
        if self._ws:
            try: self._ws.keep_running = False; self._ws.close()
            except: pass
    def _run(self):
        while self._running:
            try:
                def on_msg(ws, m): self._handle(m)
                def on_open(ws):
                    t = int(time.time())
                    ws.send(json.dumps({"time": t, "channel": "spot.trades", "event": "subscribe", "payload": [f"{self.symbol}_USDT"]}))
                
                kwargs = {"ping_interval": 20, "ping_timeout": 10}
                if self.proxy_url and self.proxy_mode == "All Connections":
                    if ":" in self.proxy_url:
                        kwargs["http_proxy_host"] = self.proxy_url.split(":")[0]
                        kwargs["http_proxy_port"] = int(self.proxy_url.split(":")[1])
                        
                self._ws = websocket.WebSocketApp("wss://api.gateio.ws/ws/v4/", on_message=on_msg, on_open=on_open)
                self._ws.run_forever(**kwargs)
            except:
                if self._running: time.sleep(2.0)
    def _handle(self, m):
        try: data = json.loads(m)
        except: return
        ch = data.get('channel')
        if not ch or data.get('event') != 'update': return
        res = data.get('result')
        if ch == 'spot.trades' and res:
            tr = res if isinstance(res, list) else [res]
            for i in tr:
                self._push('gate_spot', i.get('price'))
    def _push(self, ex, val, ts=None):
        try:
            v = float(val)
            if v > 0 and math.isfinite(v):
                timestamp = time.time()
                snap = PriceSnapshot(timestamp=timestamp, prices={ex: v})
                try: self.queue.put_nowait(snap)
                except queue.Full:
                    try: self.queue.get_nowait()
                    except queue.Empty: pass
                    try: self.queue.put_nowait(snap)
                    except queue.Full: pass
        except: pass

class DirectBingxSpotStream:
    def __init__(self, token_name: str, symbol: str, queue: queue.Queue, proxy_url: str = "", proxy_mode: str = "Private Only"):
        self.token_name, self.symbol, self.queue = token_name, symbol.upper(), queue
        self.proxy_url, self.proxy_mode = proxy_url, proxy_mode
        self._running, self._thread, self._ws = False, None, None
    def start(self):
        if self._running: return
        self._running = True
        self._thread = threading.Thread(target=self._run, name=f"bingx-spot-direct-{self.token_name}", daemon=True)
        self._thread.start()
    def stop(self):
        self._running = False
        if self._ws:
            try: self._ws.keep_running = False; self._ws.close()
            except: pass
    def _run(self):
        while self._running:
            try:
                def on_msg(ws, m): self._handle(m)
                def on_open(ws):
                    # BingX Spot uses "BTC-USDT" format
                    s = f"{self.symbol}-USDT"
                    ws.send(json.dumps({"id": f"bx_spot_tr", "reqType": "sub", "dataType": f"{s}@trade"}))
                
                self._ws = websocket.WebSocketApp("wss://open-api-ws.bingx.com/market", 
                                                 on_message=on_msg, 
                                                 on_open=on_open)
                self._ws.run_forever(ping_interval=20, ping_timeout=10)
            except:
                if self._running: time.sleep(2.0)
    def _handle(self, m):
        try:
            import gzip
            if isinstance(m, bytes): m = gzip.decompress(m).decode('utf-8')
            data = json.loads(m)
        except: return
        
        # Handle server-side ping
        if data.get('ping'):
            try: self._ws.send(json.dumps({"pong": data['ping']}))
            except: pass
            return

        dt = data.get('dataType', '')
        p = data.get('data')
        if not p or not dt: return
        
        if '@trade' in dt:
            # p contains trade data: {"s":"BTC-USDT","p":"...","T":...}
            price = p.get('p')
            ts = p.get('T')
            if price:
                trade_ts = float(ts) / 1000.0 if ts else None
                self._push('bingx_spot', price, trade_ts)

    def _push(self, ex, val, ts=None):
        try:
            v = float(val)
            if v > 0 and math.isfinite(v):
                timestamp = time.time()
                snap = PriceSnapshot(timestamp=timestamp, prices={ex: v})
                try: self.queue.put_nowait(snap)
                except queue.Full:
                    try: self.queue.get_nowait()
                    except queue.Empty: pass
                    try: self.queue.put_nowait(snap)
                    except queue.Full: pass
        except: pass


class DirectAsterStream:
    """Aster DEX Futures — Binance-compatible API (fstream.asterdex.com)"""
    def __init__(self, token_name: str, symbol: str, queue: queue.Queue, proxy_url: str = "", proxy_mode: str = "Private Only"):
        self.token_name, self.symbol, self.queue = token_name, symbol.upper(), queue
        self.proxy_url, self.proxy_mode = proxy_url, proxy_mode
        self._running, self._thread, self._ws = False, None, None
    def start(self):
        if self._running: return
        self._running = True
        self._thread = threading.Thread(target=self._run, name=f"aster-direct-{self.token_name}", daemon=True)
        self._thread.start()
    def stop(self):
        self._running = False
        if self._ws:
            try: self._ws.keep_running = False; self._ws.close()
            except: pass
    def _run(self):
        while self._running:
            try:
                def on_msg(ws, m): self._handle(m)
                def on_open(ws):
                    s = self.symbol.lower()
                    ws.send(json.dumps({
                        "method": "SUBSCRIBE",
                        "params": [f"{s}usdt@aggTrade", f"{s}usdt@markPrice@1s"],
                        "id": 1
                    }))
                self._ws = websocket.WebSocketApp("wss://fstream.asterdex.com/ws", on_message=on_msg, on_open=on_open)
                self._ws.run_forever(ping_interval=20, ping_timeout=10)
            except:
                if self._running: time.sleep(2.0)
    def _handle(self, m: str) -> None:
        try: data = json.loads(m)
        except: return
        e = data.get('e')
        if e == 'aggTrade':
            ts = float(data.get('T', 0)) / 1000.0 or time.time()
            self._push('aster', data.get('p'), ts)
        elif e == 'markPriceUpdate':
            self._push('aster_fair', data.get('p'))
    def _push(self, ex: str, val, ts=None):
        try:
            v = float(val)
            if v > 0 and math.isfinite(v):
                timestamp = time.time()
                snap = PriceSnapshot(timestamp=timestamp, prices={ex: v})
                try: self.queue.put_nowait(snap)
                except queue.Full:
                    try: self.queue.get_nowait()
                    except queue.Empty: pass
                    try: self.queue.put_nowait(snap)
                    except queue.Full: pass
        except: pass


class DirectAsterSpotStream:
    """Aster DEX Spot — Binance-compatible API (sstream.asterdex.com)"""
    def __init__(self, token_name: str, symbol: str, queue: queue.Queue, proxy_url: str = "", proxy_mode: str = "Private Only"):
        self.token_name, self.symbol, self.queue = token_name, symbol.upper(), queue
        self.proxy_url, self.proxy_mode = proxy_url, proxy_mode
        self._running, self._thread, self._ws = False, None, None
    def start(self):
        if self._running: return
        self._running = True
        self._thread = threading.Thread(target=self._run, name=f"aster-spot-direct-{self.token_name}", daemon=True)
        self._thread.start()
    def stop(self):
        self._running = False
        if self._ws:
            try: self._ws.keep_running = False; self._ws.close()
            except: pass
    def _run(self):
        while self._running:
            try:
                def on_msg(ws, m): self._handle(m)
                def on_open(ws):
                    s = self.symbol.lower()
                    ws.send(json.dumps({
                        "method": "SUBSCRIBE",
                        "params": [f"{s}usdt@aggTrade"],
                        "id": 1
                    }))
                self._ws = websocket.WebSocketApp("wss://sstream.asterdex.com/ws", on_message=on_msg, on_open=on_open)
                self._ws.run_forever(ping_interval=20, ping_timeout=10)
            except:
                if self._running: time.sleep(2.0)
    def _handle(self, m: str) -> None:
        try: data = json.loads(m)
        except: return
        if data.get('e') == 'aggTrade':
            ts = float(data.get('T', 0)) / 1000.0 or time.time()
            self._push('aster_spot', data.get('p'), ts)
    def _push(self, ex: str, val, ts=None):
        try:
            v = float(val)
            if v > 0 and math.isfinite(v):
                timestamp = time.time()
                snap = PriceSnapshot(timestamp=timestamp, prices={ex: v})
                try: self.queue.put_nowait(snap)
                except queue.Full:
                    try: self.queue.get_nowait()
                    except queue.Empty: pass
                    try: self.queue.put_nowait(snap)
                    except queue.Full: pass
        except: pass


class DirectKucoinStream:
    """KuCoin Futures — WS requires token from REST bullet-public endpoint"""
    def __init__(self, token_name: str, symbol: str, queue: queue.Queue, proxy_url: str = "", proxy_mode: str = "Private Only"):
        self.token_name, self.symbol, self.queue = token_name, symbol.upper(), queue
        self.proxy_url, self.proxy_mode = proxy_url, proxy_mode
        self._running, self._thread, self._ws = False, None, None
    def start(self):
        if self._running: return
        self._running = True
        self._thread = threading.Thread(target=self._run, name=f"kucoin-direct-{self.token_name}", daemon=True)
        self._thread.start()
    def stop(self):
        self._running = False
        if self._ws:
            try: self._ws.keep_running = False; self._ws.close()
            except: pass
    def _get_ws_url(self):
        """POST bullet-public to obtain WS token and endpoint."""
        if _requests is None: return None
        try:
            r = _requests.post("https://api-futures.kucoin.com/api/v1/bullet-public", timeout=5).json()
            d = r.get('data')
            if d and d.get('instanceServers'):
                srv = d['instanceServers'][0]
                return f"{srv['endpoint']}?token={d['token']}"
        except: pass
        return None
    def _run(self):
        while self._running:
            try:
                ws_url = self._get_ws_url()
                if not ws_url:
                    if self._running: time.sleep(5.0)
                    continue
                # KuCoin futures symbol: BTC -> XBT, then {BASE}USDTM
                base = self.symbol
                if base == 'BTC': base = 'XBT'
                kc_sym = f"{base}USDTM"
                def on_msg(ws, m): self._handle(m)
                def on_open(ws, _sym=kc_sym):
                    ws.send(json.dumps({
                        "id": int(time.time()),
                        "type": "subscribe",
                        "topic": f"/contractMarket/execution:{_sym}",
                        "response": True
                    }))
                    ws.send(json.dumps({
                        "id": int(time.time()) + 1,
                        "type": "subscribe",
                        "topic": f"/contract/instrument:{_sym}",
                        "response": True
                    }))
                self._ws = websocket.WebSocketApp(ws_url, on_message=on_msg, on_open=on_open)
                self._ws.run_forever(ping_interval=20, ping_timeout=10)
            except:
                if self._running: time.sleep(2.0)
    def _handle(self, m: str) -> None:
        try: msg = json.loads(m)
        except: return
        if msg.get('type') != 'message': return
        data = msg.get('data', {})
        topic = msg.get('topic', '')
        if 'execution' in topic:
            p = data.get('price')
            ts_val = data.get('ts', data.get('time'))
            ts = float(str(ts_val)[:13]) / 1000.0 if ts_val else time.time()
            self._push('kucoin', p, ts)
        elif 'instrument' in topic:
            p = data.get('markPrice')
            if p is not None:
                ts_val = data.get('ts', data.get('time'))
                ts = float(str(ts_val)[:13]) / 1000.0 if ts_val else time.time()
                self._push('kucoin_fair', p, ts)
    def _push(self, ex: str, val, ts=None):
        try:
            v = float(val)
            if v > 0 and math.isfinite(v):
                timestamp = time.time()
                snap = PriceSnapshot(timestamp=timestamp, prices={ex: v})
                try: self.queue.put_nowait(snap)
                except queue.Full:
                    try: self.queue.get_nowait()
                    except queue.Empty: pass
                    try: self.queue.put_nowait(snap)
                    except queue.Full: pass
        except: pass


class DirectKucoinSpotStream:
    """KuCoin Spot — WS requires token from REST bullet-public endpoint"""
    def __init__(self, token_name: str, symbol: str, queue: queue.Queue, proxy_url: str = "", proxy_mode: str = "Private Only"):
        self.token_name, self.symbol, self.queue = token_name, symbol.upper(), queue
        self.proxy_url, self.proxy_mode = proxy_url, proxy_mode
        self._running, self._thread, self._ws = False, None, None
    def start(self):
        if self._running: return
        self._running = True
        self._thread = threading.Thread(target=self._run, name=f"kucoin-spot-direct-{self.token_name}", daemon=True)
        self._thread.start()
    def stop(self):
        self._running = False
        if self._ws:
            try: self._ws.keep_running = False; self._ws.close()
            except: pass
    def _get_ws_url(self):
        """POST bullet-public to obtain WS token and endpoint."""
        if _requests is None: return None
        try:
            r = _requests.post("https://api.kucoin.com/api/v1/bullet-public", timeout=5).json()
            d = r.get('data')
            if d and d.get('instanceServers'):
                srv = d['instanceServers'][0]
                return f"{srv['endpoint']}?token={d['token']}"
        except: pass
        return None
    def _run(self):
        while self._running:
            try:
                ws_url = self._get_ws_url()
                if not ws_url:
                    if self._running: time.sleep(5.0)
                    continue
                kc_sym = f"{self.symbol}-USDT"
                def on_msg(ws, m): self._handle(m)
                def on_open(ws, _sym=kc_sym):
                    ws.send(json.dumps({
                        "id": int(time.time()),
                        "type": "subscribe",
                        "topic": f"/market/match:{_sym}",
                        "response": True
                    }))
                self._ws = websocket.WebSocketApp(ws_url, on_message=on_msg, on_open=on_open)
                self._ws.run_forever(ping_interval=20, ping_timeout=10)
            except:
                if self._running: time.sleep(2.0)
    def _handle(self, m: str) -> None:
        try: msg = json.loads(m)
        except: return
        if msg.get('type') != 'message': return
        data = msg.get('data', {})
        topic = msg.get('topic', '')
        if 'match' in topic:
            p = data.get('price')
            ts_val = data.get('time', data.get('ts'))
            ts = float(str(ts_val)[:13]) / 1000.0 if ts_val else time.time()
            self._push('kucoin_spot', p, ts)
    def _push(self, ex: str, val, ts=None):
        try:
            v = float(val)
            if v > 0 and math.isfinite(v):
                timestamp = time.time()
                snap = PriceSnapshot(timestamp=timestamp, prices={ex: v})
                try: self.queue.put_nowait(snap)
                except queue.Full:
                    try: self.queue.get_nowait()
                    except queue.Empty: pass
                    try: self.queue.put_nowait(snap)
                    except queue.Full: pass
        except: pass
