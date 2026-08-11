"""
MEXC Trading Window
Окно для быстрой торговли на MEXC с кнопками LONG/SHORT
Использует общий постоянный браузер для всех окон
"""

import tkinter as tk
from tkinter import ttk, messagebox
import logging
import time

from utils.helpers import enable_dark_title_bar
from config.settings import MEXC_TRADING_WINDOW_WIDTH, MEXC_TRADING_WINDOW_HEIGHT, MEXC_TRADING_VOLUME_PRESETS

logger = logging.getLogger(__name__)



class MexcTraderWindow:
    """Окно для торговли на MEXC с постоянно открытым браузером"""
    def __init__(self, parent, token_data, browser, always_on_top=False, on_close_callback=None, x=None, y=None):
        """
        Инициализация окна трейдера
        
        Args:
            parent: Родительское окно
            token_data: Данные токена (dict с полями name, address, chain)
            browser: Выделенный MexcBrowser для этого окна
            always_on_top: Флаг "поверх всех окон"
            on_close_callback: Коллбэк при закрытии окна (например, для освобождения браузера)
            x: Координата X
            y: Координата Y
        """
        self.parent = parent
        self.token_data = token_data
        self.browser = browser
        self.always_on_top = always_on_top
        self.on_close_callback = on_close_callback
        
        self.token_name = token_data.get('name', 'UNKNOWN')
        
        logger.info(f"Creating MEXC Trading Window for {self.token_name}")
        
        # Создаем окно
        self.window = tk.Toplevel(parent)
        self.window.title(f"MEXC Trading - {self.token_name}")
        self.window.geometry(f"{MEXC_TRADING_WINDOW_WIDTH}x{MEXC_TRADING_WINDOW_HEIGHT}")
        self.window.configure(bg='#1a1a1a')
        self.window.resizable(False, False)
        
        # Темная шапка окна (Windows)
        enable_dark_title_bar(self.window)
        
        # Устанавливаем поверх всех окон если нужно
        if self.always_on_top:
            self.window.attributes('-topmost', True)
        
        # Позиционирование окна
        if x is not None and y is not None:
            self.window.geometry(f"+{x}+{y}")
        else:
            self.center_window()
            
        self.window.update_idletasks()
        
        # Переменные
        self.volume_var = tk.StringVar(value="10")
        self.is_trading = False
        self._volume_update_timer = None
        
        # Проверка статуса переключения тикера
        initial_status = "Готов"
        if browser:
            if not browser.ready:
                initial_status = "Браузер не готов"
            elif browser.is_switching:
                initial_status = f"Переключение на {self.token_name}..."
        
        self.status_var = tk.StringVar(value=initial_status)
        
        # Position monitor widget
        self.position_monitor = None
        
        # Max volume state
        self.max_volume_usd = 0.0
        self.max_volume_contracts = 0
        self.max_button = None
        
        # Создаем UI
        self.setup_ui()
        
        # Обработчик закрытия
        self.window.protocol("WM_DELETE_WINDOW", self.on_close)
        
        # Запускаем цикл проверки статуса браузера
        if self.browser and self.browser.ready:
            self.check_browser_status()
            
        # Запускаем получение макс объема в фоне
        import threading
        threading.Thread(target=self._fetch_max_volume, daemon=True).start()
            
        logger.info(f"MEXC Trading Window created for {self.token_name}")

    
    def center_window(self):
        """Позиционирование окна в центре экрана"""
        self.window.update_idletasks()
        width = self.window.winfo_width()
        height = self.window.winfo_height()
        x = (self.window.winfo_screenwidth() // 2) - (width // 2)
        y = (self.window.winfo_screenheight() // 2) - (height // 2)
        self.window.geometry(f'{width}x{height}+{x}+{y}')
    
    def setup_ui(self):
        """Создание интерфейса"""
        # Заголовок
        title_frame = tk.Frame(self.window, bg='#1a1a1a')
        title_frame.pack(fill=tk.X, padx=10, pady=10)
        
        title_label = tk.Label(
            title_frame,
            text=f"🚀 {self.token_name} Trading",
            font=('Arial', 14, 'bold'),
            bg='#1a1a1a',
            fg='#ffffff'
        )
        title_label.pack()
        
        # Индикатор аккаунтов
        self.accounts_label = tk.Label(
            title_frame,
            text="Аккаунты: ...",
            font=('Arial', 9),
            bg='#1a1a1a',
            fg='#888888'
        )
        self.accounts_label.pack()
        
        # Поле объема
        volume_frame = tk.Frame(self.window, bg='#1a1a1a')
        volume_frame.pack(fill=tk.X, padx=20, pady=10)
        
        volume_label = tk.Label(
            volume_frame,
            text="Объем (USDT):",
            font=('Arial', 10),
            bg='#1a1a1a',
            fg='#cccccc'
        )
        volume_label.pack(side=tk.LEFT, padx=(0, 10))
        
        volume_entry = tk.Entry(
            volume_frame,
            textvariable=self.volume_var,
            font=('Arial', 12),
            bg='#2a2a2a',
            fg='#ffffff',
            insertbackground='#ffffff',
            relief=tk.FLAT,
            width=10
        )
        volume_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        volume_entry.bind('<KeyRelease>', self.on_volume_changed)
        
        # Кнопки пресетов объема
        presets_frame = tk.Frame(self.window, bg='#1a1a1a')
        presets_frame.pack(fill=tk.X, padx=20, pady=(0, 5))
        
        # Кнопка MAX
        self.max_button = tk.Button(
            presets_frame,
            text="MAX",
            font=('Arial', 8, 'bold'),
            bg='#333333',
            fg='#ffaa00',
            activebackground='#444444',
            activeforeground='#ffaa00',
            relief=tk.FLAT,
            cursor='hand2',
            command=lambda: self.set_volume(self.max_volume_usd)
        )
        self.max_button.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=1)
        
        # Остальные пресеты
        for val in MEXC_TRADING_VOLUME_PRESETS:
            btn = tk.Button(
                presets_frame,
                text=f"{val}$",
                font=('Arial', 8),
                bg='#333333',
                fg='#ffffff',
                activebackground='#444444',
                activeforeground='#ffffff',
                relief=tk.FLAT,
                cursor='hand2',
                command=lambda v=val: self.set_volume(v)
            )
            btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=1)
        
        # Кнопки LONG и SHORT
        buttons_frame = tk.Frame(self.window, bg='#1a1a1a')
        buttons_frame.pack(fill=tk.X, padx=20, pady=15)
        
        # Кнопка LONG (зеленая)
        is_ready = self.browser and self.browser.ready and not self.browser.is_switching
        button_state = tk.NORMAL if is_ready else tk.DISABLED
        
        self.long_button = tk.Button(
            buttons_frame,
            text="📈 ЛОНГ",
            font=('Arial', 12, 'bold'),
            bg='#00aa00',
            fg='#ffffff',
            activebackground='#00cc00',
            activeforeground='#ffffff',
            relief=tk.FLAT,
            cursor='hand2',
            command=self.open_long,
            state=button_state
        )
        self.long_button.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 5))
        
        # Кнопка SHORT (красная)
        self.short_button = tk.Button(
            buttons_frame,
            text="📉 ШОРТ",
            font=('Arial', 12, 'bold'),
            bg='#aa0000',
            fg='#ffffff',
            activebackground='#cc0000',
            activeforeground='#ffffff',
            relief=tk.FLAT,
            cursor='hand2',
            command=self.open_short,
            state=button_state
        )
        self.short_button.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(5, 0))
        
        # Кнопка закрытия позиции
        close_frame = tk.Frame(self.window, bg='#1a1a1a')
        close_frame.pack(fill=tk.X, padx=20, pady=(0, 10))
        
        self.close_button = tk.Button(
            close_frame,
            text="🔄 Закрыть позицию",
            font=('Arial', 10),
            bg='#555555',
            fg='#ffffff',
            activebackground='#666666',
            activeforeground='#ffffff',
            relief=tk.FLAT,
            cursor='hand2',
            command=self.close_position,
            state=button_state
        )
        self.close_button.pack(fill=tk.X)
        
        # Статус-бар
        status_frame = tk.Frame(self.window, bg='#0a0a0a')
        status_frame.pack(fill=tk.X, side=tk.BOTTOM)
        
        status_label = tk.Label(
            status_frame,
            textvariable=self.status_var,
            font=('Arial', 9),
            bg='#0a0a0a',
            fg='#888888',
            anchor=tk.W
        )
        status_label.pack(fill=tk.X, padx=10, pady=5)
    
    def check_browser_status(self):
        """Периодическая проверка статуса браузера (переключение тикера)"""
        if not self.window.winfo_exists():
            return
            
        if self.browser:
            # Обновляем количество аккаунтов (для MultiAccountBrowserWrapper)
            if hasattr(self.browser, 'browsers'):
                num_total = len(self.browser.browsers)
                num_ready = sum(1 for b in self.browser.browsers if b.ready)
                self.accounts_label.config(text=f"Активные аккаунты: {num_ready}/{num_total}")
            
            if self.browser.is_switching:
                self.status_var.set(f"Переключение на {self.token_name}...")
                self.long_button.config(state=tk.DISABLED)
                self.short_button.config(state=tk.DISABLED)
                self.close_button.config(state=tk.DISABLED)
            elif not self.browser.ready:
                self.status_var.set("Ожидание браузеров...")
                self.long_button.config(state=tk.DISABLED)
                self.short_button.config(state=tk.DISABLED)
                self.close_button.config(state=tk.DISABLED)
            else:
                # Переключение завершено
                if "Переключение" in self.status_var.get() or "Ожидание" in self.status_var.get():
                    self.status_var.set("Готов")
                    self.long_button.config(state=tk.NORMAL)
                    self.short_button.config(state=tk.NORMAL)
                    self.close_button.config(state=tk.NORMAL)
                    logger.info(f"Browser(s) ready for {self.token_name}")
                    
                    # Синхронизируем объем при первом запуске
                    self.on_volume_changed()
        
        # Повторяем проверку каждые 500мс
        self.window.after(500, self.check_browser_status)
    
    def on_volume_changed(self, event=None):
        """Обработчик изменения объема - минимальный дебаунс 50мс для ввода с клавиатуры"""
        if self._volume_update_timer:
            self.window.after_cancel(self._volume_update_timer)
        
        self._volume_update_timer = self.window.after(50, self._perform_volume_update)

    def set_volume(self, value):
        """Установить объем и моментально обновить в браузере"""
        if value <= 0:
            return
            
        # Округляем
        formatted_val = f"{value:.2f}" if value < 1000 else f"{int(value)}"
        self.volume_var.set(formatted_val)
        
        # Моментальное обновление (отменяем таймер и вызываем сразу)
        if self._volume_update_timer:
            self.window.after_cancel(self._volume_update_timer)
        self._perform_volume_update()

    def _perform_volume_update(self):
        """Непосредственное обновление объема в браузере"""
        try:
            val = self.volume_var.get()
            if not val: return
            volume = float(val)
            if volume > 0 and self.browser and self.browser.ready:
                # Отправляем команду на обновление объема в браузере
                self.browser.update_volume(volume)
                self.status_var.set(f"Объем: {volume} USDT")
        except ValueError:
            pass
        
    def _fetch_max_volume(self):
        """Получить максимальный объем из API (аналогично chart_worker)"""
        try:
            import requests
            
            # 1. Детали контракта
            url = "https://contract.mexc.com/api/v1/contract/detail"
            resp = requests.get(url, timeout=5)
            if resp.status_code != 200: return
            
            data = resp.json()
            if not data.get('success'): return
            
            risk_base_vol = None
            contract_size = None
            
            for contract in data.get('data', []):
                base_coin = contract.get('baseCoin', '').upper()
                if base_coin == self.token_name.upper() or base_coin.endswith(self.token_name.upper()):
                    risk_base_vol = contract.get('riskBaseVol')
                    contract_size = contract.get('contractSize', 1)
                    break
            
            if not risk_base_vol: return
            
            # 2. Текущая цена
            ticker_url = "https://contract.mexc.com/api/v1/contract/ticker"
            ticker_resp = requests.get(ticker_url, timeout=5)
            if ticker_resp.status_code != 200: return
            
            ticker_data = ticker_resp.json()
            if not ticker_data.get('success'): return
            
            current_price = None
            for ticker in ticker_data.get('data', []):
                symbol = ticker.get('symbol', '')
                if f"{self.token_name.upper()}_USDT" == symbol or symbol.endswith(f"{self.token_name.upper()}_USDT"):
                    current_price = float(ticker.get('lastPrice', 0))
                    break
            
            if current_price and current_price > 0:
                self.max_volume_contracts = risk_base_vol
                self.max_volume_usd = risk_base_vol * contract_size * current_price
                
                # Обновляем текст кнопки в UI потоке
                def update_btn():
                    if self.max_button and self.window.winfo_exists():
                        usd_str = f"{self.max_volume_usd/1000:.1f}k" if self.max_volume_usd >= 1000 else f"{int(self.max_volume_usd)}"
                        self.max_button.config(text=f"MAX ({usd_str}$)")
                
                self.window.after(0, update_btn)
                
        except Exception as e:
            logger.debug(f"Failed to fetch max volume for {self.token_name}: {e}")
    
    def open_long(self):
        """Открытие LONG позиции"""
        if not self.browser or not self.browser.ready:
            messagebox.showwarning("Предупреждение", "Браузер еще не готов!")
            return
        
        try:
            # Выполняем сделку (объем уже установлен)
            self.status_var.set("Открытие ЛОНГ...")
            self.browser.execute_trade('LONG')
            self.status_var.set("ЛОНГ открыт")
            logger.info(f"LONG position opened for {self.token_name}")
        except Exception as e:
            logger.error(f"Error opening LONG: {e}")
            self.status_var.set(f"Error: {str(e)}")

    
    def open_short(self):
        """Открытие SHORT позиции"""
        if not self.browser or not self.browser.ready:
            messagebox.showwarning("Предупреждение", "Браузер еще не готов!")
            return
        
        try:
            # Выполняем сделку (объем уже установлен)
            self.status_var.set("Открытие ШОРТ...")
            self.browser.execute_trade('SHORT')
            self.status_var.set("ШОРТ открыт")
            logger.info(f"SHORT position opened for {self.token_name}")
        except Exception as e:
            logger.error(f"Error opening SHORT: {e}")
            self.status_var.set(f"Error: {str(e)}")

    
    def close_position(self):
        """Закрытие позиции"""
        if not self.browser or not self.browser.ready:
            messagebox.showwarning("Предупреждение", "Браузер еще не готов!")
            return
        
        try:
            self.status_var.set("Закрытие позиции...")
            self.browser.close_position()
            self.status_var.set("Позиция закрыта")
            logger.info(f"Position closed for {self.token_name}")
        except Exception as e:
            logger.error(f"Error closing position: {e}")
            self.status_var.set(f"Error: {str(e)}")

    
    def on_close(self):
        """Обработчик закрытия окна"""
        logger.info(f"Closing MEXC Trading Window for {self.token_name}")
        
        # Вызываем коллбэк если есть
        if self.on_close_callback:
            try:
                self.on_close_callback()
            except Exception as e:
                logger.error(f"Error in on_close_callback: {e}")
        
        # Закрываем окно
        self.window.destroy()
    
    def show(self):
        """Показать окно"""
        self.window.deiconify()
    
    def hide(self):
        """Скрыть окно"""
        self.window.withdraw()


if __name__ == "__main__":
    # Тест окна
    root = tk.Tk()
    root.withdraw()
    
    test_token = {
        'name': 'BTC',
        'address': '0x...',
        'chain': 'BSC'
    }
    
    trader = MexcTraderWindow(root, test_token)
    root.mainloop()
