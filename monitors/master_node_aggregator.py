import asyncio
import json
import logging
import threading
import aiohttp
import ctypes
import os
import time
from typing import List, Dict

logger = logging.getLogger("master_aggregator")

class MasterNodeAggregator:
    """
    Клиент для сбора данных с нескольких мастер-нод (шардов).
    Подключается по WebSocket к каждой ноде и передает данные в GUI.
    """
    def __init__(self, gui_instance, node_urls: List[str]):
        self.gui = gui_instance
        self.node_urls = node_urls
        self.running = False
        self.loop = None
        self.thread = None
        self._connections = {} # {url: task}
        self.last_pause_check = 0
        self.is_paused = False
        
        # ✅ BUFFERING
        self._pending_updates = {} # {token_name: {prices: {...}, timestamp: ...}}
        self._buffer_lock = threading.Lock()

    def start(self):
        if self.running: return
        self.running = True
        self.thread = threading.Thread(target=self._run_event_loop, daemon=True)
        self.thread.start()
        logger.info(f"MasterNodeAggregator started with {len(self.node_urls)} nodes")

    def stop(self):
        self.running = False
        if self.loop:
            self.loop.call_soon_threadsafe(self.loop.stop)
        logger.info("MasterNodeAggregator stopping...")

    def _run_event_loop(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        
        # Запускаем коннекторы для каждой ноды
        for url in self.node_urls:
            ws_url = url.replace("http://", "ws://").replace("https://", "wss://") + "/ws"
            self.loop.create_task(self._connect_to_node(ws_url))
        
        # Запускаем цикл сброса буфера
        self.loop.create_task(self._flush_loop())
        
        self.loop.run_forever()

    def _check_pause(self):
        # Throttle ctypes checks to 20Hz (50ms)
        now = time.time()
        if now - self.last_pause_check < 0.05:
            return self.is_paused
        
        self.last_pause_check = now
        self.is_paused = False
        
        # 1. Check Scroll (Accessing GUI variable safely)
        try:
            last_scroll = getattr(self.gui, 'last_scroll_time', 0)
            if now - last_scroll < 0.2:
                self.is_paused = True
                return True
        except Exception:
            pass

        # 2. Check Window Drag/Hold
        try:
            fg_window = ctypes.windll.user32.GetForegroundWindow()
            if fg_window:
                pid = ctypes.c_ulong()
                ctypes.windll.user32.GetWindowThreadProcessId(fg_window, ctypes.byref(pid))
                if pid.value == os.getpid():
                    if ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000:
                        self.is_paused = True
        except Exception:
            pass
            
        return self.is_paused

    async def _flush_loop(self):
        """Периодический сброс накопленных обновлений в GUI"""
        while self.running:
            await asyncio.sleep(0.1) # 100мс: Баланс между скоростью алертов и нагрузкой на CPU
            
            if self._pending_updates:
                # Check Pause (DISABLED: We want alerts even when user interacts)
                # if self._check_pause():
                #     continue

                with self._buffer_lock:
                    batch = self._pending_updates.copy()
                    self._pending_updates.clear()
                
                if batch:
                    try:
                        # Обработка в фоновом потоке агрегатора, чтобы не вешать GUI
                        # Но GUI должен уметь это принимать
                        self.gui.handle_remote_batch_update(batch)
                    except Exception as e:
                        logger.error(f"Error flushing remote batch: {e}")

    async def _connect_to_node(self, url: str):
        """Подключение к конкретной ноде и обработка сообщений"""
        while self.running:
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.ws_connect(url, heartbeat=30) as ws:
                        logger.info(f"Connected to master node: {url}")
                        async for msg in ws:
                            if not self.running: break
                            
                            if msg.type == aiohttp.WSMsgType.TEXT:
                                try:
                                    payload = json.loads(msg.data)
                                    msg_type = payload.get("type")
                                    
                                    if msg_type == "spread_update":
                                        updates = payload.get("data", {})
                                        if updates:
                                            # ✅ ДОБАВЛЯЕМ В БУФЕР
                                            with self._buffer_lock:
                                                for token, data in updates.items():
                                                    if token not in self._pending_updates:
                                                        # Инициализируем структуру, добавляем extremes
                                                        self._pending_updates[token] = data
                                                        self._pending_updates[token]['_extremes'] = {}
                                                        
                                                        # Заполняем начальными экстремумами
                                                        if 'prices' in data:
                                                            for ex, price in data['prices'].items():
                                                                if price:
                                                                    self._pending_updates[token]['_extremes'][ex] = {'min': price, 'max': price}
                                                    else:
                                                        entry = self._pending_updates[token]
                                                        # Обновляем timestamp
                                                        entry['timestamp'] = data.get('timestamp')
                                                        
                                                        if 'prices' in data:
                                                            # Инициализируем extremes если нет (на всякий случай)
                                                            if '_extremes' not in entry:
                                                                entry['_extremes'] = {}
                                                                
                                                            current_prices = entry.setdefault('prices', {})
                                                            extremes = entry['_extremes']
                                                            
                                                            for ex, price in data['prices'].items():
                                                                if price is None: continue
                                                                
                                                                # Обновляем последнюю цену
                                                                current_prices[ex] = price
                                                                
                                                                # Обновляем экстремумы
                                                                if ex not in extremes:
                                                                    extremes[ex] = {'min': price, 'max': price}
                                                                else:
                                                                    if price < extremes[ex]['min']:
                                                                        extremes[ex]['min'] = price
                                                                    if price > extremes[ex]['max']:
                                                                        extremes[ex]['max'] = price
                                    
                                    elif msg_type == "high_spread":
                                        # ✅ Алерты пробрасываем немедленно и БЕЗОПАСНО через поток GUI
                                        try:
                                            self.gui.root.after(0, lambda p=payload: self.gui.handle_high_spread_alert(p))
                                        except Exception as e:
                                            logger.error(f"Error passing alert: {e}")
                                            
                                except Exception as e:
                                    logger.error(f"Error parsing node msg: {e}")
                            elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                                break
            except Exception as e:
                if self.running:
                    logger.warning(f"Connection lost to {url}, retrying in 5s... ({e})")
                    await asyncio.sleep(5)
            else:
                if self.running:
                    await asyncio.sleep(1)
