"""
MEXC Position Monitor Widget
Компактный виджет для отображения позиций и баланса в реальном времени для нескольких аккаунтов
"""

import tkinter as tk
from tkinter import ttk
import asyncio
import aiohttp
import json
import hmac
import hashlib
import time
import threading
import logging
import requests
from datetime import datetime
from config.account_manager import AccountManager

logger = logging.getLogger(__name__)


class PositionMonitorWidget:
    """Виджет мониторинга позиций MEXC для нескольких аккаунтов"""
    
    def __init__(self, parent, accounts, trader_window=None, always_on_top=False, on_config_change=None):
        self.parent = parent
        self.accounts = accounts  # Список словарей с конфигами аккаунтов
        self.trader_window = trader_window
        self.always_on_top = always_on_top
        self.on_config_change = on_config_change
        self.ws_url = "wss://contract.mexc.com/edge"
        self.account_manager = AccountManager()
        
        # Данные по аккаунтам
        self.accounts_data = {}
        for i, acc in enumerate(self.accounts):
            name = acc.get('name', f"Account {i+1}")
            self.accounts_data[name] = {
                'positions': {},
                'balance': 0.0,
                'status': 'Подключение...',
                'config': acc
            }
            
        # Кэш размеров контрактов
        self.contract_sizes = {}
        self._fetch_contract_details()
        
        # Создаем окно
        self.window = tk.Toplevel(parent)
        self.window.title("📊 MEXC Мониторинг позиций")
        self.window.geometry("400x350") # Чуть шире для отображения USDT
        self.window.configure(bg='#1a1a1a')
        self.window.resizable(False, True)
        
        # Устанавливаем поверх всех окон если нужно
        if self.always_on_top:
            self.window.attributes('-topmost', True)
        
        # UI элементы

        self.setup_ui()
        
        # Запускаем мониторинг для каждого аккаунта
        self.running = True
        self.threads = []
        for name in self.accounts_data:
            t = threading.Thread(target=self._monitor_account, args=(name,), daemon=True)
            t.start()
            self.threads.append(t)
        
        # Обработчик закрытия
        self.window.protocol("WM_DELETE_WINDOW", self.on_close)

    def _get_proxy_for_account(self, config):
        """
        Parse proxy string from config into requests/websockets format
        Returns: (requests_proxies, ws_proxy_url, ws_proxy_auth)
        """
        proxy_str = config.get('proxy', '')
        if not proxy_str:
            return None, None, None
            
        try:
            import re
            # Format: ip:port:user:pass or protocol://user:pass@ip:port
            
            # 1. Try simple format: ip:port:user:pass
            match_simple = re.match(r'^(?P<host>[^:]+):(?P<port>\d+):(?P<user>[^:]+):(?P<pass>.+)$', proxy_str)
            if match_simple:
                host = match_simple.group('host')
                port = match_simple.group('port')
                user = match_simple.group('user')
                password = match_simple.group('pass')
                
                proxy_url = f"http://{user}:{password}@{host}:{port}"
                requests_proxies = {
                    "http": proxy_url,
                    "https": proxy_url
                }
                
                ws_proxy_url = f"http://{host}:{port}"
                ws_proxy_auth = (user, password)
                
                return requests_proxies, ws_proxy_url, ws_proxy_auth

            # 2. Try standard URL format
            if '://' in proxy_str:
                # requests handles standard URLs well
                requests_proxies = {
                    "http": proxy_str,
                    "https": proxy_str
                }
                
                # For websockets we need to parse it
                from urllib.parse import urlparse
                parsed = urlparse(proxy_str)
                
                ws_proxy_url = f"{parsed.scheme}://{parsed.hostname}:{parsed.port}"
                ws_proxy_auth = None
                if parsed.username and parsed.password:
                    ws_proxy_auth = (parsed.username, parsed.password)
                    
                return requests_proxies, ws_proxy_url, ws_proxy_auth
                
            return None, None, None
            
        except Exception as e:
            logger.error(f"Error parsing proxy '{proxy_str}': {e}")
            return None, None, None
    
    def _fetch_contract_details(self):
        """Получение размеров контрактов с API"""
        try:
            url = "https://contract.mexc.com/api/v1/contract/detail"
            resp = requests.get(url, timeout=5)
            if resp.status_code == 200:
                data = resp.json()
                if data.get('success'):
                    for item in data.get('data', []):
                        symbol = item.get('symbol')
                        size = float(item.get('contractSize', 1))
                        self.contract_sizes[symbol] = size
            logger.info(f"Loaded {len(self.contract_sizes)} contract sizes")
        except Exception as e:
            logger.error(f"Failed to fetch contract details: {e}")

    def setup_ui(self):
        """Создание интерфейса"""
        # Заголовок
        title_label = tk.Label(
            self.window,
            text="📊 Монитор мульти-аккаунтов",
            font=('Arial', 11, 'bold'),
            bg='#1a1a1a',
            fg='#ffffff'
        )
        title_label.pack(pady=10)
        
        # Общий баланс
        self.total_balance_label = tk.Label(
            self.window,
            text="Общий баланс: $0.00",
            font=('Arial', 10, 'bold'),
            bg='#1a1a1a',
            fg='#00ff00'
        )
        self.total_balance_label.pack(pady=5)
        
        # Кнопка Close All
        self.close_all_button = tk.Button(
            self.window,
            text="🔴 Закрыть все позиции (цикл)",
            font=('Arial', 9, 'bold'),
            bg='#aa0000',
            fg='#ffffff',
            activebackground='#cc0000',
            activeforeground='#ffffff',
            relief=tk.FLAT,
            cursor='hand2',
            command=self.close_all_positions
        )
        self.close_all_button.pack(pady=5, padx=10, fill=tk.X)
        
        # Позиции
        positions_frame = tk.Frame(self.window, bg='#1a1a1a')
        positions_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)
        
        canvas = tk.Canvas(positions_frame, bg='#1a1a1a', highlightthickness=0)
        scrollbar = ttk.Scrollbar(positions_frame, orient="vertical", command=canvas.yview)
        
        self.scrollable_frame = tk.Frame(canvas, bg='#1a1a1a')
        self.scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=self.scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        
        # Статус-бар (общий)
        self.status_label = tk.Label(
            self.window,
            text="Инициализация...",
            font=('Arial', 8),
            bg='#0a0a0a',
            fg='#888888'
        )
        self.status_label.pack(fill=tk.X, side=tk.BOTTOM)

    def _monitor_account(self, account_name):
        """Поток мониторинга для одного аккаунта"""
        acc_data = self.accounts_data[account_name]
        config = acc_data['config']
        api_key = config.get('api_key')
        secret_key = config.get('secret_key')
        
        if not api_key or not secret_key:
            acc_data['status'] = 'Нет ключей API'
            return

        # 1. Начальные данные через REST
        self._fetch_rest_data(account_name)
        
        # 2. WebSocket цикл
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        
        while self.running:
            try:
                loop.run_until_complete(self._connect_ws(account_name))
            except Exception as e:
                logger.error(f"WS error for {account_name}: {e}")
                acc_data['status'] = 'Переподключение...'
                time.sleep(5)

    def _fetch_rest_data(self, account_name):
        """Получение данных через REST API для конкретного аккаунта"""
        try:
            acc_data = self.accounts_data[account_name]
            config = acc_data['config']
            api_key = config.get('api_key')
            secret_key = config.get('secret_key')
            
            timestamp = int(time.time() * 1000)
            sign_string = api_key + str(timestamp)
            signature = hmac.new(
                secret_key.encode('utf-8'),
                sign_string.encode('utf-8'),
                hashlib.sha256
            ).hexdigest()
            
            headers = {
                'ApiKey': api_key,
                'Request-Time': str(timestamp),
                'Signature': signature,
                'Content-Type': 'application/json'
            }
            
            # Get proxy settings
            proxies, _, _ = self._get_proxy_for_account(config)
            
            # Баланс
            resp = requests.get("https://contract.mexc.com/api/v1/private/account/assets", headers=headers, proxies=proxies, timeout=10)
            if resp.status_code == 200:
                data = resp.json()
                if data.get('success') and data.get('data'):
                    for asset in data['data']:
                        if asset.get('currency') == 'USDT':
                            available = float(asset.get('availableBalance', 0))
                            frozen = float(asset.get('frozenBalance', 0))
                            acc_data['balance'] = available + frozen
                            break
            
            # Позиции
            resp = requests.get("https://contract.mexc.com/api/v1/private/position/open_positions", headers=headers, proxies=proxies, timeout=10)
            if resp.status_code == 200:
                data = resp.json()
                if data.get('success') and data.get('data'):
                    acc_data['positions'] = {}
                    for pos in data['data']:
                        vol = float(pos.get('holdVol', 0))
                        if vol > 0:
                            symbol = pos.get('symbol')
                            acc_data['positions'][symbol] = pos
            
            self.window.after(0, self._refresh_ui)
        except Exception as e:
            logger.error(f"REST error for {account_name}: {e}")

    async def _connect_ws(self, account_name):
        """Подключение к WebSocket для аккаунта (aiohttp + proxy)"""
        acc_data = self.accounts_data[account_name]
        config = acc_data['config']
        api_key = config.get('api_key')
        secret_key = config.get('secret_key')
        
        # Get proxy settings
        _, ws_proxy_url, ws_proxy_auth = self._get_proxy_for_account(config)
        
        # aiohttp supports proxy directly in ws_connect
        # ws_proxy_url should be like "http://user:pass@host:port" or "http://host:port"
        # If we have auth separately, we might need to construct the URL or pass headers?
        # aiohttp 'proxy' param takes a URL string. Auth can be in URL or via proxy_auth param (BasicAuth).
        
        proxy_url = ws_proxy_url
        proxy_auth = None
        
        if ws_proxy_auth:
            # ws_proxy_auth is (user, pass)
            # aiohttp expects BasicAuth object or we can put it in URL
            # Let's put it in URL if not already there, OR use aiohttp.BasicAuth
            # But wait, our _get_proxy_for_account returns separate auth if parsed from complex string
            # or if simple format was used.
            # Let's just construct the full proxy URL with auth for simplicity if possible,
            # OR use the proxy_auth param.
            proxy_auth = aiohttp.BasicAuth(login=ws_proxy_auth[0], password=ws_proxy_auth[1])
            
        # If proxy_url has auth inside, aiohttp handles it.
        
        try:
            async with aiohttp.ClientSession() as session:
                # Connect with proxy
                async with session.ws_connect(
                    self.ws_url, 
                    proxy=proxy_url, 
                    proxy_auth=proxy_auth,
                    heartbeat=20
                ) as ws:
                    
                    # Login
                    ts = int(time.time() * 1000)
                    sign = hmac.new(secret_key.encode('utf-8'), (api_key + str(ts)).encode('utf-8'), hashlib.sha256).hexdigest()
                    
                    login_cmd = {
                        "method": "login", 
                        "param": {
                            "apiKey": api_key, 
                            "reqTime": str(ts), 
                            "signature": sign
                        }
                    }
                    await ws.send_json(login_cmd)
                    
                    resp = await ws.receive()
                    if resp.type == aiohttp.WSMsgType.TEXT:
                        resp_data = json.loads(resp.data)
                        if resp_data.get('data') == 'success':
                            acc_data['status'] = 'Подключено'
                            if proxy_url:
                                logger.info(f"Connected {account_name} via proxy {proxy_url}")
                            self.window.after(0, self._refresh_ui)
                        else:
                            logger.error(f"Login failed for {account_name}: {resp_data}")
                            raise Exception("Login failed")
                    else:
                        raise Exception(f"Unexpected login response type: {resp.type}")
                    
                    # Sub
                    await ws.send_json({"method": "sub.personal.position", "param": {}})
                    await ws.send_json({"method": "sub.personal.asset", "param": {}})
                    
                    async for msg in ws:
                        if not self.running: break
                        
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            data = json.loads(msg.data)
                            channel = data.get('channel')
                            
                            if channel == 'push.personal.position':
                                pos_list = data.get('data', [])
                                if isinstance(pos_list, dict): pos_list = [pos_list]
                                for pos in pos_list:
                                    sym = pos.get('symbol')
                                    vol = float(pos.get('holdVol', 0))
                                    if vol > 0: acc_data['positions'][sym] = pos
                                    elif sym in acc_data['positions']: del acc_data['positions'][sym]
                                self.window.after(0, self._refresh_ui)
                            
                            elif channel == 'push.personal.asset':
                                asset_list = data.get('data', [])
                                if isinstance(asset_list, dict): asset_list = [asset_list]
                                for asset in asset_list:
                                    if asset.get('currency') == 'USDT':
                                        acc_data['balance'] = float(asset.get('availableBalance', 0)) + float(asset.get('frozenBalance', 0))
                                self.window.after(0, self._refresh_ui)
                                
                        elif msg.type == aiohttp.WSMsgType.CLOSED:
                            logger.warning(f"WS closed for {account_name}")
                            break
                        elif msg.type == aiohttp.WSMsgType.ERROR:
                            logger.error(f"WS error for {account_name}: {msg.data}")
                            break
                            
        except Exception as e:
            logger.error(f"WS connection error for {account_name}: {e}")
            raise e

    def _refresh_ui(self):
        """Обновление всего UI"""
        if not self.window.winfo_exists(): return
        
        # Очищаем
        for widget in self.scrollable_frame.winfo_children():
            widget.destroy()
        
        total_balance = 0.0
        total_pnl = 0.0
        
        for name, data in self.accounts_data.items():
            total_balance += data['balance']
            
            # Фрейм аккаунта
            acc_frame = tk.Frame(self.scrollable_frame, bg='#252525', bd=1, relief=tk.FLAT)
            acc_frame.pack(fill=tk.X, pady=5, padx=2)
            
            # Заголовок аккаунта
            status_color = '#00ff00' if data['status'] == 'Connected' else '#ffaa00'
            header = tk.Frame(acc_frame, bg='#252525')
            header.pack(fill=tk.X, padx=5, pady=2)
            
            # Toggle button
            is_enabled = data['config'].get('enabled', True)
            toggle_text = "✅" if is_enabled else "❌"
            toggle_btn = tk.Button(header, text=toggle_text, font=('Arial', 8), 
                                  bg='#252525', fg='#ffffff', relief=tk.FLAT, bd=0,
                                  command=lambda n=name: self._toggle_account(n))
            toggle_btn.pack(side=tk.LEFT)
            
            # Account info
            info_text = f"{name} | ${data['balance']:.2f} | {data['status']}"
            if not is_enabled:
                info_text += " (Выключен)"
                status_color = '#888888'
                
            tk.Label(
                header, 
                text=info_text,
                font=('Arial', 9, 'bold'),
                bg='#252525',
                fg=status_color
            ).pack(side=tk.LEFT, padx=5)
            
            # Позиции аккаунта
            if not data['positions']:
                tk.Label(acc_frame, text="Нет позиций", font=('Arial', 8), bg='#252525', fg='#666666').pack(anchor='w', padx=15)
            else:
                for sym, pos in data['positions'].items():
                    side = "ЛОНГ" if pos.get('positionType') == 1 else "ШОРТ"
                    color = '#00ff00' if side == "ЛОНГ" else '#ff4444'
                    pnl = float(pos.get('unrealised', 0))
                    total_pnl += pnl
                    pnl_sign = '+' if pnl >= 0 else ''
                    
                    # Расчет объема в USDT
                    vol_contracts = float(pos.get('holdVol', 0))
                    contract_size = self.contract_sizes.get(sym, 1) # Default to 1 if not found
                    
                    # Пытаемся взять цену входа или текущую цену
                    price = float(pos.get('openAvgPrice', 0))
                    if price == 0:
                         price = float(pos.get('holdAvgPrice', 0))
                    
                    vol_usdt = vol_contracts * contract_size * price
                    
                    pos_text = f"  {sym} {side} | Vol: ${vol_usdt:.2f} ({int(vol_contracts)}) | PNL: {pnl_sign}{pnl:.2f}"
                    
                    pos_label = tk.Label(
                        acc_frame,
                        text=pos_text,
                        font=('Arial', 8),
                        bg='#252525',
                        fg='#cccccc'
                    )
                    pos_label.pack(anchor='w', padx=5)
        
        self.total_balance_label.config(text=f"Общий баланс: ${total_balance:.2f} USDT")
        
        pnl_sign = '+' if total_pnl >= 0 else ''
        pnl_color = '#00ff00' if total_pnl >= 0 else '#ff4444'
        self.status_label.config(text=f"Общий нереализованный PNL: {pnl_sign}{total_pnl:.2f} USDT", fg=pnl_color)

    def close_all_positions(self):
        """Закрыть все позиции на всех аккаунтах путем перебора"""
        if not self.trader_window or not self.trader_window.browser:
            return
            
        threading.Thread(target=self._close_all_worker, daemon=True).start()

    def _close_all_worker(self):
        """Воркер для закрытия позиций (Global Close)"""
        self.close_all_button.config(state=tk.DISABLED, text="Закрытие...")
        
        try:
            browser_wrapper = self.trader_window.browser
            
            # Определяем, это мульти-аккаунтный враппер или одиночный браузер
            browsers = []
            if hasattr(browser_wrapper, 'browsers'):
                browsers = browser_wrapper.browsers
            else:
                browsers = [browser_wrapper]
                
            # Проходим по всем аккаунтам в мониторе
            for name, data in self.accounts_data.items():
                positions = data.get('positions', {})
                if not positions: continue
                
                # Находим браузер для этого аккаунта
                target_browser = None
                for b in browsers:
                    if b.account_name == name:
                        target_browser = b
                        break
                
                if not target_browser:
                    logger.warning(f"No browser wrapper found for account {name}")
                    continue
                
                # ИСПОЛЬЗУЕМ GLOBAL CLOSE
                try:
                    logger.info(f"Triggering Global Close for {name}...")
                    target_browser.trigger_global_close()
                except Exception as e:
                    logger.error(f"Failed to trigger global close on {name}: {e}")
            
            logger.info("Close all sequence finished")
            
        except Exception as e:
            logger.error(f"Error in close all worker: {e}")
        finally:
            if self.window.winfo_exists():
                self.close_all_button.config(state=tk.NORMAL, text="🔴 Закрыть все позиции")

    def on_close(self):
        self.running = False
        self.window.destroy()

    def _toggle_account(self, account_name):
        """Toggle account enabled status"""
        acc_data = self.accounts_data.get(account_name)
        if not acc_data: return
        
        current_status = acc_data['config'].get('enabled', True)
        new_status = not current_status
        
        # Update config in memory
        acc_data['config']['enabled'] = new_status
        
        # Update via manager
        self.account_manager.update_account_status(account_name, new_status)
        
        # Notify parent to reload browser config
        if self.on_config_change:
            self.on_config_change()
        
        # Refresh UI
        self.window.after(0, self._refresh_ui)
        
        # If disabled, we might want to stop monitoring, but for now just visual indication
        # Ideally we should stop the WS connection if disabled, but that requires more complex logic
        # For now, just show status

    def show(self): self.window.deiconify()
    def hide(self): self.window.withdraw()
