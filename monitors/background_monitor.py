import websocket
import struct
import json
import threading
import time
from datetime import datetime
import numpy as np
import logging
import requests
from bs4 import BeautifulSoup
import re
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
import os
import queue
import pyperclip
# DEXWebSocketManager УДАЛЕН - используем только OKX парсинг
# from monitors.dex_websocket import DEXWebSocketManager
from config.settings import DEFAULT_EXCHANGE_VISIBILITY, BLACKLIST_FILE

logger = logging.getLogger(__name__)


# ==========================================================
# 🧠 MEXC Protobuf Decoder
# ==========================================================

def read_varint(buf, pos):
    result = 0
    shift = 0
    while True:
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            break
        shift += 7
    return result, pos

def read_length_delimited(buf, pos):
    length, pos = read_varint(buf, pos)
    data = buf[pos:pos+length]
    return data, pos + length

def read_double(buf, pos):
    return struct.unpack('<d', buf[pos:pos+8])[0], pos + 8

def read_bool(buf, pos):
    val, pos = read_varint(buf, pos)
    return bool(val), pos

def decode_deal_item(msg):
    pos = 0
    deal = {}
    while pos < len(msg):
        key, pos = read_varint(msg, pos)
        field = key >> 3
        wire = key & 0x07

        if field == 1:  # price (string)
            data, pos = read_length_delimited(msg, pos)
            deal["price"] = float(data.decode())
        elif field == 2:  # quantity (string)
            data, pos = read_length_delimited(msg, pos)
            deal["qty"] = float(data.decode())
        elif field == 3:  # tradeType (int32)
            deal["trade_type"], pos = read_varint(msg, pos)
        elif field == 4:  # time (int64)
            deal["ts"], pos = read_varint(msg, pos)
        else:
            # skip unknown
            if wire == 0: _, pos = read_varint(msg, pos)
            elif wire == 1: pos += 8
            elif wire == 2: _, pos = read_length_delimited(msg, pos)
            elif wire == 5: pos += 4
    return deal

def decode_aggre_deals(pb: bytes) -> dict:
    pos = 0
    result = {"deals": [], "event_type": None}
    while pos < len(pb):
        key, pos = read_varint(pb, pos)
        field = key >> 3
        wire = key & 0x07
        
        if field == 1:  # repeated deals
            data, pos = read_length_delimited(pb, pos)
            result["deals"].append(decode_deal_item(data))
        elif field == 2:  # eventType (string)
            data, pos = read_length_delimited(pb, pos)
            result["event_type"] = data.decode()
        else:
            if wire == 0: _, pos = read_varint(pb, pos)
            elif wire == 1: pos += 8
            elif wire == 2: _, pos = read_length_delimited(pb, pos)
            elif wire == 5: pos += 4
    return result

def decode_mexc_wrapper(pb: bytes) -> dict:
    pos = 0
    result = {"channel": None, "symbol": None, "data": None}
    while pos < len(pb):
        key, pos = read_varint(pb, pos)
        field = key >> 3
        wire = key & 0x07

        if field == 1:  # channel (string)
            data, pos = read_length_delimited(pb, pos)
            result["channel"] = data.decode()
        elif field == 3:  # symbol (string)
            data, pos = read_length_delimited(pb, pos)
            result["symbol"] = data.decode()
        elif field == 314:  # publicAggreDeals (message)
            data, pos = read_length_delimited(pb, pos)
            result["data"] = decode_aggre_deals(data)
        else:
            if wire == 0: _, pos = read_varint(pb, pos)
            elif wire == 1: pos += 8
            elif wire == 2: _, pos = read_length_delimited(pb, pos)
            elif wire == 5: pos += 4
    return result


class BackgroundMonitor:
    """Класс для фонового мониторинга всех токенов и обнаружения спредов"""
    
    def __init__(self, parent_gui):
        self.parent_gui = parent_gui
        self.running = False
        self.monitor_thread = None
        self.tokens_data = []
        self.price_data = {}  # {token_name: {'mexc': price, 'binance': price, 'bybit': price, 'okx': price, 'dex': price, 'last_update': timestamp}}
        self.spread_threshold = 5.0  # Порог спреда в процентах
        self.monitor_interval = 2.0  # Интервал проверки в секундах
        self.auto_open_charts = True  # Автоматически открывать графики
        self.disable_alerts = True  # Отключить алерты о высоком спреде (по умолчанию выключены)
        self.opened_charts = set()  # Множество уже открытых графиков для избежания дублирования
        self.blacklisted_tokens = set()  # Черный список токенов
        self.blacklist_file = BLACKLIST_FILE  # Файл для сохранения черного списка
        self.sent_alerts = set()  # Множество уже отправленных алертов
        
        # Маппинги для нового формата JSON (exchange_symbol -> token_name)
        self.binance_symbol_to_token = {}  # {'1000FLOKIUSDT': 'FLOKI'}
        self.mexc_symbol_to_token = {}     # {'FLOKIUSDT': 'FLOKI'}
        self.bybit_symbol_to_token = {}    # {'FLOKIUSDT': 'FLOKI'}
        self.okx_symbol_to_token = {}      # {'FLOKI-USDT-SWAP': 'FLOKI'}
        self.bitget_symbol_to_token = {}   # {'FLOKIUSDT': 'FLOKI'}
        self.mexc_spot_symbol_to_token = {} # {'FLOKIUSDT': 'FLOKI'}
        
        # ОПТИМИЗАЦИЯ: Одно подключение на биржу вместо отдельного для каждого токена
        self.exchange_connections = {}  # {exchange: websocket}
        self.exchange_threads = {}  # {exchange: thread}
        self.subscribed_symbols = {}  # {exchange: set of symbols}
        
        # Очередь для передачи данных в GUI поток (БЕЗЛИМИТНАЯ для быстрых обновлений)
        self.gui_queue = queue.Queue()  # Без ограничений - не теряем обновления!
        
        # История данных для всех токенов (30 минут для более детальной истории)
        self.history_data = {}  # {token_name: {'times': [], 'mexc_prices': [], 'binance_prices': [], 'dex_prices': []}}
        self.history_duration = 30 * 60  # 30 минут в секундах
        
        # ОПТИМИЗАЦИЯ: Ограничение на количество мониторимых токенов
        self.max_monitored_tokens = 2000  # Увеличено с 1000 до 2000
        self.monitored_tokens = set()  # Список токенов под мониторингом
        
        # Видимость бирж для расчета спредов (из config/settings.py)
        self.exchange_visibility = {
            'mexc': DEFAULT_EXCHANGE_VISIBILITY.get('mexc', True),
            'mexc_fair': DEFAULT_EXCHANGE_VISIBILITY.get('mexc_fair', True),
            'binance': DEFAULT_EXCHANGE_VISIBILITY.get('binance', True),
            'bybit': DEFAULT_EXCHANGE_VISIBILITY.get('bybit', True),
            'okx': DEFAULT_EXCHANGE_VISIBILITY.get('okx', True),
            'bitget': DEFAULT_EXCHANGE_VISIBILITY.get('bitget', True),
            'mexc_spot': DEFAULT_EXCHANGE_VISIBILITY.get('mexc_spot', True),
            'gate': DEFAULT_EXCHANGE_VISIBILITY.get('gate', True),
            'bingx': DEFAULT_EXCHANGE_VISIBILITY.get('bingx', True),
            'aster': DEFAULT_EXCHANGE_VISIBILITY.get('aster', False),
            'aster_fair': DEFAULT_EXCHANGE_VISIBILITY.get('aster_fair', False),
            'aster_spot': DEFAULT_EXCHANGE_VISIBILITY.get('aster_spot', False),
            'kucoin': DEFAULT_EXCHANGE_VISIBILITY.get('kucoin', False),
            'kucoin_fair': DEFAULT_EXCHANGE_VISIBILITY.get('kucoin_fair', False),
            'kucoin_spot': DEFAULT_EXCHANGE_VISIBILITY.get('kucoin_spot', False),
            'dex': DEFAULT_EXCHANGE_VISIBILITY.get('dex', True)
        }
        
        # Конфигурация бирж для оптимизированных подключений
        self.exchange_configs = {
        'binance': {
            'ws_url': 'wss://fstream.binance.com/ws',  # ИСПРАВЛЕНО: /ws для одного подключения с множественными подписками
            'ping_message': 'ping',
            'max_symbols_per_connection': 200  # Binance futures поддерживает до 200 подписок на одно подключение
        },
            'mexc': {
                'ws_url': 'wss://contract.mexc.com/edge',
                'ping_message': 'ping',
                'max_symbols_per_connection': 200  # Увеличено со 100
            },
            'bybit': {
                'ws_url': 'wss://stream.bybit.com/v5/public/linear',
                'ping_message': 'ping',
                'max_symbols_per_connection': 50  # Bybit имеет лимит на количество подписок
            },
            'okx': {
                'ws_url': 'wss://ws.okx.com:8443/ws/v5/public',
                'ping_message': 'ping',
                'max_symbols_per_connection': 240  # Увеличено со 100
            },
            'bitget': {
                'ws_url': 'wss://ws.bitget.com/v2/ws/public',
                'ping_message': 'ping',
                'max_symbols_per_connection': 100  # Увеличено с 50
            },
            'mexc_spot': {
                'ws_url': 'wss://wbs-api.mexc.com/ws',
                'ping_message': json.dumps({"method": "PING"}),
                'max_symbols_per_connection': 200  # Увеличено для меньшего количества соединений
            }
        }
        
        # ОПТИМИЗАЦИЯ: HTTP Session для переиспользования TCP соединений
        self.http_session = requests.Session()
        self.http_session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
            'Accept-Language': 'ru-RU,ru;q=0.8,en-US;q=0.5,en;q=0.3',
            'Accept-Encoding': 'gzip, deflate, br',
            'Connection': 'keep-alive',
            'Upgrade-Insecure-Requests': '1'
        })
        
        # Загружаем черный список при инициализации
        self.load_blacklist()
        
        # DEX WebSocket менеджер - ОТКЛЮЧЕН (используем только OKX парсинг)
        # self.dex_manager = DEXWebSocketManager(self)
        
        logger.info("Optimized background monitor initialized with HTTP session and DEX cache")
    
    def update_exchange_visibility(self, exchange_visibility):
        """Обновление видимости бирж для расчета спредов"""
        old_visibility = self.exchange_visibility.copy() if hasattr(self, 'exchange_visibility') else {}
        self.exchange_visibility = exchange_visibility.copy()
        logger.info(f"Exchange visibility updated: {self.exchange_visibility}")
        
        # Динамическое подключение к новым биржам
        if self.running:
            newly_enabled = []
            for exchange in self.exchange_configs.keys():
                # Если биржа была выключена и теперь включена
                if not old_visibility.get(exchange, False) and exchange_visibility.get(exchange, False):
                    newly_enabled.append(exchange)
                    logger.info(f"Exchange {exchange} was enabled, creating new connection...")
                    # Проверяем, есть ли уже соединение
                    conn_key = f"{exchange}_0"
                    if hasattr(self, '_websockets') and conn_key in self._websockets:
                        continue
                    self._create_dynamic_connection(exchange)
            
            if newly_enabled:
                logger.info(f"Created dynamic connections for: {', '.join(newly_enabled)}")
    
    def update_history(self, token_name, mexc_price=None, mexc_fair_price=None, binance_price=None, bybit_price=None, okx_price=None, bitget_price=None, dex_price=None, mexc_spot_price=None):
        """Обновление истории данных для токена"""
        current_time = time.time()
        
        if token_name not in self.history_data:
            self.history_data[token_name] = {
                'times': [],
                'mexc_prices': [],
                'mexc_fair_prices': [],
                'binance_prices': [],
                'bybit_prices': [],
                'okx_prices': [],
                'bitget_prices': [],
                'mexc_spot_prices': [],
                'dex_prices': []
            }
        
        history = self.history_data[token_name]
        
        # Всегда добавляем новую временную метку при каждом обновлении (реальное время)
        history['times'].append(current_time)
        # Добавляем цены (None если не обновляются)
        history['mexc_prices'].append(mexc_price)
        history['mexc_fair_prices'].append(mexc_fair_price)
        history['binance_prices'].append(binance_price)
        history['bybit_prices'].append(bybit_price)
        history['okx_prices'].append(okx_price)
        history['bitget_prices'].append(bitget_price)
        history['mexc_spot_prices'].append(mexc_spot_price)
        history['dex_prices'].append(dex_price)
        
        # Очищаем старые данные (старше 30 минут)
        cutoff_time = current_time - self.history_duration
        while history['times'] and history['times'][0] < cutoff_time:
            history['times'].pop(0)
            history['mexc_prices'].pop(0)
            if 'mexc_fair_prices' in history:
                history['mexc_fair_prices'].pop(0)
            history['binance_prices'].pop(0)
            history['bybit_prices'].pop(0)
            history['okx_prices'].pop(0)
            history['bitget_prices'].pop(0)
            if 'mexc_spot_prices' in history:
                history['mexc_spot_prices'].pop(0)
            history['dex_prices'].pop(0)
    
    def get_history(self, token_name):
        """Получение истории данных для токена"""
        return self.history_data.get(token_name, {
            'times': [],
            'mexc_prices': [],
            'binance_prices': [],
            'bybit_prices': [],
            'okx_prices': [],
            'dex_prices': []
        })
    
    def load_tokens(self):
        """Загрузка токенов из JSON файла"""
        try:
            # Используем файл токенов из GUI
            token_file = self.parent_gui.current_json_file
            
            if os.path.exists(token_file):
                with open(token_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    self.tokens_data = data.get('tokens', [])
                    logger.warning(f"[OK] Loaded {len(self.tokens_data)} tokens from {token_file}")
                    print(f"[OK] Loaded {len(self.tokens_data)} tokens from {token_file}")
                    
                    # Создаем маппинги для нового формата JSON
                    self._build_exchange_mappings()
            else:
                self.tokens_data = []
                logger.warning(f"[WARNING] Token file not found: {token_file}")
                print(f"[WARNING] Token file not found: {token_file}")
        except Exception as e:
            logger.error(f"[ERROR] Error loading tokens: {e}")
            print(f"[ERROR] Error loading tokens: {e}")
            self.tokens_data = []
    
    def _build_exchange_mappings(self):
        """Создает маппинги символов бирж к именам токенов"""
        # Очищаем старые маппинги
        self.binance_symbol_to_token.clear()
        self.mexc_symbol_to_token.clear()
        self.bybit_symbol_to_token.clear()
        self.okx_symbol_to_token.clear()
        self.bitget_symbol_to_token.clear()
        self.mexc_spot_symbol_to_token.clear()
        
        for token in self.tokens_data:
            token_name = token.get('name')
            if not token_name:
                continue
            
            # Для нового формата используем явные маппинги
            if 'binance' in token and token['binance']:
                binance_symbol = token['binance']
                self.binance_symbol_to_token[f"{binance_symbol}USDT"] = token_name
                
            if 'mexc' in token and token['mexc']:
                mexc_symbol = token['mexc']
                self.mexc_symbol_to_token[f"{mexc_symbol}USDT"] = token_name
                
            if 'bybit' in token and token['bybit']:
                bybit_symbol = token['bybit']
                self.bybit_symbol_to_token[f"{bybit_symbol}USDT"] = token_name
                
            if 'okx' in token and token['okx']:
                okx_symbol = token['okx']
                self.okx_symbol_to_token[f"{okx_symbol}-USDT-SWAP"] = token_name
                
            if 'bitget' in token and token['bitget']:
                bitget_symbol = token['bitget']
                self.bitget_symbol_to_token[f"{bitget_symbol}USDT"] = token_name
            
            # MEXC Spot (используем то же имя, что и для фьючерсов, но без подчеркивания)
            mexc_spot_symbol = token.get('mexc', token_name)
            self.mexc_spot_symbol_to_token[f"{mexc_spot_symbol}USDT"] = token_name
            
            # Для старого формата (без явных полей бирж) используем имя токена
            if 'binance' not in token:
                self.binance_symbol_to_token[f"{token_name}USDT"] = token_name
            if 'mexc' not in token:
                self.mexc_symbol_to_token[f"{token_name}USDT"] = token_name
            if 'bybit' not in token:
                self.bybit_symbol_to_token[f"{token_name}USDT"] = token_name
            if 'okx' not in token:
                self.okx_symbol_to_token[f"{token_name}-USDT-SWAP"] = token_name
            if 'bitget' not in token:
                self.bitget_symbol_to_token[f"{token_name}USDT"] = token_name
        
        logger.info(f"Built exchange mappings: Binance={len(self.binance_symbol_to_token)}, MEXC={len(self.mexc_symbol_to_token)}, Bybit={len(self.bybit_symbol_to_token)}, OKX={len(self.okx_symbol_to_token)}, Bitget={len(self.bitget_symbol_to_token)}, MEXC_SPOT={len(self.mexc_spot_symbol_to_token)}")
        print(f"[DEBUG] MEXC Spot mappings count: {len(self.mexc_spot_symbol_to_token)}")
    
    def connect_mexc_websocket(self, token_symbol):
        """Подключение к MEXC Futures WebSocket для конкретного токена"""
        def on_message(ws, message):
            try:
                data = json.loads(message)
                
                # Обработка тикера (раз в ~1s)
                if data.get("channel") == "push.ticker" and "data" in data:
                    ticker_data = data["data"]
                    symbol_name = f"{token_symbol}_USDT"
                    if ticker_data.get("symbol") == symbol_name and "lastPrice" in ticker_data:
                        price = float(ticker_data["lastPrice"])
                        
                        # Инициализируем price_data для токена если ещё не существует
                        if token_symbol not in self.price_data:
                            self.price_data[token_symbol] = {}
                        
                        # Обновляем цену для токена
                        old_price = self.price_data[token_symbol].get('mexc')
                        self.price_data[token_symbol]['mexc'] = price
                        self.price_data[token_symbol]['mexc_time'] = time.time()
                        
                        # Извлекаем Fair Price (Mark Price) и сохраняем как отдельную биржу
                        if "fairPrice" in ticker_data:
                            fair_price = float(ticker_data["fairPrice"])
                            self.price_data[token_symbol]['mexc_fair'] = fair_price
                            self.price_data[token_symbol]['mexc_fair_time'] = time.time()
                        
                        logger.debug(f"MEXC WebSocket Price for {token_symbol}: {price}")
                        
                        # Обновляем историю
                        fair_price = self.price_data[token_symbol].get('mexc_fair')
                        self.update_history(token_symbol, mexc_price=price, mexc_fair_price=fair_price)
                        
                        # Отправляем сигнал для обновления таблицы ПОСЛЕ обработки Fair Price
                        try:
                            self.gui_queue.put_nowait({
                                'type': 'price_update',
                                'token_name': token_symbol
                            })
                        except queue.Full:
                            logger.debug("GUI queue is full, skipping price update")
                
                # Обработка сделок (tick-by-tick)
                elif data.get("channel") == "push.deal" and "data" in data:
                    deals = data["data"]
                    if isinstance(deals, list) and len(deals) > 0:
                        last = deals[-1]
                        p = last.get("price") or last.get("p")
                        s = last.get("symbol") or last.get("s")
                        symbol_name = f"{token_symbol}_USDT"
                        if p is not None and (s is None or s == symbol_name):
                            try:
                                price = float(p)
                                old_price = self.price_data[token_symbol].get('mexc')
                                self.price_data[token_symbol]['mexc'] = price
                                self.price_data[token_symbol]['mexc_time'] = time.time()
                                
                                # Немедленно проверяем спред при каждой сделке
                                if old_price != price:
                                    dex_price = self.price_data[token_symbol].get('dex')
                                    binance_price = self.price_data[token_symbol].get('binance')
                                    # Проверяем все пары спредов
                                    if dex_price:
                                        self.check_spread_immediately(token_symbol, price, dex_price, 'mexc', 'dex')
                                    if binance_price:
                                        self.check_spread_immediately(token_symbol, price, binance_price, 'mexc', 'binance')
                                    logger.debug(f"MEXC Deal Price for {token_symbol}: {price} (change: {price - old_price if old_price else 0})")
                                
                                # Обновляем историю
                                fair_price = self.price_data[token_symbol].get('mexc_fair')
                                self.update_history(token_symbol, mexc_price=price, mexc_fair_price=fair_price)
                                
                                # Отправляем сигнал для обновления таблицы (с проверкой переполнения)
                                # Отправляем сигнал для обновления таблицы (ОТКЛЮЧЕНО для оптимизации)
                                # try:
                                #     self.gui_queue.put_nowait({
                                #         'type': 'price_update',
                                #         'token_name': token_symbol
                                #     })
                                # except queue.Full:
                                #     logger.debug("GUI queue is full, skipping price update")
                            except Exception:
                                pass
                
                # Обработка pong ответа
                elif data.get("method") == "pong":
                    pass
                    
            except Exception as e:
                logger.error(f"MEXC message error for {token_symbol}: {e}")
        
        def on_error(ws, error):
            logger.error(f"MEXC WebSocket error for {token_symbol}: {error}")
        
        def on_close(ws, close_status_code, close_msg):
            logger.debug(f"MEXC WebSocket connection closed for {token_symbol}")
            if self.running and token_symbol in self.ws_connections:
                threading.Timer(5.0, lambda: self.connect_mexc_websocket(token_symbol)).start()
        
        def on_open(ws):
            logger.debug(f"MEXC Futures WebSocket connected for {token_symbol}")
            symbol_name = f"{token_symbol}_USDT"
            subscribe_msg = {
                "method": "sub.ticker",
                "param": {
                    "symbol": symbol_name
                }
            }
            ws.send(json.dumps(subscribe_msg))
            logger.info(f"MEXC: Subscribed to {symbol_name} ticker for token {token_symbol}")
            
            # Дополнительно подписываемся на сделки
            subscribe_deal = {
                "method": "sub.deal",
                "param": {
                    "symbol": symbol_name
                }
            }
            try:
                ws.send(json.dumps(subscribe_deal))
                logger.info(f"Subscribed to {symbol_name} deals")
            except Exception as e:
                logger.error(f"Subscribe deal error for {token_symbol}: {e}")
        
        def ping_loop():
            while self.running and token_symbol in self.ws_connections:
                try:
                    ping_msg = {"method": "ping"}
                    self.ws_connections[token_symbol].send(json.dumps(ping_msg))
                    time.sleep(10)
                except Exception as e:
                    logger.debug(f"MEXC ping error for {token_symbol}: {e}")
                    break
        
        def run_websocket():
            ws = websocket.WebSocketApp(
                "wss://contract.mexc.com/edge",
                on_message=on_message,
                on_error=on_error,
                on_close=on_close,
                on_open=on_open
            )
            self.ws_connections[token_symbol] = ws
            threading.Thread(target=ping_loop, daemon=True).start()
            ws.run_forever()
        
        # Запускаем WebSocket в отдельном потоке
        thread = threading.Thread(target=run_websocket, daemon=True)
        thread.start()
        self.ws_threads[token_symbol] = thread
    
    def connect_binance_websocket(self, token_symbol):
        """Подключение к Binance Futures WebSocket для конкретного токена"""
        # Сразу запускаем WebSocket без проверок
        self._start_binance_websocket_background(token_symbol)
    
    def connect_bybit_websocket(self, token_symbol):
        """Подключение к Bybit WebSocket для конкретного токена"""
        # Сразу запускаем WebSocket без проверок
        self._start_bybit_websocket_background(token_symbol)
    
    def connect_okx_websocket(self, token_symbol):
        """Подключение к OKX Futures WebSocket для конкретного токена"""
        # Сразу запускаем WebSocket без проверок
        self._start_okx_websocket_background(token_symbol)
    
    def connect_bitget_websocket(self, token_symbol):
        """Подключение к Bitget Futures WebSocket для конкретного токена"""
        # Сразу запускаем WebSocket без проверок
        self._start_bitget_websocket_background(token_symbol)
    
    def _start_binance_websocket_background(self, token_symbol):
        """Запуск WebSocket соединения с Binance Futures для фонового мониторинга"""
        def on_message(ws, message):
            try:
                data = json.loads(message)
                
                # Обработка сообщений от Binance Futures
                # Сообщения приходят напрямую, без обертки в 'stream' и 'data'
                if 'e' in data:
                    event_type = data['e']
                    
                    # Обработка 24hrTicker сообщений
                    if event_type == '24hrTicker':
                        if 'c' in data:
                            price = float(data['c'])
                            if price > 0:
                                # Обновляем все токены с данным именем
                                old_price = self.price_data[token_symbol].get('binance')
                                self.price_data[token_symbol]['binance'] = price
                                self.price_data[token_symbol]['binance_time'] = time.time()
                                
                                if old_price != price:
                                    dex_price = self.price_data[token_symbol].get('dex')
                                    mexc_price = self.price_data[token_symbol].get('mexc')
                                    # Проверяем все пары спредов
                                    if dex_price:
                                        self.check_spread_immediately(token_symbol, price, dex_price, 'binance', 'dex')
                                    if mexc_price:
                                        self.check_spread_immediately(token_symbol, mexc_price, price, 'mexc', 'binance')
                                logger.info(f"Binance Futures ticker price for {token_symbol}: {price}")
                                
                                # Обновляем историю
                                self.update_history(token_symbol, binance_price=price)
                                
                                # Отправляем сигнал для обновления таблицы
                                # Отправляем сигнал для обновления таблицы (ОТКЛЮЧЕНО для оптимизации)
                                # try:
                                #     self.gui_queue.put_nowait({
                                #         'type': 'price_update',
                                #         'token_name': token_symbol
                                #     })
                                # except queue.Full:
                                #     logger.debug("GUI queue is full, skipping price update")
                    
                    # Обработка trade сообщений
                    elif event_type == 'trade':
                        if 'p' in data:
                            price = float(data['p'])
                            if price > 0:
                                # Обновляем все токены с данным именем
                                old_price = self.price_data[token_symbol].get('binance')
                                self.price_data[token_symbol]['binance'] = price
                                self.price_data[token_symbol]['binance_time'] = time.time()
                                
                                if old_price != price:
                                    dex_price = self.price_data[token_symbol].get('dex')
                                    mexc_price = self.price_data[token_symbol].get('mexc')
                                    # Проверяем все пары спредов
                                    if dex_price:
                                        self.check_spread_immediately(token_symbol, price, dex_price, 'binance', 'dex')
                                    if mexc_price:
                                        self.check_spread_immediately(token_symbol, mexc_price, price, 'mexc', 'binance')
                                logger.debug(f"Binance Futures trade price for {token_symbol}: {price} (change: {price - old_price if old_price else 0})")
                                
                                # Обновляем историю
                                self.update_history(token_symbol, binance_price=price)
                                
                                # Отправляем сигнал для обновления таблицы
                                # Отправляем сигнал для обновления таблицы (ОТКЛЮЧЕНО для оптимизации)
                                # try:
                                #     self.gui_queue.put_nowait({
                                #         'type': 'price_update',
                                #         'token_name': token_symbol
                                #     })
                                # except queue.Full:
                                #     logger.debug("GUI queue is full, skipping price update")
                                
            except Exception as e:
                logger.error(f"Binance Futures message error for {token_symbol}: {e}")
        
        def on_error(ws, error):
            logger.error(f"Binance Futures WebSocket error for {token_symbol}: {error}")
            # Если токен не найден, не переподключаемся
            if "Unknown symbol" in str(error) or "Invalid symbol" in str(error):
                logger.warning(f"Token {token_symbol} not found on Binance Futures, stopping reconnection attempts")
                return
        
        def on_close(ws, close_status_code, close_msg):
            logger.debug(f"Binance WebSocket connection closed for {token_symbol}")
            if self.running and f"{token_symbol}_binance" in self.ws_connections:
                threading.Timer(5.0, lambda: self._start_binance_websocket_background(token_symbol)).start()
        
        def on_open(ws):
            logger.info(f"Binance Futures WebSocket connected for {token_symbol}")
            symbol_name = f"{token_symbol.lower()}usdt"
            subscribe_msg = {
                "method": "SUBSCRIBE",
                "params": [
                    f"{symbol_name}@ticker",
                    f"{symbol_name}@trade"
                ],
                "id": 1
            }
            ws.send(json.dumps(subscribe_msg))
            logger.info(f"Subscribed to {symbol_name} ticker and trades on Binance Futures")
        
        def run_websocket():
            ws = websocket.WebSocketApp(
                "wss://fstream.binance.com/ws",
                on_message=on_message,
                on_error=on_error,
                on_close=on_close,
                on_open=on_open
            )
            self.ws_connections[f"{token_symbol}_binance"] = ws
            ws.run_forever()
        
        # Запускаем WebSocket в отдельном потоке
        thread = threading.Thread(target=run_websocket, daemon=True)
        thread.start()
        self.ws_threads[f"{token_symbol}_binance"] = thread
    
    def _start_bybit_websocket_background(self, token_symbol):
        """Запуск WebSocket соединения с Bybit для фонового мониторинга"""
        def on_message(ws, message):
            try:
                data = json.loads(message)
                
                # Обработка сообщений от Bybit
                if 'topic' in data and 'data' in data:
                    topic = data['topic']
                    
                    # Обработка ticker сообщений
                    if 'tickers' in topic:
                        if 'data' in data and len(data['data']) > 0:
                            ticker_data = data['data'][0]
                            if 'lastPrice' in ticker_data:
                                price = float(ticker_data['lastPrice'])
                                if price > 0:
                                    # Обновляем все токены с данным именем
                                    old_price = self.price_data[token_symbol].get('bybit')
                                    self.price_data[token_symbol]['bybit'] = price
                                    self.price_data[token_symbol]['bybit_time'] = time.time()
                                    
                                    if old_price != price:
                                        dex_price = self.price_data[token_symbol].get('dex')
                                        mexc_price = self.price_data[token_symbol].get('mexc')
                                        binance_price = self.price_data[token_symbol].get('binance')
                                        # Проверяем все пары спредов
                                        if dex_price:
                                            self.check_spread_immediately(token_symbol, price, dex_price, 'bybit', 'dex')
                                        if mexc_price:
                                            self.check_spread_immediately(token_symbol, mexc_price, price, 'mexc', 'bybit')
                                        if binance_price:
                                            self.check_spread_immediately(token_symbol, binance_price, price, 'binance', 'bybit')
                                    logger.info(f"Bybit ticker price for {token_symbol}: {price}")
                                    
                                    # Обновляем историю
                                    self.update_history(token_symbol, bybit_price=price)
                                    
                                    # Отправляем сигнал для обновления таблицы
                                    # Отправляем сигнал для обновления таблицы (ОТКЛЮЧЕНО для оптимизации)
                                    # try:
                                    #     self.gui_queue.put_nowait({
                                    #         'type': 'price_update',
                                    #         'token_name': token_symbol
                                    #     })
                                    # except queue.Full:
                                    #     logger.debug("GUI queue is full, skipping price update")
                    
                    # Обработка trade сообщений
                    elif 'publicTrade' in topic:
                        if 'data' in data and len(data['data']) > 0:
                            trade_data = data['data'][0]
                            if 'p' in trade_data:
                                price = float(trade_data['p'])
                                if price > 0:
                                    # Обновляем все токены с данным именем
                                    old_price = self.price_data[token_symbol].get('bybit')
                                    self.price_data[token_symbol]['bybit'] = price
                                    self.price_data[token_symbol]['bybit_time'] = time.time()
                                    
                                    if old_price != price:
                                        dex_price = self.price_data[token_symbol].get('dex')
                                        mexc_price = self.price_data[token_symbol].get('mexc')
                                        binance_price = self.price_data[token_symbol].get('binance')
                                        # Проверяем все пары спредов
                                        if dex_price:
                                            self.check_spread_immediately(token_symbol, price, dex_price, 'bybit', 'dex')
                                        if mexc_price:
                                            self.check_spread_immediately(token_symbol, mexc_price, price, 'mexc', 'bybit')
                                        if binance_price:
                                            self.check_spread_immediately(token_symbol, binance_price, price, 'binance', 'bybit')
                                    logger.debug(f"Bybit trade price for {token_symbol}: {price} (change: {price - old_price if old_price else 0})")
                                    
                                    # Обновляем историю
                                    self.update_history(token_symbol, bybit_price=price)
                                    
                                    # Отправляем сигнал для обновления таблицы
                                    # Отправляем сигнал для обновления таблицы (ОТКЛЮЧЕНО для оптимизации)
                                    # try:
                                    #     self.gui_queue.put_nowait({
                                    #         'type': 'price_update',
                                    #         'token_name': token_symbol
                                    #     })
                                    # except queue.Full:
                                    #     logger.debug("GUI queue is full, skipping price update")
                                    
            except Exception as e:
                logger.error(f"Bybit message error for {token_symbol}: {e}")
        
        def on_error(ws, error):
            logger.error(f"Bybit WebSocket error for {token_symbol}: {error}")
            # Если токен не найден, не переподключаемся
            if "Unknown symbol" in str(error) or "Invalid symbol" in str(error):
                logger.warning(f"Token {token_symbol} not found on Bybit, stopping reconnection attempts")
                return
        
        def on_close(ws, close_status_code, close_msg):
            logger.debug(f"Bybit WebSocket connection closed for {token_symbol}")
            if self.running and f"{token_symbol}_bybit" in self.ws_connections:
                threading.Timer(5.0, lambda: self._start_bybit_websocket_background(token_symbol)).start()
        
        def on_open(ws):
            logger.info(f"Bybit WebSocket connected for {token_symbol}")
            symbol_name = f"{token_symbol}USDT"
            subscribe_msg = {
                "op": "subscribe",
                "args": [
                    f"tickers.{symbol_name}",
                    f"publicTrade.{symbol_name}"
                ]
            }
            ws.send(json.dumps(subscribe_msg))
            logger.info(f"Subscribed to {symbol_name} ticker and trades on Bybit")
        
        def run_websocket():
            ws = websocket.WebSocketApp(
                "wss://stream.bybit.com/v5/public/linear",
                on_message=on_message,
                on_error=on_error,
                on_close=on_close,
                on_open=on_open
            )
            self.ws_connections[f"{token_symbol}_bybit"] = ws
            ws.run_forever()
        
        # Запускаем WebSocket в отдельном потоке
        thread = threading.Thread(target=run_websocket, daemon=True)
        thread.start()
        self.ws_threads[f"{token_symbol}_bybit"] = thread
    
    def _start_okx_websocket_background(self, token_symbol):
        """Запуск WebSocket соединения с OKX Futures для фонового мониторинга"""
        def on_message(ws, message):
            try:
                data = json.loads(message)
                
                # Обработка сообщений от OKX Futures
                if 'arg' in data and 'data' in data:
                    arg = data['arg']
                    
                    # Обработка ticker сообщений
                    if arg.get('channel') == 'tickers':
                        if 'data' in data and len(data['data']) > 0:
                            ticker_data = data['data'][0]
                            if 'last' in ticker_data:
                                price = float(ticker_data['last'])
                                if price > 0:
                                    # Обновляем все токены с данным именем
                                    old_price = self.price_data[token_symbol].get('okx')
                                    self.price_data[token_symbol]['okx'] = price
                                    self.price_data[token_symbol]['okx_time'] = time.time()
                                    
                                    if old_price != price:
                                        dex_price = self.price_data[token_symbol].get('dex')
                                        mexc_price = self.price_data[token_symbol].get('mexc')
                                        binance_price = self.price_data[token_symbol].get('binance')
                                        bybit_price = self.price_data[token_symbol].get('bybit')
                                        # Проверяем все пары спредов
                                        if dex_price:
                                            self.check_spread_immediately(token_symbol, price, dex_price, 'okx', 'dex')
                                        if mexc_price:
                                            self.check_spread_immediately(token_symbol, mexc_price, price, 'mexc', 'okx')
                                        if binance_price:
                                            self.check_spread_immediately(token_symbol, binance_price, price, 'binance', 'okx')
                                        if bybit_price:
                                            self.check_spread_immediately(token_symbol, bybit_price, price, 'bybit', 'okx')
                                    logger.info(f"OKX Futures ticker price for {token_symbol}: {price}")
                                    
                                    # Обновляем историю
                                    self.update_history(token_symbol, okx_price=price)
                                    
                                    # Отправляем сигнал для обновления таблицы
                                    # Отправляем сигнал для обновления таблицы (ОТКЛЮЧЕНО для оптимизации)
                                    # try:
                                    #     self.gui_queue.put_nowait({
                                    #         'type': 'price_update',
                                    #         'token_name': token_symbol
                                    #     })
                                    # except queue.Full:
                                    #     logger.debug("GUI queue is full, skipping price update")
                    
                    # Обработка trade сообщений
                    elif arg.get('channel') == 'trades':
                        if 'data' in data and len(data['data']) > 0:
                            trade_data = data['data'][0]
                            if 'px' in trade_data:
                                price = float(trade_data['px'])
                                if price > 0:
                                    # Обновляем все токены с данным именем
                                    old_price = self.price_data[token_symbol].get('okx')
                                    self.price_data[token_symbol]['okx'] = price
                                    self.price_data[token_symbol]['okx_time'] = time.time()
                                    
                                    if old_price != price:
                                        dex_price = self.price_data[token_symbol].get('dex')
                                        mexc_price = self.price_data[token_symbol].get('mexc')
                                        binance_price = self.price_data[token_symbol].get('binance')
                                        bybit_price = self.price_data[token_symbol].get('bybit')
                                        # Проверяем все пары спредов
                                        if dex_price:
                                            self.check_spread_immediately(token_symbol, price, dex_price, 'okx', 'dex')
                                        if mexc_price:
                                            self.check_spread_immediately(token_symbol, mexc_price, price, 'mexc', 'okx')
                                        if binance_price:
                                            self.check_spread_immediately(token_symbol, binance_price, price, 'binance', 'okx')
                                        if bybit_price:
                                            self.check_spread_immediately(token_symbol, bybit_price, price, 'bybit', 'okx')
                                    logger.debug(f"OKX Futures trade price for {token_symbol}: {price} (change: {price - old_price if old_price else 0})")
                                    
                                    # Обновляем историю
                                    self.update_history(token_symbol, okx_price=price)
                                    
                                    # Отправляем сигнал для обновления таблицы
                                    # Отправляем сигнал для обновления таблицы (ОТКЛЮЧЕНО для оптимизации)
                                    # try:
                                    #     self.gui_queue.put_nowait({
                                    #         'type': 'price_update',
                                    #         'token_name': token_symbol
                                    #     })
                                    # except queue.Full:
                                    #     logger.debug("GUI queue is full, skipping price update")
                                    
            except Exception as e:
                logger.error(f"OKX Futures message error for {token_symbol}: {e}")
        
        def on_error(ws, error):
            logger.error(f"OKX Futures WebSocket error for {token_symbol}: {error}")
            # Если токен не найден, не переподключаемся
            if "Invalid symbol" in str(error) or "Symbol not found" in str(error):
                logger.warning(f"Token {token_symbol} not found on OKX Futures, stopping reconnection attempts")
                return
        
        def on_close(ws, close_status_code, close_msg):
            logger.debug(f"OKX Futures WebSocket connection closed for {token_symbol}")
            if self.running and f"{token_symbol}_okx" in self.ws_connections:
                threading.Timer(5.0, lambda: self._start_okx_websocket_background(token_symbol)).start()
        
        def on_open(ws):
            logger.info(f"OKX Futures WebSocket connected for {token_symbol}")
            symbol_name = f"{token_symbol}-USDT-SWAP"
            subscribe_msg = {
                "op": "subscribe",
                "args": [
                    {"channel": "tickers", "instId": symbol_name},
                    {"channel": "trades", "instId": symbol_name}
                ]
            }
            ws.send(json.dumps(subscribe_msg))
            logger.info(f"Subscribed to {symbol_name} ticker and trades on OKX Futures")
        
        def run_websocket():
            ws = websocket.WebSocketApp(
                "wss://ws.okx.com:8443/ws/v5/public",
                on_message=on_message,
                on_error=on_error,
                on_close=on_close,
                on_open=on_open
            )
            self.ws_connections[f"{token_symbol}_okx"] = ws
            ws.run_forever()
        
        # Запускаем WebSocket в отдельном потоке
        thread = threading.Thread(target=run_websocket, daemon=True)
        thread.start()
        self.ws_threads[f"{token_symbol}_okx"] = thread
    
    def _start_bitget_websocket_background(self, token_symbol):
        """Запуск WebSocket соединения с Bitget FUTURES для фонового мониторинга"""
        def on_message(ws, message):
            try:
                data = json.loads(message)
                
                # Обработка сообщений от Bitget FUTURES
                if 'data' in data and isinstance(data['data'], list) and len(data['data']) > 0:
                    ticker_data = data['data'][0]
                    # Для фьючерсов используется поле 'lastPr'
                    if 'lastPr' in ticker_data:
                        price = float(ticker_data['lastPr'])
                        if price > 0:
                            # Обновляем все токены с данным именем
                            old_price = self.price_data[token_symbol].get('bitget')
                            self.price_data[token_symbol]['bitget'] = price
                            self.price_data[token_symbol]['bitget_time'] = time.time()
                            
                            if old_price != price:
                                dex_price = self.price_data[token_symbol].get('dex')
                                mexc_price = self.price_data[token_symbol].get('mexc')
                                binance_price = self.price_data[token_symbol].get('binance')
                                bybit_price = self.price_data[token_symbol].get('bybit')
                                okx_price = self.price_data[token_symbol].get('okx')
                                # Проверяем все пары спредов
                                if dex_price:
                                    self.check_spread_immediately(token_symbol, price, dex_price, 'bitget', 'dex')
                                if mexc_price:
                                    self.check_spread_immediately(token_symbol, mexc_price, price, 'mexc', 'bitget')
                                if binance_price:
                                    self.check_spread_immediately(token_symbol, binance_price, price, 'binance', 'bitget')
                                if bybit_price:
                                    self.check_spread_immediately(token_symbol, bybit_price, price, 'bybit', 'bitget')
                                if okx_price:
                                    self.check_spread_immediately(token_symbol, okx_price, price, 'okx', 'bitget')
                            logger.info(f"Bitget Spot ticker price for {token_symbol}: {price}")
                            
                            # Обновляем историю
                            self.update_history(token_symbol, bitget_price=price)
                            
                            # Отправляем сигнал для обновления таблицы
                            # Пересылаем в GUI очередь (ОТКЛЮЧЕНО для оптимизации - pull model)
                            # try:
                            #     self.gui_queue.put_nowait({
                            #         'type': 'price_update',
                            #         'token_name': token_symbol
                            #     })
                            # except queue.Full:
                            #     logger.debug("GUI queue is full, skipping price update")
                                
            except Exception as e:
                logger.error(f"Error processing Bitget WebSocket message: {e}")
        
        def on_error(ws, error):
            logger.error(f"Bitget WebSocket error: {error}")
        
        def on_close(ws, close_status_code, close_msg):
            logger.info(f"Bitget WebSocket closed for {token_symbol}")
        
        def on_open(ws):
            logger.info(f"Bitget FUTURES WebSocket connected for {token_symbol}")
            # Отправляем подписку на фьючерсный тикер
            subscribe_msg = {
                "op": "subscribe",
                "args": [{"instType": "USDT-FUTURES", "channel": "ticker", "instId": f"{token_symbol}USDT"}]
            }
            ws.send(json.dumps(subscribe_msg))
        
        def run_websocket():
            # URL для Bitget FUTURES WebSocket
            ws_url = "wss://ws.bitget.com/v2/ws/public"
            
            ws = websocket.WebSocketApp(
                ws_url,
                on_message=on_message,
                on_error=on_error,
                on_close=on_close,
                on_open=on_open
            )
            self.ws_connections[f"{token_symbol}_bitget"] = ws
            ws.run_forever()
        
        # Запускаем WebSocket в отдельном потоке
        thread = threading.Thread(target=run_websocket, daemon=True)
        thread.start()
        self.ws_threads[f"{token_symbol}_bitget"] = thread
    
    def get_batch_prices(self):
        """Получает цены всех токенов пакетно с бирж"""
        try:
            # Получаем все цены с каждой биржи одним запросом
            binance_all_prices = self.get_binance_all_prices()
            mexc_all_prices, mexc_fair_prices = self.get_mexc_all_prices()
            bybit_all_prices = self.get_bybit_all_prices()
            okx_all_prices = self.get_okx_all_prices()
            bitget_all_prices = self.get_bitget_all_prices()
            
            current_time = time.time()
            
            # Обновляем ВСЕ токены сразу
            for token in self.tokens_data[:self.max_monitored_tokens]:
                token_name = token['name']
                
                # Инициализируем структуру данных если нужно
                if token_name not in self.price_data:
                    self.price_data[token_name] = {
                        'mexc': None,
                        'mexc_fair': None,
                        'binance': None,
                        'bybit': None,
                        'okx': None,
                        'bitget': None,
                        'dex': None,
                        'mexc_time': 0,
                        'mexc_fair_time': 0,
                        'binance_time': 0,
                        'bybit_time': 0,
                        'okx_time': 0,
                        'bitget_time': 0,
                        'dex_time': 0
                    }
                
                # Обновляем цены из общих списков
                if token_name in binance_all_prices:
                    self.price_data[token_name]['binance'] = binance_all_prices[token_name]
                    self.price_data[token_name]['binance_time'] = current_time
                if token_name in mexc_all_prices:
                    self.price_data[token_name]['mexc'] = mexc_all_prices[token_name]
                    self.price_data[token_name]['mexc_time'] = current_time
                if token_name in mexc_fair_prices:
                    self.price_data[token_name]['mexc_fair'] = mexc_fair_prices[token_name]
                    self.price_data[token_name]['mexc_fair_time'] = current_time
                if token_name in bybit_all_prices:
                    self.price_data[token_name]['bybit'] = bybit_all_prices[token_name]
                    self.price_data[token_name]['bybit_time'] = current_time
                if token_name in okx_all_prices:
                    self.price_data[token_name]['okx'] = okx_all_prices[token_name]
                    self.price_data[token_name]['okx_time'] = current_time
                if token_name in bitget_all_prices:
                    self.price_data[token_name]['bitget'] = bitget_all_prices[token_name]
                    self.price_data[token_name]['bitget_time'] = current_time
                
                # DEX цены и спреды проверяем отдельно, чтобы не замедлять основной процесс
            
            # Отправляем сигнал для обновления ВСЕЙ таблицы сразу
            try:
                self.gui_queue.put_nowait({
                    'type': 'batch_update',
                    'message': 'All prices updated'
                })
            except queue.Full:
                logger.debug("GUI queue is full, skipping batch update")
            
            # Запускаем отдельный поток для DEX цен и спредов
            threading.Thread(target=self.process_dex_and_spreads, daemon=True).start()
                
        except Exception as e:
            logger.error(f"Ошибка пакетного получения цен: {e}")
    
    def process_dex_and_spreads(self):
        """Обрабатывает DEX цены и спреды в отдельном потоке"""
        try:
            current_time = time.time()
            
            # Обрабатываем только первые 100 токенов для DEX (чтобы не перегружать)
            tokens_to_process = self.tokens_data[:min(100, self.max_monitored_tokens)]
            
            for token in tokens_to_process:
                token_name = token['name']
                
                # Получаем DEX цену
                dex_price = self.get_dex_price_sync(token_name)
                if dex_price is not None:
                    # Инициализируем структуру данных для токена если её нет
                    if token_name not in self.price_data:
                        self.price_data[token_name] = {
                            'mexc': None, 'binance': None, 'bybit': None,
                            'okx': None, 'bitget': None, 'dex': None,
                            'last_update': time.time()
                        }
                    
                    old_dex_price = self.price_data[token_name].get('dex')
                    self.price_data[token_name]['dex'] = dex_price
                    self.price_data[token_name]['dex_time'] = current_time
                    
                    # Обновляем историю DEX цены
                    self.update_history(token_name, dex_price=dex_price)
                    
                    # Отправляем обновление в GUI только если цена изменилась
                    if old_dex_price != dex_price:
                        try:
                            self.gui_queue.put_nowait({
                                'type': 'price_update',
                                'token_name': token_name,
                                'exchange': 'dex',
                                'price': dex_price
                            })
                        except queue.Full:
                            pass
                
                # Проверяем спреды
                self.check_all_spreads(token_name)
                
        except Exception as e:
            logger.error(f"Ошибка обработки DEX цен и спредов: {e}")
    
    def get_binance_all_prices(self):
        """Получает ВСЕ цены с Binance одним запросом"""
        try:
            url = "https://fapi.binance.com/fapi/v1/ticker/price"
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                prices = {}
                for item in data:
                    symbol = item['symbol']
                    # Используем маппинг для получения имени токена
                    token_name = self.binance_symbol_to_token.get(symbol)
                    if token_name:
                        prices[token_name] = float(item['price'])
                logger.info(f"Получено {len(prices)} цен с Binance")
                return prices
        except Exception as e:
            logger.error(f"Ошибка получения всех цен Binance: {e}")
        return {}
    
    def get_mexc_all_prices(self):
        """Получает ВСЕ цены с MEXC одним запросом"""
        try:
            url = "https://contract.mexc.com/api/v1/contract/ticker"
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                prices = {}
                if data.get('code') == 0:
                    fair_prices = {}
                    for item in data.get('data', []):
                        symbol = item.get('symbol', '')
                        # Конвертируем MEXC формат (TOKEN_USDT) в стандартный (TOKENUSDT)
                        normalized_symbol = symbol.replace('_USDT', 'USDT')
                        # Используем маппинг для получения имени токена
                        token_name = self.mexc_symbol_to_token.get(normalized_symbol)
                        if token_name:
                            prices[token_name] = float(item.get('lastPrice', 0))
                            if 'fairPrice' in item:
                                fair_prices[token_name] = float(item.get('fairPrice', 0))
                logger.info(f"Получено {len(prices)} цен с MEXC")
                return prices, fair_prices
        except Exception as e:
            logger.error(f"Ошибка получения всех цен MEXC: {e}")
        return {}, {}
    
    def get_bybit_all_prices(self):
        """Получает ВСЕ цены с Bybit одним запросом"""
        try:
            url = "https://api.bybit.com/v5/market/tickers?category=linear"
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                prices = {}
                if data.get('retCode') == 0:
                    for item in data.get('result', {}).get('list', []):
                        symbol = item.get('symbol', '')
                        # Используем маппинг для получения имени токена
                        token_name = self.bybit_symbol_to_token.get(symbol)
                        if token_name:
                            prices[token_name] = float(item.get('lastPrice', 0))
                logger.info(f"Получено {len(prices)} цен с Bybit")
                return prices
        except Exception as e:
            logger.error(f"Ошибка получения всех цен Bybit: {e}")
        return {}
    
    def get_okx_all_prices(self):
        """Получает ВСЕ цены с OKX одним запросом"""
        try:
            url = "https://www.okx.com/api/v5/market/tickers?instType=SWAP"
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                prices = {}
                if data.get('code') == '0':
                    for item in data.get('data', []):
                        inst_id = item.get('instId', '')
                        # Используем маппинг для получения имени токена
                        token_name = self.okx_symbol_to_token.get(inst_id)
                        if token_name:
                            prices[token_name] = float(item.get('last', 0))
                logger.info(f"Получено {len(prices)} цен с OKX")
                return prices
        except Exception as e:
            logger.error(f"Ошибка получения всех цен OKX: {e}")
        return {}
    
    def get_bitget_all_prices(self):
        """Получает ВСЕ цены с Bitget одним запросом"""
        try:
            url = "https://api.bitget.com/api/v2/mix/market/tickers?productType=USDT-FUTURES"
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                prices = {}
                if data.get('code') == '00000':
                    for item in data.get('data', []):
                        symbol = item.get('symbol', '')
                        # Используем маппинг для получения имени токена
                        token_name = self.bitget_symbol_to_token.get(symbol)
                        if token_name:
                            prices[token_name] = float(item.get('lastPr', 0))
                logger.info(f"Получено {len(prices)} цен с Bitget")
                return prices
        except Exception as e:
            logger.error(f"Ошибка получения всех цен Bitget: {e}")
        return {}
    
    def validate_dex_price(self, token_name, dex_price):
        """Проверяет разумность DEX цены по сравнению с CEX ценами"""
        if dex_price is None or dex_price <= 0:
            return False
        
        # Базовая проверка диапазона
        if dex_price > 1000000 or dex_price < 0.0000001:
            logger.warning(f"[DEX Validation] {token_name}: цена {dex_price} вне разумного диапазона")
            return False
        
        # Если есть CEX цены, проверяем отклонение
        price_data = self.price_data.get(token_name, {})
        cex_prices = [
            price_data.get('mexc'),
            price_data.get('binance'),
            price_data.get('bybit'),
            price_data.get('okx'),
            price_data.get('bitget')
        ]
        
        # Фильтруем None и получаем валидные CEX цены
        valid_cex_prices = [p for p in cex_prices if p is not None and p > 0]
        
        if valid_cex_prices:
            # Берем медианную CEX цену для сравнения
            median_cex = sorted(valid_cex_prices)[len(valid_cex_prices) // 2]
            
            # Проверяем отклонение (не более чем в 50 раз)
            ratio = dex_price / median_cex if median_cex > 0 else float('inf')
            
            if ratio > 50 or ratio < 0.02:  # DEX цена отличается более чем в 50 раз
                logger.warning(
                    f"[DEX Validation] {token_name}: подозрительная DEX цена {dex_price:.8f} "
                    f"(медианная CEX: {median_cex:.8f}, отношение: {ratio:.2f}x)"
                )
                return False
        
        return True
    
    def get_dex_price_sync(self, token_name):
        """Синхронное получение DEX цены"""
        try:
            # Находим токен в tokens_data
            token_info = None
            for token in self.tokens_data:
                if token['name'] == token_name:
                    token_info = token
                    break
            
            if not token_info:
                return None
            
            token_address = token_info.get('address')
            if not token_address:
                return None
            
            dex_price = self.get_dex_price(token_address)
            
            # Валидируем полученную цену
            if dex_price is not None and not self.validate_dex_price(token_name, dex_price):
                logger.info(f"[DEX] Отклонена подозрительная цена для {token_name}: {dex_price}")
                return None
            
            return dex_price
        except Exception as e:
            logger.error(f"Ошибка получения DEX цены для {token_name}: {e}")
            return None
    
    def check_all_spreads(self, token_name):
        """Проверяет все спреды для токена"""
        try:
            # Пропускаем токены из черного списка
            if self.is_blacklisted(token_name):
                return
            
            # Получаем цены из price_data
            price_data = self.price_data.get(token_name, {})
            mexc_price = price_data.get('mexc')
            binance_price = price_data.get('binance')
            bybit_price = price_data.get('bybit')
            okx_price = price_data.get('okx')
            bitget_price = price_data.get('bitget')
            dex_price = price_data.get('dex')
            
            # Проверяем все возможные спреды
            prices = {
                'mexc': mexc_price,
                'binance': binance_price,
                'bybit': bybit_price,
                'okx': okx_price,
                'bitget': bitget_price,
                'dex': dex_price
            }
            
            # Проверяем все пары
            for exchange1, price1 in prices.items():
                if price1 is None or not self.exchange_visibility.get(exchange1, True):
                    continue
                    
                for exchange2, price2 in prices.items():
                    if exchange1 == exchange2 or price2 is None or not self.exchange_visibility.get(exchange2, True):
                        continue
                    
                    if self.should_calculate_spread(exchange1, exchange2):
                        spread = abs(price1 - price2) / min(price1, price2) * 100
                        if spread > 5.0:  # Порог 5%
                            self.check_spread_immediately(token_name, price1, price2, exchange1, exchange2)
                            
        except Exception as e:
            logger.error(f"Ошибка проверки спредов для {token_name}: {e}")

    def get_dex_price(self, token_address, chain_hint=None):
        """Получение цены с OKX Web3"""
        try:
            # Определяем блокчейн
            chain = None
            if chain_hint:
                ch = chain_hint.strip().lower()
                mapping = {
                    'ethereum': 'ethereum', 'eth': 'ethereum', 'erc20': 'ethereum',
                    'bsc': 'bsc', 'bep20': 'bsc', 'binance-smart-chain': 'bsc',
                    'sol': 'solana', 'solana': 'solana',
                    'base': 'base',
                    'arbitrum': 'arbitrum', 'arbitrum_one': 'arbitrum', 'arbitrum one': 'arbitrum',
                    'polygon': 'polygon', 'matic': 'polygon',
                    'ton': 'ton', 'toncoin': 'ton', 'the-open-network': 'ton'
                }
                chain = mapping.get(ch)
            if chain is None:
                if len(token_address) == 44:
                    chain = 'solana'
                elif token_address.startswith('0x'):
                    chain = 'bsc'
                elif token_address.startswith('EQ'):
                    chain = 'ton'
                else:
                    chain = 'bsc'
            
            okx_url = f"https://web3.okx.com/ru/token/{chain}/{token_address}"
            headers = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
                'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
                'Accept-Language': 'ru-RU,ru;q=0.8,en-US;q=0.5,en;q=0.3',
                'Accept-Encoding': 'gzip, deflate, br',
                'Connection': 'keep-alive',
                'Upgrade-Insecure-Requests': '1'
            }
            
            logger.debug(f"Fetching DEX price from: {okx_url}")
            # ОПТИМИЗАЦИЯ: Используем HTTP session для переиспользования соединений
            response = self.http_session.get(okx_url, timeout=10)
            logger.debug(f"Response status: {response.status_code}")
            if response.status_code == 200 and response.text:
                soup = BeautifulSoup(response.content, 'html.parser')
                
                # ПРИОРИТЕТ 1: Ищем в title страницы (там всегда правильная цена)
                if soup.title:
                    title_text = soup.title.string
                    # Формат: "TOKEN $0,012913 (Name) | ..."
                    match = re.search(r'\$([0-9,.]+)', title_text)
                    if match:
                        price_str = match.group(1)
                        try:
                            # Правильно парсим число с учетом формата
                            # Если есть и запятая, и точка -> американский формат (1,234.56)
                            if ',' in price_str and '.' in price_str:
                                # Удаляем запятые (разделители тысяч), оставляем точку
                                price_str = price_str.replace(',', '')
                            # Если только запятая -> европейский формат (0,123)
                            elif ',' in price_str:
                                # Заменяем запятую на точку
                                price_str = price_str.replace(',', '.')
                            # Если только точка или ничего -> уже правильный формат
                            
                            price = float(price_str)
                            if price > 0:
                                logger.debug(f"OKX Price ({chain.upper()}) from title: {price}")
                                return price
                        except ValueError:
                            pass
                
                # FALLBACK: Ищем цены с $ в тексте страницы
                page_text = response.text
                dollar_prices = re.findall(r'\$([0-9,.]+)', page_text)
                if dollar_prices:
                    # Берем первую цену с $ (обычно основная цена)
                    try:
                        price_str = dollar_prices[0]
                        # Правильно парсим число с учетом формата
                        # Если есть и запятая, и точка -> американский формат (1,234.56)
                        if ',' in price_str and '.' in price_str:
                            # Удаляем запятые (разделители тысяч), оставляем точку
                            price_str = price_str.replace(',', '')
                        # Если только запятая -> европейский формат (0,123)
                        elif ',' in price_str:
                            # Заменяем запятую на точку
                            price_str = price_str.replace(',', '.')
                        # Если только точка или ничего -> уже правильный формат
                        
                        price = float(price_str)
                        if price > 0 and price < 1000000:
                            logger.debug(f"OKX Price ({chain.upper()}) from $ pattern: {price}")
                            return price
                    except ValueError:
                        pass
                
                # Ищем в JSON данных (приоритет)
                scripts = soup.find_all('script', type='application/json')
                for script in scripts:
                    try:
                        data = json.loads(script.string)
                        if isinstance(data, dict):
                            # Ищем цену в JSON структуре
                            def find_price_in_json(obj, path=""):
                                if isinstance(obj, dict):
                                    for k, v in obj.items():
                                        # Ищем поле с ценой
                                        if 'price' in k.lower() and isinstance(v, (int, float)):
                                            if v > 0 and v < 1000000:  # Простая проверка
                                                logger.debug(f"OKX Price ({chain.upper()}) from JSON {path}.{k}: {v}")
                                                return v
                                        elif isinstance(v, dict):
                                            result = find_price_in_json(v, f"{path}.{k}" if path else k)
                                            if result:
                                                return result
                                return None
                            
                            json_price = find_price_in_json(data)
                            if json_price:
                                return json_price
                    except (json.JSONDecodeError, TypeError):
                        continue
                
                # Последний fallback - ищем цену с контекстом (price:, "price", и т.д.)
                # НЕ используем общий поиск чисел, т.к. может захватить случайные данные
                price_context_patterns = [
                    r'"price"[:\s]+([0-9,.]+)',  # "price": 123.45 или "price" 123.45
                    r'price[:\s]+\$?([0-9,.]+)',  # price: $123.45
                    r'currentPrice[:\s]+([0-9,.]+)',  # currentPrice: 123.45
                ]
                
                for pattern in price_context_patterns:
                    matches = re.findall(pattern, page_text, re.IGNORECASE)
                    if matches:
                        try:
                            price_str = matches[0]
                            # Правильно парсим число с учетом формата
                            if ',' in price_str and '.' in price_str:
                                price_str = price_str.replace(',', '')
                            elif ',' in price_str:
                                price_str = price_str.replace(',', '.')
                            
                            price = float(price_str)
                            if 0.0000001 < price < 1000000:  # Разумный диапазон для крипто цен
                                logger.debug(f"OKX Price ({chain.upper()}) from context pattern: {price}")
                                return price
                        except ValueError:
                            continue
            return None
        except Exception as e:
            logger.error(f"OKX price fetch error for {token_address}: {e}")
            return None
    
    def check_spread(self, token_name, cex_price, dex_price):
        """Проверка спреда между CEX и DEX ценами"""
        if cex_price is None or dex_price is None or cex_price <= 0 or dex_price <= 0:
            return None
        
        spread = ((dex_price - cex_price) / cex_price) * 100
        return spread
    
    def should_calculate_spread(self, exchange1, exchange2):
        """Проверяет, должны ли две биржи участвовать в расчете спреда"""
        return (self.exchange_visibility.get(exchange1, True) and 
                self.exchange_visibility.get(exchange2, True))
    
    def _get_exchange_display_name(self, exchange):
        """Преобразует внутреннее название биржи в читаемое"""
        exchange_names = {
            'mexc': 'MEXC',
            'binance': 'Binance',
            'bybit': 'Bybit',
            'okx': 'OKX',
            'bitget': 'Bitget',
            'dex': 'DEX',
            'cex': 'CEX'
        }
        return exchange_names.get(exchange, exchange.upper())
    
    def check_spread_immediately(self, token_name, cex_price, dex_price, exchange1='cex', exchange2='dex'):
        """Немедленная проверка спреда при изменении цены"""
        # Базовая проверка наличия цен
        if not cex_price or not dex_price:
            return
        
        # Проверяем, должны ли эти биржи участвовать в расчете спреда
        if not self.should_calculate_spread(exchange1, exchange2):
            return
        
        # Проверка типов данных
        try:
            cex_price = float(cex_price)
            dex_price = float(dex_price)
        except (TypeError, ValueError):
            logger.warning(f"Некорректный тип цен для {token_name}: {exchange1}={cex_price}, {exchange2}={dex_price}")
            return
        
        # Проверяем разумность цен (должны быть положительными и в разумном диапазоне)
        if cex_price <= 0 or dex_price <= 0:
            logger.warning(f"Отрицательные или нулевые цены для {token_name}: {exchange1}={cex_price}, {exchange2}={dex_price}")
            return
        
        # Проверка на слишком большие цены (вероятно ошибка парсинга)
        if cex_price > 1000000 or dex_price > 1000000:
            logger.warning(f"Подозрительно высокие цены для {token_name}: {exchange1}={cex_price}, {exchange2}={dex_price}")
            return
        
        # Проверка на слишком маленькие цены (могут быть артефактами)
        if cex_price < 0.0000001 or dex_price < 0.0000001:
            logger.warning(f"Подозрительно низкие цены для {token_name}: {exchange1}={cex_price}, {exchange2}={dex_price}")
            return
        
        # ДОПОЛНИТЕЛЬНАЯ ПРОВЕРКА: Фильтруем нереальные разницы в ценах
        # Если одна цена в 100+ раз больше другой, это скорее всего ошибка парсинга
        price_ratio = max(cex_price, dex_price) / min(cex_price, dex_price)
        if price_ratio > 100:
            logger.warning(f"Подозрительное соотношение цен для {token_name}: {exchange1}={cex_price}, {exchange2}={dex_price} (ratio={price_ratio:.1f}x)")
            return
        
        # Вычисляем спред
        spread = ((dex_price - cex_price) / cex_price) * 100
        abs_spread = abs(spread)
        
        # Дополнительная проверка на разумность спреда
        if abs_spread > 10000:  # Максимум 10000% спред
            logger.warning(f"Нереальный спред для {token_name}: {abs_spread:.2f}% ({exchange1}={cex_price}, {exchange2}={dex_price})")
            return
        
        # Проверка: если спред слишком большой (больше 50%), дополнительно проверяем корректность
        if abs_spread > 50:
            # Проверяем, что обе цены были обновлены недавно (не старые данные)
            current_time = time.time()
            price_info = self.price_data.get(token_name, {})
            
            # Получаем время последнего обновления каждой биржи
            last_update_time = price_info.get('last_update', 0)
            
            # Если данные старше 60 секунд, не показываем алерт
            if current_time - last_update_time > 60:
                logger.info(f"Skipping alert for {token_name} - price data is stale (age: {current_time - last_update_time:.0f}s)")
                return
        
        # Проверяем на алерт (спред больше порога) - для всех бирж
        if abs_spread >= self.spread_threshold:
            # Отправляем алерт немедленно для всех бирж
            try:
                # Проверяем, не находится ли токен в черном списке
                if self.is_blacklisted(token_name):
                    logger.debug(f"Token {token_name} is blacklisted, skipping alert")
                    return
                
                if not self.disable_alerts:
                    # Округляем спред до диапазона 0.5% для предотвращения спама при малых изменениях
                    # Например: 9.1%, 9.3%, 9.7% все будут округлены до 9.0%
                    spread_range = int(abs_spread / 0.5) * 0.5
                    alert_key = f"{token_name}_{exchange1}_{exchange2}_{spread_range}"
                    
                    # Проверяем, не был ли уже отправлен такой алерт
                    if alert_key not in self.sent_alerts:
                        # Преобразуем внутренние названия в читаемые
                        exchange1_name = self._get_exchange_display_name(exchange1)
                        exchange2_name = self._get_exchange_display_name(exchange2)
                        
                        message = {
                            'type': 'high_spread',
                            'token': token_name,
                            'spread': spread,
                            'price1': cex_price,
                            'price2': dex_price,
                            'exchange1': exchange1_name,
                            'exchange2': exchange2_name,
                            'timestamp': time.time()
                        }
                        self.gui_queue.put(message)
                        self.sent_alerts.add(alert_key)
                        
                        # Автоматически удаляем алерт через 5 минут, чтобы можно было показать снова
                        def remove_alert():
                            if alert_key in self.sent_alerts:
                                self.sent_alerts.discard(alert_key)
                                logger.info(f"Alert expired for {token_name} ({exchange1_name} vs {exchange2_name})")
                        
                        threading.Timer(300, remove_alert).start()
                        
                        logger.info(f"Immediate high spread alert ({exchange1_name} vs {exchange2_name}): {token_name} - {spread:.2f}%")
            except Exception as e:
                logger.error(f"Error in immediate spread check: {e}")
    
    def monitor_loop(self):
        """Цикл мониторинга - ТОЧНО КАК В СТАРОЙ ВЕРСИИ (последовательная обработка)"""
        logger.info("Started monitoring loop (sequential, like old version)")
        print("[MONITOR] Started monitoring loop - sequential processing (OLD VERSION STYLE)")
        
        tokens_to_monitor = self.tokens_data[:self.max_monitored_tokens]
        self.monitored_tokens = set([token['name'] for token in tokens_to_monitor])
        
        logger.info(f"Monitoring DEX prices for {len(tokens_to_monitor)} tokens")
        print(f"[MONITOR] Processing {len(tokens_to_monitor)} tokens sequentially")
        
        # ТОЧНО КАК В СТАРОЙ ВЕРСИИ - последовательная обработка
        while self.running:
            try:
                current_time = time.time()
                
                for token in tokens_to_monitor:
                    if not self.running:
                        break
                    
                    token_name = token['name']
                    
                    # Пропускаем токены из черного списка
                    if self.is_blacklisted(token_name):
                        continue
                    
                    token_address = token['address']
                    chain_hint = token.get('chain')
                    
                    # Получаем DEX цену (CEX уже получается через WebSocket)
                    dex_price = self.get_dex_price(token_address, chain_hint)
                    
                    if dex_price is not None:
                        old_dex_price = self.price_data[token_name].get('dex') if token_name in self.price_data else None
                        
                        # Инициализируем если нужно
                        if token_name not in self.price_data:
                            self.price_data[token_name] = {
                                'mexc': None, 'binance': None, 'bybit': None,
                                'okx': None, 'bitget': None, 'dex': None
                            }
                        
                        self.price_data[token_name]['dex'] = dex_price
                        self.price_data[token_name]['dex_time'] = current_time
                        
                        # Немедленно проверяем спред при изменении DEX цены
                        if old_dex_price != dex_price:
                            # Обновляем историю
                            self.update_history(token_name, dex_price=dex_price)
                            
                            # Отправляем сигнал для обновления таблицы
                            try:
                                self.gui_queue.put_nowait({
                                    'type': 'price_update',
                                    'token_name': token_name,
                                    'exchange': 'dex',
                                    'price': dex_price
                                })
                            except queue.Full:
                                logger.debug("GUI queue is full, skipping price update")
                        
                        # Проверяем спред
                        self.check_all_spreads(token_name)
                
                # БЕЗ SLEEP - работаем в реальном времени как в старой версии
                # Сразу начинаем новый цикл
                
            except Exception as e:
                logger.error(f"Error in monitor loop: {e}")
                time.sleep(5)  # Пауза при ошибке
        
        logger.info("Background monitoring stopped")
    
    def start_monitoring(self):
        """Запуск оптимизированного мониторинга"""
        if self.running:
            logger.warning("Monitoring is already running")
            return
        
        self.load_tokens()
        if not self.tokens_data:
            logger.warning("No tokens to monitor")
            return
        
        self.running = True
        
        # ОПТИМИЗАЦИЯ: Создаем единые подключения для всех бирж
        self._create_optimized_connections()
        
        # DEX WebSocket менеджер ОТКЛЮЧЕН (используем только OKX парсинг из title)
        # self.dex_manager.start()
        
        # Запускаем мониторинг DEX цен
        self.monitor_thread = threading.Thread(target=self.monitor_loop, daemon=True)
        self.monitor_thread.start()
        
        logger.info(f"Started OPTIMIZED monitoring for {len(self.tokens_data)} tokens with {len(self.exchange_configs)} exchange connections")
    
    def stop_monitoring(self):
        """Остановка оптимизированного мониторинга"""
        if not self.running:
            return
        
        logger.info("Stopping OPTIMIZED background monitoring...")
        self.running = False
        
        # DEX WebSocket менеджер УДАЛЕН
        # self.dex_manager.stop()
        
        # ОПТИМИЗАЦИЯ: Закрываем единые подключения по биржам
        for exchange, ws in list(self.exchange_connections.items()):
            try:
                if ws:
                    ws.close()
                    logger.info(f"Closed WebSocket for {exchange.upper()}")
            except Exception as e:
                logger.error(f"Error closing WebSocket for {exchange}: {e}")
        
        # Очищаем соединения
        self.exchange_connections.clear()
        self.exchange_threads.clear()
        self.subscribed_symbols.clear()
        
        # Очищаем данные о ценах и истории (чтобы старые цены не показывались для новых токенов)
        self.price_data.clear()
        self.history_data.clear()
        logger.info("Cleared price data and history")
        
        # Останавливаем основной поток мониторинга
        if self.monitor_thread and self.monitor_thread.is_alive():
            self.monitor_thread.join(timeout=3)
            if self.monitor_thread.is_alive():
                logger.warning("Monitor thread did not stop gracefully")
        
        logger.info("Background monitoring stopped")
    
    def update_settings(self, spread_threshold=None, monitor_interval=None, auto_open_charts=None, disable_alerts=None, max_tokens=None, enable_alert_sound=None):
        """Обновление настроек мониторинга"""
        if spread_threshold is not None:
            self.spread_threshold = spread_threshold
        if monitor_interval is not None:
            self.monitor_interval = monitor_interval
        if auto_open_charts is not None:
            self.auto_open_charts = auto_open_charts
        if max_tokens is not None:
            self.max_monitored_tokens = max_tokens
            logger.info(f"Max monitored tokens updated to {max_tokens}")
        if disable_alerts is not None:
            self.disable_alerts = disable_alerts
        if enable_alert_sound is not None:
            self.enable_alert_sound = enable_alert_sound
        logger.info(f"Monitor settings updated: threshold={self.spread_threshold}%, interval={self.monitor_interval}s, auto_open={self.auto_open_charts}, disable_alerts={self.disable_alerts}")
    
    def add_to_blacklist(self, token_name):
        """Добавить токен в черный список"""
        self.blacklisted_tokens.add(token_name)
        self.save_blacklist()  # Сохраняем изменения
        logger.info(f"Token {token_name} added to blacklist")
    
    def remove_from_blacklist(self, token_name):
        """Удалить токен из черного списка"""
        self.blacklisted_tokens.discard(token_name)
        self.save_blacklist()  # Сохраняем изменения
        logger.info(f"Token {token_name} removed from blacklist")
    
    def is_blacklisted(self, token_name):
        """Проверить, находится ли токен в черном списке"""
        return token_name in self.blacklisted_tokens
    
    def get_blacklisted_tokens(self):
        """Получить список токенов в черном списке"""
        return list(self.blacklisted_tokens)
    
    def load_blacklist(self):
        """Загрузка черного списка из файла"""
        try:
            if os.path.exists(self.blacklist_file):
                with open(self.blacklist_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    self.blacklisted_tokens = set(data.get('blacklisted_tokens', []))
                    logger.info(f"Loaded blacklist with {len(self.blacklisted_tokens)} tokens")
            else:
                self.blacklisted_tokens = set()
                logger.info("No blacklist file found, starting with empty blacklist")
        except Exception as e:
            logger.error(f"Error loading blacklist: {e}")
            self.blacklisted_tokens = set()
    
    def save_blacklist(self):
        """Сохранение черного списка в файл"""
        try:
            data = {
                'blacklisted_tokens': list(self.blacklisted_tokens),
                'last_updated': time.time()
            }
            with open(self.blacklist_file, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            logger.info(f"Blacklist saved with {len(self.blacklisted_tokens)} tokens")
        except Exception as e:
            logger.error(f"Error saving blacklist: {e}")
    
    # ОПТИМИЗИРОВАННЫЕ МЕТОДЫ: Единое подключение на биржу
    def _create_optimized_connections(self):
        """Создает единые подключения для всех бирж"""
        tokens_to_monitor = self.tokens_data[:self.max_monitored_tokens]
        
        # Создание подключений
        
        # Создаем подключения для ВСЕХ бирж ОДНОВРЕМЕННО
        for exchange in self.exchange_configs.keys():
            if self.exchange_visibility.get(exchange, True):
                # Форматируем символы в зависимости от биржи
                symbols = []
                
                if exchange == 'mexc':
                    # Используем явное поле mexc или fallback на name
                    symbols = [f"{token.get('mexc', token['name'])}_USDT" for token in tokens_to_monitor if token.get('mexc', token['name'])]
                elif exchange == 'binance':
                    # Используем явное поле binance или fallback на name
                    symbols = [f"{token.get('binance', token['name'])}USDT" for token in tokens_to_monitor if token.get('binance', token['name'])]
                elif exchange == 'bybit':
                    # Используем явное поле bybit или fallback на name
                    symbols = [f"{token.get('bybit', token['name'])}USDT" for token in tokens_to_monitor if token.get('bybit', token['name'])]
                elif exchange == 'okx':
                    # OKX использует формат BTC-USDT-SWAP
                    symbols = [f"{token.get('okx', token['name'])}-USDT-SWAP" for token in tokens_to_monitor if token.get('okx', token['name'])]
                elif exchange == 'bitget':
                    # Bitget также использует формат с дефисами
                    symbols = [f"{token.get('bitget', token['name'])}USDT" for token in tokens_to_monitor if token.get('bitget', token['name'])]
                elif exchange == 'mexc_spot':
                    # MEXC Spot использует формат без подчеркивания
                    symbols = [f"{token.get('mexc', token['name'])}USDT" for token in tokens_to_monitor if token.get('mexc', token['name'])]
                
                # Разбиваем на батчи если токенов больше чем max_symbols_per_connection
                max_per_conn = self.exchange_configs[exchange]['max_symbols_per_connection']
                
                if len(symbols) <= max_per_conn:
                    # Запуск биржи
                    self._create_single_exchange_connection(exchange, symbols, batch_id=0)
                else:
                    # Создаем несколько подключений
                    num_batches = (len(symbols) + max_per_conn - 1) // max_per_conn
                    # Запуск биржи с несколькими подключениями
                    
                    for batch_id in range(num_batches):
                        start_idx = batch_id * max_per_conn
                        end_idx = min(start_idx + max_per_conn, len(symbols))
                        batch_symbols = symbols[start_idx:end_idx]
                        
                        # Создание подключения
                        self._create_single_exchange_connection(exchange, batch_symbols, batch_id=batch_id)
    
    def _create_dynamic_connection(self, exchange):
        """Создает подключение для биржи в runtime когда она включается пользователем"""
        tokens_to_monitor = self.tokens_data[:self.max_monitored_tokens]
        
        # Форматируем символы в зависимости от биржи
        symbols = []
        
        if exchange == 'mexc':
            symbols = [f"{token.get('mexc', token['name'])}_USDT" for token in tokens_to_monitor if token.get('mexc', token['name'])]
        elif exchange == 'binance':
            symbols = [f"{token.get('binance', token['name'])}USDT" for token in tokens_to_monitor if token.get('binance', token['name'])]
        elif exchange == 'bybit':
            symbols = [f"{token.get('bybit', token['name'])}USDT" for token in tokens_to_monitor if token.get('bybit', token['name'])]
        elif exchange == 'okx':
            symbols = [f"{token.get('okx', token['name'])}-USDT-SWAP" for token in tokens_to_monitor if token.get('okx', token['name'])]
        elif exchange == 'bitget':
            symbols = [f"{token.get('bitget', token['name'])}USDT" for token in tokens_to_monitor if token.get('bitget', token['name'])]
        elif exchange == 'mexc_spot':
            symbols = [f"{token.get('mexc', token['name'])}USDT" for token in tokens_to_monitor if token.get('mexc', token['name'])]
        
        # Разбиваем на батчи если нужно
        max_per_conn = self.exchange_configs[exchange]['max_symbols_per_connection']
        
        if len(symbols) <= max_per_conn:
            self._create_single_exchange_connection(exchange, symbols, batch_id=0)
        else:
            num_batches = (len(symbols) + max_per_conn - 1) // max_per_conn
            for batch_id in range(num_batches):
                start_idx = batch_id * max_per_conn
                end_idx = min(start_idx + max_per_conn, len(symbols))
                batch_symbols = symbols[start_idx:end_idx]
                self._create_single_exchange_connection(exchange, batch_symbols, batch_id=batch_id)
        
        logger.info(f"Dynamic connection created for {exchange} with {len(symbols)} symbols")
    
    def _create_single_exchange_connection(self, exchange, symbols, batch_id=0):
        """Создает единое подключение для биржи со всеми символами"""
        config = self.exchange_configs[exchange]
        connection_key = f"{exchange}_{batch_id}"  # Уникальный ключ для каждого подключения
        
        def on_message(ws, message):
            self._handle_exchange_message(exchange, message)
        
        def on_error(ws, error):
            logger.error(f"{exchange.upper()} #{batch_id} WebSocket error: {error}")
        
        def on_close(ws, close_status_code, close_msg):
            # WebSocket connection closed (normal)
            pass
            if self.running:
                # Переподключаемся СРАЗУ без задержки
                self._create_single_exchange_connection(exchange, symbols, batch_id)
        
        def on_open(ws):
            # WebSocket подключен
            logger.info(f"{exchange.upper()} #{batch_id} WebSocket opened, subscribing to {len(symbols)} symbols...")
            self._subscribe_to_all_symbols(exchange, symbols, batch_id)
        
        def run_websocket():
            try:
                ws = websocket.WebSocketApp(
                    config['ws_url'],
                    on_message=on_message,
                    on_error=on_error,
                    on_close=on_close,
                    on_open=on_open
                )
                self.exchange_connections[connection_key] = ws
                logger.info(f"Starting WebSocket for {exchange.upper()} #{batch_id}...")
                ws.run_forever(ping_interval=30, ping_timeout=10)
            except Exception as e:
                logger.error(f"WebSocket error for {exchange.upper()} #{batch_id}: {e}")
        
        thread = threading.Thread(target=run_websocket, daemon=True)
        thread.start()
        self.exchange_threads[connection_key] = thread
    
    def _subscribe_to_all_symbols(self, exchange, symbols, batch_id=0):
        """Подписывается на все символы для биржи"""
        connection_key = f"{exchange}_{batch_id}"
        ws = self.exchange_connections.get(connection_key)
        if not ws:
            return
        
        # Все символы уже отфильтрованы в _create_optimized_connections
        symbols_to_subscribe = symbols
        
        if exchange == 'binance':
            subscribe_msg = {
                "method": "SUBSCRIBE",
                "params": [f"{symbol.lower()}@ticker" for symbol in symbols_to_subscribe],
                "id": 1
            }
            ws.send(json.dumps(subscribe_msg))
            
        elif exchange == 'mexc':
            # MEXC futures использует формат с param (не params!)
            for symbol in symbols_to_subscribe:
                subscribe_msg = {
                    "method": "sub.ticker",
                    "param": {
                        "symbol": symbol
                    }
                }
                ws.send(json.dumps(subscribe_msg))
                logger.debug(f"MEXC subscription sent for {symbol}")
            
        elif exchange == 'bybit':
            # Bybit v5 использует publicTrade для фьючерсов (linear perpetual)
            # ВАЖНО: Подписываемся ПО ОДНОМУ символу за раз!
            # Если подписаться сразу на много и хотя бы один не существует - Bybit разрывает соединение!
            # При подписке по одному - Bybit просто возвращает success:false и продолжает работать
            
            # Подписка на Bybit (без вывода в консоль)
            
            # Инициализируем счетчик успешных подписок для этого батча
            if not hasattr(self, 'bybit_subscription_stats'):
                self.bybit_subscription_stats = {'sent': 0, 'success': 0, 'failed': 0}
            
            for symbol in symbols_to_subscribe:
                try:
                    subscribe_msg = {
                        "op": "subscribe",
                        "args": [f"publicTrade.{symbol}"]
                    }
                    ws.send(json.dumps(subscribe_msg))
                    self.bybit_subscription_stats['sent'] += 1
                    time.sleep(0.005)  # Небольшая задержка (5мс) между подписками
                except Exception as e:
                    logger.error(f"Bybit send error for {symbol}: {e}")
            
            # Запросы отправлены
            
        elif exchange == 'okx':
            # OKX использует channel "tickers" (не "ticker"!)
            subscribe_msg = {
                "op": "subscribe",
                "args": [{"channel": "tickers", "instId": symbol} for symbol in symbols_to_subscribe]
            }
            ws.send(json.dumps(subscribe_msg))
            logger.debug(f"OKX subscription: {subscribe_msg}")
            
        elif exchange == 'bitget':
            # Bitget futures использует "ticker" channel и "instType": "USDT-FUTURES"
            subscribe_msg = {
                "op": "subscribe",
                "args": [{"instType": "USDT-FUTURES", "channel": "ticker", "instId": symbol} for symbol in symbols_to_subscribe]
            }
            ws.send(json.dumps(subscribe_msg))
            logger.debug(f"Bitget subscription: {subscribe_msg}")
            
        elif exchange == 'mexc_spot':
            # MEXC Spot использует SUBSCRIPTION и Protobuf
            # Формат: spot@public.aggre.deals.v3.api.pb@100ms@SYMBOL
            subscribe_msg = {
                "method": "SUBSCRIPTION",
                "params": [f"spot@public.aggre.deals.v3.api.pb@100ms@{symbol}" for symbol in symbols_to_subscribe]
            }
            ws.send(json.dumps(subscribe_msg))
            logger.info(f"MEXC Spot (Protobuf) subscription sent for {len(symbols_to_subscribe)} symbols")
            print(f"[DEBUG] MEXC Spot subscribed to {len(symbols_to_subscribe)} symbols")
            logger.debug(f"MEXC Spot subscription details: {subscribe_msg}")
        
        # Добавляем символы к уже подписанным (может быть несколько батчей)
        if exchange not in self.subscribed_symbols:
            self.subscribed_symbols[exchange] = set()
        self.subscribed_symbols[exchange].update(symbols_to_subscribe)
        
        # Подписка завершена
    
    def _handle_exchange_message(self, exchange, message):
        """Обрабатывает входящие сообщения от биржи"""
        try:
            # Для MEXC Spot данные могут быть байтами
            if exchange == 'mexc_spot' and isinstance(message, bytes):
                # Пропускаем JSON загрузку для байтов
                data = message
            else:
                data = json.loads(message)
            
            # Обрабатываем сообщения без debug-вывода (слишком много данных)
            if exchange == 'binance':
                self._handle_binance_message(data)
            elif exchange == 'mexc':
                self._handle_mexc_message(data)
            elif exchange == 'bybit':
                self._handle_bybit_message(data)
            elif exchange == 'okx':
                self._handle_okx_message(data)
            elif exchange == 'bitget':
                self._handle_bitget_message(data)
            elif exchange == 'mexc_spot':
                # Для MEXC Spot сообщение может быть бинарным (Protobuf)
                if isinstance(message, bytes):
                    # Декодируем и обрабатываем
                    try:
                        wrapper = decode_mexc_wrapper(message)
                        if wrapper and wrapper.get('data'):
                            self._handle_mexc_spot_message(wrapper)
                    except Exception as e:
                        logger.error(f"Error decoding MEXC Spot PB message: {e}")
                        print(f"[DEBUG] MEXC Spot Decode Error: {e}")
                else:
                    # Это JSON (например, ответ на подписку)
                    # print(f"[DEBUG] MEXC Spot JSON: {message}")
                    data = json.loads(message)
                    self._handle_mexc_spot_message(data)
                
        except Exception as e:
            logger.error(f"Error handling message from {exchange}: {e}")
            logger.error(f"Message that caused error: {message[:200]}")
    
    def _handle_binance_message(self, data):
        """Обрабатывает сообщения от Binance"""
        try:
            # Binance Futures использует ПРЯМОЙ формат (не stream!)
            if 'e' in data and data['e'] == '24hrTicker':
                symbol = data.get('s', '').upper()
                price = float(data.get('c', 0))
                
                if price > 0 and symbol:
                    # Цена получена
                    self._update_token_price(symbol, 'binance', price)
            elif 'result' in data:
                # Ответ на подписку
                logger.info(f"Binance subscription response: {data.get('result')}")
        except Exception as e:
            logger.error(f"Binance error: {e}")
    
    def _handle_mexc_message(self, data):
        """Обрабатывает сообщения от MEXC"""
        try:
            if isinstance(data, dict):
                channel = data.get("channel", "")
                
                if channel == "push.ticker" and "data" in data:
                    ticker_data = data["data"]
                    symbol = ticker_data.get("symbol", "").replace("_USDT", "USDT")
                    
                    # MEXC использует "lastPrice"
                    price = 0
                    if "lastPrice" in ticker_data:
                        price = float(ticker_data["lastPrice"])
                    elif "last" in ticker_data:
                        price = float(ticker_data["last"])
                    
                    if price > 0 and symbol:
                        # Цена получена
                        self._update_token_price(symbol, 'mexc', price)
                elif channel == "rs.error":
                    # MEXC contract not exists (normal)
                    pass
        except Exception as e:
            logger.error(f"MEXC error: {e}")
    
    def _handle_bybit_message(self, data):
        """Обрабатывает сообщения от Bybit publicTrade"""
        try:
            if 'topic' in data and 'data' in data:
                topic = data['topic']
                trade_data = data['data']
                
                # Обрабатываем publicTrade (реальные сделки)
                if 'publicTrade' in topic:
                    # trade_data всегда список сделок
                    if isinstance(trade_data, list) and len(trade_data) > 0:
                        # Берем последнюю сделку из списка
                        last_trade = trade_data[-1]
                        
                        # Извлекаем данные сделки
                        # p = price, v = volume, S = side (Buy/Sell), T = timestamp
                        price = float(last_trade.get('p', 0))
                        symbol = last_trade.get('s', '')  # Symbol в publicTrade
                        
                        if price > 0 and symbol:
                            # Цена получена
                            self._update_token_price(symbol, 'bybit', price)
                    
            elif 'success' in data:
                if data.get('success'):
                    # Успешная подписка
                    if hasattr(self, 'bybit_subscription_stats'):
                        self.bybit_subscription_stats['success'] += 1
                        
                        # Прогресс подписки
                else:
                    # Ошибка подписки (токен не существует на Bybit)
                    if hasattr(self, 'bybit_subscription_stats'):
                        self.bybit_subscription_stats['failed'] += 1
                    
                    error_msg = data.get('ret_msg', '')
                    # Извлекаем символ из сообщения об ошибке
                    if 'topic:publicTrade.' in error_msg:
                        failed_symbol = error_msg.split('topic:publicTrade.')[-1]
                        logger.debug(f"[WARNING] Bybit: токен {failed_symbol} не найден (это нормально)")
                    else:
                        logger.warning(f"[WARNING] Bybit subscription error: {error_msg}")
                    # НЕ разрываем соединение, просто игнорируем - это ключевое отличие от массовой подписки!
                    
            elif 'op' in data and data.get('op') == 'pong':
                # Pong response - ignore
                pass
        except Exception as e:
            # Bybit parsing error (normal)
            pass
    
    def _handle_okx_message(self, data):
        """Обрабатывает сообщения от OKX"""
        try:
            if 'data' in data:
                ticker_data = data['data'][0] if isinstance(data['data'], list) else data['data']
                symbol = ticker_data.get('instId', '')
                
                # OKX возвращает BTC-USDT-SWAP, передаем как есть для маппинга
                # ИСПРАВЛЕНО: не преобразуем символ, используем оригинальный instId
                
                price = float(ticker_data.get('last', 0))
                
                if price > 0 and symbol:
                    # Цена получена
                    self._update_token_price(symbol, 'okx', price)
        except Exception as e:
            # OKX error (normal)
            pass
    
    def _handle_bitget_message(self, data):
        """Обрабатывает сообщения от Bitget"""
        try:
            if 'data' in data:
                ticker_list = data['data']
                
                # Bitget может отправлять данные как массив или объект
                if isinstance(ticker_list, list):
                    for ticker_data in ticker_list:
                        symbol = ticker_data.get('instId', '')
                        price = float(ticker_data.get('last', 0)) or float(ticker_data.get('lastPr', 0))
                        
                        if price > 0 and symbol:
                            # Цена получена
                            self._update_token_price(symbol, 'bitget', price)
                else:
                    # Одиночный объект
                    symbol = ticker_list.get('instId', '')
                    price = float(ticker_list.get('last', 0))
                    
                    if price > 0 and symbol:
                        # Цена получена
                        self._update_token_price(symbol, 'bitget', price)
            elif 'event' in data and data.get('event') == 'subscribe':
                # Подписка завершена
                pass
        except Exception as e:
            # Bitget error (normal)
            pass
            
    def _handle_mexc_spot_message(self, data):
        """Обрабатывает сообщения от MEXC Spot (Protobuf decoded или JSON)"""
        try:
            # 1. Проверяем, является ли это decoded wrapper (от Protobuf)
            # data будет словарем, если мы его уже декодировали в _handle_exchange_message
            if isinstance(data, dict) and 'channel' in data and 'data' in data:
                # Это данные сделок из Protobuf (wrapper)
                wrapper = data
                symbol_raw = wrapper.get('symbol')
                
                deals_data = wrapper.get('data')
                if not deals_data or not isinstance(deals_data, dict):
                    return

                deals = deals_data.get('deals')
                if not deals:
                    return
                    
                # Берем последнюю сделку
                last_deal = deals[-1]
                price = last_deal.get('price')
                
                if symbol_raw and price:
                    # Находим токен по raw символу (например BTCUSDT)
                    token_name = self.mexc_spot_symbol_to_token.get(symbol_raw)
                    if token_name:
                        self._update_token_price(token_name, 'mexc_spot', float(price))
                        # print(f"[DEBUG] MEXC Spot UPDATE: {token_name} -> {price}")
                    else:
                        pass
                        # print(f"[DEBUG] MEXC Spot unknown token: {symbol_raw}")
            
            # 2. Обработка JSON ответов (например, ошибки подписки или PONG)
            elif isinstance(data, dict):
                if 'code' in data and data.get('code') != 0:
                    msg = data.get('msg', 'Unknown error')
                    if "Not Subscribed successfully" in msg:
                        logger.error(f"MEXC Spot subscription error: {msg}")
                    elif "Blocked" in msg:
                        logger.critical(f"MEXC Spot BLOCKED: {msg}")
                # Игнорируем успешные подписки и PONG
            
        except Exception as e:
            logger.error(f"Error handling MEXC Spot message: {e}")

    
    def _update_token_price(self, symbol, exchange, price):
        """Обновляет цену токена"""
        # Используем маппинг для получения имени токена в зависимости от биржи
        token_name = None
        
        if exchange == 'binance':
            token_name = self.binance_symbol_to_token.get(symbol)
        elif exchange == 'mexc':
            token_name = self.mexc_symbol_to_token.get(symbol)
        elif exchange == 'bybit':
            token_name = self.bybit_symbol_to_token.get(symbol)
        elif exchange == 'okx':
            token_name = self.okx_symbol_to_token.get(symbol)
        elif exchange == 'bitget':
            token_name = self.bitget_symbol_to_token.get(symbol)
        elif exchange == 'mexc_spot':
            token_name = self.mexc_spot_symbol_to_token.get(symbol)
        
        # Если токен не найден в маппинге, пропускаем
        if not token_name:
            return
        
        # Пропускаем токены из черного списка
        if self.is_blacklisted(token_name):
            return
        
        if token_name not in self.price_data:
            self.price_data[token_name] = {
                'mexc': None, 'binance': None, 'bybit': None,
                'okx': None, 'bitget': None, 'mexc_spot': None, 'dex': None,
                'last_update': time.time()
            }
        
        old_price = self.price_data[token_name].get(exchange)
        self.price_data[token_name][exchange] = price
        self.price_data[token_name]['last_update'] = time.time()
        
        # Правильно передаем параметр с суффиксом _price
        history_kwargs = {f"{exchange}_price": price}
        self.update_history(token_name, **history_kwargs)
        
        if old_price != price:
            self._check_spreads_for_token(token_name)
        
        try:
            self.gui_queue.put_nowait({
                'type': 'price_update',
                'token_name': token_name,
                'exchange': exchange,
                'price': price
            })
        except queue.Full:
            pass
    
    def _check_spreads_for_token(self, token_name):
        """Проверяет спреды для токена"""
        # Пропускаем токены из черного списка
        if self.is_blacklisted(token_name):
            return
        
        if token_name not in self.price_data:
            return
        
        prices = self.price_data[token_name]
        available_prices = {ex: price for ex, price in prices.items() 
                          if price is not None and ex != 'last_update'}
        
        exchanges = list(available_prices.keys())
        for i in range(len(exchanges)):
            for j in range(i + 1, len(exchanges)):
                ex1, ex2 = exchanges[i], exchanges[j]
                price1, price2 = available_prices[ex1], available_prices[ex2]
                
                if price1 and price2:
                    spread = ((price2 - price1) / price1) * 100
                    abs_spread = abs(spread)
                    
                    if abs_spread >= self.spread_threshold:
                        self.check_spread_immediately(token_name, price1, price2, ex1, ex2)
    
    def get_connection_stats(self):
        """Получает статистику подключений"""
        # Считаем активные WebSocket подключения (может быть несколько на биржу)
        active_connections = len([ws for ws in self.exchange_connections.values() if hasattr(ws, 'sock') and ws.sock])
        total_symbols = sum(len(symbols) for symbols in self.subscribed_symbols.values())
        
        # Считаем уникальные биржи
        unique_exchanges = set()
        for key in self.exchange_connections.keys():
            exchange_name = key.split('_')[0]  # Извлекаем имя биржи из 'binance_0', 'bybit_1' и т.д.
            unique_exchanges.add(exchange_name)
        
        return {
            'active_connections': active_connections,
            'total_exchanges': len(unique_exchanges),
            'total_connections': len(self.exchange_connections),  # Общее количество подключений
            'total_symbols': total_symbols,
            'monitored_tokens': len(self.monitored_tokens)
        }


