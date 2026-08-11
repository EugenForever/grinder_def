import websocket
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

# ✅ Импорт настроек режима алертов
try:
    from config.settings import ALERT_MODE
except ImportError:
    ALERT_MODE = "absolute"

logger = logging.getLogger(__name__)


class TokenDialog:
    def __init__(self, parent):
        self.result = None
        
        # Создаем диалоговое окно
        self.dialog = tk.Toplevel(parent)
        self.dialog.title("Добавить новый токен")
        self.dialog.geometry("400x300")
        self.dialog.configure(bg='#121212')
        self.dialog.transient(parent)
        self.dialog.grab_set()
        self.dialog.attributes('-topmost', True) # ✅ По верх всех окон
        
        # Центрируем окно
        self.dialog.geometry("+%d+%d" % (parent.winfo_rootx() + 50, parent.winfo_rooty() + 50))
        
        self.setup_ui()
    
    def setup_ui(self):
        main_frame = ttk.Frame(self.dialog, padding="20")
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # Заголовок
        ttk.Label(main_frame, text="Добавить новый токен", 
                 font=('Arial', 14, 'bold')).pack(pady=(0, 20))
        
        # Поля ввода
        ttk.Label(main_frame, text="Название токена:", 
                 font=('Arial', 10, 'bold')).pack(anchor=tk.W, pady=(0, 5))
        self.name_entry = ttk.Entry(main_frame, width=40, font=('Arial', 10))
        self.name_entry.pack(fill=tk.X, pady=(0, 10))
        
        ttk.Label(main_frame, text="Адрес токена:", 
                 font=('Arial', 10, 'bold')).pack(anchor=tk.W, pady=(0, 5))
        self.address_entry = ttk.Entry(main_frame, width=40, font=('Arial', 10))
        self.address_entry.pack(fill=tk.X, pady=(0, 10))
        
        ttk.Label(main_frame, text="Блокчейн:", 
                 font=('Arial', 10, 'bold')).pack(anchor=tk.W, pady=(0, 5))
        self.chain_combobox = ttk.Combobox(main_frame, width=37, font=('Arial', 10))
        self.chain_combobox['values'] = ['BSC', 'Ethereum', 'Solana', 'Polygon', 'Arbitrum', 'Optimism']
        self.chain_combobox.set('BSC')
        self.chain_combobox.pack(fill=tk.X, pady=(0, 10))
        
        ttk.Label(main_frame, text="Описание (опционально):", 
                 font=('Arial', 10, 'bold')).pack(anchor=tk.W, pady=(0, 5))
        self.description_entry = ttk.Entry(main_frame, width=40, font=('Arial', 10))
        self.description_entry.pack(fill=tk.X, pady=(0, 20))
        
        # Кнопки
        button_frame = ttk.Frame(main_frame)
        button_frame.pack(fill=tk.X)
        
        ttk.Button(button_frame, text="Отмена", 
                  command=self.cancel).pack(side=tk.RIGHT, padx=(5, 0))
        ttk.Button(button_frame, text="Добавить токен", 
                  command=self.add_token).pack(side=tk.RIGHT)
        
        # Фокус на первое поле
        self.name_entry.focus()
        
        # Привязка Enter
        self.name_entry.bind('<Return>', lambda e: self.address_entry.focus())
        self.address_entry.bind('<Return>', lambda e: self.chain_combobox.focus())
        self.chain_combobox.bind('<Return>', lambda e: self.description_entry.focus())
        self.description_entry.bind('<Return>', lambda e: self.add_token())
    
    def add_token(self):
        """Добавление токена"""
        name = self.name_entry.get().strip().upper()
        address = self.address_entry.get().strip()
        chain = self.chain_combobox.get().strip()
        description = self.description_entry.get().strip()
        
        if not name or not address or not chain:
            messagebox.showerror("Ошибка", "Пожалуйста, заполните все обязательные поля")
            return
        
        self.result = {
            'name': name,
            'address': address,
            'chain': chain,
            'description': description
        }
        
        self.dialog.destroy()
    
    def cancel(self):
        """Отмена"""
        self.dialog.destroy()


class BlacklistDialog:
    def __init__(self, parent, monitor, gui):
        self.monitor = monitor
        self.gui = gui
        self.result = None
        
        # Хранилище для всех токенов (для фильтрации)
        self.all_available_tokens = []
        self.all_blacklisted_tokens = []
        
        # Создаем диалоговое окно
        self.dialog = tk.Toplevel(parent)
        self.dialog.title("Управление черным списком токенов")
        self.dialog.geometry("800x750")
        self.dialog.configure(bg='#121212')
        self.dialog.transient(parent)
        self.dialog.grab_set()
        self.dialog.attributes('-topmost', True) # ✅ По верх всех окон
        
        # Центрируем окно
        self.dialog.geometry("+%d+%d" % (parent.winfo_rootx() + 50, parent.winfo_rooty() + 50))
        
        self.setup_ui()
    
    def setup_ui(self):
        main_frame = ttk.Frame(self.dialog, padding="20")
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # Заголовок
        ttk.Label(main_frame, text="Управление черным списком токенов", 
                 font=('Arial', 14, 'bold')).pack(pady=(0, 20))
        
        # Информация
        info_label = ttk.Label(main_frame, text="Токены из черного списка будут исключены из мониторинга и таблицы спредов", 
                              font=('Arial', 9), foreground='gray')
        info_label.pack(anchor=tk.W, pady=(0, 10))
        
        # Список всех токенов
        ttk.Label(main_frame, text="Доступные токены:", 
                 font=('Arial', 10, 'bold')).pack(anchor=tk.W, pady=(10, 5))
        
        # Фрейм для списков
        lists_frame = ttk.Frame(main_frame)
        lists_frame.pack(fill=tk.BOTH, expand=True, pady=10)
        
        # Левая колонка - доступные токены
        left_frame = ttk.LabelFrame(lists_frame, text="Доступные токены", padding="10")
        left_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 10))
        
        # Поле поиска для доступных токенов
        search_frame_left = ttk.Frame(left_frame)
        search_frame_left.pack(fill=tk.X, pady=(0, 5))
        ttk.Label(search_frame_left, text="🔍", font=('Arial', 10)).pack(side=tk.LEFT, padx=(0, 5))
        self.available_search_var = tk.StringVar()
        self.available_search_var.trace('w', lambda *args: self.filter_available_tokens())
        available_search_entry = ttk.Entry(search_frame_left, textvariable=self.available_search_var, font=('Arial', 9))
        available_search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        
        # Счетчик для доступных токенов
        self.available_count_label = ttk.Label(left_frame, text="", font=('Arial', 8), foreground='gray')
        self.available_count_label.pack(anchor=tk.W, pady=(2, 5))
        
        # Список доступных токенов
        self.available_listbox = tk.Listbox(left_frame, height=12, font=('Arial', 9))
        self.available_listbox.pack(fill=tk.BOTH, expand=True)
        
        # Скроллбар для левого списка
        left_scrollbar = ttk.Scrollbar(left_frame, orient=tk.VERTICAL, command=self.available_listbox.yview)
        self.available_listbox.configure(yscrollcommand=left_scrollbar.set)
        left_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        
        # Правая колонка - черный список
        right_frame = ttk.LabelFrame(lists_frame, text="Токены в черном списке", padding="10")
        right_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)
        
        # Поле поиска для черного списка
        search_frame_right = ttk.Frame(right_frame)
        search_frame_right.pack(fill=tk.X, pady=(0, 5))
        ttk.Label(search_frame_right, text="🔍", font=('Arial', 10)).pack(side=tk.LEFT, padx=(0, 5))
        self.blacklisted_search_var = tk.StringVar()
        self.blacklisted_search_var.trace('w', lambda *args: self.filter_blacklisted_tokens())
        blacklisted_search_entry = ttk.Entry(search_frame_right, textvariable=self.blacklisted_search_var, font=('Arial', 9))
        blacklisted_search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        
        # Счетчик для черного списка
        self.blacklisted_count_label = ttk.Label(right_frame, text="", font=('Arial', 8), foreground='gray')
        self.blacklisted_count_label.pack(anchor=tk.W, pady=(2, 5))
        
        # Список токенов в черном списке
        self.blacklisted_listbox = tk.Listbox(right_frame, height=12, font=('Arial', 9))
        self.blacklisted_listbox.pack(fill=tk.BOTH, expand=True)
        
        # Скроллбар для правого списка
        right_scrollbar = ttk.Scrollbar(right_frame, orient=tk.VERTICAL, command=self.blacklisted_listbox.yview)
        self.blacklisted_listbox.configure(yscrollcommand=right_scrollbar.set)
        right_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        
        # Кнопки управления
        buttons_frame = ttk.Frame(main_frame)
        buttons_frame.pack(fill=tk.X, pady=10)
        
        ttk.Button(buttons_frame, text="➡ Добавить в черный список", 
                  command=self.add_to_blacklist).pack(side=tk.LEFT, padx=5)
        ttk.Button(buttons_frame, text="⬅ Удалить из черного списка", 
                  command=self.remove_from_blacklist).pack(side=tk.LEFT, padx=5)
        ttk.Button(buttons_frame, text="🔄 Обновить списки", 
                  command=self.refresh_lists).pack(side=tk.LEFT, padx=5)
        
        # Кнопки закрытия
        close_frame = ttk.Frame(main_frame)
        close_frame.pack(fill=tk.X, pady=(20, 0))
        
        ttk.Button(close_frame, text="Закрыть", 
                  command=self.dialog.destroy).pack(side=tk.RIGHT)
        
        # Заполняем списки
        self.refresh_lists()
    
    def refresh_lists(self):
        """Обновление списков токенов"""
        # Получаем черный список
        blacklisted = set(self.monitor.get_blacklisted_tokens())
        
        # Сохраняем все доступные токены
        self.all_available_tokens = []
        for token in self.gui.tokens_data:
            token_name = token['name']
            if token_name not in blacklisted:
                display_text = f"{token_name} ({token['chain']})"
                self.all_available_tokens.append(display_text)
        
        # Сохраняем все токены из черного списка
        self.all_blacklisted_tokens = []
        for token_name in blacklisted:
            # Находим информацию о токене
            token_info = None
            for token in self.gui.tokens_data:
                if token['name'] == token_name:
                    token_info = token
                    break
            
            if token_info:
                display_text = f"{token_name} ({token_info['chain']})"
            else:
                display_text = token_name
            
            self.all_blacklisted_tokens.append(display_text)
        
        # Применяем фильтры
        self.filter_available_tokens()
        self.filter_blacklisted_tokens()
    
    def filter_available_tokens(self):
        """Фильтрация доступных токенов по поисковому запросу"""
        search_text = self.available_search_var.get().lower()
        
        # Очищаем список
        self.available_listbox.delete(0, tk.END)
        
        # Заполняем отфильтрованными токенами
        count = 0
        for token_text in self.all_available_tokens:
            if search_text in token_text.lower():
                self.available_listbox.insert(tk.END, token_text)
                count += 1
        
        # Обновляем счетчик
        total = len(self.all_available_tokens)
        if search_text:
            self.available_count_label.config(text=f"Показано {count} из {total} токенов")
        else:
            self.available_count_label.config(text=f"Всего: {total} токенов")
    
    def filter_blacklisted_tokens(self):
        """Фильтрация токенов в черном списке по поисковому запросу"""
        search_text = self.blacklisted_search_var.get().lower()
        
        # Очищаем список
        self.blacklisted_listbox.delete(0, tk.END)
        
        # Заполняем отфильтрованными токенами
        count = 0
        for token_text in self.all_blacklisted_tokens:
            if search_text in token_text.lower():
                self.blacklisted_listbox.insert(tk.END, token_text)
                count += 1
        
        # Обновляем счетчик
        total = len(self.all_blacklisted_tokens)
        if search_text:
            self.blacklisted_count_label.config(text=f"Показано {count} из {total} токенов")
        else:
            self.blacklisted_count_label.config(text=f"Всего: {total} токенов")
    
    def add_to_blacklist(self):
        """Добавление токена в черный список"""
        selection = self.available_listbox.curselection()
        if not selection:
            messagebox.showwarning("Предупреждение", "Пожалуйста, выберите токен для добавления в черный список")
            return
        
        # Получаем выбранный токен
        selected_text = self.available_listbox.get(selection[0])
        token_name = selected_text.split(' (')[0]  # Извлекаем имя токена
        
        # Добавляем в черный список
        self.monitor.add_to_blacklist(token_name)
        
        # Обновляем списки
        self.refresh_lists()
        
        # Обновляем таблицу спредов
        if hasattr(self.gui, 'spread_tree'):
            self.gui.update_spread_table()
        
        # messagebox.showinfo("Success", f"Token {token_name} added to blacklist")  # Отключено по запросу пользователя
    
    def remove_from_blacklist(self):
        """Удаление токена из черного списка"""
        selection = self.blacklisted_listbox.curselection()
        if not selection:
            messagebox.showwarning("Предупреждение", "Пожалуйста, выберите токен для удаления из черного списка")
            return
        
        # Получаем выбранный токен
        selected_text = self.blacklisted_listbox.get(selection[0])
        token_name = selected_text.split(' (')[0]  # Извлекаем имя токена
        
        # Удаляем из черного списка
        self.monitor.remove_from_blacklist(token_name)
        
        # Обновляем списки
        self.refresh_lists()
        
        # Обновляем таблицу спредов
        if hasattr(self.gui, 'spread_tree'):
            self.gui.update_spread_table()
        
        # messagebox.showinfo("Success", f"Token {token_name} removed from blacklist")  # Отключено по запросу пользователя


class MonitorSettingsDialog:
    def __init__(self, parent, monitor):
        self.monitor = monitor
        self.result = None
        
        # Создаем диалоговое окно
        self.dialog = tk.Toplevel(parent)
        self.dialog.title("Настройки мониторинга")
        self.dialog.geometry("500x520")  # Увеличили для чекбокса
        self.dialog.configure(bg='#121212')
        self.dialog.transient(parent)
        self.dialog.grab_set()
        self.dialog.attributes('-topmost', True) # ✅ По верх всех окон
        
        # Центрируем окно
        self.dialog.geometry("+%d+%d" % (parent.winfo_rootx() + 50, parent.winfo_rooty() + 50))
        
        self.setup_ui()
    
    def setup_ui(self):
        main_frame = ttk.Frame(self.dialog, padding="20")
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # Заголовок
        ttk.Label(main_frame, text="Настройки фонового мониторинга", 
                 font=('Arial', 14, 'bold')).pack(pady=(0, 20))
        
        # Режим алертов
        ttk.Label(main_frame, text="Режим алертов:", 
                 font=('Arial', 10, 'bold')).pack(anchor=tk.W, pady=(0, 5))

        
        # ✅ Используем настройку из settings.py или из монитора
        alert_mode = getattr(self.monitor, 'alert_mode', ALERT_MODE)
        self.alert_mode_var = tk.StringVar(value=alert_mode)
        
        mode_frame = ttk.Frame(main_frame)
        mode_frame.pack(fill=tk.X, pady=(0, 5))
        
        ttk.Radiobutton(mode_frame, text="Абсолютный (спред >= порога)", 
                       variable=self.alert_mode_var, value="absolute",
                       command=self._on_mode_change).pack(anchor=tk.W)
        ttk.Radiobutton(mode_frame, text="Изменение (увеличение спреда со временем)", 
                       variable=self.alert_mode_var, value="change",
                       command=self._on_mode_change).pack(anchor=tk.W)
        
        ttk.Label(main_frame, text="ℹ️ Абсолютный: алерт при достижении порога\nИзменение: алерт при увеличении спреда на порог за временное окно", 
                 font=('Arial', 8), foreground='gray').pack(anchor=tk.W, pady=(0, 10))
        
        # Настройки для режима "абсолютный"
        self.absolute_settings_frame = ttk.LabelFrame(main_frame, text="Настройки абсолютного алерта", padding="10")
        
        ttk.Label(self.absolute_settings_frame, text="Порог спреда (%):", 
                 font=('Arial', 9, 'bold')).pack(anchor=tk.W, pady=(0, 5))
        self.threshold_var = tk.StringVar(value=str(self.monitor.spread_threshold))
        self.threshold_entry = ttk.Entry(self.absolute_settings_frame, textvariable=self.threshold_var, width=40, font=('Arial', 9))
        self.threshold_entry.pack(fill=tk.X, pady=(0, 10))
        
        ttk.Label(self.absolute_settings_frame, text="Порог сброса алерта (%):", 
                 font=('Arial', 9, 'bold')).pack(anchor=tk.W, pady=(0, 5))
        alert_reset_threshold = getattr(self.monitor, 'alert_reset_threshold', 3.0)
        self.alert_reset_threshold_var = tk.StringVar(value=str(alert_reset_threshold))
        self.alert_reset_threshold_entry = ttk.Entry(self.absolute_settings_frame, 
                                                     textvariable=self.alert_reset_threshold_var, 
                                                     width=40, font=('Arial', 9))
        self.alert_reset_threshold_entry.pack(fill=tk.X, pady=(0, 5))
        ttk.Label(self.absolute_settings_frame, text="⚠️ Алерт сбрасывается, когда спред опускается ниже этого значения", 
                 font=('Arial', 8), foreground='gray').pack(anchor=tk.W, pady=(0, 0))
        
        # Настройки для режима "изменение"
        self.change_settings_frame = ttk.LabelFrame(main_frame, text="Настройки алерта по изменению спреда", padding="10")
        
        ttk.Label(self.change_settings_frame, text="Порог изменения спреда (%):", 
                 font=('Arial', 9, 'bold')).pack(anchor=tk.W, pady=(0, 5))
        spread_change_threshold = getattr(self.monitor, 'spread_change_threshold', 5.0)
        self.spread_change_threshold_var = tk.StringVar(value=str(spread_change_threshold))
        self.spread_change_threshold_entry = ttk.Entry(self.change_settings_frame, 
                                                       textvariable=self.spread_change_threshold_var, 
                                                       width=40, font=('Arial', 9))
        self.spread_change_threshold_entry.pack(fill=tk.X, pady=(0, 10))
        
        ttk.Label(self.change_settings_frame, text="Временное окно (секунды):", 
                 font=('Arial', 9, 'bold')).pack(anchor=tk.W, pady=(0, 5))
        spread_change_window = getattr(self.monitor, 'spread_change_window', 60)
        self.spread_change_window_var = tk.StringVar(value=str(spread_change_window))
        self.spread_change_window_entry = ttk.Entry(self.change_settings_frame, 
                                                    textvariable=self.spread_change_window_var, 
                                                    width=40, font=('Arial', 9))
        self.spread_change_window_entry.pack(fill=tk.X, pady=(0, 10))
        
        ttk.Label(self.change_settings_frame, text="Ожидание (секунды):", 
                 font=('Arial', 9, 'bold')).pack(anchor=tk.W, pady=(0, 5))
        spread_change_cooldown = getattr(self.monitor, 'spread_change_cooldown', 300)
        self.spread_change_cooldown_var = tk.StringVar(value=str(spread_change_cooldown))
        self.spread_change_cooldown_entry = ttk.Entry(self.change_settings_frame, 
                                                      textvariable=self.spread_change_cooldown_var, 
                                                      width=40, font=('Arial', 9))
        self.spread_change_cooldown_entry.pack(fill=tk.X, pady=(0, 5))
        ttk.Label(self.change_settings_frame, text="⚠️ Минимальное время между алертами для одной пары токенов", 
                 font=('Arial', 8), foreground='gray').pack(anchor=tk.W, pady=(0, 0))
        
        # Показываем правильный фрейм в зависимости от режима
        self._on_mode_change()
        
        # Чекбокс для автоматического открытия графиков
        self.auto_open_var = tk.BooleanVar(value=self.monitor.auto_open_charts)
        auto_open_check = ttk.Checkbutton(main_frame, text="Автоматически открывать графики при высоком спреде", 
                                        variable=self.auto_open_var)
        auto_open_check.pack(anchor=tk.W, pady=(10, 20))
        
        # Кнопки
        button_frame = ttk.Frame(main_frame)
        button_frame.pack(fill=tk.X)

        
        ttk.Button(button_frame, text="Отмена", 
                  command=self.cancel).pack(side=tk.RIGHT, padx=(5, 0))
        ttk.Button(button_frame, text="Сохранить настройки", 
                  command=self.save_settings).pack(side=tk.RIGHT)
        
        # Фокус на первое поле
        self.threshold_entry.focus()
    
    def _on_mode_change(self):
        """Показать/скрыть настройки в зависимости от режима"""
        mode = self.alert_mode_var.get()
        
        # Скрываем оба фрейма
        self.absolute_settings_frame.pack_forget()
        self.change_settings_frame.pack_forget()
        
        # Показываем нужный фрейм
        if mode == "change":
            self.change_settings_frame.pack(fill=tk.X, pady=(0, 10))
        else:  # absolute
            self.absolute_settings_frame.pack(fill=tk.X, pady=(0, 10))

    
    def save_settings(self):
        """Сохранение настроек"""
        try:
            threshold = float(self.threshold_var.get())
            alert_reset_threshold = float(self.alert_reset_threshold_var.get())
            auto_open = self.auto_open_var.get()
            
            # ✅ НОВОЕ: Получаем настройки режима алертов
            alert_mode = self.alert_mode_var.get()
            spread_change_threshold = float(self.spread_change_threshold_var.get())
            spread_change_window = int(self.spread_change_window_var.get())
            spread_change_cooldown = int(self.spread_change_cooldown_var.get())
            
            if threshold <= 0 or alert_reset_threshold <= 0:
                messagebox.showerror("Ошибка", "Значения должны быть положительными числами")
                return
            
            if alert_reset_threshold >= threshold:
                messagebox.showerror("Ошибка", "Порог сброса алерта должен быть меньше порога спреда")
                return
            
            # ✅ НОВОЕ: Валидация настроек режима "change"
            if spread_change_threshold <= 0 or spread_change_window <= 0 or spread_change_cooldown <= 0:
                messagebox.showerror("Ошибка", "Настройки изменения спреда должны быть положительными числами")
                return
            
            # ✅ НОВОЕ: Обновляем настройки режима алертов
            self.monitor.alert_mode = alert_mode
            self.monitor.spread_change_threshold = spread_change_threshold
            self.monitor.spread_change_window = spread_change_window
            self.monitor.spread_change_cooldown = spread_change_cooldown
            
            # Обновляем threshold, alert_reset_threshold и auto_open
            self.monitor.spread_threshold = threshold
            self.monitor.alert_reset_threshold = alert_reset_threshold
            self.monitor.auto_open_charts = auto_open
            
            messagebox.showinfo("Успех", f"Настройки сохранены! Режим алертов: {alert_mode}")
            self.dialog.destroy()
            
        except ValueError:
            messagebox.showerror("Ошибка", "Пожалуйста, введите корректные числа")
    
    def cancel(self):
        """Отмена"""
        self.dialog.destroy()


class ExchangeManagerDialog:
    """Объединенный диалог управления видимостью и исключениями бирж"""
    def __init__(self, parent, visibility_dict, exclusion_dict):
        self.dialog = tk.Toplevel(parent)
        self.dialog.title("🏦 Управление биржами")
        self.dialog.geometry("500x700")
        self.dialog.configure(bg='#0b0b0b')
        self.dialog.transient(parent)
        self.dialog.grab_set()
        self.dialog.attributes('-topmost', True) # ✅ По верх всех окон
        
        # Центрируем
        self.dialog.geometry("+%d+%d" % (parent.winfo_rootx() + 50, parent.winfo_rooty() + 50))
        
        self.visibility = visibility_dict
        self.exclusion = exclusion_dict
        self.setup_ui()
        
    def setup_ui(self):
        # Настройка стилей для темной темы
        style = ttk.Style()
        style.configure("DeepDark.TFrame", background='#0b0b0b')
        style.configure("DeepDark.TLabel", background='#0b0b0b', foreground='white')
        style.configure("DeepDark.TCheckbutton", background='#0b0b0b', foreground='white')
        style.configure("Header.TLabel", background='#0b0b0b', foreground='#00ff00', font=('Arial', 10, 'bold'))

        main_frame = ttk.Frame(self.dialog, padding="20", style="DeepDark.TFrame")
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # Заголовок
        ttk.Label(main_frame, text="Управление биржами", font=('Arial', 14, 'bold'), style="DeepDark.TLabel").pack(pady=(0, 20))

        # Фрейм для заголовков (grid)
        header_frame = ttk.Frame(main_frame, style="DeepDark.TFrame")
        header_frame.pack(fill=tk.X, pady=(0, 10))
        
        # Настраиваем веса и минимальную ширину колонок для заголовков
        header_frame.columnconfigure(0, minsize=180) # Биржа
        header_frame.columnconfigure(1, minsize=100) # Показать
        header_frame.columnconfigure(2, minsize=100) # Исключить
        
        ttk.Label(header_frame, text="Биржа", style="Header.TLabel").grid(row=0, column=0, sticky=tk.W)
        ttk.Label(header_frame, text="Показать", style="Header.TLabel").grid(row=0, column=1)
        ttk.Label(header_frame, text="Исключить", style="Header.TLabel").grid(row=0, column=2)
        
        # Контейнер со скроллом
        container = ttk.Frame(main_frame, style="DeepDark.TFrame")
        container.pack(fill=tk.BOTH, expand=True)
        
        canvas = tk.Canvas(container, bg='#0b0b0b', highlightthickness=0)
        scrollbar = ttk.Scrollbar(container, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas, style="DeepDark.TFrame")
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        
        # ✅ Bind mousewheel
        self._bind_mousewheel(canvas, canvas)
        self._bind_mousewheel(scrollable_frame, canvas)
        
        # Список бирж (повторяем grid для каждой строки)
        exchanges = sorted(self.visibility.keys())
        for exchange in exchanges:
            row = ttk.Frame(scrollable_frame, style="DeepDark.TFrame")
            row.pack(fill=tk.X, pady=2)
            
            # Тот же grid layout для строк
            row.columnconfigure(0, minsize=180)
            row.columnconfigure(1, minsize=100)
            row.columnconfigure(2, minsize=100)
            
            display_name = exchange.replace('_', ' ').title().replace('Mexc', 'MEXC').replace('Okx', 'OKX').replace('Dex', 'DEX')
            
            # Название биржи
            ttk.Label(row, text=display_name, style="DeepDark.TLabel").grid(row=0, column=0, sticky=tk.W)
            
            # Чекбокс видимости
            v_var = self.visibility[exchange]
            # Используем grid с центрированием
            cb_v = ttk.Checkbutton(row, variable=v_var, style="DeepDark.TCheckbutton")
            cb_v.grid(row=0, column=1)
            
            # Чекбокс исключения
            e_var = self.exclusion.get(exchange)
            if e_var:
                cb_e = ttk.Checkbutton(row, variable=e_var, style="DeepDark.TCheckbutton")
                cb_e.grid(row=0, column=2)
            else:
                ttk.Label(row, text="-", style="DeepDark.TLabel").grid(row=0, column=2)

        # Кнопки
        btn_frame = ttk.Frame(main_frame, style="DeepDark.TFrame")
        btn_frame.pack(fill=tk.X, pady=(20, 0))
        
        ttk.Button(btn_frame, text="Сбросить всё", command=self.reset_all).pack(side=tk.LEFT, padx=5)
        ttk.Button(btn_frame, text="Готово", command=self.dialog.destroy).pack(side=tk.RIGHT, padx=5)

    def reset_all(self):
        for var in self.visibility.values():
            var.set(True)
        for var in self.exclusion.values():
            var.set(False)

    def _on_mousewheel(self, event, canvas):
        """Handle mouse wheel scrolling"""
        import sys
        if sys.platform == 'win32':
            canvas.yview_scroll(int(-1*(event.delta/120)), "units")
        elif sys.platform == 'darwin':
            canvas.yview_scroll(int(-1*event.delta), "units")
        else:
            if event.num == 4:
                canvas.yview_scroll(-1, "units")
            elif event.num == 5:
                canvas.yview_scroll(1, "units")

    def _bind_mousewheel(self, widget, canvas):
        """Recursively bind mouse wheel to widget and all its children"""
        import sys
        if sys.platform == 'linux':
            widget.bind("<Button-4>", lambda e: self._on_mousewheel(e, canvas), add="+")
            widget.bind("<Button-5>", lambda e: self._on_mousewheel(e, canvas), add="+")
        else:
            widget.bind("<MouseWheel>", lambda e: self._on_mousewheel(e, canvas), add="+")
        
        for child in widget.winfo_children():
            self._bind_mousewheel(child, canvas)
