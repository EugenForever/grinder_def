"""
Улучшенная версия BackgroundMonitor с интеграцией DEX WebSocket
Добавляет реальное время обновления DEX данных
"""

import websocket
import json
import threading
import time
import asyncio
import aiohttp
import json
import math
from datetime import datetime
import numpy as np
import logging
import requests
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
import os
import queue
import pyperclip
from collections import deque  # ОПТИМИЗАЦИЯ: для быстрой работы с историей
from typing import Optional, Dict, List, Any
import struct


from .dex_ws_manager import DexToken, DexWebsocketManager
from utils.alert_logger import log_high_spread
from config.settings import (
    DEFAULT_EXCHANGE_VISIBILITY,
    MONITOR_SPREAD_THRESHOLD,
    MONITOR_ALERT_RESET_THRESHOLD,
    MONITOR_INTERVAL,
    MONITOR_MAX_TOKENS,
    DISABLE_ALERTS_DEFAULT,
    AUTO_OPEN_CHARTS,
    MONITOR_HISTORY_DURATION,
    PYQT_CHART_MAX_POINTS,
    TOKEN_ALERT_COOLDOWN,
    BLACKLIST_FILE,
    OPTIMIZE_HISTORY
)

# ✅ НОВОЕ: Импорт настроек режима алертов
try:
    from config.settings import (
        ALERT_MODE,
        SPREAD_CHANGE_THRESHOLD,
        SPREAD_CHANGE_WINDOW,
        SPREAD_CHANGE_COOLDOWN,
        CUSTOM_ALERTS,
        MONITOR_SIGMA_THRESHOLD,
        MONITOR_SIGMA_HISTORY_WINDOW,
        MONITOR_SIGMA_MIN_CHANGE,
        MONITOR_SIGMA_NOISE_FLOOR,
        ENABLE_ALERT_SOUND
    )
except ImportError:
    # По умолчанию старый режим
    ALERT_MODE = "absolute"
    SPREAD_CHANGE_THRESHOLD = 5.0
    SPREAD_CHANGE_WINDOW = 60
    SPREAD_CHANGE_COOLDOWN = 300
    CUSTOM_ALERTS = [{"threshold": 5.0, "window": 60, "cooldown": 300}]
    MONITOR_SIGMA_THRESHOLD = 4.0
    MONITOR_SIGMA_HISTORY_WINDOW = 300
    MONITOR_SIGMA_MIN_CHANGE = 1.0
    MONITOR_SIGMA_NOISE_FLOOR = 0.1
    ENABLE_ALERT_SOUND = True

logger = logging.getLogger(__name__)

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

def read_bool(buffer, offset):
    """Reads a boolean value."""
    val, offset = read_varint(buffer, offset)
    return bool(val), offset

def read_double(buffer, offset):
    """Reads a double (8 bytes)."""
    if offset + 8 > len(buffer):
        raise ValueError("Buffer underflow while reading double")
    val = struct.unpack('<d', buffer[offset:offset+8])[0]
    return val, offset + 8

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
                deal['p'] = val.decode('utf-8')  # Price as string
            elif field_number == 2: # v (string)
                val, offset = read_length_delimited(msg, offset)
                deal['v'] = val.decode('utf-8')  # Volume/quantity as string
            elif field_number == 3: # T (int64)
                val, offset = read_varint(msg, offset)
                deal['deal_type'] = val # 1=buy, 2=sell
            elif field_number == 4: # t (int64)
                val, offset = read_varint(msg, offset)
                deal['timestamp'] = val
            elif field_number == 5: # S (int32) - trade type
                val, offset = read_varint(msg, offset)
            else:
                # Skip unknown fields
                if wire_type == 0: # Varint
                    _, offset = read_varint(msg, offset)
                elif wire_type == 2: # Length-delimited
                    _, offset = read_length_delimited(msg, offset)
                elif wire_type == 1: # 64-bit
                    offset += 8
                elif wire_type == 5: # 32-bit
                    offset += 4
                else:
                    break # Unknown wire type
        except Exception:
            break
            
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
            elif field_number == 2: # start (int64)
                val, offset = read_varint(msg, offset)
            elif field_number == 3: # end (int64)
                val, offset = read_varint(msg, offset)
            else:
                # Skip
                if wire_type == 0: _, offset = read_varint(msg, offset)
                elif wire_type == 2: _, offset = read_length_delimited(msg, offset)
                elif wire_type == 1: offset += 8
                elif wire_type == 5: offset += 4
                else: break
        except Exception:
            break
    return result

def decode_mexc_wrapper(msg):
    """
    Decodes the top-level PushDataV3ApiWrapper.
    Looks for field 314 (PublicAggreDealsV3Api).
    """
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
            elif field_number == 2: # t (int64) - timestamp
                val, offset = read_varint(msg, offset)
                wrapper['timestamp'] = val
            elif field_number == 3: # s (string) - symbol (e.g. BTCUSDT)
                val, offset = read_length_delimited(msg, offset)
                wrapper['symbol'] = val.decode('utf-8')
            elif field_number == 314: # d (PublicAggreDealsV3Api) - payload for aggre.deals
                val, offset = read_length_delimited(msg, offset)
                # ВАЖНО: Сохраняем сырые байты, а не декодированный результат!
                wrapper['data'] = val  # val это bytes, которые будут декодированы позже
            else:
                # Skip unknown
                if wire_type == 0: _, offset = read_varint(msg, offset)
                elif wire_type == 2: _, offset = read_length_delimited(msg, offset)
                elif wire_type == 1: offset += 8
                elif wire_type == 5: offset += 4
                else: break
        except Exception as e:
            break
            
    return wrapper



class EnhancedBackgroundMonitor:
    """Улучшенный фоновый мониторинг с DEX WebSocket поддержкой"""
    
    def __init__(self, parent_gui):
        self.parent_gui = parent_gui
        self.running = False
        
        # ✅ НОВОЕ: Callback для внешних потребителей сделок (например, Веб-сервера)
        self.trade_callback = None
        
        self.monitor_thread = None
        self.tokens_data = []
        self.price_data = {}  # {token_name: {'mexc': price, 'binance': price, ..., 'bingx_spot': price, 'dex': price, 'last_update': timestamp}}
        self.history_data = {}  # {token_name: {'times': [], 'mexc_prices': [], 'binance_prices': [], 'gate_prices': [], 'bingx_spot_prices': [], 'dex_prices': []}}
        self.spread_threshold = MONITOR_SPREAD_THRESHOLD  # Порог спреда в процентах (из config/settings.py)
        self.alert_reset_threshold = MONITOR_ALERT_RESET_THRESHOLD  # Порог сброса состояния алерта (из config/settings.settings.py)
        self.monitor_interval = MONITOR_INTERVAL  # Интервал проверки в секундах (из config/settings.py)
        self.auto_open_charts = AUTO_OPEN_CHARTS  # Автоматически открывать графики (из config/settings.py)
        self.disable_alerts = DISABLE_ALERTS_DEFAULT  # Отключить алерты о высоком спреде (из config/settings.py)
        self.opened_charts = set()  # Множество уже открытых графиков для избежания дублирования
        from utils.helpers import get_project_root
        if os.path.isabs(BLACKLIST_FILE):
             self.blacklist_file = BLACKLIST_FILE
        else:
             self.blacklist_file = os.path.join(get_project_root(), BLACKLIST_FILE)
        self.sent_alerts = set()  # Множество уже отправленных алертов (для обратной совместимости)
        # Состояние алертов с гистерезисом: ключ = f"{token_name}_{exchange1}_{exchange2}", значение = True/False
        # True = алерт уже отправлен, False = можно отправлять новый алерт
        self.alert_state = {}  # {f"{token_name}_{exchange1}_{exchange2}": bool}
        
        # Глобальное состояние алертов для токенов: ключ = token_name, значение = timestamp последнего алерта
        # Используется для предотвращения отправки нескольких алертов для одного токена одновременно
        self.token_alert_timestamps = {}  # {token_name: timestamp}
        self.token_alert_cooldown = TOKEN_ALERT_COOLDOWN  # Минимальный интервал между алертами для одного токена (из config/settings.py)
        self._alert_lock = threading.Lock()  # Блокировка для атомарной проверки и установки состояния
        
        # Маппинги для нового формата JSON (exchange_symbol -> token_name)
        self.binance_symbol_to_token = {}  # {'BTCUSDT': 'BTC'}
        self.mexc_symbol_to_token = {}     # {'BTC_USDT': 'BTC'}
        self.bybit_symbol_to_token = {}    # {'BTCUSDT': 'BTC'}
        self.okx_symbol_to_token = {}      # {'BTC-USDT-SWAP': 'BTC'}
        self.bitget_symbol_to_token = {}   # {'BTCUSDT': 'BTC'}
        self.gate_symbol_to_token = {}     # {'BTC_USDT': 'BTC'}
        self.bingx_symbol_to_token = {}    # {'BTC-USDT': 'BTC'}
        self.bingx_spot_symbol_to_token = {} # {'BTC-USDT': 'BTC'}
        
        # ОПТИМИЗАЦИЯ: Одно подключение на биржу вместо отдельного для каждого токена
        self.exchange_connections = {}  # {exchange: websocket}
        self.exchange_threads = {}  # {exchange: thread}
        self.subscribed_symbols = {}  # {exchange: set of symbols}
        self.mexc_spot_symbol_to_token = {} # {'BTCUSDT': 'BTC'}
        self.bitget_spot_symbol_to_token = {} # {'BTCUSDT': 'BTC'}
        self.gate_spot_symbol_to_token = {}   # {'BTC_USDT': 'BTC'}
        
        # Очередь для передачи данных в GUI поток (ограничиваем размер)
        self.gui_queue = queue.Queue(maxsize=100)
        
        # ✅ НОВОЕ: Asyncio loop для всех WebSocket соединений
        self.loop = None
        self.loop_thread = None
        self.async_tasks = {}  # {connection_key: asyncio.Task}
        self.session = None    # aiohttp.ClientSession
        self.session_connector = None
        
        # ✅ НОВОЕ: Подключения "по требованию" для графиков
        self.on_demand_connections = {}  # {exchange: websocket}
        from config.settings import CHART_ON_DEMAND_EXCHANGES
        self.chart_on_demand_exchanges = set(CHART_ON_DEMAND_EXCHANGES)
        
        # История данных для всех токенов (из config/settings.py)
        self.history_data = {}  # {token_name: {'times': [], 'mexc_prices': [], 'binance_prices': [], 'gate_prices': [], 'dex_prices': []}}
        self.history_duration = MONITOR_HISTORY_DURATION  # Длительность истории в секундах (из config/settings.py)
        
        # ОПТИМИЗАЦИЯ: Ограничение на количество мониторимых токенов
        self.max_monitored_tokens = MONITOR_MAX_TOKENS  # Максимум токенов для мониторинга (из config/settings.py)
        self.monitored_tokens = set()  # Список токенов под мониторингом
        
        self.exchange_visibility = {
            'mexc': DEFAULT_EXCHANGE_VISIBILITY.get('mexc', True),
            'mexc_fair': DEFAULT_EXCHANGE_VISIBILITY.get('mexc_fair', True),
            'binance': DEFAULT_EXCHANGE_VISIBILITY.get('binance', True),
            'binance_fair': DEFAULT_EXCHANGE_VISIBILITY.get('binance_fair', True),
            'bybit': DEFAULT_EXCHANGE_VISIBILITY.get('bybit', True),
            'bybit_fair': DEFAULT_EXCHANGE_VISIBILITY.get('bybit_fair', True),
            'okx': DEFAULT_EXCHANGE_VISIBILITY.get('okx', True),
            'okx_fair': DEFAULT_EXCHANGE_VISIBILITY.get('okx_fair', True),
            'bitget': DEFAULT_EXCHANGE_VISIBILITY.get('bitget', True),
            'bitget_fair': DEFAULT_EXCHANGE_VISIBILITY.get('bitget_fair', True),
            'gate': DEFAULT_EXCHANGE_VISIBILITY.get('gate', True),
            'gate_fair': DEFAULT_EXCHANGE_VISIBILITY.get('gate_fair', True),
            'gate_spot': DEFAULT_EXCHANGE_VISIBILITY.get('gate_spot', True),
            'mexc_spot': DEFAULT_EXCHANGE_VISIBILITY.get('mexc_spot', True),
            'bitget_spot': DEFAULT_EXCHANGE_VISIBILITY.get('bitget_spot', True),
            'bingx': DEFAULT_EXCHANGE_VISIBILITY.get('bingx', True),
            'bingx_fair': DEFAULT_EXCHANGE_VISIBILITY.get('bingx_fair', True),
            'bingx_spot': DEFAULT_EXCHANGE_VISIBILITY.get('bingx_spot', True),
            'aster': DEFAULT_EXCHANGE_VISIBILITY.get('aster', False),
            'aster_fair': DEFAULT_EXCHANGE_VISIBILITY.get('aster_fair', False),
            'aster_spot': DEFAULT_EXCHANGE_VISIBILITY.get('aster_spot', False),
            'kucoin': DEFAULT_EXCHANGE_VISIBILITY.get('kucoin', False),
            'kucoin_fair': DEFAULT_EXCHANGE_VISIBILITY.get('kucoin_fair', False),
            'kucoin_spot': DEFAULT_EXCHANGE_VISIBILITY.get('kucoin_spot', False),
            'dex': DEFAULT_EXCHANGE_VISIBILITY.get('dex', True)
        }
        
        # ✅ НОВОЕ: NumPy структуры для сверхбыстрых расчетов
        self.exchange_list = [
            'mexc', 'mexc_fair', 'mexc_spot', 'binance', 'binance_fair', 
            'bybit', 'bybit_fair', 'okx', 'okx_fair', 
            'bitget', 'bitget_fair', 'bitget_spot', 'gate', 'gate_fair', 'gate_spot',
            'bingx', 'bingx_fair', 'bingx_spot',
            'aster', 'aster_fair', 'aster_spot',
            'kucoin', 'kucoin_fair', 'kucoin_spot',
            'dex'
        ]
        self.ex_to_idx = {ex: i for i, ex in enumerate(self.exchange_list)}
        self.token_to_idx = {} # Заполнится в load_tokens
        self.price_matrix = None # np.zeros((num_tokens, num_exchanges))
        
        # Конфигурация бирж для оптимизированных подключений
        self.exchange_configs = {
            'binance': {
                'ws_url': 'wss://fstream.binance.com/ws',
                'ping_message': None, # aiohttp autoping is enough
                'max_symbols_per_connection': 250 # Validated: Binance allows 1024 streams/conn. 250 is extremely safe.
            },
            'mexc': {
                'ws_url': 'wss://contract.mexc.com/edge',
                'ping_message': '{"method":"ping"}', # Explicit JSON ping required for MEXC Futures
                'max_symbols_per_connection': 190 # Validated: MEXC V2 allows 200 subs/conn. Using 190 for safety.
            },
            'mexc_spot': {
                'ws_url': 'wss://wbs-api.mexc.com/ws',
                'ping_message': 'PING',
                'max_symbols_per_connection': 190 # Validated: MEXC Spot V2 also allows 200 subs/conn.
            },
            'bybit': {
                'ws_url': 'wss://stream.bybit.com/v5/public/linear',
                'ping_message': None,
                'max_symbols_per_connection': 100 # Bybit V5 public streams are flexible, 100 is standard safe batch.
            },
            'okx': {
                'ws_url': 'wss://ws.okx.com:8443/ws/v5/public',
                'ping_message': None,
                'max_symbols_per_connection': 100 # Standard safe limit for OKX public channels.
            },
            'bitget': {
                'ws_url': 'wss://ws.bitget.com/v2/ws/public',
                'ping_message': None,
                'max_symbols_per_connection': 100 # Bitget allows many subs, 100 keeps connection count reasonable.
            },
            'bitget_spot': {
                'ws_url': 'wss://ws.bitget.com/v2/ws/public',
                'ping_message': None,
                'max_symbols_per_connection': 100
            },
            'gate': {
                'ws_url': 'wss://fx-ws.gateio.ws/v4/ws/usdt',
                'ping_message': {"channel": "futures.ping"},
                'max_symbols_per_connection': 100 # Gate has high throughput, 100 is safe.
            },
            'gate_spot': {
                'ws_url': 'wss://api.gateio.ws/ws/v4/',
                'ping_message': {"channel": "spot.ping"},
                'max_symbols_per_connection': 100 
            },
            'bingx': {
                'ws_url': 'wss://open-api-swap.bingx.com/swap-market',
                'ping_message': 'Ping',
                'max_symbols_per_connection': 60 # STRICT LIMIT: 200 topics max. 60 sym * 3 topics = 180.
            },
            'bingx_spot': {
                'ws_url': 'wss://open-api-ws.bingx.com/market',
                'ping_message': 'Ping',
                'max_symbols_per_connection': 60 
            }
        }
        
        # ✅ ОПТИМИЗАЦИЯ: Лимит соединений (инициализируется в async loop)
        self.session_connector = None
        self.session = None
        
        # DEX WebSocket manager (OKX Web3)
        self.dex_ws_manager = DexWebsocketManager(self._handle_dex_price)
        self.dex_tokens: list[DexToken] = []
        
        # ✅ НОВОЕ: Настройки режима алертов
        self.alert_mode = ALERT_MODE
        self.spread_change_threshold = SPREAD_CHANGE_THRESHOLD
        self.spread_change_window = SPREAD_CHANGE_WINDOW
        self.spread_change_cooldown = SPREAD_CHANGE_COOLDOWN
        self.custom_alerts = CUSTOM_ALERTS
        self.sigma_threshold = MONITOR_SIGMA_THRESHOLD
        self.sigma_history_window = MONITOR_SIGMA_HISTORY_WINDOW
        self.sigma_min_change = MONITOR_SIGMA_MIN_CHANGE
        self.sigma_noise_floor = MONITOR_SIGMA_NOISE_FLOOR
        self.enable_alert_sound = ENABLE_ALERT_SOUND
        
        # ✅ ОПТИМИЗАЦИЯ: Кеш статистики Sigma для снижения нагрузки
        # Формат: {(token, ex1, ex2): {'mean': float, 'std': float, 'timestamp': float}}
        self.sigma_stats_cache = {}
        self.sigma_cache_ttl = 1.0  # Обновляем статистику раз в секунду
        
        # ✅ НОВОЕ: История спредов для режима "change"
        # Формат: {token_name: {(ex1, ex2): [(timestamp, spread), ...]}}
        self.spread_history = {}
        
        # ✅ НОВОЕ: Режим пассивного мониторинга для шардинга
        self.sharding_passive_mode = False
        
        # ✅ НОВОЕ: Cooldown для режима "change"
        # Формат: {(token_name, ex1, ex2): timestamp последнего алерта}
        self.spread_change_alert_timestamps = {}
        
        # ✅ НОВОЕ: Исключенные биржи для фильтрации алертов
        # Если токен торгуется на любой из этих бирж, алерты для него не отправляются
        self.excluded_exchanges = set()  # {'binance', 'mexc', ...}
        
        # Загружаем черный список при инициализации
        self.load_blacklist()
        
        # Настройка оптимизации истории
        self.optimize_history = OPTIMIZE_HISTORY
        
        # ✅ НОВОЕ: Отслеживание неизвестных символов (для логирования без спама)
        self._unknown_symbols_logged = set()
        
        logger.info(f"Enhanced background monitor initialized with alert mode: {self.alert_mode}")
    
    def start_monitoring(self):
        """Запуск улучшенного мониторинга с DEX WebSocket"""
        if self.running:
            logger.warning("Enhanced monitoring is already running")
            return
        
        self.load_tokens()
        if not self.tokens_data:
            logger.warning("No tokens to monitor")
            return
        
        self.running = True
        
        # ✅ ОПТИМИЗАЦИЯ: Если включен шардинг, НЕ запускаем фоновые соединения
        if self.sharding_passive_mode:
            logger.info("PASSIVE MODE ENABLED: Skipping background WebSocket connections startup")
        else:
            # ОПТИМИЗАЦИЯ: Создаем единые подключения для всех бирж
            self._create_optimized_connections()
            
            # ✅ НОВОЕ: Запуск asyncio цикла в отдельном потоке
            self._start_async_loop()
            
            # DEX WebSocket manager - запускается внутри _create_optimized_connections или отдельно
            # Но если мы в активном режиме, он должен работать.
        
        self.monitor_thread = threading.Thread(target=self.enhanced_monitor_loop, daemon=True)
        self.monitor_thread.start()

        msg = "PASSIVE" if self.sharding_passive_mode else "ENHANCED"
        logger.info(f"Started {msg} monitoring for {len(self.tokens_data)} tokens")
    
        logger.info("Enhanced background monitoring stopped")

    def stop_all_connections(self):
        """
        Физически останавливает все фоновые сетевые подключения.
        Используется при переключении в режим шардинга для экономии трафика.
        """
        # Проверяем, есть ли что отключать, чтобы не спамить в логи зря
        has_active_cex = len(self.exchange_connections) > 0
        # У dex_ws_manager проверяем наличие активных стримов
        has_active_dex = hasattr(self.dex_ws_manager, '_streams') and len(self.dex_ws_manager._streams) > 0
        
        if not has_active_cex and not has_active_dex:
            return

        logger.debug("SHARDING ACTIVE: Terminating all local background connections...")
        
        # 1. Закрываем WebSockets бирж
        for exchange, ws in list(self.exchange_connections.items()):
            try:
                if ws and not ws.closed:
                    ws.close()
                    logger.debug(f"Closed local WebSocket for {exchange.upper()}")
            except Exception as e:
                logger.error(f"Error closing WebSocket for {exchange}: {e}")
        
        self.exchange_connections.clear()
        self.exchange_threads.clear()
        self.subscribed_symbols.clear()
        
        # 2. Останавливаем DEX мониторинг
        try:
            if hasattr(self, 'dex_ws_manager'):
                self.dex_ws_manager.stop()
                logger.info("DEX background monitoring stopped")
        except Exception as e:
            logger.error(f"Error stopping DEX manager: {e}")
            
        # 3. Останавливаем asyncio цикл
        self._stop_async_loop()
        logger.debug("Local background connections terminated successfully")

    def restart_all_connections(self):
        """
        Перезапускает все фоновые сетевые подключения.
        Используется при отключении шардинга для возврата в локальный режим.
        """
        if not self.running:
            logger.warning("Monitor is not running, cannot restart connections")
            return
            
        logger.debug("LOCAL MODE ACTIVE: Restarting all background connections...")
        
        # 1. Пересоздаем оптимизированные подключения
        self._create_optimized_connections()
        
        # 2. Запускаем asyncio цикл
        self._start_async_loop()
        
        # 3. Перезапускаем DEX
        # В нашей реализации DexWebsocketManager обычно запускается при инициализации asyncio цикла
        # Но если нужно явно - добавим сюда.
        logger.debug("Local background connections restarted")
    
    def enhanced_monitor_loop(self):
        """EVENT-DRIVEN мониторинг - цены обновляются только при получении данных с WebSocket"""
        logger.info("Started EVENT-DRIVEN monitoring loop (no polling)")
        
        tokens_to_monitor = self.tokens_data[:self.max_monitored_tokens]
        self.monitored_tokens = set([token['name'] for token in tokens_to_monitor])
        
        logger.info(f"Monitoring {len(tokens_to_monitor)} tokens in EVENT-DRIVEN mode")
        logger.info("[OK] All price updates are event-driven via WebSocket callbacks")
        logger.info("[OK] Spread checks happen immediately on price changes")
        logger.info("[OK] Optimized spread checking: only updated exchange pairs (3x faster)")
        logger.info("[OK] No polling - CPU usage minimized")
        
        # Просто ждём пока running = True, вся работа делается в WebSocket коллбэках
        while self.running:
            try:
                # В пассивном режиме мы не делаем тяжелых HTTP-запросов к биржам,
                # так как все спреды приходят от шардов.
                # Мы работаем только через WebSockets для открытых графиков.
                if self.sharding_passive_mode:
                    time.sleep(1.0)
                    continue

                # Спим долго - вся работа идёт через WebSocket коллбэки в _update_token_price()
                time.sleep(10)
                
            except Exception as e:
                logger.error(f"Error in monitor loop: {e}")
                time.sleep(5)
        
        logger.info("EVENT-DRIVEN monitoring stopped")
    
    def check_all_spreads_batch(self):
        """DEPRECATED: Спреды проверяются event-driven в _update_token_price()"""
        # Этот метод больше не нужен - спреды проверяются при каждом обновлении цены
        # через _check_spreads_for_token() который вызывается из _update_token_price()
        pass
    
    def get_batch_prices(self):
        """Получает цены всех токенов пакетно с бирж"""
        try:
            # Получаем все цены с каждой биржи одним запросом
            binance_all_prices = self.get_binance_all_prices()
            mexc_all_prices = self.get_mexc_all_prices()
            bybit_all_prices = self.get_bybit_all_prices()
            okx_all_prices = self.get_okx_all_prices()
            bitget_all_prices = self.get_bitget_all_prices()
            gate_all_prices = self.get_gate_all_prices()
            bingx_all_prices = self.get_bingx_all_prices()
            bingx_spot_all_prices = self.get_bingx_spot_all_prices()
            
            current_time = time.time()
            
            # Обновляем ВСЕ токены сразу
            for token in self.tokens_data[:self.max_monitored_tokens]:
                token_name = token['name']
                
                # Инициализируем структуру данных если нужно
                if token_name not in self.price_data:
                    self.price_data[token_name] = {
                        'mexc': None, 'mexc_fair': None, 'mexc_spot': None,
                        'binance': None, 'binance_fair': None,
                        'bybit': None, 'bybit_fair': None,
                        'okx': None, 'okx_fair': None,
                        'bitget': None, 'bitget_fair': None, 'bitget_spot': None,
                        'gate': None, 'gate_fair': None, 'gate_spot': None,
                        'bingx': None, 'bingx_fair': None,
                        'dex': None,
                        'mexc_time': 0, 'mexc_fair_time': 0, 'mexc_spot_time': 0,
                        'binance_time': 0, 'binance_fair_time': 0,
                        'bybit_time': 0, 'bybit_fair_time': 0,
                        'okx_time': 0, 'okx_fair_time': 0,
                        'bitget_time': 0, 'bitget_fair_time': 0, 'bitget_spot_time': 0,
                        'gate_time': 0, 'gate_fair_time': 0, 'gate_spot_time': 0,
                        'bingx_time': 0, 'bingx_fair_time': 0, 'bingx_spot_time': 0,
                        'dex_time': 0
                    }
                
                # Обновляем цены из общих списков
                if token_name in binance_all_prices:
                    self.price_data[token_name]['binance'] = binance_all_prices[token_name]
                    self.price_data[token_name]['binance_time'] = current_time
                if token_name in mexc_all_prices:
                    self.price_data[token_name]['mexc'] = mexc_all_prices[token_name]
                    self.price_data[token_name]['mexc_time'] = current_time
                if token_name in bybit_all_prices:
                    self.price_data[token_name]['bybit'] = bybit_all_prices[token_name]
                    self.price_data[token_name]['bybit_time'] = current_time
                if token_name in okx_all_prices:
                    self.price_data[token_name]['okx'] = okx_all_prices[token_name]
                    self.price_data[token_name]['okx_time'] = current_time
                if token_name in bitget_all_prices:
                    self.price_data[token_name]['bitget'] = bitget_all_prices[token_name]
                    self.price_data[token_name]['bitget_time'] = current_time
                if token_name in gate_all_prices:
                    self.price_data[token_name]['gate'] = gate_all_prices[token_name].get('last')
                    self.price_data[token_name]['gate_time'] = current_time
                    if gate_all_prices[token_name].get('mark'):
                        self.price_data[token_name]['gate_fair'] = gate_all_prices[token_name].get('mark')
                        self.price_data[token_name]['gate_fair_time'] = current_time
                if token_name in bingx_all_prices:
                    self.price_data[token_name]['bingx'] = bingx_all_prices[token_name]
                    self.price_data[token_name]['bingx_time'] = current_time
                if token_name in bingx_spot_all_prices:
                    self.price_data[token_name]['bingx_spot'] = bingx_spot_all_prices[token_name]
                    self.price_data[token_name]['bingx_spot_time'] = current_time
                
                # DEX цены обновляются через WebSocket менеджер
                # Нет необходимости в отдельном опросе
            
            # Отправляем сигнал для обновления ВСЕЙ таблицы сразу
            try:
                self.gui_queue.put_nowait({
                    'type': 'batch_update',
                    'message': 'All prices updated'
                })
            except queue.Full:
                logger.debug("GUI queue is full, skipping batch update")
                
        except Exception as e:
            logger.error(f"Ошибка пакетного получения цен: {e}")
    
    def get_dex_price(self, token_name):
        """Получение DEX цены через OKX парсинг"""
        # DEX WebSocket УДАЛЕН - используем OKX парсинг
        return None  # Метод не используется
    
    def get_connection_stats(self):
        """Получает статистику подключений включая DEX WebSocket"""
        # Считаем активные WebSocket подключения (может быть несколько на биржу)
        active_connections = len([ws for ws in self.exchange_connections.values() if not ws.closed])
        total_symbols = sum(len(symbols) for symbols in self.subscribed_symbols.values())
        
        # Считаем уникальные биржи
        unique_exchanges = set()
        for key in self.exchange_connections.keys():
            exchange_name = key.split('_')[0]  # Извлекаем имя биржи из 'binance_0', 'bybit_1' и т.д.
            unique_exchanges.add(exchange_name)
        
        # DEX WebSocket УДАЛЕН
        # dex_status = self.dex_websocket_manager.get_connection_status()
        dex_connections = 0  # DEX WebSocket удален
        dex_status = 'disabled'  # DEX WebSocket удален
        
        return {
            'active_connections': active_connections,
            'total_exchanges': len(unique_exchanges),
            'total_connections': len(self.exchange_connections),
            'total_symbols': total_symbols,
            'monitored_tokens': len(self.monitored_tokens),
            'dex_connections': dex_connections,
            'dex_status': dex_status
        }
    
    # Остальные методы остаются такими же, как в оригинальном BackgroundMonitor
    # (get_binance_all_prices, get_mexc_all_prices, etc.)
    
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
                    for item in data.get('data', []):
                        symbol = item.get('symbol', '').replace('_USDT', 'USDT')
                        # Используем маппинг для получения имени токена
                        token_name = self.mexc_symbol_to_token.get(symbol)
                        if token_name:
                            prices[token_name] = float(item.get('lastPrice', 0))
                logger.info(f"Получено {len(prices)} цен с MEXC")
                return prices
        except Exception as e:
            logger.error(f"Ошибка получения всех цен MEXC: {e}")
        return {}
    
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
    
    def get_gate_all_prices(self):
        """Получает ВСЕ цены с Gate.io одним запросом"""
        try:
            url = "https://api.gateio.ws/api/v4/futures/usdt/tickers"
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                prices = {}
                if isinstance(data, list):
                    for item in data:
                        contract = item.get('contract', '')
                        token_name = self.gate_symbol_to_token.get(contract)
                        last_price = item.get('last') or item.get('last_price')
                        mark_price = item.get('mark_price')
                        if token_name:
                            prices[token_name] = {
                                'last': float(last_price) if last_price else None,
                                'mark': float(mark_price) if mark_price else None
                            }
                logger.info(f"Получено {len(prices)} цен с Gate.io")
                return prices
        except Exception as e:
            logger.error(f"Ошибка получения всех цен Gate.io: {e}")
        return {}

    def get_bingx_all_prices(self):
        """Получает ВСЕ цены с BingX одним запросом"""
        try:
            url = "https://open-api.bingx.com/openApi/swap/v2/quote/ticker"
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                prices = {}
                if data.get('code') == 0:
                    for item in data.get('data', []):
                        symbol = item.get('symbol', '')
                        # Используем маппинг для получения имени токена
                        token_name = self.bingx_symbol_to_token.get(symbol)
                        if token_name:
                            prices[token_name] = float(item.get('lastPrice', 0))
                logger.info(f"Получено {len(prices)} цен с BingX")
                return prices
        except Exception as e:
            logger.error(f"Ошибка получения всех цен BingX: {e}")
            return {}

    def get_bingx_spot_all_prices(self):
        """Получает ВСЕ цены с BingX Spot одним запросом"""
        try:
            url = "https://open-api.bingx.com/openApi/spot/v1/market/ticker"
            response = requests.get(url, timeout=10)
            data = response.json()
            
            prices = {}
            if data.get('code') == 0:
                for item in data.get('data', []):
                    # BingX Spot tickers: symbol is "BTC-USDT"
                    symbol = item.get('symbol', '')
                    price = float(item.get('lastPrice', 0))
                    
                    if symbol and price > 0:
                        token_name = self.bingx_spot_symbol_to_token.get(symbol)
                        if token_name:
                            prices[token_name] = price
            
                logger.info(f"Получено {len(prices)} цен с BingX Spot")
                return prices
            else:
                logger.error(f"Ошибка получения цен BingX Spot: {data}")
                return {}
        except Exception as e:
            logger.error(f"Ошибка получения всех цен BingX Spot: {e}")
            return {}
        return {}
    
    # Остальные методы из оригинального BackgroundMonitor...
    # (load_tokens, update_history, check_spread, etc.)
    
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
                    
                    # ✅ НОВОЕ: Инициализация NumPy матрицы
                    self.token_to_idx = {t['name']: i for i, t in enumerate(self.tokens_data)}
                    self.price_matrix = np.full((len(self.tokens_data), len(self.exchange_list)), np.nan)
                    
                    # Создаем маппинги для нового формата JSON
                    self._build_exchange_mappings()
                    self._build_dex_token_list()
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
        self.gate_symbol_to_token.clear()
        self.bingx_symbol_to_token.clear()
        self.mexc_spot_symbol_to_token.clear()
        self.bitget_spot_symbol_to_token.clear()
        self.gate_spot_symbol_to_token.clear()
        
        logger.info(f"Building exchange mappings for {len(self.tokens_data)} tokens...")
        
        for token in self.tokens_data:
            token_name = token.get('name')
            if not token_name:
                continue
                
            # Binance
            if 'binance' in token and token['binance']:
                binance_symbol = token['binance']
                self.binance_symbol_to_token[f"{binance_symbol}USDT"] = token_name
            else:
                self.binance_symbol_to_token[f"{token_name}USDT"] = token_name
                
            # MEXC (преобразуем _USDT в USDT, так как WebSocket преобразует перед маппингом)
            if 'mexc' in token and token['mexc']:
                mexc_symbol = token['mexc']
                self.mexc_symbol_to_token[f"{mexc_symbol}USDT"] = token_name

            
            # MEXC Spot (Normalizing to remove underscores to match Protobuf data)
            mexc_spot_raw = token.get('mexc_spot')
            if mexc_spot_raw:
                # Если уже содержит _USDT или USDT, чистим
                mexc_spot_clean = str(mexc_spot_raw).replace('_USDT', '').replace('USDT', '')
                # Сохраняем как 'BTCUSDT' (без подчеркивания, как приходит в protobuf decoder с нормализацией)
                self.mexc_spot_symbol_to_token[f"{mexc_spot_clean}USDT"] = token_name

                
            # Bybit
            if 'bybit' in token and token['bybit']:
                bybit_symbol = token['bybit']
                self.bybit_symbol_to_token[f"{bybit_symbol}USDT"] = token_name

                
            # OKX
            if 'okx' in token and token['okx']:
                okx_symbol = token['okx']
                self.okx_symbol_to_token[f"{okx_symbol}-USDT-SWAP"] = token_name

                
            # Bitget
            if 'bitget' in token and token['bitget']:
                bitget_symbol = token['bitget']
                self.bitget_symbol_to_token[f"{bitget_symbol}USDT"] = token_name

                
            # Bitget Spot
            if 'bitget_spot' in token and token['bitget_spot']:
                bitget_spot_symbol = token['bitget_spot']
                self.bitget_spot_symbol_to_token[f"{bitget_spot_symbol}USDT"] = token_name

                
            # Gate.io
            if 'gate' in token and token['gate']:
                gate_symbol = str(token['gate']).upper()
                if gate_symbol.endswith('_USDT') or gate_symbol.endswith('USDT'):
                    self.gate_symbol_to_token[gate_symbol] = token_name
                else:
                    self.gate_symbol_to_token[f"{gate_symbol}_USDT"] = token_name

                
            # Gate Spot
            gate_spot_raw = token.get('gate_spot')
            if gate_spot_raw and gate_spot_raw != 'None' and str(gate_spot_raw).strip():
                gate_spot_clean = str(gate_spot_raw).replace('_USDT', '').replace('USDT', '')
                # Дополнительная проверка после очистки
                if gate_spot_clean and gate_spot_clean != 'None' and gate_spot_clean.strip():
                    self.gate_spot_symbol_to_token[f"{gate_spot_clean}_USDT"] = token_name

                
            # BingX
            if 'bingx' in token and token['bingx']:
                bingx_symbol = str(token['bingx']).upper()
                # Если символ уже в формате XXX-USDT, не добавляем суффикс
                if "-USDT" in bingx_symbol or bingx_symbol.endswith("USDT"):
                    self.bingx_symbol_to_token[bingx_symbol] = token_name
                else:
                    self.bingx_symbol_to_token[f"{bingx_symbol}-USDT"] = token_name

            # BingX Spot
            bingx_spot_raw = token.get('bingx_spot')
            if bingx_spot_raw and bingx_spot_raw != 'None' and str(bingx_spot_raw).strip():
                bingx_spot_symbol = str(bingx_spot_raw).upper()
                # Если символ уже в формате XXX-USDT, не добавляем суффикс
                if "-USDT" in bingx_spot_symbol or bingx_spot_symbol.endswith("USDT"):
                    self.bingx_spot_symbol_to_token[bingx_spot_symbol] = token_name
                else:
                    self.bingx_spot_symbol_to_token[f"{bingx_spot_symbol}-USDT"] = token_name

        
        logger.info(f"Built exchange mappings: Binance={len(self.binance_symbol_to_token)}, MEXC={len(self.mexc_symbol_to_token)}, MEXC Spot={len(self.mexc_spot_symbol_to_token)}, Bybit={len(self.bybit_symbol_to_token)}, OKX={len(self.okx_symbol_to_token)}, Bitget={len(self.bitget_symbol_to_token)}, Bitget Spot={len(self.bitget_spot_symbol_to_token)}, Gate={len(self.gate_symbol_to_token)}, Gate Spot={len(self.gate_spot_symbol_to_token)}, BingX={len(self.bingx_symbol_to_token)}, BingX Spot={len(self.bingx_spot_symbol_to_token)}")
        
        # ✅ ДИАГНОСТИКА: Проверяем наличие Gate Spot
        if len(self.gate_spot_symbol_to_token) == 0:
            logger.warning("[DIAGNOSTIC] Gate Spot mapping is EMPTY! Check tokens JSON structure.")
        else:
            logger.info(f"[DIAGNOSTIC] Gate Spot mapping has {len(self.gate_spot_symbol_to_token)} entries. Samples: {list(self.gate_spot_symbol_to_token.items())[:5]}")

    def _build_dex_token_list(self):
        """Формирует список токенов, для которых нужно получать DEX цену."""
        tokens: list[DexToken] = []

        for token in self.tokens_data:
            token_name = token.get('name')
            address = str(token.get('address', '') or '').strip()

            if not token_name or not address or address.upper() == 'FUTURES':
                continue

            chain = token.get('chain')
            if chain is not None:
                chain = str(chain).strip() or None

            tokens.append(DexToken(name=token_name, address=address, chain_hint=chain))

        self.dex_tokens = tokens
        
        # Запускаем DEX WebSocket только если биржа видима И МЫ НЕ В РЕЖИМЕ ШАРДИНГА
        if tokens and self.exchange_visibility.get('dex', True):
            if self.sharding_passive_mode:
                logger.info("Sharding active: Skipping DEX background connections during initialization")
                return
                
            logger.info(f"Prepared {len(tokens)} tokens for DEX WebSocket streaming")
            self.dex_ws_manager.start(tokens)
        else:
            if not self.exchange_visibility.get('dex', True):
                logger.info("DEX WebSocket disabled (exchange visibility off)")
            else:
                logger.info("No tokens with real addresses for DEX WebSocket streaming")
            self.dex_ws_manager.stop()

    def _handle_dex_price(self, token_name: str, chain_id: str, price: float, source: str, liquidity: Optional[float] = None) -> None:
        if not self.running:
            return

        try:
            # Обновляем цену и ликвидность
            self._update_token_price(token_name, 'dex', price, liquidity=liquidity)
                
        except Exception as exc:  # pragma: no cover - defensive logging
            logger.exception(
                "Failed to process DEX price for %s on chain %s: %s",
                token_name,
                chain_id,
                exc,
            )

    def update_history(self, token_name, timestamp=None, **kwargs):
        """
        ОПТИМИЗИРОВАННОЕ обновление истории данных для токена
        
        Использует дедупликацию: новая точка создается только при изменении цены
        или раз в 5 секунд (heartbeat). Это позволяет 10 000 точкам охватывать
        часы истории вместо минут при сохранении 100% точности.
        """
        current_time = timestamp if timestamp is not None else time.time()
        
        if token_name not in self.history_data:
            # Инициализация структуры истории
            self.history_data[token_name] = {
                'times': deque(maxlen=PYQT_CHART_MAX_POINTS),
                'last_recorded': {ex: None for ex in self.exchange_list}
            }
            # Добавляем деки для всех бирж
            for ex in self.exchange_list:
                self.history_data[token_name][f"{ex}_prices"] = deque(maxlen=PYQT_CHART_MAX_POINTS)
            
            # ✅ НОВОЕ: Добавляем деку для ликвидности DEX
            self.history_data[token_name]["dex_liquidity"] = deque(maxlen=PYQT_CHART_MAX_POINTS)
            self.history_data[token_name]['last_recorded_liq'] = None
        
        history = self.history_data[token_name]
        last_recorded = history['last_recorded']
        
        # Определяем, нужно ли создавать новую запись или обновить существующую
        should_append = False
        if not history['times']:
            should_append = True
        else:
            # 1. Проверяем, изменилась ли цена хоть на одной бирже из пришедших
            for key, val in kwargs.items():
                if val is not None:
                    ex_name = key.replace('_price', '')
                    if val != last_recorded.get(ex_name):
                        should_append = True
                        break
            
            # 1.1 Также проверяем ликвидность
            if not should_append and 'dex_liquidity' in kwargs:
                if kwargs['dex_liquidity'] != history.get('last_recorded_liq'):
                    should_append = True
            
            # 2. Heartbeat: если прошло более 5 секунд, создаем новую точку для плавности
        # ИЛИ если оптимизация выключена - создаем точки чаще (раз в 50мс), даже если цена не изменилась
        # Это позволяет видеть "плотность" сделок на активном рынке.
        if not should_append:
            if not self.optimize_history:
                # Ограничиваем частоту записи до 20 Гц (50мс), чтобы не перегружать буфер
                if (current_time - history['times'][-1] > 0.05):
                    should_append = True
            elif (current_time - history['times'][-1] > 5.0):
                should_append = True
        
        if should_append:
            # Создаем новый временной слот
            history['times'].append(current_time)
            for ex in self.exchange_list:
                # Берем новую цену из аргументов или последнюю известную (forward filling)
                val = kwargs.get(f"{ex}_price")
                if val is None:
                    val = last_recorded.get(ex)
                
                history[f"{ex}_prices"].append(val)
                last_recorded[ex] = val
                
            # ✅ НОВОЕ: Сохраняем ликвидность DEX
            liq_val = kwargs.get("dex_liquidity")
            if liq_val is None:
                liq_val = history.get('last_recorded_liq')
            history["dex_liquidity"].append(liq_val)
            history['last_recorded_liq'] = liq_val
        else:
            # Обновляем существующий последний слот (цена та же, просто время идет вперед)
            history['times'][-1] = current_time
            for key, val in kwargs.items():
                if val is not None:
                    if key == 'dex_liquidity':
                        history["dex_liquidity"][-1] = val
                        history['last_recorded_liq'] = val
                    else:
                        ex_name = key.replace('_price', '')
                        history[f"{ex_name}_prices"][-1] = val
                        last_recorded[ex_name] = val

    
    def get_history(self, token_name):
        """Получение истории данных для токена"""
        return self.history_data.get(token_name, {
            'times': deque(),
            'mexc_prices': deque(),
            'mexc_fair_prices': deque(),
            'binance_prices': deque(),
            'binance_fair_prices': deque(),
            'bybit_prices': deque(),
            'bybit_fair_prices': deque(),
            'okx_prices': deque(),
            'okx_fair_prices': deque(),
            'bitget_prices': deque(),
            'bitget_fair_prices': deque(),
            'gate_prices': deque(),
            'gate_fair_prices': deque(),
            'bingx_prices': deque(),
            'bingx_fair_prices': deque(),
            'bingx_spot_prices': deque(),
            'dex_prices': deque()
        })
    
    def check_spread(self, token_name, cex_price, dex_price):
        """Проверка спреда между CEX и DEX ценами"""
        if cex_price is None or dex_price is None or cex_price <= 0 or dex_price <= 0:
            return None
        
        spread = ((dex_price - cex_price) / cex_price) * 100
        return spread
    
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
            bingx_price = price_data.get('bingx')
            bingx_spot_price = price_data.get('bingx_spot')
            dex_price = price_data.get('dex')
            
            # Проверяем все возможные спреды
            prices = {
                'mexc': mexc_price,
                'binance': binance_price,
                'bybit': bybit_price,
                'okx': okx_price,
                'bitget': bitget_price,
                'bingx': bingx_price,
                'bingx_spot': bingx_spot_price,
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
                        # ИСПРАВЛЕНО: Правильный расчет спреда
                        # Используем меньшую цену как базу (как в оригинальном методе)
                        base_price = min(price1, price2)
                        spread = abs(price1 - price2) / base_price * 100
                        
                        # Дополнительная проверка на разумность цен
                        if price1 > 0 and price2 > 0 and spread < 10000:  # Максимум 10000% спред
                            if spread > 5.0:  # Порог 5%
                                self.check_spread_immediately(token_name, price1, price2, exchange1, exchange2)
                            
        except Exception as e:
            logger.error(f"Ошибка проверки спредов для {token_name}: {e}")
    
    def should_calculate_spread(self, exchange1, exchange2):
        """Проверяет, должны ли две биржи участвовать в расчете спреда"""
        return (self.exchange_visibility.get(exchange1, True) and 
                self.exchange_visibility.get(exchange2, True))
    
    def check_spread_immediately(self, token_name, cex_price, dex_price, exchange1='cex', exchange2='dex', force_alert=False, alert_data=None):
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
        
        # Проверяем разумность цен
        if cex_price <= 0 or dex_price <= 0:
            logger.warning(f"Отрицательные или нулевые цены для {token_name}: {exchange1}={cex_price}, {exchange2}={dex_price}")
            return
        
        if cex_price > 100000000 or dex_price > 100000000:
            # logger.warning(f"Подозрительно высокие цены для {token_name}: {exchange1}={cex_price}, {exchange2}={dex_price}")
            return
        
        if cex_price < 0.0000000001 or dex_price < 0.0000000001:
            # logger.warning(f"Подозрительно низкие цены для {token_name}: {exchange1}={cex_price}, {exchange2}={dex_price}")
            # Для мем-коинов цены могут быть очень низкими, уменьшаем порог или просто убираем лог
            if cex_price <= 0 or dex_price <= 0:
                return

        
        # Проверка соотношения цен
        price_ratio = max(cex_price, dex_price) / min(cex_price, dex_price)
        if price_ratio > 100:
            # ✅ НОВОЕ: Автоматическая коррекция размерности (1000x, 1000000x)
            # Если разница колоссальная, пробуем нормализовать для сравнения
            for factor in [1000, 1000000]:
                if 0.9 <= (price_ratio / factor) <= 1.1:
                    if cex_price > dex_price:
                        cex_price /= factor
                    else:
                        dex_price /= factor
                    # Пересчитываем ratio
                    price_ratio = max(cex_price, dex_price) / min(cex_price, dex_price)
                    break
            
            if price_ratio > 1000: # Если после коррекции все еще > 1000x
                # logger.warning(f"Подозрительное соотношение цен для {token_name}: {exchange1}={cex_price}, {exchange2}={dex_price} (ratio={price_ratio:.1f}x)")
                return
        
        # Вычисляем спред
        spread = ((dex_price - cex_price) / cex_price) * 100
        abs_spread = abs(spread)
        
        # Проверка на разумность спреда
        if abs_spread > 10000:
            logger.warning(f"Нереальный спред для {token_name}: {abs_spread:.2f}% ({exchange1}={cex_price}, {exchange2}={dex_price})")
            return
        
        # ЛОГИКА ГИСТЕРЕЗИСА ДЛЯ АЛЕРТОВ:
        # 1. Если спред >= порога И состояние == False → отправить алерт, установить состояние = True
        # 2. Если спред >= порога И состояние == True → ничего не делать (уже отправили)
        # 3. Если спред < порога сброса И состояние == True → сбросить состояние = False
        # 4. Если спред < порога сброса И состояние == False → ничего не делать
        
        # Создаем ключ состояния для этой пары токен-биржи
        exchanges_sorted = tuple(sorted([exchange1, exchange2]))
        state_key = f"{token_name}_{exchanges_sorted[0]}_{exchanges_sorted[1]}"
        
        try:
            # ✅ ИСПРАВЛЕНИЕ: Сброс состояния должен работать ВСЕГДА (даже если алерты выключены),
            # чтобы при включении мы имели актуальное состояние.
            if abs_spread < self.alert_reset_threshold:
                with self._alert_lock:
                    if state_key in self.alert_state and self.alert_state[state_key]:
                        self.alert_state[state_key] = False
                        logger.info(f"🔄 Hysteresis: Reset alert state for {token_name} ({exchange1} vs {exchange2}) - spread {abs_spread:.2f}% < {self.alert_reset_threshold}%")
                return

            # ✅ ИСПРАВЛЕНИЕ: Кнопка "Выключить алерты" теперь проверяется СТРОГО перед любым действием
            if self.disable_alerts:
                return

            # ✅ ДИАГНОСТИКА: Закомментировал фильтр, чтобы проверить, пишутся ли логи вообще
            # if self.alert_mode == "change" and abs_spread < 0.2:
            #     return

            # Проверяем черный список
            if self.is_blacklisted(token_name):
                return
            
            # Проверяем исключенные биржи (ТОЛЬКО для текущей пары)
            if exchange1 in self.excluded_exchanges or exchange2 in self.excluded_exchanges:
                return
            
            # ✅ ИСПРАВЛЕНИЕ: Проверка на срабатывание должна учитывать текущий режим
            # - В режиме "change" стреляем ТОЛЬКО если пришел force_alert из логики изменений
            # - В режиме "absolute" стреляем если достигнут порог спреда
            should_fire = force_alert or (self.alert_mode == "absolute" and abs_spread >= self.spread_threshold)
            
            # Получаем человекочитаемые названия для логов
            exchange1_name = self._get_exchange_display_name(exchange1)
            exchange2_name = self._get_exchange_display_name(exchange2)
            
            if should_fire:
                # ✅ ЛОГИРОВАНИЕ В ОТДЕЛЬНЫЙ ФАЙЛ
                try:
                    # logger.info(f"DEBUG: Triggering alert for {token_name} {spread:.2f}%")
                    log_high_spread(
                        token_name, 
                        exchange1_name, 
                        exchange2_name, 
                        spread, 
                        cex_price, 
                        dex_price,
                        mode=self.alert_mode,
                        delta=alert_data.get('delta') if alert_data else None,
                        window=alert_data.get('window') if alert_data else None,
                        threshold=alert_data.get('threshold') if alert_data else None,
                        z_score=alert_data.get('z_score') if alert_data else None,
                        mean=alert_data.get('mean') if alert_data else None,
                        std=alert_data.get('std') if alert_data else None
                    )
                except Exception as e:
                    logger.error(f"Error logging alert to file: {e}")

                # Атомарная проверка состояния, cooldown и установка состояния (защита от race condition)
                with self._alert_lock:
                    current_alert_state = self.alert_state.get(state_key, False)
                    
                    # ✅ ИСПРАВЛЕНИЕ: Если это принудительный алерт (режим change), 
                    # игнорируем текущее состояние "высокого спреда" в таблице.
                    # Это позволяет получать алерты на каждые новые +5% изменения, 
                    # даже если токен УЖЕ висит в таблице с высоким спредом.
                    if current_alert_state and not force_alert:
                        return
                    
                    current_time = time.time()
                    last_alert_time = self.token_alert_timestamps.get(token_name, 0)
                    time_since_last_alert = current_time - last_alert_time
                    
                    # Глобальный кулдаун (0.5с) всё равно оставляем для защиты от флуда
                    if time_since_last_alert < self.token_alert_cooldown:
                        return
                    
                    # Устанавливаем состояние (только для абсолютных, change mode управляется своими кулдаунами)
                    if not force_alert:
                        self.alert_state[state_key] = True
                        
                    self.token_alert_timestamps[token_name] = current_time
                    alert_timestamp = current_time
                    
                    exchange1_name = self._get_exchange_display_name(exchange1)
                    exchange2_name = self._get_exchange_display_name(exchange2)
                    
                    if self.auto_open_charts:
                        try:
                            # Находим полные данные токена
                            token_data = next((t for t in self.tokens_data if t.get('name') == token_name), None)
                            
                            if token_data and hasattr(self.parent_gui, 'open_chart_for_token'):
                                # Копируем тикер
                                ticker = f"{token_name}USDT"
                                try:
                                    import pyperclip
                                    pyperclip.copy(ticker)
                                except: pass
                                
                                # Звук
                                if self.enable_alert_sound:
                                    try:
                                        import winsound
                                        winsound.MessageBeep(winsound.MB_ICONASTERISK)
                                    except: pass
                                
                                # Открываем график
                                if hasattr(self.parent_gui, 'root'):
                                    self.parent_gui.root.after(0, lambda t=token_data: self.parent_gui.open_chart_for_token(t))
                                    logger.info(f"🚀 Auto-opening chart ({self.alert_mode}): {token_name} ({exchange1_name} vs {exchange2_name}) spread {spread:.2f}%")
                        except Exception as e:
                            logger.error(f"Error auto-opening chart: {e}")
                    else:
                        # Показываем алерт в GUI очереди
                        message = {
                            'type': 'high_spread',
                            'token': token_name,
                            'spread': spread,
                            'price1': cex_price,
                            'price2': dex_price,
                            'exchange1': exchange1_name,
                            'exchange2': exchange2_name,
                            'timestamp': alert_timestamp,
                            'mode': self.alert_mode
                        }
                        self.gui_queue.put(message)
                        logger.info(f"🚨 High spread alert triggered ({self.alert_mode}): {token_name} ({exchange1_name} vs {exchange2_name}) spread {spread:.2f}%")

        except Exception as e:
            logger.error(f"Error in immediate spread check: {e}")
    
    def _get_exchange_display_name(self, exchange):
        """Преобразует внутреннее название биржи в читаемое"""
        exchange_names = {
            'mexc': 'MEXC',
            'mexc_fair': 'MEXC Fair',
            'binance': 'Binance',
            'binance_fair': 'Binance Fair',
            'bybit': 'Bybit',
            'bybit_fair': 'Bybit Fair',
            'okx': 'OKX',
            'okx_fair': 'OKX Fair',
            'bitget': 'Bitget',
            'bitget_fair': 'Bitget Fair',
            'gate': 'Gate',
            'gate_fair': 'Gate Fair',
            'bingx': 'BingX',
            'bingx_fair': 'BingX Fair',
            'bingx_spot': 'BingX Spot',
            'dex': 'DEX',
            'cex': 'CEX'
        }
        return exchange_names.get(exchange, exchange.upper())
    
    def add_to_blacklist(self, token_name):
        """Добавить токен в черный список"""
        self.blacklisted_tokens.add(token_name)
        self.save_blacklist()
        logger.info(f"Token {token_name} added to blacklist")
    
    def remove_from_blacklist(self, token_name):
        """Удалить токен из черного списка"""
        self.blacklisted_tokens.discard(token_name)
        self.save_blacklist()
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
    
    def update_settings(self, spread_threshold=None, monitor_interval=None, auto_open_charts=None, disable_alerts=None, max_tokens=None, alert_reset_threshold=None, optimize_history=None, alert_mode=None, chart_on_demand_exchanges=None, custom_alerts=None, sigma_threshold=None, sigma_min_history=None, sigma_min_change=None, sigma_noise_floor=None, enable_alert_sound=None):
        """Обновление настроек мониторинга"""
        if custom_alerts is not None:
            self.custom_alerts = custom_alerts
            # ✅ ОПТИМИЗАЦИЯ: Предварительно расширяем группы бирж для каждого правила
            for alert_cfg in self.custom_alerts:
                alert_cfg['_s1'] = self._expand_exchange_group(alert_cfg.get('set1', []))
                alert_cfg['_s2'] = self._expand_exchange_group(alert_cfg.get('set2', []))
            logger.info(f"Custom alerts updated: {len(self.custom_alerts)} items (sets pre-calculated)")
        if chart_on_demand_exchanges is not None:
            self.chart_on_demand_exchanges = set(chart_on_demand_exchanges)
            logger.info(f"Chart on-demand exchanges updated: {self.chart_on_demand_exchanges}")
        if spread_threshold is not None:
            self.spread_threshold = spread_threshold
        if alert_reset_threshold is not None:
            self.alert_reset_threshold = alert_reset_threshold
        if monitor_interval is not None:
            self.monitor_interval = monitor_interval
        if auto_open_charts is not None:
            self.auto_open_charts = auto_open_charts
        if max_tokens is not None:
            self.max_monitored_tokens = max_tokens
            logger.info(f"Max monitored tokens updated to {max_tokens}")
        if disable_alerts is not None:
            self.disable_alerts = disable_alerts
        if optimize_history is not None:
            self.optimize_history = optimize_history
            logger.info(f"History optimization updated to {optimize_history}")
        if alert_mode is not None:
            self.alert_mode = alert_mode
            logger.info(f"Alert mode updated to {alert_mode}")
        if sigma_threshold is not None:
            self.sigma_threshold = sigma_threshold
            logger.info(f"Sigma threshold updated to {sigma_threshold}")
        if sigma_min_history is not None:
            # Note: keeping param name for compatibility or updating if needed
            self.sigma_history_window = sigma_min_history
            logger.info(f"Sigma history window updated to {sigma_min_history}s")
        if sigma_min_change is not None:
            self.sigma_min_change = sigma_min_change
            logger.info(f"Sigma min change updated to {sigma_min_change}%")
        if sigma_noise_floor is not None:
            self.sigma_noise_floor = sigma_noise_floor
            logger.info(f"Sigma noise floor updated to {sigma_noise_floor}")
        if enable_alert_sound is not None:
            self.enable_alert_sound = enable_alert_sound
            logger.info(f"Alert sound {'enabled' if self.enable_alert_sound else 'disabled'}")
            
        logger.info(f"Monitor settings updated: threshold={self.spread_threshold}%, mode={self.alert_mode}, sigma_threshold={getattr(self, 'sigma_threshold', 'N/A')}")
    
    def update_excluded_exchanges(self, excluded_exchanges):
        """Обновление списка исключенных бирж для фильтрации алертов
        
        Args:
            excluded_exchanges: set или list названий бирж для исключения
        """
        if isinstance(excluded_exchanges, (set, list)):
            new_set = set(excluded_exchanges)
            if hasattr(self, 'excluded_exchanges') and self.excluded_exchanges == new_set:
                return
            self.excluded_exchanges = new_set
            logger.info(f"Excluded exchanges updated: {self.excluded_exchanges}")
        else:
            logger.warning(f"Invalid excluded_exchanges type: {type(excluded_exchanges)}")
    
    def _should_exclude_token(self, token_name):
        """DEPRECATED: Используйте проверку конкретных бирж в check_spread_immediately"""
        return False

    def update_exchange_visibility(self, exchange_visibility):
        """Обновление видимости бирж и управление WebSocket соединениями"""
        old_visibility = self.exchange_visibility.copy() if hasattr(self, 'exchange_visibility') else {}
        self.exchange_visibility = exchange_visibility.copy()
        logger.debug(f"Exchange visibility updated: {self.exchange_visibility}")
        
        # Если мониторинг не запущен, просто обновляем видимость
        if not self.running:
            return
        
        # Определяем какие биржи нужно отключить, а какие подключить
        exchanges_to_disconnect = []
        exchanges_to_connect = []
        
        for exchange in self.exchange_configs.keys():
            was_visible = old_visibility.get(exchange, True)
            is_visible = exchange_visibility.get(exchange, True)
            
            if was_visible and not is_visible:
                # Биржа стала невидимой - нужно отключить
                exchanges_to_disconnect.append(exchange)
            elif not was_visible and is_visible:
                # Биржа стала видимой - нужно подключить
                exchanges_to_connect.append(exchange)
        
        # Отключаем WebSocket соединения для невидимых бирж
        for exchange in exchanges_to_disconnect:
            logger.debug(f"Disabling connection for {exchange} (visibility unchecked)")
            self._disconnect_exchange_connections(exchange)
        
        # Подключаем WebSocket соединения для видимых бирж
        if exchanges_to_connect:
            # ✅ ОПТИМИЗАЦИЯ: В пассивном режиме (шардинг) не включаем фоновые CEX
            if self.sharding_passive_mode:
                logger.debug(f"Passive mode: skipping connections start for {', '.join(exchanges_to_connect)}")
            else:
                logger.debug(f"Enabling connections for: {', '.join(exchanges_to_connect)}")
                self._create_connections_for_exchanges(exchanges_to_connect)
        
        # Управление DEX WebSocket
        was_dex_visible = old_visibility.get('dex', True)
        is_dex_visible = exchange_visibility.get('dex', True)
        
        if was_dex_visible and not is_dex_visible:
            logger.info("Stopping DEX WebSocket (visibility disabled)")
            self.dex_ws_manager.stop()
        elif not was_dex_visible and is_dex_visible:
            # ✅ ОПТИМИЗАЦИЯ: В пассивном режиме (шардинг) не включаем фоновый DEX
            if self.sharding_passive_mode:
                logger.debug("Passive mode: skipping DEX websocket start on visibility change")
                return
                
            logger.info("Starting DEX WebSocket (visibility enabled)")
            if self.running and self.tokens_data:
                dex_tokens = []
                for token in self.tokens_data[:self.max_monitored_tokens]:
                    if 'address' in token and 'chain' in token:
                        from .dex_ws_manager import DexToken
                        dex_tokens.append(DexToken(
                            name=token['name'],
                            address=token['address'],
                            chain_hint=token.get('chain')
                        ))
                if dex_tokens:
                    self.dex_ws_manager.start(dex_tokens)
    
    def _disconnect_exchange_connections(self, exchange):
        """Отключает все WebSocket соединения для биржи"""
        try:
            # Находим все соединения для этой биржи (могут быть несколько батчей)
            connection_keys_to_close = [
                key for key in self.async_tasks.keys() 
                if key.startswith(f"{exchange}_")
            ]
            
            for connection_key in connection_keys_to_close:
                task = self.async_tasks.get(connection_key)
                if task:
                    logger.debug(f"Cancelling asyncio task for {connection_key}")
                    # Отменяем задачу в asyncio цикле
                    if self.loop:
                        self.loop.call_soon_threadsafe(task.cancel)
                    
                    # Удаляем из словарей
                    self.async_tasks.pop(connection_key, None)
                    self.exchange_connections.pop(connection_key, None)
                    self.subscribed_symbols.pop(connection_key, None)
        except Exception as e:
            logger.error(f"Error disconnecting exchange {exchange}: {e}")
    
    def _create_connections_for_exchanges(self, exchanges):
        """Создает WebSocket соединения для указанных бирж"""
        tokens_to_monitor = self.tokens_data[:self.max_monitored_tokens]
        
        for exchange in exchanges:
            if exchange not in self.exchange_configs:
                continue
            
            if not self.exchange_visibility.get(exchange, True):
                continue
            
            # Форматируем символы в зависимости от биржи
            symbols = []
            for token in tokens_to_monitor:
                # Получаем имя токена для биржи
                token_symbol = token.get(exchange)
                
                # Строгая проверка (кроме Binance)
                if not token_symbol or str(token_symbol).upper() == 'NONE':
                    if exchange == 'binance':
                        token_symbol = token['name']
                    else:
                        continue
                
                if exchange == 'mexc':
                    symbols.append(f"{token_symbol}_USDT")
                elif exchange == 'mexc_spot':
                    symbols.append(f"{token_symbol}_USDT")
                elif exchange == 'okx':
                    symbols.append(f"{token_symbol}-USDT-SWAP")
                elif exchange == 'bitget':
                    symbols.append(f"{token_symbol}USDT")
                elif exchange == 'gate' or exchange == 'gate_spot':
                    ts = str(token_symbol).upper()
                    if ts.endswith('_USDT') or ts.endswith('USDT'):
                        # Gate Spot (and Futures) want "BTC_USDT"
                        if '_' not in ts:
                            ts = ts.replace('USDT', '_USDT')
                        symbols.append(ts)
                    else:
                        symbols.append(f"{ts}_USDT")
                elif exchange == 'bingx' or exchange == 'bingx_spot':
                    ts = str(token_symbol).upper()
                    if "-USDT" in ts or ts.endswith("USDT"):
                        # ✅ FIX: BingX Spot (and newer Swap API) needs "BTC-USDT"
                        if '-' not in ts and ts.endswith('USDT'):
                            ts = ts.replace('USDT', '-USDT')
                        symbols.append(ts)
                    else:
                        symbols.append(f"{ts}-USDT")
                else:
                    symbols.append(f"{token_symbol}USDT")

            
            # Разбиваем на батчи если токенов больше чем max_symbols_per_connection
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
    
    def _create_optimized_connections(self):
        """Создает единые подключения для всех бирж"""
        tokens_to_monitor = self.tokens_data[:self.max_monitored_tokens]
        
        # Создание подключений только для видимых бирж
        for exchange in self.exchange_configs.keys():
            if self.exchange_visibility.get(exchange, True):
                base_exchange = exchange.replace('_fair', '').replace('_spot', '')
                symbols = []
                for token in tokens_to_monitor:
                    # ✅ ОПТИМИЗАЦИЯ: Для DEX всегда нужен адрес в JSON
                    if base_exchange == 'dex' and 'address' not in token:
                        continue
                        
                    if exchange == 'gate_spot' and 'gate_spot' not in token:
                         continue
                    
                    if exchange == 'mexc_spot' and 'mexc_spot' not in token:
                        continue
                        
                    if exchange == 'bitget_spot' and 'bitget_spot' not in token:
                        continue

                    if exchange == 'bingx_spot' and 'bingx_spot' not in token:
                        continue

                    # Получаем имя токена для биржи
                    token_symbol = token.get(exchange)
                
                    if not token_symbol:
                        if exchange == 'binance':
                             token_symbol = token['name']
                        else:
                             continue
                    
                    if not token_symbol or str(token_symbol) == 'None':
                        continue
                    
                    if exchange == 'mexc':
                        symbols.append(f"{token_symbol}_USDT")
                    elif exchange == 'mexc_spot':
                        symbols.append(f"{token_symbol}_USDT")
                    elif exchange == 'okx':
                        symbols.append(f"{token_symbol}-USDT-SWAP")
                    elif exchange == 'bitget' or exchange == 'bitget_spot':
                        symbols.append(f"{token_symbol}USDT")
                    elif exchange == 'gate' or exchange == 'gate_spot':
                        ts = str(token_symbol).upper()
                        if ts == 'NONE': # Skip invalid symbols
                             continue
                        if ts.endswith('_USDT'):
                            symbols.append(ts)
                        elif ts.endswith('USDT'):
                            symbols.append(ts.replace('USDT', '_USDT'))
                        else:
                            symbols.append(f"{ts}_USDT")
                    elif exchange == 'bingx' or exchange == 'bingx_spot':
                        ts = str(token_symbol).upper()
                        if ts == 'NONE':
                             continue
                        if "-USDT" in ts or ts.endswith("USDT"):
                            # ✅ FIX: Ensure hyphen for BingX Spot
                            if '-' not in ts and ts.endswith('USDT'):
                                ts = ts.replace('USDT', '-USDT')
                            symbols.append(ts)
                        else:
                            symbols.append(f"{ts}-USDT")
                    else:
                        symbols.append(f"{token_symbol}USDT")
                
                # Разбиваем на батчи если токенов больше чем max_symbols_per_connection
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

    def _get_ws_symbol(self, exchange, token_info):
        """Возвращает форматированный символ для подписки в WebSocket"""
        token_symbol = token_info.get(exchange, token_info['name'])
        ws_symbol = ""
        
        if exchange == 'mexc' or exchange == 'mexc_spot': ws_symbol = f"{token_symbol}_USDT"
        elif exchange == 'okx': ws_symbol = f"{token_symbol}-USDT-SWAP"
        elif exchange == 'bitget': ws_symbol = f"{token_symbol}USDT"
        elif exchange == 'gate' or exchange == 'gate_spot':
            ts = str(token_symbol).upper()
            ws_symbol = ts if ts.endswith('_USDT') else f"{ts}_USDT"
        elif exchange == 'bingx':
            ts = str(token_symbol).upper()
            ws_symbol = ts if "-USDT" in ts else f"{ts}-USDT"
        else: ws_symbol = f"{token_symbol}USDT"
        
        return ws_symbol

    def ensure_token_monitored(self, token_name: str, on_demand_exchanges: list = None):
        """
        Гарантирует, что токен находится в списке мониторинга.
        Если его нет - подписывается на него 'на лету'.
        Если переданы on_demand_exchanges - подключается к ним если они неактивны.
        """
        token_name = token_name.upper()
        
        # 1. Находим данные токена в общем списке
        token_info = next((t for t in self.tokens_data if t.get('name', '').upper() == token_name), None)
        if not token_info:
            logger.warning(f"Cannot dynamically monitor unknown token: {token_name}")
            return
            
        # 2. Обычная подписка для активных фоновых бирж
        if token_name not in self.monitored_tokens:
            logger.info(f"Dynamic background subscription requested for: {token_name}")
            self.monitored_tokens.add(token_name)
            
            for exchange in self.exchange_configs.keys():
                if not self.exchange_visibility.get(exchange, True):
                    continue
                    
                ws_symbol = self._get_ws_symbol(exchange, token_info)
                if not ws_symbol: continue
                
                # Находим WebSocket и отправляем подписку
                conn_key = f"{exchange}_0"
                ws = self.exchange_connections.get(conn_key)
                
                if ws and not ws.closed:
                    asyncio.run_coroutine_threadsafe(
                        self._async_subscribe(ws, exchange, [ws_symbol]), 
                        self.loop
                    )
        
        # 3. Подписка "по требованию" для графиков (если биржи выключены в фоне)
        if on_demand_exchanges:
            for exchange in on_demand_exchanges:
                # Если биржа уже активна в фоне - она либо уже подписана, либо подписалась выше
                if self.exchange_visibility.get(exchange, False):
                    continue
                
                # Создаем или используем on-demand подключение
                self._ensure_on_demand_connection(exchange, token_info)

    def _ensure_on_demand_connection(self, exchange, token_info):
        """Создает отдельное подключение для биржи (on-demand) и подписывает токен"""
        if not self.loop:
            self._start_async_loop()
            
        connection_key = f"{exchange}_ondemand"
        ws_symbol = self._get_ws_symbol(exchange, token_info)
        if not ws_symbol: return

        # Если задачи нет - создаем
        if connection_key not in self.async_tasks or self.async_tasks[connection_key].done():
            logger.info(f"[On-Demand] Creating initial connection for {exchange}...")
            task = asyncio.run_coroutine_threadsafe(
                self._async_websocket_manager(exchange, [ws_symbol], batch_id='ondemand'), 
                self.loop
            )
            self.async_tasks[connection_key] = task
            
            if exchange not in self.subscribed_symbols:
                self.subscribed_symbols[exchange] = set()
            self.subscribed_symbols[exchange].add(ws_symbol)
        else:
            # Если задача уже жива, проверяем подписан ли символ
            if ws_symbol not in self.subscribed_symbols.get(exchange, set()):
                logger.info(f"[On-Demand] Adding {ws_symbol} to existing {exchange} connection...")
                
                # Находим WS (он должен быть в self.exchange_connections)
                ws = self.exchange_connections.get(connection_key)
                if ws and not ws.closed:
                    asyncio.run_coroutine_threadsafe(
                        self._async_subscribe(ws, exchange, [ws_symbol]), 
                        self.loop
                    )
                    self.subscribed_symbols.setdefault(exchange, set()).add(ws_symbol)
                logger.info(f"Sent dynamic sub for {token_info['name']} to {exchange}")
    
    def _start_async_loop(self):
        """Запускает asyncio цикл в отдельном потоке"""
        if self.loop_thread and self.loop_thread.is_alive():
            return

        self.loop = asyncio.new_event_loop()
        self.loop_thread = threading.Thread(target=self._run_async_loop, daemon=True)
        self.loop_thread.start()
        logger.info("Asyncio loop thread started")

    def _run_async_loop(self):
        """Вспомогательный метод для запуска цикла в потоке"""
        asyncio.set_event_loop(self.loop)
        
        # ✅ Инициализируем сессию ПРЯМО В ЦИКЛЕ, чтобы избежать RuntimeError
        async def init_session():
            if not self.session_connector or self.session_connector.closed:
                self.session_connector = aiohttp.TCPConnector(limit=500, ttl_dns_cache=300)
            self.session = aiohttp.ClientSession(connector=self.session_connector)
            logger.info("Centralized aiohttp session created within async loop")

        self.loop.run_until_complete(init_session())
        self.loop.run_forever()

    def _stop_async_loop(self):
        """Останавливает asyncio цикл и все задачи"""
        if not self.loop:
            return

        # Отменяем все задачи
        for task in self.async_tasks.values():
            task.cancel()
        
        # Останавливаем цикл
        self.loop.call_soon_threadsafe(self.loop.stop)
        if self.loop_thread:
            self.loop_thread.join(timeout=2)
        
        self.loop = None
        self.loop_thread = None
        self.async_tasks.clear()
        logger.info("Asyncio loop stopped")

    async def _async_websocket_manager(self, exchange, symbols, batch_id):
        """Асинхронный менеджер WebSocket соединения"""
        connection_key = f"{exchange}_{batch_id}"
        config = self.exchange_configs[exchange]
        url = config['ws_url']
        
        retry_delay = 5
        while self.running:
            try:
                # Session is now managed centrally in _run_async_loop
                if not self.session or self.session.closed:
                    await asyncio.sleep(1)
                    continue

                # Optimized: Increase heartbeat to 45s (was 30s) to be less aggressive.
                # using autoping=True (default) to handle standard PING/PONG.
                async with self.session.ws_connect(url, heartbeat=45.0, autoping=True) as ws:
                    self.exchange_connections[connection_key] = ws
                    logger.info(f"Connected to {exchange.upper()} #{batch_id}")
                    
                    # Подписка
                    await self._async_subscribe(ws, exchange, symbols)
                    
                    # ✅ HEARTBEAT: Enabled for ALL exchanges that specify a ping_message
                    heartbeat_task = None
                    if config.get('ping_message'):
                        async def send_heartbeat():
                            while True:
                                try:
                                    # Use a safe interval (15-30s)
                                    interval = 15 if exchange in ['mexc', 'mexc_spot', 'bingx', 'bingx_spot'] else 30
                                    await asyncio.sleep(interval)
                                    if not ws.closed:
                                        msg = config['ping_message']
                                        if isinstance(msg, str):
                                            if exchange == 'bingx' or exchange == 'bingx_spot':
                                                # BingX market V2 prefers the raw string 'Ping'
                                                await ws.send_str("Ping")
                                            else:
                                                await ws.send_json({"method": msg} if exchange == 'mexc' else {"op": msg} if exchange in ['bybit', 'okx', 'bitget'] else msg)
                                        elif isinstance(msg, dict):
                                            await ws.send_json(msg)
                                        # logger.debug(f"Sent heartbeat to {exchange.upper()} #{batch_id}")
                                except asyncio.CancelledError:
                                    break
                                except Exception as e:
                                    # Safe check for closed socket
                                    if not ws.closed:
                                        # Only log if it's not a common disconnection error
                                        if "closing transport" not in str(e):
                                            logger.warning(f"Heartbeat error for {exchange}: {e}")
                                    break
                        heartbeat_task = asyncio.create_task(send_heartbeat())
                   
                    try:
                        async for msg in ws:
                            if msg.type == aiohttp.WSMsgType.TEXT:
                                # Обработка ответа на PING (MEXC отвечает {"method":"ping","data":"pong"}) - это просто пройдет через общий хэндлер
                                self._handle_exchange_message(exchange, msg.data, connection_key=connection_key)
                            elif msg.type == aiohttp.WSMsgType.BINARY:
                                # BingX отправляет GZIP-сжатые данные как binary
                                self._handle_exchange_message(exchange, msg.data, connection_key=connection_key)
                            elif msg.type == aiohttp.WSMsgType.CLOSED:
                                break
                            elif msg.type == aiohttp.WSMsgType.ERROR:
                                break
                    finally:
                        if heartbeat_task:
                            heartbeat_task.cancel()
            except asyncio.CancelledError:
                logger.info(f"WebSocket task for {exchange} cancelled")
                break
            except Exception as e:
                # Suppress "Cannot write to closing transport" noise
                if "Cannot write to closing transport" not in str(e) and "Connection to remote host was lost" not in str(e):
                     logger.error(f"WebSocket error for {exchange} #{batch_id}: {e}")
                else:
                     logger.warning(f"WebSocket disconnected for {exchange} #{batch_id}: {e} (reconnecting...)")
            
            if not self.running:
                break
               
            logger.info(f"Reconnecting to {exchange.upper()} #{batch_id} in {retry_delay}s...")
            await asyncio.sleep(retry_delay)

    async def _async_subscribe(self, ws, exchange, symbols):
        """Асинхронная подписка на символы"""
        # Диагностика для BingX Spot
        if exchange == 'bingx_spot':
            logger.info(f"[DEBUG] BingX Spot _async_subscribe called with {len(symbols)} symbols: {symbols[:5] if len(symbols) > 5 else symbols}")
        try:
            if exchange == 'binance':
                params_all = []
                for s in symbols:
                    params_all.append(f"{s.lower()}@ticker")
                    params_all.append(f"{s.lower()}@markPrice@1s")
                    params_all.append(f"{s.lower()}@trade")
                
                chunk_size = 30 # Slightly reduced
                for i in range(0, len(params_all), chunk_size):
                    chunk = params_all[i:i + chunk_size]
                    msg = {"method": "SUBSCRIBE", "params": chunk, "id": int(time.time() * 1000) + i}
                    await ws.send_json(msg)
                    # Binance WebSocket limit: 10 messages per second.
                    # We send 3 streams per token. 250 tokens = 750 streams.
                    # 750 / 30 = 25 messages.
                    # 0.25s delay => 4 messages/sec => SAFE.
                    await asyncio.sleep(0.25)
            
            elif exchange == 'mexc':
                for i, s in enumerate(symbols):
                    ws_symbol = s if "_" in s else f"{s}_USDT"
                    await ws.send_json({"method": "sub.ticker", "param": {"symbol": ws_symbol}})
                    await ws.send_json({"method": "sub.deal", "param": {"symbol": ws_symbol}})
                    await ws.send_json({"method": "sub.fair.price", "param": {"symbol": ws_symbol}})
                    # Small sleep per token to be reliable on MEXC
                    await asyncio.sleep(0.01)

            elif exchange == 'mexc_spot':
                # MEXC Spot поддерживает до 30 подписок в одном сообщении
                normalized_symbols = [s.replace('_', '') for s in symbols]
                chunk_size = 30
                for i in range(0, len(normalized_symbols), chunk_size):
                    chunk = normalized_symbols[i:i + chunk_size]
                    pb_params = [f"spot@public.aggre.deals.v3.api.pb@100ms@{s}" for s in chunk]
                    await ws.send_json({"method": "SUBSCRIPTION", "params": pb_params})
                    await asyncio.sleep(0.05)
                logger.info(f"MEXC Spot (Protobuf) subscribed to {len(symbols)} symbols in chunks")
                # print(f"[DEBUG] MEXC Spot subscribed to {len(symbols)} symbols")
                # [DEBUG] Print first few symbols to verify format
                # print(f"[DEBUG] MEXC Spot sample symbols (normalized): {normalized_symbols[:3]}")
            elif exchange == 'bybit':
                # ✅ ОПТИМИЗАЦИЯ: Пакетная подписка для Bybit (до 10 символов)
                chunk_size = 10
                for i in range(0, len(symbols), chunk_size):
                    chunk = symbols[i:i + chunk_size]
                    args = []
                    for s in chunk:
                        args.append(f"tickers.{s}")
                        args.append(f"publicTrade.{s}")
                    await ws.send_json({"op": "subscribe", "args": args})
                    await asyncio.sleep(0.02)

            elif exchange == 'okx':
                all_args = []
                for s in symbols:
                    all_args.append({"channel": "tickers", "instId": s})
                    all_args.append({"channel": "mark-price", "instId": s})
                    all_args.append({"channel": "trades", "instId": s})
                
                chunk_size = 50
                for i in range(0, len(all_args), chunk_size):
                    chunk = all_args[i:i + chunk_size]
                    await ws.send_json({"op": "subscribe", "args": chunk})
                    await asyncio.sleep(0.02)

            elif exchange == 'bitget':
                chunk_size = 50
                for i in range(0, len(symbols), chunk_size):
                    chunk = symbols[i:i + chunk_size]
                    args = []
                    for s in chunk:
                        args.append({"instType": "USDT-FUTURES", "channel": "ticker", "instId": s})
                        args.append({"instType": "USDT-FUTURES", "channel": "trade", "instId": s})
                    await ws.send_json({"op": "subscribe", "args": args})
                    await asyncio.sleep(0.02)
                    
            elif exchange == 'bitget_spot':
                chunk_size = 50
                for i in range(0, len(symbols), chunk_size):
                    chunk = symbols[i:i + chunk_size]
                    args = []
                    for s in chunk:
                        args.append({"instType": "SPOT", "channel": "ticker", "instId": s})
                        args.append({"instType": "SPOT", "channel": "trade", "instId": s})
                    await ws.send_json({"op": "subscribe", "args": args})
                    await asyncio.sleep(0.02)

            elif exchange == 'gate':
                chunk_size = 50
                for i in range(0, len(symbols), chunk_size):
                    chunk = symbols[i:i + chunk_size]
                    t = int(time.time())
                    await ws.send_json({"time": t, "channel": "futures.tickers", "event": "subscribe", "payload": chunk})
                    await ws.send_json({"time": t, "channel": "futures.trades", "event": "subscribe", "payload": chunk})
                    # Removed redundant 'req'
                    await asyncio.sleep(0.02)
                    
            elif exchange == 'gate_spot':
                chunk_size = 50 # Reduced from 100
                for i in range(0, len(symbols), chunk_size):
                    chunk = symbols[i:i + chunk_size]
                    t = int(time.time())
                    # logger.info(f"Gate Spot SUB payload: {chunk[:3]}...")
                    await ws.send_json({"time": t, "channel": "spot.tickers", "event": "subscribe", "payload": chunk})
                    await ws.send_json({"time": t, "channel": "spot.trades", "event": "subscribe", "payload": chunk})
                    await asyncio.sleep(0.5) # Increased delay for Gate

            elif exchange == 'bingx':
                for i, s in enumerate(symbols):
                    # BingX v2 allows rapid fire sub
                    await ws.send_json({"id": f"bx_v2_{i}_tk", "reqType": "sub", "dataType": f"{s}@ticker"})
                    await ws.send_json({"id": f"bx_v2_{i}_fr", "reqType": "sub", "dataType": f"{s}@markPrice"})
                    await ws.send_json({"id": f"bx_v2_{i}_tr", "reqType": "sub", "dataType": f"{s}@trade"})
                    await asyncio.sleep(0.005)

            elif exchange == 'bingx_spot':
                for i, s in enumerate(symbols):
                    # BingX Spot subscription format: "BTC-USDT@trade" (NOT "spot.trade.BTC-USDT")
                    # s is already formatted as "BTC-USDT"
                    await ws.send_json({"id": f"bx_spot_{i}_tr", "reqType": "sub", "dataType": f"{s}@trade"})
                    await asyncio.sleep(0.005)
                logger.info(f"BingX Spot subscribed to {len(symbols)} symbols")

            if exchange not in self.subscribed_symbols:
                self.subscribed_symbols[exchange] = set()
            self.subscribed_symbols[exchange].update(symbols)
            
        except Exception as e:
            logger.error(f"Error subscribing to {exchange}: {e}")

    def _create_single_exchange_connection(self, exchange, symbols, batch_id=0):
        """Создает единое подключение для биржи (теперь через asyncio)"""
        if not self.loop:
            self._start_async_loop()
            
        connection_key = f"{exchange}_{batch_id}"
        
        # Если задача уже запущена, не создаем дубликат
        if connection_key in self.async_tasks and not self.async_tasks[connection_key].done():
            return

        # Запускаем асинхронную задачу в цикле
        task = asyncio.run_coroutine_threadsafe(
            self._async_websocket_manager(exchange, symbols, batch_id), 
            self.loop
        )
        self.async_tasks[connection_key] = task
    
        
        if exchange not in self.subscribed_symbols:
            self.subscribed_symbols[exchange] = set()
        self.subscribed_symbols[exchange].update(symbols)
    
    def _handle_exchange_message(self, exchange, message, connection_key=None):
        """Обрабатывает входящие сообщения от биржи"""
        # Игнорируем сообщения от невидимых бирж (если это не on-demand подключение для графиков)
        is_ondemand = connection_key and 'ondemand' in str(connection_key)
        if not self.exchange_visibility.get(exchange, True) and not is_ondemand:
            return
        
        try:
            # BingX отправляет данные в GZIP-сжатом виде
            if exchange == 'bingx' or exchange == 'bingx_spot':
                import gzip
                if isinstance(message, bytes):
                    try:
                        message = gzip.decompress(message).decode('utf-8')
                    except Exception:
                        return

            if isinstance(message, bytes):
                # MEXC Spot использует Protobuf (бинарные данные)
                if exchange == 'mexc_spot':
                    # [DEBUG] Log binary message arrival
                    # print(f"[DEBUG] MEXC Spot BINARY MSG: len={len(message)}")
                    try:
                        wrapper = decode_mexc_wrapper(message)
                        # [DEBUG] Log wrapper decode result
                        # if wrapper:
                        #     print(f"[DEBUG] MEXC Spot WRAPPER: channel={wrapper.get('channel', 'N/A')[:50]}, has_data={bool(wrapper.get('data'))}")
                        # else:
                        #     print(f"[DEBUG] MEXC Spot WRAPPER: None")
                        if wrapper and wrapper.get('data'):
                            self._handle_mexc_spot_message(wrapper)
                        return
                    except Exception as e:
                        logger.error(f"Error decoding MEXC Spot PB: {e}")
                        print(f"[DEBUG] MEXC Spot DECODE ERROR: {e}")
                        return

                try:
                    message = message.decode('utf-8')
                except Exception:
                    return

            if isinstance(message, str):
                stripped = message.strip()
                if not stripped:
                    return
                # Handle plain text pings (BingX)
                if stripped == "Ping":
                    if connection_key and connection_key in self.exchange_connections:
                        asyncio.create_task(self.exchange_connections[connection_key].send_str("Pong"))
                    return
                if stripped.lower() in {"ping", "pong"}:
                    return
                message = stripped

            try:
                data = json.loads(message)
            except json.JSONDecodeError:
                logger.debug("Non-JSON message from %s: %s", exchange, str(message)[:200])
                return
            

            
            if exchange == 'binance':
                self._handle_binance_message(data)
            elif exchange == 'mexc':
                self._handle_mexc_message(data, connection_key=connection_key)
            elif exchange == 'bybit':
                self._handle_bybit_message(data)
            elif exchange == 'okx':
                self._handle_okx_message(data)
            elif exchange == 'bitget':
                self._handle_bitget_message(data)
            elif exchange == 'gate':
                self._handle_gate_message(data, connection_key=connection_key)
            elif exchange == 'bingx':
                self._handle_bingx_message(data, connection_key=connection_key)
            elif exchange == 'mexc_spot':
                self._handle_mexc_spot_message(data, connection_key=connection_key)
            elif exchange == 'bitget_spot':
                self._handle_bitget_spot_message(data)
            elif exchange == 'gate_spot':
                self._handle_gate_spot_message(data, connection_key=connection_key)
            elif exchange == 'bingx_spot':
                self._handle_bingx_spot_message(data, connection_key=connection_key)
                
        except Exception as e:
            logger.error(f"Error handling message from {exchange}: {e}")
    
    def _handle_binance_message(self, data):
        """Обрабатывает сообщения от Binance"""
        try:
            if 'e' in data:
                # Извлекаем время события (E) или транзакции (T)
                ts_raw = data.get('T') or data.get('E')
                timestamp = float(ts_raw) / 1000.0 if ts_raw else None

                if data['e'] == '24hrTicker':
                    symbol = data.get('s', '').upper()
                    price = float(data.get('c', 0))
                    
                    if price > 0 and symbol:
                        token_name = self.binance_symbol_to_token.get(symbol)
                        if token_name:
                            self._update_token_price(token_name, 'binance', price, timestamp=timestamp)
                elif data['e'] == 'markPriceUpdate':
                    symbol = data.get('s', '').upper()
                    price = float(data.get('p', 0))
                    
                    if price > 0 and symbol:
                        token_name = self.binance_symbol_to_token.get(symbol)
                        if token_name:
                            self._update_token_price(token_name, 'binance_fair', price, timestamp=timestamp)
                elif data['e'] == 'trade':
                    symbol = data.get('s', '').upper()
                    price = float(data.get('p', 0))
                    
                    if price > 0 and symbol:
                        token_name = self.binance_symbol_to_token.get(symbol)
                        if token_name:
                            self._update_token_price(token_name, 'binance', price, timestamp=timestamp)

        except Exception as e:
            logger.error(f"Binance error: {e}")
    
    def _handle_mexc_message(self, data, connection_key=None):
        """Обрабатывает сообщения от MEXC"""
        try:
            if isinstance(data, dict):
                if data.get("method") == "ping":
                    # Respond to server ping
                    if connection_key and connection_key in self.exchange_connections:
                        asyncio.create_task(self.exchange_connections[connection_key].send_json({"method": "pong"}))
                    return

                channel = data.get("channel", "")
                
                if channel == "push.ticker" and "data" in data:
                    ticker_data = data["data"]
                    symbol = ticker_data.get("symbol", "").replace("_USDT", "USDT")
                    
                    price = 0
                    if "lastPrice" in ticker_data:
                        price = float(ticker_data["lastPrice"])
                    elif "last" in ticker_data:
                        price = float(ticker_data["last"])
                    
                    # Получаем fairPrice (Mark Price)
                    fair_price = None
                    if "fairPrice" in ticker_data:
                        try:
                            fair_price = float(ticker_data["fairPrice"])
                        except (TypeError, ValueError):
                            fair_price = None
                    
                    if price > 0 and symbol:
                        token_name = self.mexc_symbol_to_token.get(symbol)
                        if token_name:
                            # Обновляем основную цену
                            self._update_token_price(token_name, 'mexc', price)
                            
                            # Обновляем Fair Price
                            # Если fairPrice пришел - используем его
                            if fair_price is not None and fair_price > 0:
                                self._update_token_price(token_name, 'mexc_fair', fair_price)
                            # Иначе используем lastPrice как fallback, чтобы колонка не была пустой
                            else:
                                self._update_token_price(token_name, 'mexc_fair', price)
                                
                elif channel == "push.deal" and "data" in data:
                    deals = data["data"]
                    if isinstance(deals, list) and deals:
                        # ✅ ИСПРАВЛЕНИЕ: Обрабатываем ВСЕ сделки, а не только последнюю
                        for deal in deals:
                            symbol = (deal.get("symbol") or deal.get("s") or "").replace("_USDT", "USDT")
                            raw_price = deal.get("price") or deal.get("p")
                            
                            # ✅ ИЗВЛЕКАЕМ ВРЕМЯ СДЕЛКИ
                            ts_raw = deal.get("t")
                            timestamp = None
                            if ts_raw:
                                try:
                                    timestamp = float(ts_raw) / 1000.0
                                except (TypeError, ValueError):
                                    pass
                            
                            if raw_price is not None and symbol:
                                try:
                                    price = float(raw_price)
                                except (TypeError, ValueError):
                                    price = None
                                if price and price > 0:
                                    token_name = self.mexc_symbol_to_token.get(symbol)
                                    if token_name:
                                        self._update_token_price(token_name, 'mexc', price, timestamp=timestamp)
                
                elif channel == "push.fair.price" and "data" in data:
                    ticker_data = data["data"]
                    symbol = ticker_data.get("symbol", "").replace("_USDT", "USDT")
                    fair_price = ticker_data.get("price")
                    
                    if fair_price is not None and symbol:
                        try:
                            fair_price = float(fair_price)
                            if fair_price > 0:
                                token_name = self.mexc_symbol_to_token.get(symbol)
                                if token_name:
                                    self._update_token_price(token_name, 'mexc_fair', fair_price)
                        except (TypeError, ValueError):
                            pass
        except Exception as e:
            logger.error(f"MEXC error: {e}")
    
    def _handle_bybit_message(self, data):
        """Обрабатывает сообщения от Bybit"""
        try:
            if 'topic' in data and 'data' in data:
                topic = data['topic']
                trade_data = data['data']
                
                if 'publicTrade' in topic:
                    if isinstance(trade_data, list) and len(trade_data) > 0:
                        # ✅ ИСПРАВЛЕНИЕ: Обрабатываем ВСЕ сделки
                        for trade in trade_data:
                            price = float(trade.get('p', 0))
                            symbol = trade.get('s', '')
                            
                            # ✅ ИЗВЛЕКАЕМ ВРЕМЯ СДЕЛКИ
                            ts_raw = trade.get('T') # Bybit publicTrade uses 'T' for timestamp
                            timestamp = None
                            if ts_raw:
                                try:
                                    timestamp = float(ts_raw) / 1000.0
                                except (TypeError, ValueError):
                                    pass
                            
                            if price > 0 and symbol:
                                # Используем маппинг для получения имени токена
                                token_name = self.bybit_symbol_to_token.get(symbol)
                                if token_name:
                                    self._update_token_price(token_name, 'bybit', price, timestamp=timestamp)
                elif 'tickers' in topic:
                    # Ticker data contains markPrice
                    ticker_data = trade_data
                    symbol = ticker_data.get('symbol', '')
                    mark_price = ticker_data.get('markPrice')
                    last_price = ticker_data.get('lastPrice')
                    
                    # ✅ ИЗВЛЕКАЕМ ВРЕМЯ
                    ts_raw = ticker_data.get('ts')
                    timestamp = float(ts_raw) / 1000.0 if ts_raw else None
                    
                    if symbol:
                        token_name = self.bybit_symbol_to_token.get(symbol)
                        if token_name:
                            if mark_price:
                                self._update_token_price(token_name, 'bybit_fair', float(mark_price), timestamp=timestamp)
                            if last_price:
                                self._update_token_price(token_name, 'bybit', float(last_price), timestamp=timestamp)
        except Exception as e:
            logger.error(f"Bybit error: {e}")
    
    def _handle_okx_message(self, data):
        """Обрабатывает сообщения от OKX"""
        try:
            if 'arg' in data and 'data' in data:
                channel = data['arg'].get('channel')
                ticker_data_list = data['data'] if isinstance(data['data'], list) else [data['data']]
                
                for ticker_data in ticker_data_list:
                    symbol = ticker_data.get('instId', '')
                    ts_raw = ticker_data.get('ts')
                    timestamp = float(ts_raw) / 1000.0 if ts_raw else None
                    
                    if channel == 'tickers':
                        price = float(ticker_data.get('last', 0))
                        if price > 0 and symbol:
                            token_name = self.okx_symbol_to_token.get(symbol)
                            if token_name:
                                self._update_token_price(token_name, 'okx', price, timestamp=timestamp)
                    elif channel == 'mark-price':
                        price = float(ticker_data.get('markPx', 0))
                        if price > 0 and symbol:
                            token_name = self.okx_symbol_to_token.get(symbol)
                            if token_name:
                                self._update_token_price(token_name, 'okx_fair', price, timestamp=timestamp)
                    elif channel == 'trades':
                        price = float(ticker_data.get('px', 0))
                        if price > 0 and symbol:
                            token_name = self.okx_symbol_to_token.get(symbol)
                            if token_name:
                                self._update_token_price(token_name, 'okx', price, timestamp=timestamp)

        except Exception as e:
            logger.error(f"OKX error: {e}")
    
    def _handle_bitget_message(self, data):
        """Обрабатывает сообщения от Bitget"""
        try:
            arg = data.get('arg', {})
            channel = arg.get('channel')
            if channel == 'trade':
                trade_list = data.get('data', [])
                for trade_data in trade_list:
                    symbol = trade_data.get('instId', '')
                    price = float(trade_data.get('price', 0)) or float(trade_data.get('p', 0))
                    
                    # ✅ ИЗВЛЕКАЕМ ВРЕМЯ СДЕЛКИ
                    ts_raw = trade_data.get('ts')
                    timestamp = None
                    if ts_raw:
                        try:
                            timestamp = float(ts_raw) / 1000.0
                        except (TypeError, ValueError):
                            pass
                    
                    if symbol and price > 0:
                        token_name = self.bitget_symbol_to_token.get(symbol)
                        if token_name:
                            self._update_token_price(token_name, 'bitget', price, timestamp=timestamp)
                return



            if 'data' in data:
                ticker_data = data['data']
                # Bitget может возвращать список или объект
                if isinstance(ticker_data, list):
                    for item in ticker_data:
                        symbol = item.get('instId', '')
                        price = float(item.get('last', 0)) or float(item.get('lastPr', 0))
                        
                        # Check for mark price in list item
                        mark = item.get('markPrice')
                        if mark and symbol:
                             try:
                                 mark_price = float(mark)
                                 if mark_price > 0:
                                     token_name = self.bitget_symbol_to_token.get(symbol)
                                     if token_name:
                                         self._update_token_price(token_name, 'bitget_fair', mark_price)
                             except (TypeError, ValueError):
                                 pass
                        
                        if price > 0 and symbol:
                             token_name = self.bitget_symbol_to_token.get(symbol)
                             if token_name:
                                 self._update_token_price(token_name, 'bitget', price)
                else:
                     symbol = ticker_data.get('instId', '')
                     price = float(ticker_data.get('last', 0)) or float(ticker_data.get('lastPr', 0))
                     
                     # Check for mark price
                     # Check for mark price
                     mark = ticker_data.get('markPrice')
                     if mark:
                         try:
                             mark_price = float(mark)
                             if mark_price > 0 and symbol:
                                 token_name = self.bitget_symbol_to_token.get(symbol)
                                 if token_name:
                                     # print(f"[DEBUG] Bitget Fair UPDATE: {token_name} -> {mark_price}")
                                     self._update_token_price(token_name, 'bitget_fair', mark_price)
                         except (TypeError, ValueError):
                             pass
                             
                     if price > 0 and symbol:
                         token_name = self.bitget_symbol_to_token.get(symbol)
                         if token_name:
                             self._update_token_price(token_name, 'bitget', price)

        except Exception as e:
            logger.error(f"Bitget error: {e}")

    def _handle_bitget_spot_message(self, data):
        """Обрабатывает сообщения от Bitget Spot"""
        try:
            if not isinstance(data, dict):
                return

            arg = data.get('arg', {})
            channel = arg.get('channel')
            
            if channel == 'trade':
                trade_list = data.get('data', [])
                for trade_data in trade_list:
                    symbol = trade_data.get('instId', '')
                    price_val = trade_data.get('price') or trade_data.get('p')
                    
                    ts_raw = trade_data.get('ts')
                    timestamp = None
                    if ts_raw:
                        try:
                            timestamp = float(ts_raw) / 1000.0
                        except (TypeError, ValueError):
                            pass
                    
                    if symbol and price_val:
                        try:
                            price = float(price_val)
                            if price > 0:
                                token_name = self.bitget_spot_symbol_to_token.get(symbol)
                                if token_name:
                                    self._update_token_price(token_name, 'bitget_spot', price, timestamp=timestamp)
                        except (TypeError, ValueError):
                            pass
                return

            if 'data' in data:
                ticker_data_list = data['data']
                if isinstance(ticker_data_list, list):
                    for item in ticker_data_list:
                        symbol = item.get('instId', '')
                        price_val = item.get('lastPr') or item.get('last')
                        
                        if symbol and price_val:
                            try:
                                price = float(price_val)
                                if price > 0:
                                    token_name = self.bitget_spot_symbol_to_token.get(symbol)
                                    if token_name:
                                        self._update_token_price(token_name, 'bitget_spot', price)
                            except (TypeError, ValueError):
                                pass

        except Exception as e:
            logger.error(f"Bitget Spot error: {e}")

    def _handle_gate_spot_message(self, data, connection_key=None):
        """Обрабатывает сообщения от Gate Spot"""
        try:
            if not isinstance(data, dict):
                return
            
            channel = data.get('channel')
            if channel == 'spot.ping':
                if connection_key and connection_key in self.exchange_connections:
                    asyncio.create_task(self.exchange_connections[connection_key].send_json({"time": int(time.time()), "channel": "spot.pong"}))
                return
            
            if not channel:
                return
            
            # Log subscribe events or errors
            if data.get('error') or data.get('event') == 'subscribe':
                logger.info(f"Gate Spot SUB/ERR: {data}")
            
            if channel == 'spot.trades' and data.get('event') == 'update':
                trades = data.get('result', [])
                if isinstance(trades, list):
                    for trade in trades:
                        symbol = trade.get('currency_pair')
                        price_val = trade.get('price')
                        ts_raw = trade.get('create_time_ms')
                        timestamp = None
                        if ts_raw:
                            try:
                                timestamp = float(ts_raw) / 1000.0
                            except: pass
                            
                        if symbol and price_val:
                            try:
                                price = float(price_val)
                                if price > 0:
                                    token_name = self.gate_spot_symbol_to_token.get(symbol)
                                    if token_name:
                                        self._update_token_price(token_name, 'gate_spot', price, timestamp=timestamp)
                            except: pass
                return
                
            if channel == 'spot.tickers' and data.get('event') == 'update':
                result = data.get('result')
                # print(f"[DEBUG] Gate Spot DATA: {str(data)[:200]}")
                if result:
                    items = result if isinstance(result, list) else [result]
                    for item in items:
                        symbol = item.get('currency_pair')
                        price_val = item.get('last')
                        if symbol and price_val:
                            try:
                                price = float(price_val)
                                if price > 0:
                                    token_name = self.gate_spot_symbol_to_token.get(symbol)
                                    if token_name:
                                        # print(f"[DEBUG] Gate Spot UPDATE: {token_name} -> {price}")
                                        self._update_token_price(token_name, 'gate_spot', price)
                                    else:

                                        # Only log once per unknown symbol to avoid spam
                                        if symbol not in self._unknown_symbols_logged:
                                            self._unknown_symbols_logged.add(symbol)
                                            logger.warning(f"Gate Spot mapping missing for {symbol}. Token map size: {len(self.gate_spot_symbol_to_token)}")
                                            # if len(self.gate_spot_symbol_to_token) > 0:
                                                # logger.info(f"Example keys: {list(self.gate_spot_symbol_to_token.keys())[:5]}")
                            except: pass
                return
        except Exception as e:
            logger.error(f"Gate Spot error: {e}", exc_info=True)
            pass
            
        if data.get('event') == 'subscribe':
             logger.info(f"Gate Spot SUB result: {data}")

    def _handle_mexc_spot_message(self, data, connection_key=None):
        """Обрабатывает сообщения от MEXC Spot (Protobuf decoded или JSON)"""
        try:
            if isinstance(data, dict):
                if data.get("method") == "ping":
                    if connection_key and connection_key in self.exchange_connections:
                        asyncio.create_task(self.exchange_connections[connection_key].send_json({"method": "pong"}))
                    return
            # 1. Проверяем, является ли это decoded wrapper (от Protobuf)
            # data будет словарем, если мы его уже декодировали в _handle_exchange_message
            if isinstance(data, dict) and 'channel' in data and 'data' in data:
                # Это данные сделок из Protobuf (wrapper)
                wrapper = data
                # Символ находится в channel: spot@public.aggre.deals.v3.api.pb@100ms@BTCUSDT
                channel_name = wrapper.get('channel', '')
                symbol_raw = channel_name.split('@')[-1] if '@' in channel_name else ''
                
                deals_data = wrapper.get('data')
                # deals_data should be bytes (nested protobuf)
                if not deals_data:
                    return
                
                # [DEBUG] Log deals_data length
                # print(f"[DEBUG] MEXC Spot: deals_data len={len(deals_data)} bytes for {symbol_raw}")
                
                # Decode deals from the nested bytes
                deals_result = decode_aggre_deals(deals_data)
                deals_list = deals_result.get('deals', [])
                
                # [DEBUG] Show how many deals and first symbol  
                # if deals_list:
                #     first_price = deals_list[0].get('p', 'N/A')
                #     print(f"[DEBUG] MEXC Spot: {symbol_raw} price={first_price}")

                # Извлекаем время из обертки (MEXC Spot protobuf wrapper timestamp в мс)
                ts_raw = wrapper.get('timestamp')
                timestamp = float(ts_raw) / 1000.0 if ts_raw else None

                for deal in deals_list:
                    price_str = deal.get('p')
                    
                    if price_str:
                        try:
                            price = float(price_str)
                            
                            # symbol_raw уже извлечен из channel выше (например, BTCUSDT)
                            if symbol_raw:
                                # Сначала пробуем как есть (BTCUSDT)
                                token_name = self.mexc_spot_symbol_to_token.get(symbol_raw)
                                
                                # Если не нашли, пробуем добавить подчеркивание (BTC_USDT)
                                if not token_name and 'USDT' in symbol_raw:
                                    # BTCUSDT -> BTC_USDT
                                    normalized = symbol_raw.replace('USDT', '_USDT')
                                    token_name = self.mexc_spot_symbol_to_token.get(normalized)
                                
                                if token_name:
                                    self._update_token_price(token_name, 'mexc_spot', price, timestamp=timestamp)
                                    # [DEBUG] Success
                                    # if token_name == 'BTC':
                                    #    print(f"[DEBUG] MEXC Spot UPDATE: BTC -> {price}")
                                else:
                                    # [DEBUG] Log missing token
                                    if 'BTC' in symbol_raw or 'ETH' in symbol_raw:
                                        print(f"[DEBUG] MEXC Spot MISSING MAP: {symbol_raw}, tried also: {symbol_raw.replace('USDT', '_USDT')}")
                                        print(f"[DEBUG] Available keys sample: {list(self.mexc_spot_symbol_to_token.keys())[:10]}")
                        except (ValueError, TypeError):
                            pass
                return


            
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
    
    def _handle_gate_message(self, data, connection_key=None):
        """Обрабатывает сообщения от Gate.io"""
        try:
            # print(f"[DEBUG] Gate Futures MSG: {str(data)[:100]}") # Temp diagnostic
            channel = data.get('channel')
            if channel == 'futures.ping':
                if connection_key and connection_key in self.exchange_connections:
                    asyncio.create_task(self.exchange_connections[connection_key].send_json({"time": int(time.time()), "channel": "futures.pong"}))
                return

            if channel == 'futures.trades':
                trades = data.get('result') or data.get('data', [])
                if not isinstance(trades, list): trades = [trades]
                for trade in trades:
                    contract = trade.get('contract') or trade.get('symbol')
                    if contract:
                        price_str = trade.get('price') or trade.get('p')
                        
                        # ✅ ИЗВЛЕКАЕМ ВРЕМЯ СДЕЛКИ
                        ts_raw = trade.get('create_time_ms') or trade.get('t')
                        timestamp = None
                        if ts_raw:
                            try:
                                timestamp = float(ts_raw) / 1000.0
                            except (TypeError, ValueError):
                                pass
                        elif trade.get('create_time'):
                             try:
                                timestamp = float(trade.get('create_time'))
                             except (TypeError, ValueError):
                                pass
                        
                        if price_str:
                            token_name = self.gate_symbol_to_token.get(contract)
                            if token_name:
                                try:
                                    price = float(price_str)
                                    if price > 0:
                                        # print(f"[DEBUG] Gate Futures UPDATE: {token_name} -> {price}")
                                        self._update_token_price(token_name, 'gate', price, timestamp=timestamp)
                                except (TypeError, ValueError):
                                    pass
                return

            items = []
            if isinstance(data.get('result'), list):
                items = data['result']
            elif isinstance(data.get('result'), dict):
                items = [data['result']]
            elif isinstance(data.get('data'), list):
                items = data['data']
            elif isinstance(data.get('data'), dict):
                items = [data['data']]
            
            for ticker in items:
                symbol = ticker.get('contract') or ticker.get('symbol')
                price_str = ticker.get('last') or ticker.get('last_price')
                mark_price_str = ticker.get('mark_price')
                
                # ✅ ИЗВЛЕКАЕМ ВРЕМЯ ТИКЕРА
                # Gate.io futures tickers use 'update_time_ms' or 'time_ms'
                ts_raw = ticker.get('update_time_ms') or ticker.get('time_ms')
                timestamp = float(ts_raw) / 1000.0 if ts_raw else None

                if symbol:
                    token_name = self.gate_symbol_to_token.get(symbol)
                    if not token_name:
                        continue
                        
                    if price_str:
                        try:
                            price = float(price_str)
                            if price > 0:
                                self._update_token_price(token_name, 'gate', price, timestamp=timestamp)
                        except (TypeError, ValueError):
                            pass
                            
                    if mark_price_str:
                        try:
                            mark_price = float(mark_price_str)
                            if mark_price > 0:
                                # print(f"[DEBUG] Gate Fair UPDATE: {token_name} -> {mark_price}")
                                self._update_token_price(token_name, 'gate_fair', mark_price, timestamp=timestamp)
                        except (TypeError, ValueError):
                            pass
        except Exception as e:
            logger.error(f"Gate error: {e}")

    def _handle_bingx_message(self, data, connection_key=None):
        """Обрабатывает сообщения от BingX"""
        try:
            if data.get('dataType') == 'Ping':
                if connection_key and connection_key in self.exchange_connections:
                    asyncio.create_task(self.exchange_connections[connection_key].send_json({"dataType": "Pong"}))
                return
            
            # Diagnostic for BingX (errors only)
            if data.get('code') is not None and data.get('code') != 0:
                # Silence "symbol not supported" errors (commonly due to spot-only tokens)
                if data.get('code') == 80015:
                    return
                logger.warning(f"BingX error/info: {data}")
                return
            
            dataType = data.get('dataType', '')
            ticker_data = data.get('data')
            
            if not ticker_data or not dataType:
                return
            
            # Extract symbol and handle different channels
            if '@' in dataType:
                symbol = dataType.split('@')[0]
                token_name = self.bingx_symbol_to_token.get(symbol)
                if not token_name:
                    return

                if '@ticker' in dataType:
                    if isinstance(ticker_data, dict):
                        price_str = ticker_data.get('c')
                        # ✅ ИЗВЛЕКАЕМ ВРЕМЯ ТИКЕРА
                        ts_raw = ticker_data.get('T') # BingX tickers use 'T' for timestamp
                        timestamp = float(ts_raw) / 1000.0 if ts_raw else None

                        if price_str:
                            try:
                                price = float(price_str)
                                if price > 0:
                                    self._update_token_price(token_name, 'bingx', price, timestamp=timestamp)
                            except: pass
                elif '@markPrice' in dataType:
                    if isinstance(ticker_data, dict):
                        price_str = ticker_data.get('p')
                        # ✅ ИЗВЛЕКАЕМ ВРЕМЯ МАРК-ЦЕНЫ
                        ts_raw = ticker_data.get('T') # BingX markPrice uses 'T' for timestamp
                        timestamp = float(ts_raw) / 1000.0 if ts_raw else None

                        if price_str:
                            try:
                                price = float(price_str)
                                if price > 0:
                                    self._update_token_price(token_name, 'bingx_fair', price, timestamp=timestamp)
                            except: pass
                elif '@trade' in dataType:
                    trades = ticker_data if isinstance(ticker_data, list) else [ticker_data]
                    if trades:
                        # ✅ ИЗВЛЕКАЕМ ВРЕМЯ
                        ts_raw = trades[-1].get('T') or trades[-1].get('t')
                        timestamp = float(ts_raw) / 1000.0 if ts_raw else None

                        # Grab the latest trade price
                        p_last = trades[-1].get('p')
                        if p_last:
                            try:
                                price = float(p_last)
                                if price > 0:
                                    # print(f"[DEBUG] BingX Trade UPDATE: {token_name} -> {price}")
                                    self._update_token_price(token_name, 'bingx', price, timestamp=timestamp)
                            except: pass
        except Exception as e:
            logger.error(f"BingX error: {e}")

    def _handle_bingx_spot_message(self, data, connection_key=None):
        """Обрабатывает сообщения от BingX Spot"""
        try:
            if not isinstance(data, dict):
                logger.warning(f"[DEBUG] BingX Spot: received non-dict message: {type(data)}")
                return
            
            # Логируем первые несколько сообщений для диагностики
            if not hasattr(self, '_bingx_spot_msg_count'):
                self._bingx_spot_msg_count = 0
            
            if self._bingx_spot_msg_count < 5:
                logger.info(f"[DEBUG] BingX Spot message #{self._bingx_spot_msg_count}: {str(data)[:200]}")
                self._bingx_spot_msg_count += 1
            
            # Handle Ping/Pong if embedded
            if data.get('ping'):
                 if connection_key and connection_key in self.exchange_connections:
                     asyncio.create_task(self.exchange_connections[connection_key].send_json({"pong": data['ping']}))
                 return

            # Handle subscription responses
            if data.get('code') == 0 and 'msg' in data and 'data' not in data:
                # Successful subscription response
                return
            
            if data.get('code') and data.get('code') != 0:
                # Error response - log only first few
                if self._bingx_spot_msg_count < 10:
                    logger.warning(f"[DEBUG] BingX Spot error: {data}")
                return

            if 'data' not in data:
                if self._bingx_spot_msg_count < 10:
                    logger.warning(f"[DEBUG] BingX Spot: message without 'data' field: {data}")
                return
                
            data_field = data.get('data')
            dataType = data.get('dataType', '')
            
            # BingX Spot message format: {"code":0,"data":{...},"dataType":"BTC-USDT@trade"}
            # (NOT "spot.trade.BTC-USDT" - that was wrong!)
            
            if '@trade' in dataType:
                 trade_data = data_field
                 symbol = trade_data.get('s', '')
                 price_str = trade_data.get('p')
                 ts_raw = trade_data.get('T') # Trade time
                 timestamp = None
                 if ts_raw:
                     try:
                         timestamp = float(ts_raw) / 1000.0
                     except: pass
                     
                 if symbol and price_str:
                     try:
                         price = float(price_str)
                         if price > 0:
                             token_name = self.bingx_spot_symbol_to_token.get(symbol)
                             if token_name:
                                 self._update_token_price(token_name, 'bingx_spot', price, timestamp=timestamp)
                                 if self._bingx_spot_msg_count < 10:
                                     logger.info(f"[DEBUG] BingX Spot price update: {token_name} = {price}")
                             else:
                                 if self._bingx_spot_msg_count < 10:
                                     logger.warning(f"[DEBUG] BingX Spot: unknown symbol {symbol}")
                     except: pass
                     
        except Exception as e:
            logger.error(f"BingX Spot error: {e}")
    
    def _update_token_price(self, token_name, exchange, price, timestamp=None, liquidity=None):
        """
        ОПТИМИЗИРОВАННОЕ обновление цены токена
        
        Args:
            token_name: имя токена (например, 'BTC', 'ETH')
            exchange: биржа ('binance', 'mexc', 'bybit', 'okx', 'bitget')
            price: цена токена
            timestamp: время сделки (если None, используется текущее время)
        
        Обрабатывает только реальные изменения цен, игнорируя дублирующие тики.
        Это снижает нагрузку в 5-10 раз!
        """
        # Игнорируем обновления от невидимых бирж (первая проверка для экономии ресурсов)
        if not self.exchange_visibility.get(exchange, True):
            return
        
        # ✅ НОВОЕ: Автоматическая коррекция размерности (1000x, 1000000x)
        # Если цена сильно отличается от уже существующих для этого токена, пробуем нормализовать
        try:
            token_price_dict = self.price_data.get(token_name, {})
            # Берем любую другую существующую цену для сравнения
            other_prices = [p for k, p in token_price_dict.items() if p and k != exchange and not k.endswith('_time') and math.isfinite(p)]
            if other_prices:
                ref_price = other_prices[0]
                ratio = price / ref_price
                for factor in [1000, 1000000]:
                    if 0.8 <= (ratio / factor) <= 1.2:
                        price /= factor
                        # logger.debug(f"Normalized {token_name} on {exchange}: divided by {factor}")
                        break
                    elif 0.8 <= (ratio * factor) <= 1.2:
                        price *= factor
                        # logger.debug(f"Normalized {token_name} on {exchange}: multiplied by {factor}")
                        break
        except: pass

        if exchange.endswith('_spot'):
            pass # Removed debug prints
            
            
        # ✅ ЗАЩИТА: Игнорируем нулевые, отрицательные или некорректные цены
        if price <= 0 or not math.isfinite(price):
            return
        
        # Пропускаем токены из черного списка
        if self.is_blacklisted(token_name):
            return
        
        # ✅ ИСПОЛЬЗУЕМ ПЕРЕДАННОЕ ВРЕМЯ ИЛИ ТЕКУЩЕЕ
        current_time = timestamp if timestamp is not None else time.time()
        
        if token_name not in self.price_data:
            self.price_data[token_name] = {
                'mexc': None, 'mexc_fair': None, 'mexc_spot': None,
                'binance': None, 'binance_fair': None,
                'bybit': None, 'bybit_fair': None,
                'okx': None, 'okx_fair': None,
                'bitget': None, 'bitget_fair': None, 'bitget_spot': None,
                'gate': None, 'gate_fair': None, 'gate_spot': None,
                'bingx': None, 'bingx_fair': None,
                'dex': None,
                'last_update': current_time
            }
        
        old_price = self.price_data[token_name].get(exchange)
        
        # Важно фиксировать каждый тик даже при одинаковой цене
        price_changed = old_price != price
        
        # Цена изменилась - обновляем всё
        self.price_data[token_name][exchange] = price
        self.price_data[token_name]['last_update'] = current_time
        
        # ✅ НОВОЕ: Сохраняем ликвидность если передана
        if liquidity is not None:
            self.price_data[token_name]['dex_liquidity'] = liquidity
        
        # ✅ НОВОЕ: Обновляем NumPy матрицу
        if token_name in self.token_to_idx and exchange in self.ex_to_idx:
            t_idx = self.token_to_idx[token_name]
            e_idx = self.ex_to_idx[exchange]
            self.price_matrix[t_idx, e_idx] = price
        
        # Формируем аргументы для истории
        history_kwargs = {f"{exchange}_price": price}
        if exchange == 'dex' and liquidity is not None:
            history_kwargs['dex_liquidity'] = liquidity
            
        # ✅ ПЕРЕДАЕМ ВРЕМЯ В update_history
        self.update_history(token_name, timestamp=current_time, **history_kwargs)
        
        # ✅ НОВОЕ: Регистрация активного токена (нужно для трансляции на Веб-дашборд)
        if token_name not in self.monitored_tokens:
            self.monitored_tokens.add(token_name)
            
        # ✅ НОВОЕ: Трансляция сделки в Веб-сервер через callback (для графиков в реальном времени)
        if self.trade_callback:
            try:
                self.trade_callback(token_name, exchange, price, current_time, liquidity)
            except Exception as e:
                pass # Игнорируем ошибки в колбэке
        
        if price_changed:
            self._check_spreads_for_token(token_name, updated_exchange=exchange)
        
        # ✅ ОПТИМИЗАЦИЯ: В Pull Model мы не шлем каждое обновление цены в очередь.
        # GUI сам заберет актуальные цены из self.price_data по таймеру или after_idle.
        # Это убирает главный тормоз системы при большом количестве бирж.
        """
        try:
            self.gui_queue.put_nowait({
                'type': 'price_update',
                'token_name': token_name,
                'exchange': exchange,
                'price': price
            })
        except queue.Full:
            try:
                self.gui_queue.get_nowait()
            except queue.Empty:
                pass
        """

        try:
            if hasattr(self.parent_gui, "forward_chart_tick"):
                self.parent_gui.forward_chart_tick(token_name, exchange, price, time.time())
        except Exception as exc:
            logger.debug("Chart stream forward failed for %s: %s", token_name, exc)

        try:
            if hasattr(self.parent_gui, "notify_table_update"):
                # Уведомляем таблицу о необходимости обновления
                self.parent_gui.notify_table_update(token_name)
        except Exception as exc:
            logger.debug("Table update notification failed for %s: %s", token_name, exc)

        # ✅ НОВОЕ: Отправка данных внешним потребителям (Веб-сервер)
        if self.trade_callback:
            try:
                # Передаем снапшот сделки
                self.trade_callback(token_name, exchange, price, current_time, liquidity=liquidity)
            except Exception as e:
                logger.error(f"Trade callback error: {e}")
    
    def _update_spread_history(self, token_name, ex1, ex2, spread):
        """
        ОПТИМИЗИРОВАННОЕ обновление истории спредов через deque
        """
        if token_name not in self.spread_history:
            self.spread_history[token_name] = {}
        
        pair_key = tuple(sorted([ex1, ex2]))
        
        if pair_key not in self.spread_history[token_name]:
            # maxlen=120 (2 минуты при 1 тике в сек) - достаточно для окна в 60с
            self.spread_history[token_name][pair_key] = deque(maxlen=120)
        
        history = self.spread_history[token_name][pair_key]
        # ✅ FIX: Сохраняем РЕАЛЬНЫЙ спред (со знаком), чтобы правильно считать изменение (дельту)
        history.append((time.time(), spread))
    
    def _check_spread_change(self, token_name, ex1, ex2, current_spread, window=None, threshold=None):
        """
        ОПТИМИЗИРОВАННАЯ проверка изменения спреда через deque
        """
        current_time = time.time()
        pair_key = tuple(sorted([ex1, ex2]))
        
        history = self.spread_history.get(token_name, {}).get(pair_key)
        # ✅ FIX: Нужно хотя бы 2 точки в истории, чтобы было с чем сравнивать (избегаем алерта при запуске)
        if not history or len(history) < 2:
            return False, None, None, None
        
        target_window = window if window is not None else self.spread_change_window
        target_threshold = threshold if threshold is not None else self.spread_change_threshold
        
        window_start = current_time - target_window
        
        # ✅ ОПТИМИЗАЦИЯ: Ищем с КОНЦА истории (новые данные), так как обычно окно небольшое (5-60с)
        # Это в десятки раз быстрее, чем перебирать всю историю с начала
        old_spread = None
        for ts, spread in reversed(history):
            if ts <= window_start:
                old_spread = spread
                break
            
        if old_spread is None:
            # Если окно больше чем вся история, берем самый старый элемент
            old_spread = history[0][1] if history else None
            
        if old_spread is None:
            return False, None, None, None
        
        # ✅ FIX: Alert on ANY change (increase OR decrease)
        # We use current_spread and old_spread directly, NOT their absolute values first,
        # to correctly capture "flips" (e.g. from -10% to +10% is a 20% change).
        spread_change = abs(current_spread - old_spread)
        
        if spread_change >= target_threshold:
            return True, old_spread, current_spread, spread_change
        
        return False, None, None, None
    
    def _check_spread_change_cooldown(self, token_name, ex1, ex2, alert_id=None, cooldown_val=None):
        """
        NEW: Checks cooldown for spread change alert
        
        Returns:
            bool: True if alert can be sent, False if cooldown is active
        """
        current_time = time.time()
        # Добавляем alert_id в ключ, чтобы разные правила алертов работали независимо
        pair_key = (token_name, tuple(sorted([ex1, ex2])), alert_id)
        
        target_cooldown = cooldown_val if cooldown_val is not None else self.spread_change_cooldown
        
        last_alert_time = self.spread_change_alert_timestamps.get(pair_key, 0)
        time_since_last = current_time - last_alert_time
        
        if time_since_last < target_cooldown:
            # logger.debug(f"Spread change cooldown active for {token_name} ({ex1} vs {ex2}) rule {alert_id}: {time_since_last:.1f}s / {target_cooldown}s")
            return False
        
        # Обновляем timestamp последнего алерта
        self.spread_change_alert_timestamps[pair_key] = current_time
        return True
    
    def _check_spreads_for_token(self, token_name, updated_exchange=None):
        """
        ВЕКТОРНАЯ проверка спредов для токена через NumPy
        """
        if self.is_blacklisted(token_name) or self._should_exclude_token(token_name):
            return
        
        t_idx = self.token_to_idx.get(token_name)
        if t_idx is None or self.price_matrix is None:
            return

        # Получаем все цены для этого токена из матрицы
        token_prices = self.price_matrix[t_idx]
        
        # Индексы доступных цен (не NaN)
        valid_mask = ~np.isnan(token_prices)
        valid_indices = np.where(valid_mask)[0]
        
        if len(valid_indices) < 2:
            return

        # Если указана обновившаяся биржа, проверяем только пары с ней
        if updated_exchange and updated_exchange in self.ex_to_idx:
            u_idx = self.ex_to_idx[updated_exchange]
            if not valid_mask[u_idx]:
                return
                
            updated_price = token_prices[u_idx]
            
            # Векторный расчет спредов для всех остальных бирж
            other_indices = valid_indices[valid_indices != u_idx]
            if len(other_indices) == 0:
                return
                
            other_prices = token_prices[other_indices]
            spreads = ((other_prices - updated_price) / updated_price) * 100
            
            # Проверка алертов для каждой пары
            for i, other_idx in enumerate(other_indices):
                other_exchange = self.exchange_list[other_idx]
                spread = spreads[i]
                
                # ✅ ОПТИМИЗАЦИЯ: Пропускаем пары с очень малым спредом
                # Если абсолютный спред < 0.5%, не делаем ничего (ни истории, ни алертов)
                # Это снижает нагрузку в разы для стабильных пар
                if abs(spread) < 0.5:
                    continue
                
                # Обновляем историю спредов
                self._update_spread_history(token_name, updated_exchange, other_exchange, spread)
                
                # Логика алертов
                self._process_alert_logic(token_name, updated_exchange, other_exchange, spread, updated_price, other_prices[i])
        else:
            # Полная проверка всех пар (редко)
            for i in range(len(valid_indices)):
                for j in range(i + 1, len(valid_indices)):
                    idx1, idx2 = valid_indices[i], valid_indices[j]
                    ex1, ex2 = self.exchange_list[idx1], self.exchange_list[idx2]
                    p1, p2 = token_prices[idx1], token_prices[idx2]
                    
                    spread = ((p2 - p1) / p1) * 100
                    
                    # ✅ ОПТИМИЗАЦИЯ: Пропускаем пары с малым спредом
                    if abs(spread) < 0.5:
                        continue
                    
                    self._update_spread_history(token_name, ex1, ex2, spread)
                    self._process_alert_logic(token_name, ex1, ex2, spread, p1, p2)

    def _process_alert_logic(self, token_name, ex1, ex2, spread, p1, p2):
        """Вспомогательный метод для обработки логики алертов"""
        abs_spread = abs(spread)
        should_alert = False
        alert_reason = ""
        alert_data = None
        
        if self.alert_mode == "absolute":
            if abs_spread >= self.spread_threshold:
                should_alert = True
                alert_reason = f"spread {abs_spread:.2f}% >= {self.spread_threshold}%"
        elif self.alert_mode == "change":
            # Проверяем все кастомные правила алертов
            for alert_cfg in self.custom_alerts:
                thresh = alert_cfg.get('threshold', 5.0)
                window = alert_cfg.get('window', 60)
                cooldown = alert_cfg.get('cooldown', 300)
                set1_expanded = alert_cfg.get('_s1', set())
                set2_expanded = alert_cfg.get('_s2', set())
                
                # Фильтрация по биржам (используем уже готовые сеты)
                if not self._is_exchange_match_fast(ex1, ex2, set1_expanded, set2_expanded):
                    continue
                
                set1 = alert_cfg.get('set1', [])
                set2 = alert_cfg.get('set2', [])
                
                # Уникальный ID правила для независимых кулдаунов
                # Добавляем хеш фильтров в ID, чтобы правила с одинаковым временем но разными биржами были независимы
                filter_hash = f"{sorted(set1)}_{sorted(set2)}"
                alert_id = f"custom_{thresh}_{window}_{filter_hash}"
                
                changed, old_spread, new_spread, change_amount = self._check_spread_change(
                    token_name, ex1, ex2, spread, window=window, threshold=thresh
                )
                
                if changed and self._check_spread_change_cooldown(token_name, ex1, ex2, alert_id, cooldown):
                    should_alert = True
                    alert_reason = f"spread increased +{change_amount:.2f}% (in last {window}s)"
                    alert_data = {
                        'delta': change_amount,
                        'window': window,
                        'threshold': thresh
                    }
                    break # Срабатывает первое подходящее правило
        elif self.alert_mode == "sigma":
            # ✅ НОВОЕ: Режим Sigma (Z-Score) через временнОе окно
            pair_key = tuple(sorted([ex1, ex2]))
            history = self.spread_history.get(token_name, {}).get(pair_key)
            
            if history and len(history) >= 10: # Минимум 10 точек для любой статистики
                current_time = time.time()
                window_start = current_time - self.sigma_history_window
                
                # Фильтруем историю по времени
                spread_vals = [h[1] for h in history if h[0] >= window_start]
                
                if len(spread_vals) >= 10:
                    # ✅ ОПТИМИЗАЦИЯ: Проверяем кеш статистики
                    cache_key = (token_name, ex1, ex2)
                    cached_stats = self.sigma_stats_cache.get(cache_key)
                    
                    # Используем кеш если он свежий (< 1 секунды)
                    if cached_stats and (current_time - cached_stats['timestamp']) < self.sigma_cache_ttl:
                        mean = cached_stats['mean']
                        std = cached_stats['std']
                    else:
                        # Пересчитываем статистику и кешируем
                        mean = np.mean(spread_vals)
                        std = np.std(spread_vals)
                        self.sigma_stats_cache[cache_key] = {
                            'mean': mean,
                            'std': std,
                            'timestamp': current_time
                        }
                    
                    # Фильтр шума (std floor) - не даем Z-score улетать в космос на микро-колебаниях
                    calc_std = max(std, self.sigma_noise_floor)
                    
                    z_score = (spread - mean) / calc_std
                    abs_change = abs(spread - mean)
                    
                    # Нас интересует сильное отклонение И значимое изменение в процентах
                    if abs(z_score) >= self.sigma_threshold and abs_change >= self.sigma_min_change:
                        if self._check_spread_change_cooldown(token_name, ex1, ex2, "sigma", 300):
                            should_alert = True
                            alert_reason = f"Sigma anomaly: Z={z_score:.2f} (Δ {abs_change:+.2f}%)"
                            alert_data = {
                                'mode': 'sigma',
                                'z_score': z_score,
                                'threshold': self.sigma_threshold,
                                'mean': mean,
                                'std': std
                            }
        
        # ✅ FIX: All alert actions (sound, open, log) are now centralized in check_spread_immediately
        # We always call it to allow state reset (hysteresis) even if should_alert is False.
        # But we pass force_alert=True if our internal logic (like "change" mode) decided to fire.
        self.check_spread_immediately(token_name, p1, p2, ex1, ex2, force_alert=should_alert, alert_data=alert_data)

    def _is_exchange_match_fast(self, ex1, ex2, s1, s2):
        """Быстрая проверка фильтров поиска по готовым сетам"""
        if not s1 and not s2:
            return True
        if s1 and not s2:
            return ex1 in s1 or ex2 in s1
        return (ex1 in s1 and ex2 in s2) or (ex2 in s1 and ex1 in s2)

    def _is_exchange_match(self, ex1, ex2, set1, set2):
        """Проверяет, подходят ли биржи под фильтры правила (медленная версия для совместимости)"""
        s1 = self._expand_exchange_group(set1)
        s2 = self._expand_exchange_group(set2)
        return self._is_exchange_match_fast(ex1, ex2, s1, s2)

    def _expand_exchange_group(self, group):
        """Расширяет алиасы групп бирж в список реальных имен"""
        if not group: return []
        expanded = set()
        for item in group:
            item_low = item.lower()
            if item_low == 'cex':
                expanded.update([ex for ex in self.exchange_list if ex != 'dex'])
            elif item_low == 'dex':
                expanded.add('dex')
            elif item_low == 'any':
                expanded.update(self.exchange_list)
            else:
                expanded.add(item)
        return expanded




