import tkinter as tk
from tkinter import ttk
import os
import json
import logging
from config import settings
from utils.helpers import get_project_root, enable_dark_title_bar

logger = logging.getLogger(__name__)

def apply_dark_theme(root, status_label=None):
    """Настроить тёмную тему для ttk-виджетов"""
    try:
        # Базовая настройка окна
        root.configure(bg='#000000')
        enable_dark_title_bar(root)
        
        style = ttk.Style(root)
        # Надёжная база для кастомизации
        try:
            style.theme_use('clam')
        except Exception:
            pass
            
        bg = '#08080c'  # Deep obsidian
        fg = '#e0e0e0'  # Clean white
        accent = '#1c1c2e' # Dark navy accent
        hover = '#2d2d44'  # Lighter navy for hover
        
        # Загружаем сохраненные цвета если есть
        try:
            colors_path = settings.UI_COLORS_FILE
            if os.path.exists(colors_path):
                with open(colors_path, 'r') as f:
                    saved_colors = json.load(f)
                    bg = saved_colors.get('bg', bg)
                    fg = saved_colors.get('fg', fg)
                    accent = saved_colors.get('accent', accent)
                    hover = saved_colors.get('hover', hover)
                    logger.info(f"Loaded saved UI colors: bg={bg}, fg={fg}, accent={accent}, hover={hover}")
        except Exception as e:
            logger.error(f"Error loading saved UI colors: {e}")
            
        root.tk_setPalette(background=bg, foreground=fg, activeBackground=hover, activeForeground=fg)
        
        # Общие контейнеры
        style.configure('TFrame', background=bg)
        style.configure('TLabelframe', background=bg, foreground=fg)
        style.configure('TLabelframe.Label', background=bg, foreground=fg)
        # Тексты и подписи
        style.configure('TLabel', background=bg, foreground=fg)
        # Кнопки
        style.configure('TButton', background=accent, foreground=fg)
        style.map('TButton', background=[('active', hover)])
        # Комбобокс
        style.configure('TCombobox', fieldbackground=bg, background=accent, foreground=fg)
        style.map('TCombobox', fieldbackground=[('readonly', bg)], foreground=[('readonly', fg)], background=[('readonly', accent)])
        # Поля ввода
        style.configure('TEntry', fieldbackground=bg, foreground=fg, background=accent)
        # Заголовки таблицы Treeview
        style.configure('Treeview.Heading', background=bg, foreground=fg, relief='flat')
        style.map('Treeview.Heading', background=[('active', hover)])
        # Сама таблица Treeview (строки с данными)
        style.configure('Treeview', background=bg, foreground=fg, fieldbackground=bg, borderwidth=0)
        style.map('Treeview', background=[('selected', accent)], foreground=[('selected', fg)])
        # Чекбоксы
        style.configure('TCheckbutton', background=bg, foreground=fg)
        style.map('TCheckbutton', background=[('active', bg)])
        # Scrollbar (черный)
        style.configure('Vertical.TScrollbar', background=bg, troughcolor=bg, bordercolor=bg, arrowcolor=fg)
        style.map('Vertical.TScrollbar', background=[('active', hover)])
        
        return {
            'bg': bg,
            'fg': fg,
            'accent': accent,
            'hover': hover
        }
    except Exception as e:
        logger.error(f"Failed to apply dark theme: {e}")
        return None

class ColorSettingsDialog:
    def __init__(self, parent, main_app):
        self.parent = parent
        self.main_app = main_app
        
        # Создаем диалоговое окно
        self.dialog = tk.Toplevel(parent)
        self.dialog.title("🎨 Настройка цветов интерфейса")
        self.dialog.geometry("600x700")
        self.dialog.configure(bg='#2b2b2b')
        self.dialog.transient(parent)
        self.dialog.grab_set()
        
        # Центрируем окно
        self.dialog.geometry("+%d+%d" % (parent.winfo_rootx() + 100, parent.winfo_rooty() + 50))
        
        self._setup_ui()
        
    def _setup_ui(self):
        # Главный фрейм с прокруткой
        main_frame = ttk.Frame(self.dialog, padding="20")
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # Заголовок
        title_label = ttk.Label(main_frame, text="Настройка цветов интерфейса", 
                               font=("Arial", 14, "bold"))
        title_label.pack(pady=(0, 10))
        
        # Подсказка
        hint_label = ttk.Label(main_frame, 
                              text="Введите HEX-коды цветов (например: #2b2b2b или 2b2b2b)\nИзменения применяются мгновенно!", 
                              font=("Arial", 9), foreground='gray')
        hint_label.pack(pady=(0, 15))
        
        # Canvas для прокрутки
        canvas = tk.Canvas(main_frame, bg='#2b2b2b', highlightthickness=0)
        scrollbar = ttk.Scrollbar(main_frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Текущие цвета
        self.current_colors = {
            'bg': '#000000',
            'fg': '#ffffff',
            'accent': '#0f0f0f',
            'hover': '#1a1a1a'
        }
        
        # Загружаем сохраненные цвета если есть
        try:
            colors_path = settings.UI_COLORS_FILE
            if os.path.exists(colors_path):
                with open(colors_path, 'r') as f:
                    saved_colors = json.load(f)
                    self.current_colors.update(saved_colors)
                    # Обновляем цвета спреда если они были изменены
                    if hasattr(self.main_app, 'spread_colors'):
                        for key in ['low_spread', 'medium_spread', 'high_spread', 'no_data']:
                            if key in saved_colors:
                                self.main_app.spread_colors[key] = saved_colors[key]
        except Exception as e:
            logger.error(f"Error loading saved colors: {e}")
        
        # Создаем секции с полями ввода
        # === ОСНОВНЫЕ ЦВЕТА ===
        section1 = ttk.LabelFrame(scrollable_frame, text="Основные цвета", padding="10")
        section1.pack(fill=tk.X, pady=5)
        
        self._create_color_input(section1, "🖼️ Фон окна:", 'bg', self.current_colors['bg'])
        self._create_color_input(section1, "📝 Цвет текста:", 'fg', self.current_colors['fg'])
        self._create_color_input(section1, "🎯 Акцент (кнопки):", 'accent', self.current_colors['accent'])
        self._create_color_input(section1, "👆 При наведении:", 'hover', self.current_colors['hover'])
        
        # === ЦВЕТА ТАБЛИЦЫ ===
        section2 = ttk.LabelFrame(scrollable_frame, text="Таблица токенов", padding="10")
        section2.pack(fill=tk.X, pady=5)
        
        self._create_color_input(section2, "📋 Фон таблицы:", 'table_bg', self.current_colors.get('table_bg', self.current_colors['bg']))
        self._create_color_input(section2, "✍️ Текст таблицы:", 'table_fg', self.current_colors.get('table_fg', self.current_colors['fg']))
        self._create_color_input(section2, "✅ Выделенная строка:", 'table_selected', self.current_colors.get('table_selected', self.current_colors['accent']))
        
        # === ЦВЕТА СПРЕДА ===
        section2_5 = ttk.LabelFrame(scrollable_frame, text="Цвета спреда в таблице", padding="10")
        section2_5.pack(fill=tk.X, pady=5)
        
        self._create_color_input(section2_5, "🟢 Низкий спред (<2%):", 'low_spread', self.current_colors.get('low_spread', '#2d5a2d'))
        self._create_color_input(section2_5, "🟡 Средний спред (2-5%):", 'medium_spread', self.current_colors.get('medium_spread', '#8b6914'))
        self._create_color_input(section2_5, "🔴 Высокий спред (>5%):", 'high_spread', self.current_colors.get('high_spread', '#8b3a3a'))
        self._create_color_input(section2_5, "⚪ Нет данных:", 'no_data', self.current_colors.get('no_data', '#4a4a4a'))
        
        # === ЦВЕТА БИРЖ НА ГРАФИКАХ ===
        section2_7 = ttk.LabelFrame(scrollable_frame, text="Цвета бирж на графиках (PyQtGraph)", padding="10")
        section2_7.pack(fill=tk.X, pady=5)
        
        chart_colors = self._load_chart_colors()
        
        self._create_color_input(section2_7, "🟢 MEXC:", 'chart_exchange_mexc', chart_colors.get('mexc', '#00ff00'))
        self._create_color_input(section2_7, "🟢 MEXC Fair:", 'chart_exchange_mexc_fair', chart_colors.get('mexc_fair', '#90ee90'))
        self._create_color_input(section2_7, "🟢 MEXC Spot:", 'chart_exchange_mexc_spot', chart_colors.get('mexc_spot', '#00fa9a'))
        self._create_color_input(section2_7, "🟡 Binance:", 'chart_exchange_binance', chart_colors.get('binance', '#ffd700'))
        self._create_color_input(section2_7, "🟡 Binance Fair:", 'chart_exchange_binance_fair', chart_colors.get('binance_fair', '#ffff96'))
        self._create_color_input(section2_7, "🔵 Bybit:", 'chart_exchange_bybit', chart_colors.get('bybit', '#0080ff'))
        self._create_color_input(section2_7, "🔵 Bybit Fair:", 'chart_exchange_bybit_fair', chart_colors.get('bybit_fair', '#87cefa'))
        self._create_color_input(section2_7, "⚪ OKX:", 'chart_exchange_okx', chart_colors.get('okx', '#ffffff'))
        self._create_color_input(section2_7, "⚪ OKX Fair:", 'chart_exchange_okx_fair', chart_colors.get('okx_fair', '#d3d3d3'))
        self._create_color_input(section2_7, "🔷 Bitget:", 'chart_exchange_bitget', chart_colors.get('bitget', '#40e0d0'))
        self._create_color_input(section2_7, "🔷 Bitget Fair:", 'chart_exchange_bitget_fair', chart_colors.get('bitget_fair', '#afeeee'))
        self._create_color_input(section2_7, "🔷 Bitget Spot:", 'chart_exchange_bitget_spot', chart_colors.get('bitget_spot', '#20b2aa'))
        self._create_color_input(section2_7, "🟠 Gate:", 'chart_exchange_gate', chart_colors.get('gate', '#ff7f50'))
        self._create_color_input(section2_7, "🟠 Gate Fair:", 'chart_exchange_gate_fair', chart_colors.get('gate_fair', '#ffa07a'))
        self._create_color_input(section2_7, "🟠 Gate Spot:", 'chart_exchange_gate_spot', chart_colors.get('gate_spot', '#ff6347'))
        self._create_color_input(section2_7, "🟣 BingX:", 'chart_exchange_bingx', chart_colors.get('bingx', '#ff00ff'))
        self._create_color_input(section2_7, "🟣 BingX Fair:", 'chart_exchange_bingx_fair', chart_colors.get('bingx_fair', '#ee82ee'))
        self._create_color_input(section2_7, "🟣 BingX Spot:", 'chart_exchange_bingx_spot', chart_colors.get('bingx_spot', '#9400d3'))
        self._create_color_input(section2_7, "🟠 Aster:", 'chart_exchange_aster', chart_colors.get('aster', '#ffcc99'))
        self._create_color_input(section2_7, "🟠 Aster Fair:", 'chart_exchange_aster_fair', chart_colors.get('aster_fair', '#ffe5cc'))
        self._create_color_input(section2_7, "🟠 Aster Spot:", 'chart_exchange_aster_spot', chart_colors.get('aster_spot', '#cc9966'))
        self._create_color_input(section2_7, "🟢 KuCoin:", 'chart_exchange_kucoin', chart_colors.get('kucoin', '#24ae8f'))
        self._create_color_input(section2_7, "🟢 KuCoin Fair:", 'chart_exchange_kucoin_fair', chart_colors.get('kucoin_fair', '#48c8aa'))
        self._create_color_input(section2_7, "🟢 KuCoin Spot:", 'chart_exchange_kucoin_spot', chart_colors.get('kucoin_spot', '#148c6e'))
        self._create_color_input(section2_7, "🔴 DEX:", 'chart_exchange_dex', chart_colors.get('dex', '#ff0000'))
        
        # === БЫСТРЫЕ ПРЕСЕТЫ ===
        section3 = ttk.LabelFrame(scrollable_frame, text="Быстрые темы (пресеты)", padding="10")
        section3.pack(fill=tk.X, pady=5)
        
        presets = [
            ("Черная (по умолчанию)", {'bg': '#000000', 'fg': '#ffffff', 'accent': '#0f0f0f', 'hover': '#1a1a1a', 
             'low_spread': '#2d5a2d', 'medium_spread': '#8b6914', 'high_spread': '#8b3a3a'}),
            ("Темно-серая", {'bg': '#2b2b2b', 'fg': '#ffffff', 'accent': '#3b3b3b', 'hover': '#4b4b4b',
             'low_spread': '#2d5a2d', 'medium_spread': '#8b6914', 'high_spread': '#8b3a3a'}),
            ("Синяя", {'bg': '#0a0e27', 'fg': '#00d4ff', 'accent': '#1a2645', 'hover': '#2a3655',
             'low_spread': '#1a4d1a', 'medium_spread': '#8b6914', 'high_spread': '#8b3a3a'}),
            ("Зеленая матрица", {'bg': '#001a00', 'fg': '#00ff41', 'accent': '#003300', 'hover': '#004d00',
             'low_spread': '#00ff00', 'medium_spread': '#ffff00', 'high_spread': '#ff0000'}),
            ("Фиолетовая", {'bg': '#1a0033', 'fg': '#ff00ff', 'accent': '#330066', 'hover': '#4d0099',
             'low_spread': '#2d5a2d', 'medium_spread': '#8b6914', 'high_spread': '#8b3a3a'}),
            ("Светлая", {'bg': '#f0f0f0', 'fg': '#000000', 'accent': '#d0d0d0', 'hover': '#e0e0e0',
             'low_spread': '#90ee90', 'medium_spread': '#ffeb3b', 'high_spread': '#ff6b6b'}),
        ]
        
        preset_buttons = ttk.Frame(section3)
        preset_buttons.pack(fill=tk.X, pady=5)
        
        for i, (name, colors) in enumerate(presets):
            row = i // 2
            col = i % 2
            btn = ttk.Button(preset_buttons, text=name, width=25,
                           command=lambda c=colors: self._apply_preset(c))
            btn.grid(row=row, column=col, padx=5, pady=3)
        
        # === КНОПКИ УПРАВЛЕНИЯ ===
        buttons_frame = ttk.Frame(scrollable_frame)
        buttons_frame.pack(fill=tk.X, pady=15)
        
        ttk.Button(buttons_frame, text="💾 Сохранить", width=15,
                  command=self._save_and_notify).pack(side=tk.LEFT, padx=5)
        ttk.Button(buttons_frame, text="🔄 Сбросить", width=15,
                  command=self._reset_colors).pack(side=tk.LEFT, padx=5)
        ttk.Button(buttons_frame, text="✖️ Закрыть", width=15,
                  command=self.dialog.destroy).pack(side=tk.LEFT, padx=5)
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        
        # Mousewheel support (local to canvas)
        def _on_mousewheel(event):
            canvas.yview_scroll(int(-1*(event.delta/120)), "units")
        canvas.bind("<MouseWheel>", _on_mousewheel)

    def _create_color_input(self, parent, label_text, color_key, default_value):
        row = ttk.Frame(parent)
        row.pack(fill=tk.X, pady=8, padx=10)
        
        label = ttk.Label(row, text=label_text, width=25, font=("Arial", 10))
        label.pack(side=tk.LEFT, padx=5)
        
        entry = ttk.Entry(row, width=15, font=("Arial", 10))
        entry.pack(side=tk.LEFT, padx=5)
        entry.insert(0, default_value)
        
        preview_canvas = tk.Canvas(row, width=40, height=25, bg=default_value, 
                                  highlightthickness=1, highlightbackground='white')
        preview_canvas.pack(side=tk.LEFT, padx=5)
        
        apply_btn = ttk.Button(row, text="Apply", width=8,
                              command=lambda: self._apply_color(color_key, entry.get(), preview_canvas))
        apply_btn.pack(side=tk.LEFT, padx=5)
        
        return entry

    def _apply_color(self, color_key, hex_value, preview_canvas=None):
        try:
            hex_value = hex_value.strip()
            if not hex_value.startswith('#'):
                hex_value = '#' + hex_value
            
            if len(hex_value) != 7:
                raise ValueError("Invalid length")
            int(hex_value[1:], 16)
            
            if preview_canvas:
                preview_canvas.config(bg=hex_value)
            
            style = ttk.Style(self.parent)
            
            if color_key == 'bg':
                self.parent.configure(bg=hex_value)
                style.configure('TFrame', background=hex_value)
                style.configure('TLabelframe', background=hex_value)
                style.configure('TLabelframe.Label', background=hex_value)
                style.configure('TLabel', background=hex_value)
                style.configure('Treeview', background=hex_value, fieldbackground=hex_value)
                style.configure('Treeview.Heading', background=hex_value)
                style.configure('TCheckbutton', background=hex_value)
                self.current_colors['bg'] = hex_value
                
            elif color_key == 'fg':
                style.configure('TLabel', foreground=hex_value)
                style.configure('Treeview', foreground=hex_value)
                style.configure('Treeview.Heading', foreground=hex_value)
                style.configure('TCheckbutton', foreground=hex_value)
                self.current_colors['fg'] = hex_value
                
            elif color_key == 'accent':
                style.configure('TButton', background=hex_value)
                style.configure('TCombobox', background=hex_value)
                style.map('Treeview', background=[('selected', hex_value)])
                self.current_colors['accent'] = hex_value
                
            elif color_key == 'hover':
                style.map('TButton', background=[('active', hex_value)])
                style.map('Treeview.Heading', background=[('active', hex_value)])
                self.current_colors['hover'] = hex_value
                
            elif color_key == 'table_bg':
                style.configure('Treeview', background=hex_value, fieldbackground=hex_value)
                style.configure('Treeview.Heading', background=hex_value)
                
            elif color_key == 'table_fg':
                style.configure('Treeview', foreground=hex_value)
                style.configure('Treeview.Heading', foreground=hex_value)
                
            elif color_key == 'table_selected':
                style.map('Treeview', background=[('selected', hex_value)])
            
            elif color_key in ['low_spread', 'medium_spread', 'high_spread', 'no_data']:
                if hasattr(self.main_app, 'spread_colors'):
                    self.main_app.spread_colors[color_key] = hex_value
                    self.main_app.apply_spread_colors()
                    self.current_colors[color_key] = hex_value
            
            elif color_key.startswith('chart_exchange_'):
                exchange_name = color_key.replace('chart_exchange_', '')
                self._save_chart_color(exchange_name, hex_value)
            
            logger.info(f"Applied color {color_key}: {hex_value}")
            
        except Exception as e:
            messagebox.showerror("Ошибка", f"Неверный формат HEX-кода!\nПример: #2b2b2b или 2b2b2b\n\nОшибка: {e}")

    def _apply_preset(self, preset_colors):
        for key, value in preset_colors.items():
            self._apply_color(key, value)
        self.dialog.destroy()
        messagebox.showinfo("Успешно", "Тема применена!\nНастройки сохранены.")
        self._save_colors()

    def _save_colors(self):
        try:
            colors_path = settings.UI_COLORS_FILE
            with open(colors_path, 'w') as f:
                json.dump(self.current_colors, f, indent=2, ensure_ascii=False)
            logger.info("UI colors saved")
        except Exception as e:
            logger.error(f"Error saving colors: {e}")

    def _save_and_notify(self):
        self._save_colors()
        messagebox.showinfo("Успешно", "Настройки сохранены!")

    def _reset_colors(self):
        if messagebox.askyesno("Сброс", "Сбросить все цвета к черной теме по умолчанию?"):
            default = {'bg': '#000000', 'fg': '#ffffff', 'accent': '#0f0f0f', 'hover': '#1a1a1a'}
            for key, value in default.items():
                self._apply_color(key, value)
            self._save_colors()
            self.dialog.destroy()
            messagebox.showinfo("Успешно", "Цвета сброшены!")

    def _load_chart_colors(self):
        chart_colors = {}
        try:
            colors_path = os.path.join(get_project_root(), 'chart_colors.json')
            if os.path.exists(colors_path):
                with open(colors_path, 'r') as f:
                    chart_colors = json.load(f)
        except Exception as e:
            logger.error(f"Error loading chart colors: {e}")
            
        default_chart_colors = {
            'mexc': '#00ff00', 'mexc_fair': '#90ee90', 'mexc_spot': '#00fa9a',
            'binance': '#ffd700', 'binance_fair': '#ffff96',
            'bybit': '#0080ff', 'bybit_fair': '#87cefa',
            'okx': '#ffffff', 'okx_fair': '#d3d3d3',
            'bitget': '#40e0d0', 'bitget_fair': '#afeeee', 'bitget_spot': '#20b2aa',
            'gate': '#ff7f50', 'gate_fair': '#ffa07a', 'gate_spot': '#ff6347',
            'bingx': '#ff00ff', 'bingx_fair': '#ee82ee', 'bingx_spot': '#9400d3',
            'aster': '#ffcc99', 'aster_fair': '#ffe5cc', 'aster_spot': '#cc9966',
            'kucoin': '#24ae8f', 'kucoin_fair': '#48c8aa', 'kucoin_spot': '#148c6e',
            'dex': '#ff0000'
        }
        for key, value in default_chart_colors.items():
            if key not in chart_colors:
                chart_colors[key] = value
        return chart_colors

    def _save_chart_color(self, exchange_name, hex_value):
        try:
            colors_path = os.path.join(get_project_root(), 'chart_colors.json')
            chart_colors = {}
            if os.path.exists(colors_path):
                with open(colors_path, 'r') as f:
                    chart_colors = json.load(f)
            
            chart_colors[exchange_name] = hex_value
            with open(colors_path, 'w') as f:
                json.dump(chart_colors, f, indent=2, ensure_ascii=False)
            
            logger.info(f"Chart color for {exchange_name} updated to {hex_value}")
            messagebox.showinfo("Успешно", f"Цвет {exchange_name} обновлен!\nПерезапустите графики для применения изменений.")
        except Exception as e:
            logger.error(f"Error saving chart color: {e}")
