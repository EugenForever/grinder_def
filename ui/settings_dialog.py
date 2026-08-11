"""Settings Editor Dialog for modifying config/settings.py"""
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
import sys
import os
import ast

# Add parent directory to path to import settings_manager
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config.settings_manager import load_settings, save_settings, get_default_settings
from config.account_manager import AccountManager
from utils.helpers import get_random_user_agent


class SettingsDialog(tk.Toplevel):
    """Dialog for editing application settings"""
    
    def __init__(self, parent, gui_instance=None):
        super().__init__(parent)
        self.parent = parent
        self.gui_instance = gui_instance
        self.title("⚙️ Редактор настроек")
        
        # Load current settings first to get window size
        self.current_settings = load_settings()
        
        # Get window size from settings
        window_size = self.current_settings.get('SETTINGS_DIALOG_SIZE', "800x600")
        self.geometry(window_size)
        self.resizable(True, True)
        
        self.modified = False
        
        # Create UI
        self.create_widgets()
        
        # Center window
        self.update_idletasks()
        x = (self.winfo_screenwidth() // 2) - (self.winfo_width() // 2)
        y = (self.winfo_screenheight() // 2) - (self.winfo_height() // 2)
        self.geometry(f"+{x}+{y}")
    
    def create_widgets(self):
        """Create all UI widgets"""
        # Main container
        main_frame = ttk.Frame(self, padding="10")
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # Create notebook (tabs)
        self.notebook = ttk.Notebook(main_frame)
        self.notebook.pack(fill=tk.BOTH, expand=True, pady=(0, 10))
        
        # Create tabs
        self.create_monitoring_tab()
        self.create_accounts_tab()
        self.create_exchanges_tab()
        self.create_trading_tab()
        self.create_ui_tab()
        self.create_window_sizes_tab()
        self.create_performance_tab()
        self.create_sharding_tab()
        
        # Buttons frame
        button_frame = ttk.Frame(main_frame)
        button_frame.pack(fill=tk.X)
        
        ttk.Button(button_frame, text="💾 Применить", command=self.apply_settings, width=15).pack(side=tk.LEFT, padx=5)
        ttk.Button(button_frame, text="🔄 Сброс", command=self.load_defaults, width=15).pack(side=tk.LEFT, padx=5)
        ttk.Button(button_frame, text="❌ Отмена", command=self.destroy, width=15).pack(side=tk.RIGHT, padx=5)
        
        # Load API method from keys.json
        try:
            import os, json as _json
            base_dir = os.path.dirname(os.path.abspath(__file__))
            root_dir = os.path.dirname(base_dir)
            keys_path = os.path.join(root_dir, 'config', 'keys.json')
            if not os.path.exists(keys_path):
                keys_path = os.path.join(root_dir, 'keys.json')
            
            if os.path.exists(keys_path):
                with open(keys_path, 'r', encoding='utf-8') as f:
                    keys = _json.load(f)
                if hasattr(self, 'mexc_api_method_var'):
                    self.mexc_api_method_var.set(keys.get('mexc_futures_api_method', 'metascalp'))
        except Exception as e:
            print(f"[SettingsDialog] Failed to load API method: {e}")
    
    def _toggle_charts_btn(self):
        if self.gui_instance:
            self.gui_instance.toggle_charts_always_on_top()
            text = "📌 Toggle Charts On Top ✓" if self.gui_instance.charts_always_on_top else "📌 Toggle Charts On Top"
            self.charts_on_top_btn.config(text=text)
            # Update the checkbox in Window Sizes tab if it exists
            if 'CHARTS_ALWAYS_ON_TOP_DEFAULT' in self.setting_vars:
                self.setting_vars['CHARTS_ALWAYS_ON_TOP_DEFAULT'].set(self.gui_instance.charts_always_on_top)

    def _toggle_spread_btn(self):
        if self.gui_instance:
            self.gui_instance.toggle_spread_charts_always_on_top()
            text = "📊 Toggle Spread Charts On Top ✓" if self.gui_instance.spread_charts_always_on_top else "📊 Toggle Spread Charts On Top"
            self.spread_on_top_btn.config(text=text)
            # Update the checkbox in Window Sizes tab if it exists
            if 'SPREAD_CHARTS_ALWAYS_ON_TOP_DEFAULT' in self.setting_vars:
                self.setting_vars['SPREAD_CHARTS_ALWAYS_ON_TOP_DEFAULT'].set(self.gui_instance.spread_charts_always_on_top)

    def _toggle_trading_btn(self):
        if self.gui_instance:
            self.gui_instance.toggle_mexc_trading_always_on_top()
            text = "💰 Toggle Trading On Top ✓" if self.gui_instance.mexc_trading_always_on_top else "💰 Toggle Trading On Top"
            self.trading_on_top_btn.config(text=text)
            # Update the checkbox in Trading tab if it exists
            if 'MEXC_TRADING_ALWAYS_ON_TOP_DEFAULT' in self.setting_vars:
                self.setting_vars['MEXC_TRADING_ALWAYS_ON_TOP_DEFAULT'].set(self.gui_instance.mexc_trading_always_on_top)

    def _on_mousewheel(self, event, canvas):
        """Handle mouse wheel scrolling"""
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
        if sys.platform == 'linux':
            widget.bind("<Button-4>", lambda e: self._on_mousewheel(e, canvas), add="+")
            widget.bind("<Button-5>", lambda e: self._on_mousewheel(e, canvas), add="+")
        else:
            widget.bind("<MouseWheel>", lambda e: self._on_mousewheel(e, canvas), add="+")
        
        for child in widget.winfo_children():
            self._bind_mousewheel(child, canvas)

    def create_monitoring_tab(self):
        """Create Monitoring settings tab"""
        frame = ttk.Frame(self.notebook, padding="10")
        self.notebook.add(frame, text="📊 Мониторинг")
        
        # Create scrollable frame
        canvas = tk.Canvas(frame)
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Info label
        info_label = ttk.Label(scrollable_frame, 
                              text="⚙️ Это значения ПО УМОЛЧАНИЮ, используемые при запуске приложения",
                              font=('Arial', 9, 'italic'), foreground='#888888')
        info_label.grid(row=0, column=0, columnspan=2, sticky=tk.W, pady=(0, 10))
        
        # --- Global Monitor Settings ---
        ttk.Label(scrollable_frame, text="Глобальные настройки мониторинга:",
                 font=('Arial', 9, 'bold')).grid(row=1, column=0, columnspan=2, sticky=tk.W, pady=(5, 5))
        
        self.add_number_field(scrollable_frame, "MONITOR_INTERVAL",
                             "Интервал мониторинга (сек)", 2,
                             "Интервал проверки мониторинга")
        
        self.add_number_field(scrollable_frame, "MONITOR_MAX_TOKENS",
                             "Макс. отслеживаемых токенов", 3,
                             "Максимальное количество токенов для мониторинга")
        
        # --- Alert Mode Selection ---
        ttk.Label(scrollable_frame, text="Режим алертов:",
                 font=('Arial', 9, 'bold')).grid(row=4, column=0, columnspan=2, sticky=tk.W, pady=(10, 5))
        
        self.add_dropdown_field(scrollable_frame, "ALERT_MODE",
                               "Режим алертов", 5,
                               ["absolute", "change", "sigma"],
                               "absolute: алерт при спреде >= порога | change: алерт при росте спреда | sigma: по отклонению (Z-Score)")
        
        # --- Dynamic Settings Container ---
        self.monitor_dynamic_container = ttk.Frame(scrollable_frame)
        self.monitor_dynamic_container.grid(row=6, column=0, columnspan=2, sticky=tk.W, pady=5)
        
        # 1. Absolute Mode Frame
        self.monitor_absolute_frame = ttk.LabelFrame(self.monitor_dynamic_container, text="Настройки абсолютного режима", padding="10")
        
        self.add_number_field(self.monitor_absolute_frame, "MONITOR_SPREAD_THRESHOLD", 
                             "Порог спреда (%)", 0, 
                             "Минимальный процент спреда для срабатывания алерта")
        
        self.add_number_field(self.monitor_absolute_frame, "MONITOR_ALERT_RESET_THRESHOLD",
                             "Порог сброса алерта (%)", 1,
                             "Процент спреда для сброса состояния алерта")
        
        # 2. Change Mode Frame (Multi-Alert)
        self.monitor_change_frame = ttk.LabelFrame(self.monitor_dynamic_container, text="Настройки Multi-Alert", padding="10")
        
        # Treeview for custom alerts
        cols = ("threshold", "window", "cooldown", "group1", "group2")
        self.alert_tree = ttk.Treeview(self.monitor_change_frame, columns=cols, show="headings", height=5)
        self.alert_tree.heading("threshold", text="%")
        self.alert_tree.heading("window", text="Окно (с)")
        self.alert_tree.heading("cooldown", text="Кулд (с)")
        self.alert_tree.heading("group1", text="Группа 1")
        self.alert_tree.heading("group2", text="Группа 2")
        
        self.alert_tree.column("threshold", width=40, anchor="center")
        self.alert_tree.column("window", width=60, anchor="center")
        self.alert_tree.column("cooldown", width=60, anchor="center")
        self.alert_tree.column("group1", width=100, anchor="center")
        self.alert_tree.column("group2", width=100, anchor="center")
        
        self.alert_tree.grid(row=0, column=0, columnspan=2, sticky=tk.NSEW, pady=5)
        
        # Buttons for alerts
        alert_btn_frame = ttk.Frame(self.monitor_change_frame)
        alert_btn_frame.grid(row=1, column=0, columnspan=2, sticky=tk.W)
        
        ttk.Button(alert_btn_frame, text="➕ Добавить", command=self._add_custom_alert).pack(side=tk.LEFT, padx=2)
        ttk.Button(alert_btn_frame, text="🗑️ Удалить", command=self._delete_custom_alert).pack(side=tk.LEFT, padx=2)
        
        # Initial load
        self.custom_alerts = list(self.current_settings.get('CUSTOM_ALERTS', []))
        self._refresh_custom_alerts()
        
        # 3. Sigma Mode Frame
        self.monitor_sigma_frame = ttk.LabelFrame(self.monitor_dynamic_container, text="Настройки режима Sigma (Z-Score)", padding="10")
        
        self.add_number_field(self.monitor_sigma_frame, "MONITOR_SIGMA_THRESHOLD",
                             "Порог отклонения (Сигма)", 0,
                             "Количество стандартных отклонений для срабатывания алерта (рек. 3.0-6.0)")
        
        self.add_number_field(self.monitor_sigma_frame, "MONITOR_SIGMA_HISTORY_WINDOW",
                             "Окно истории (сек)", 1,
                             "Длительность истории для расчета статистики (напр. 300 = 5 минут)")
        
        self.add_number_field(self.monitor_sigma_frame, "MONITOR_SIGMA_MIN_CHANGE",
                             "Мин. изменение (%)", 2,
                             "Минимальное изменение спреда для алерта (защита от спама)")
                             
        self.add_number_field(self.monitor_sigma_frame, "MONITOR_SIGMA_NOISE_FLOOR",
                             "Порог шума (std)", 3,
                             "Минимальная волатильность (рек. 0.1-0.2)")
        
        # --- Common Alert Behavior ---
        ttk.Label(scrollable_frame, text="Поведение алертов:",
                 font=('Arial', 9, 'bold')).grid(row=12, column=0, columnspan=2, sticky=tk.W, pady=(10, 5))
        
        self.add_checkbox_field(scrollable_frame, "AUTO_OPEN_CHARTS",
                               "Авто-открытие графиков (по умолч.)", 13,
                               "Автоматически открывать графики при алертах по умолчанию")
        
        self.add_checkbox_field(scrollable_frame, "ENABLE_ALERT_SOUND",
                               "Включить звук алерта", 14,
                               "Проигрывать звуковой сигнал при срабатывании алерта")
        
        self.add_checkbox_field(scrollable_frame, "PYQT_CHART_AUTO_CLOSE_ENABLED",
                               "Авто-закрытие графиков", 15,
                               "Автоматически закрывать графики после периода бездействия")
        
        self.add_number_field(scrollable_frame, "PYQT_CHART_AUTO_CLOSE_SECONDS",
                             "Таймаут авто-закрытия (сек)", 16,
                             "Секунды бездействия перед авто-закрытием графика")
        
        self.add_checkbox_field(scrollable_frame, "DISABLE_ALERTS_DEFAULT",
                               "Выключать алерты при запуске", 17,
                               "Запускать приложение с выключенными алертами")
        
        self.add_number_field(scrollable_frame, "TOKEN_ALERT_COOLDOWN",
                             "Задержка алертов токена (сек)", 18,
                             "Минимальное время между алертами для одного токена")
        
        # --- History Settings ---
        ttk.Label(scrollable_frame, text="Настройки истории:",
                 font=('Arial', 9, 'bold')).grid(row=18, column=0, columnspan=2, sticky=tk.W, pady=(10, 5))
        
        self.add_checkbox_field(scrollable_frame, "OPTIMIZE_HISTORY",
                               "Оптимизировать историю (Экономия RAM)", 20,
                               "Включите для экономии памяти. Выключите для более точных графиков.")
        
        # Quick Actions
        ttk.Label(scrollable_frame, text="Быстрые действия:",
                 font=('Arial', 9, 'bold')).grid(row=20, column=0, columnspan=2, sticky=tk.W, pady=(10, 5))
        
        actions_frame = ttk.Frame(scrollable_frame)
        actions_frame.grid(row=21, column=0, columnspan=2, sticky=tk.W)
        
        if self.gui_instance:
            ttk.Button(actions_frame, text="📂 Load JSON", 
                      command=self.gui_instance.select_json_file).pack(side=tk.LEFT, padx=5)
            # Monitor Settings button removed by request (dup)
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        
        # Bind mousewheel
        self._bind_mousewheel(canvas, canvas)
        self._bind_mousewheel(scrollable_frame, canvas)
        
        # Setup dynamic visibility trace
        if 'ALERT_MODE' in self.setting_vars:
            self.setting_vars['ALERT_MODE'].trace_add('write', self._update_monitoring_visibility)
            # Update immediately
            self.after(100, self._update_monitoring_visibility)

    def _update_monitoring_visibility(self, *args):
        """Show/hide settings based on alert mode"""
        try:
            mode = self.setting_vars['ALERT_MODE'].get()
            
            # Hide all first
            self.monitor_absolute_frame.pack_forget()
            self.monitor_change_frame.pack_forget()
            self.monitor_sigma_frame.pack_forget()
            
            if mode == 'absolute':
                self.monitor_absolute_frame.pack(fill=tk.X, expand=True)
            elif mode == 'change':
                self.monitor_change_frame.pack(fill=tk.X, expand=True)
            elif mode == 'sigma':
                self.monitor_sigma_frame.pack(fill=tk.X, expand=True)
        except Exception as e:
            print(f"Error updating visibility: {e}")

    def _refresh_custom_alerts(self):
        """Refresh custom alerts table"""
        for item in self.alert_tree.get_children():
            self.alert_tree.delete(item)
        for alert in self.custom_alerts:
            g1 = ", ".join(alert.get('set1', [])) or "Any"
            g2 = ", ".join(alert.get('set2', [])) or "Any"
            self.alert_tree.insert("", tk.END, values=(
                alert.get('threshold', 0),
                alert.get('window', 0),
                alert.get('cooldown', 0),
                g1, g2
            ))

    def _add_custom_alert(self):
        """Add new custom alert via checkbox dialog"""
        # Получаем список бирж из монитора
        exchanges = []
        if self.gui_instance and hasattr(self.gui_instance, 'background_monitor'):
            exchanges = getattr(self.gui_instance.background_monitor, 'exchange_list', [])
        
        if not exchanges:
            exchanges = ['mexc', 'binance', 'bybit', 'okx', 'bitget', 'gate', 'bingx', 'dex']
            
        dialog = CustomAlertAddDialog(self, exchanges)
        self.wait_window(dialog)
        
        if dialog.result:
            self.custom_alerts.append(dialog.result)
            self._refresh_custom_alerts()
            self.modified = True

    def _delete_custom_alert(self):
        """Delete selected custom alert"""
        selected = self.alert_tree.selection()
        if not selected: return
        idx = self.alert_tree.index(selected[0])
        del self.custom_alerts[idx]
        self._refresh_custom_alerts()
        self.modified = True

    def create_accounts_tab(self):
        """Create Accounts management tab"""
        frame = ttk.Frame(self.notebook, padding="10")
        self.notebook.add(frame, text="👥 Аккаунты")
        
        # Account Manager instance
        self.account_manager = AccountManager()
        self.accounts = self.account_manager.load_accounts()
        
        # Info label
        info_label = ttk.Label(frame, 
                              text="⚙️ Управление торговыми аккаунтами (сохраняется в mexc trader/config.json)",
                              font=('Arial', 9, 'italic'), foreground='#888888')
        info_label.pack(fill=tk.X, pady=(0, 10))
        
        # Table Frame
        table_frame = ttk.Frame(frame)
        table_frame.pack(fill=tk.BOTH, expand=True)
        
        # Treeview for accounts
        columns = ("name", "api_key", "enabled")
        self.acc_tree = ttk.Treeview(table_frame, columns=columns, show="headings", selectmode="browse")
        
        self.acc_tree.heading("name", text="Имя")
        self.acc_tree.heading("api_key", text="API Ключ")
        self.acc_tree.heading("enabled", text="Включен")
        
        self.acc_tree.column("name", width=150)
        self.acc_tree.column("api_key", width=200)
        self.acc_tree.column("enabled", width=80, anchor="center")
        
        scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=self.acc_tree.yview)
        self.acc_tree.configure(yscrollcommand=scrollbar.set)
        
        self.acc_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        
        # Populate table
        self._refresh_accounts_table()
        
        # Buttons Frame
        btn_frame = ttk.Frame(frame)
        btn_frame.pack(fill=tk.X, pady=10)
        
        ttk.Button(btn_frame, text="➕ Добавить", command=self._add_account).pack(side=tk.LEFT, padx=5)
        ttk.Button(btn_frame, text="✏️ Изменить", command=self._edit_account).pack(side=tk.LEFT, padx=5)
        ttk.Button(btn_frame, text="🗑️ Удалить", command=self._delete_account).pack(side=tk.LEFT, padx=5)
        ttk.Button(btn_frame, text="🔄 Переключить", command=self._toggle_account_enable).pack(side=tk.LEFT, padx=5)

    def _refresh_accounts_table(self):
        """Refresh accounts table"""
        for item in self.acc_tree.get_children():
            self.acc_tree.delete(item)
            
        for acc in self.accounts:
            status = "✅" if acc.get('enabled', True) else "❌"
            # Mask API key
            api_key = acc.get('api_key', '')
            masked_key = f"{api_key[:4]}...{api_key[-4:]}" if len(api_key) > 8 else api_key
            
            self.acc_tree.insert("", tk.END, values=(acc.get('name', 'Неизвестно'), masked_key, status), tags=(str(acc.get('enabled', True)),))
            
        # Color tags
        self.acc_tree.tag_configure("True", foreground="#00ff00")
        self.acc_tree.tag_configure("False", foreground="#ff4444")

    def _add_account(self):
        """Add new account dialog"""
        self._show_account_dialog()

    def _edit_account(self):
        """Edit selected account"""
        selected = self.acc_tree.selection()
        if not selected:
            messagebox.showwarning("Предупреждение", "Пожалуйста, выберите аккаунт для редактирования")
            return
            
        idx = self.acc_tree.index(selected[0])
        acc = self.accounts[idx]
        self._show_account_dialog(acc, idx)

    def _delete_account(self):
        """Delete selected account"""
        selected = self.acc_tree.selection()
        if not selected:
            messagebox.showwarning("Предупреждение", "Пожалуйста, выберите аккаунт для удаления")
            return
            
        idx = self.acc_tree.index(selected[0])
        acc = self.accounts[idx]
        
        if messagebox.askyesno("Подтверждение", f"Удалить аккаунт '{acc.get('name')}'?"):
            del self.accounts[idx]
            self.account_manager.save_accounts(self.accounts)
            self._refresh_accounts_table()

    def _toggle_account_enable(self):
        """Toggle enabled status of selected account"""
        selected = self.acc_tree.selection()
        if not selected:
            messagebox.showwarning("Предупреждение", "Пожалуйста, выберите аккаунт для переключения")
            return
            
        idx = self.acc_tree.index(selected[0])
        self.accounts[idx]['enabled'] = not self.accounts[idx].get('enabled', True)
        self.account_manager.save_accounts(self.accounts)
        self._refresh_accounts_table()

    def _show_account_dialog(self, account=None, index=None):
        """Show dialog to add/edit account"""
        dialog = tk.Toplevel(self)
        dialog.title("Редактировать аккаунт" if account else "Добавить аккаунт")
        dialog.geometry("400x520")
        dialog.resizable(False, False)
        
        # Center
        dialog.update_idletasks()
        x = self.winfo_x() + (self.winfo_width() // 2) - (dialog.winfo_width() // 2)
        y = self.winfo_y() + (self.winfo_height() // 2) - (dialog.winfo_height() // 2)
        dialog.geometry(f"+{x}+{y}")
        
        # Vars
        name_var = tk.StringVar(value=account.get('name', '') if account else '')
        api_key_var = tk.StringVar(value=account.get('api_key', '') if account else '')
        secret_key_var = tk.StringVar(value=account.get('secret_key', '') if account else '')
        uid_var = tk.StringVar(value=account.get('u_id', '') if account else '')
        proxy_var = tk.StringVar(value=account.get('proxy', '') if account else '')
        ua_var = tk.StringVar(value=account.get('user_agent', get_random_user_agent()) if account else get_random_user_agent())
        enabled_var = tk.BooleanVar(value=account.get('enabled', True) if account else True)
        
        # UI
        ttk.Label(dialog, text="Имя:").pack(anchor=tk.W, padx=10, pady=(10, 0))
        ttk.Entry(dialog, textvariable=name_var, width=40).pack(padx=10, pady=5)
        
        ttk.Label(dialog, text="API Ключ:").pack(anchor=tk.W, padx=10)
        ttk.Entry(dialog, textvariable=api_key_var, width=40).pack(padx=10, pady=5)
        
        ttk.Label(dialog, text="Секретный Ключ:").pack(anchor=tk.W, padx=10)
        ttk.Entry(dialog, textvariable=secret_key_var, width=40, show="*").pack(padx=10, pady=5)
        
        ttk.Label(dialog, text="U_ID (Cookie):").pack(anchor=tk.W, padx=10)
        ttk.Entry(dialog, textvariable=uid_var, width=40).pack(padx=10, pady=5)
        
        ttk.Label(dialog, text="Прокси (опционально):").pack(anchor=tk.W, padx=10)
        ttk.Entry(dialog, textvariable=proxy_var, width=40).pack(padx=10, pady=5)
        
        ttk.Label(dialog, text="User Agent:").pack(anchor=tk.W, padx=10)
        ttk.Entry(dialog, textvariable=ua_var, width=40).pack(padx=10, pady=5)
        
        ttk.Checkbutton(dialog, text="Включен", variable=enabled_var).pack(anchor=tk.W, padx=10, pady=10)
        
        def save():
            new_acc = {
                "name": name_var.get(),
                "api_key": api_key_var.get(),
                "secret_key": secret_key_var.get(),
                "u_id": uid_var.get(),
                "proxy": proxy_var.get(),
                "enabled": enabled_var.get(),
                "user_agent": ua_var.get()
            }
            
            if not new_acc['name'] or not new_acc['api_key'] or not new_acc['secret_key']:
                messagebox.showerror("Ошибка", "Имя, API Ключ и Секретный Ключ обязательны")
                return
            
            if index is not None:
                self.accounts[index] = new_acc
            else:
                self.accounts.append(new_acc)
                
            if self.account_manager.save_accounts(self.accounts):
                self._refresh_accounts_table()
                dialog.destroy()
            else:
                messagebox.showerror("Ошибка", "Не удалось сохранить аккаунты")

        ttk.Button(dialog, text="Сохранить", command=save).pack(pady=20)

    def create_exchanges_tab(self):
        """Create Exchanges settings tab"""
        frame = ttk.Frame(self.notebook, padding="10")
        self.notebook.add(frame, text="🏦 Биржи")
        
        # Create scrollable frame
        canvas = tk.Canvas(frame)
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Info label
        info_label = ttk.Label(scrollable_frame, 
                              text="⚙️ Настройки видимости и исключения бирж по умолчанию",
                              font=('Arial', 9, 'italic'), foreground='#888888')
        info_label.grid(row=0, column=0, columnspan=2, sticky=tk.W, pady=(0, 10))
        
        # Default Exchange Visibility
        ttk.Label(scrollable_frame, text="Видимость бирж по умолчанию (при запуске):",
                 font=('Arial', 9, 'bold')).grid(row=1, column=0, columnspan=2, sticky=tk.W, pady=(5, 5))
        
        visibility = self.current_settings.get('DEFAULT_EXCHANGE_VISIBILITY', {})
        row = 2
        self.visibility_vars = {}
        
        # Create a grid of checkboxes for visibility
        exchanges = sorted(visibility.keys())
        for i, exchange in enumerate(exchanges):
            var = tk.BooleanVar(value=visibility.get(exchange, False))
            check = ttk.Checkbutton(scrollable_frame, text=exchange, variable=var)
            check.grid(row=row + (i // 2), column=i % 2, sticky=tk.W, pady=2)
            self.visibility_vars[exchange] = var
            
        row += (len(exchanges) + 1) // 2
        
        # Excluded Exchanges
        ttk.Label(scrollable_frame, text="Исключенные биржи по умолчанию (скрывать токены):",
                 font=('Arial', 9, 'bold')).grid(row=row, column=0, columnspan=2, sticky=tk.W, pady=(15, 5))
        row += 1
        
        excluded = self.current_settings.get('DEFAULT_EXCLUDED_EXCHANGES', [])
        self.excluded_vars = {}
        
        # Use the same list of exchanges as visibility
        for i, exchange in enumerate(exchanges):
            var = tk.BooleanVar(value=exchange in excluded)
            check = ttk.Checkbutton(scrollable_frame, text=exchange, variable=var)
            check.grid(row=row + (i // 2), column=i % 2, sticky=tk.W, pady=2)
            self.excluded_vars[exchange] = var
            
        row += (len(exchanges) + 1) // 2
        
        # ✅ NEW: Chart On-Demand Connections
        ttk.Label(scrollable_frame, text="Подключения графиков по требованию (только при открытии):",
                 font=('Arial', 9, 'bold')).grid(row=row, column=0, columnspan=2, sticky=tk.W, pady=(15, 5))
        row += 1
        
        on_demand = self.current_settings.get('CHART_ON_DEMAND_EXCHANGES', [])
        self.on_demand_vars = {}
        
        for i, exchange in enumerate(exchanges):
            var = tk.BooleanVar(value=exchange in on_demand)
            check = ttk.Checkbutton(scrollable_frame, text=exchange, variable=var)
            check.grid(row=row + (i // 2), column=i % 2, sticky=tk.W, pady=2)
            self.on_demand_vars[exchange] = var
            
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        
        # Bind mousewheel
        self._bind_mousewheel(canvas, canvas)
        self._bind_mousewheel(scrollable_frame, canvas)

    def create_trading_tab(self):
        """Create Trading settings tab"""
        frame = ttk.Frame(self.notebook, padding="10")
        self.notebook.add(frame, text="💰 Торговля")
        
        # Create scrollable frame
        canvas = tk.Canvas(frame)
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Info label
        info_label = ttk.Label(scrollable_frame, 
                              text="⚙️ Настройки торговли на MEXC и исполнения",
                              font=('Arial', 9, 'italic'), foreground='#888888')
        info_label.grid(row=0, column=0, columnspan=2, sticky=tk.W, pady=(0, 10))
        
        # MEXC Trading Settings
        ttk.Label(scrollable_frame, text="Настройки торговли MEXC:",
                 font=('Arial', 9, 'bold')).grid(row=1, column=0, columnspan=2, sticky=tk.W, pady=(5, 5))
        
        self.add_checkbox_field(scrollable_frame, "ENABLE_MEXC_TRADING_WINDOW",
                               "Включить окно торговли MEXC", 2,
                               "Показывать окно торговли MEXC при открытии графиков")
        
        # MEXC Futures API Method selector
        ttk.Label(scrollable_frame, text="Метод API MEXC Futures:",
                 font=('Arial', 9, 'bold')).grid(row=3, column=0, columnspan=2, sticky=tk.W, pady=(10, 2))
        
        api_method_frame = ttk.Frame(scrollable_frame)
        api_method_frame.grid(row=4, column=0, columnspan=2, sticky=tk.W, pady=(0, 5))
        
        self.mexc_api_method_var = tk.StringVar(value="metascalp")
        ttk.Radiobutton(api_method_frame, text="MetaScalp/KingLab (требует U_ID)",
                       variable=self.mexc_api_method_var, value="metascalp").pack(side=tk.LEFT, padx=(0, 15))
        ttk.Radiobutton(api_method_frame, text="Official Open-API (ApiKey + Secret, без U_ID)",
                       variable=self.mexc_api_method_var, value="official").pack(side=tk.LEFT)
        
        ttk.Label(scrollable_frame, text="⚠️ После смены метода API необходимо перезапустить приложение",
                 font=('Arial', 8, 'italic'), foreground='#ff8800').grid(row=5, column=0, columnspan=2, sticky=tk.W, pady=(0, 5))
        
        self.add_checkbox_field(scrollable_frame, "SHOW_MEXC_BROWSER",
                               "Показывать окно браузера MEXC", 6,
                               "Если выключено, браузер MEXC будет работать в фоновом режиме")
        
        self.add_checkbox_field(scrollable_frame, "MEXC_TRADING_ALWAYS_ON_TOP_DEFAULT",
                               "Окно торговли поверх всех окон", 7,
                               "Окна торговли MEXC будут оставаться поверх других окон")
        
        self.add_number_field(scrollable_frame, "MEXC_TRADING_DEFAULT_VOLUME",
                             "Объем по умолчанию (USDT)", 8,
                             "Объем по умолчанию для сделок MEXC")
        
        # Volume Presets
        ttk.Label(scrollable_frame, text="Пресеты объема (USDT):",
                 font=('Arial', 9, 'bold')).grid(row=9, column=0, columnspan=2, sticky=tk.W, pady=(10, 5))
        
        presets = self.current_settings.get('MEXC_TRADING_VOLUME_PRESETS', [10, 20, 50, 100])
        self.preset_vars = []
        preset_frame = ttk.Frame(scrollable_frame)
        preset_frame.grid(row=10, column=0, columnspan=2, sticky=tk.W)
        
        for i in range(4):
            val = presets[i] if i < len(presets) else 0
            var = tk.StringVar(value=str(val))
            entry = ttk.Entry(preset_frame, textvariable=var, width=8)
            entry.pack(side=tk.LEFT, padx=(0, 5))
            self.preset_vars.append(var)
        
        self.add_text_field(scrollable_frame, "MEXC_TRADING_WINDOW_SIZE",
                           "Размер окна торговли", 11,
                           "Формат: ШИРИНАxВЫСОТА")
        
        self.add_text_field(scrollable_frame, "QUICK_TRADE_HOTKEY",
                           "Горячая клавиша торговли", 12,
                           "Клавиша для открытия окна торговли (напр., F1, Control-t)")
        
        self.add_text_field(scrollable_frame, "POSITION_MONITOR_HOTKEY",
                           "Монитор позиций", 13,
                           "Клавиша для закрытия всех позиций (напр., P, Control-p)")
        
        if self.gui_instance:
            ttk.Label(scrollable_frame, text="Быстрые переключатели:",
                     font=('Arial', 9, 'bold')).grid(row=13, column=0, columnspan=2, sticky=tk.W, pady=(10, 5))
            
            trading_text = "💰 Торговля поверх всех ✓" if self.gui_instance.mexc_trading_always_on_top else "💰 Торговля поверх всех"
            self.trading_on_top_btn = ttk.Button(scrollable_frame, text=trading_text, 
                      command=self._toggle_trading_btn)
            self.trading_on_top_btn.grid(row=14, column=0, sticky=tk.W, pady=2)
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        
        # Bind mousewheel
        self._bind_mousewheel(canvas, canvas)
        self._bind_mousewheel(scrollable_frame, canvas)
    
    def create_ui_tab(self):
        """Create UI Preferences tab"""
        frame = ttk.Frame(self.notebook, padding="10")
        self.notebook.add(frame, text="🎨 Интерфейс")
        
        # Create scrollable frame
        canvas = tk.Canvas(frame)
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Info label
        info_label = ttk.Label(scrollable_frame, 
                              text="⚙️ Это настройки интерфейса ПО УМОЛЧАНИЮ, используемые при запуске приложения",
                              font=('Arial', 9, 'italic'), foreground='#888888')
        info_label.grid(row=0, column=0, columnspan=2, sticky=tk.W, pady=(0, 10))
        
        # Default Exchange Visibility - MOVED TO EXCHANGES TAB
        # ttk.Label(scrollable_frame, text="Default Exchange Visibility (on startup):",
        #          font=('Arial', 9, 'bold')).grid(row=1, column=0, columnspan=2, sticky=tk.W, pady=(5, 5))
        
        # Note: DEFAULT_EXCHANGE_VISIBILITY is a dict, need special handling
        # ttk.Label(scrollable_frame, text="⚠️ Exchange visibility dict - edit in settings.py directly",
        #          font=('Arial', 8), foreground='orange').grid(row=2, column=0, columnspan=2, sticky=tk.W, pady=(0, 5))
        
        # Table Settings
        ttk.Label(scrollable_frame, text="Настройки таблицы:",
                 font=('Arial', 9, 'bold')).grid(row=3, column=0, columnspan=2, sticky=tk.W, pady=(10, 5))
        
        self.add_checkbox_field(scrollable_frame, "SHOW_ONLY_WITH_SPREAD_DEFAULT",
                               "Показывать только токены со спредом (по умолч.)", 4,
                               "Показывать только токены со спредом по умолчанию")
        
        self.add_number_field(scrollable_frame, "MIN_SPREAD_FILTER_DEFAULT",
                             "Порог фильтра спреда (%) по умолч.", 5,
                             "Минимальный порог фильтрации спреда")
        
        self.add_number_field(scrollable_frame, "MAX_ROWS_DISPLAY_DEFAULT",
                             "Макс. отображаемых строк по умолч.", 6,
                             "Максимальное количество строк в таблице спредов")
        
        # Chart Settings
        ttk.Label(scrollable_frame, text="Настройки графиков:",
                 font=('Arial', 9, 'bold')).grid(row=7, column=0, columnspan=2, sticky=tk.W, pady=(10, 5))
        
        self.add_checkbox_field(scrollable_frame, "CHARTS_ALWAYS_ON_TOP_DEFAULT",
                               "Графики поверх всех окон (по умолч.)", 8,
                               "Графики цен всегда поверх по умолчанию")
        
        self.add_checkbox_field(scrollable_frame, "SPREAD_CHARTS_ALWAYS_ON_TOP_DEFAULT",
                               "Графики спреда поверх всех (по умолч.)", 9,
                               "Графики спреда всегда поверх по умолчанию")
        
        self.add_checkbox_field(scrollable_frame, "USE_EXTERNAL_CHART",
                               "Внешние графики PyQt", 10,
                               "Использовать высокопроизводительные графики PyQtGraph")
        
        self.add_checkbox_field(scrollable_frame, "PYQT_CHART_ENABLE_CROSSHAIR",
                               "Включить перекрестие на графике", 11,
                               "Включить перекрестие для точных показаний")
        
        self.add_checkbox_field(scrollable_frame, "ENABLE_WARM_CHART_PROCESS",
                               "Мгновенное открытие (Теплый процесс)", 12,
                               "Держать скрытый процесс графика для мгновенного открытия")
        
        self.add_number_field(scrollable_frame, "PYQT_CHART_SPREAD_FONT_SIZE",
                             "Размер шрифта метки спреда", 13,
                             "Размер шрифта метки спреда (левая колонка)")
        
        self.add_number_field(scrollable_frame, "PYQT_CHART_PRICE_FONT_SIZE",
                             "Размер шрифта цены", 14,
                             "Размер шрифта цены на графике")

        self.add_checkbox_field(scrollable_frame, "PYQT_CHART_DOUBLE_CLICK_SPREADS",
                               "Окно спреда по двойному клику", 15,
                               "Открывать отдельное окно истории спреда при двойном клике на панель спреда")
        
        self.add_checkbox_field(scrollable_frame, "PYQT_CHART_ENABLE_LABEL_STACKING",
                               "Умное расположение меток цен", 16,
                               "Если включено, метки не будут перекрываться. Если выключено, они могут накладываться.")
        
        # MEXC Trading Settings - MOVED TO TRADING TAB
        # ttk.Label(scrollable_frame, text="MEXC Trading:",
        #          font=('Arial', 9, 'bold')).grid(row=12, column=0, columnspan=2, sticky=tk.W, pady=(10, 5))
        
        # self.add_checkbox_field(scrollable_frame, "ENABLE_MEXC_TRADING_WINDOW",
        #                        "Enable MEXC Trading Window", 13,
        #                        "Show MEXC trading window when opening charts")
        
        # self.add_checkbox_field(scrollable_frame, "SHOW_MEXC_BROWSER",
        #                        "Show MEXC Browser Window", 14,
        #                        "If disabled, the MEXC browser will run in headless mode (invisible)")
        
        # self.add_number_field(scrollable_frame, "MEXC_TRADING_DEFAULT_VOLUME",
        #                      "Default Trading Volume (USDT)", 15,
        #                      "Default volume for MEXC trades in USDT")
        
        # File Paths
        ttk.Label(scrollable_frame, text="Пути к файлам:",
                 font=('Arial', 9, 'bold')).grid(row=17, column=0, columnspan=2, sticky=tk.W, pady=(10, 5))
        
        self.add_text_field(scrollable_frame, "TOKENS_FILE_DEFAULT",
                           "Файл токенов по умолч.", 18,
                           "JSON файл токенов по умолчанию")
        
        # Color Settings
        ttk.Label(scrollable_frame, text="Настройки цветов:",
                 font=('Arial', 9, 'bold')).grid(row=19, column=0, columnspan=2, sticky=tk.W, pady=(10, 5))
        
        if self.gui_instance:
            ttk.Button(scrollable_frame, text="🎨 Цвета", 
                       command=self.gui_instance.open_color_settings).grid(row=20, column=0, sticky=tk.W, pady=5)
            
            # Always On Top Toggles
            ttk.Label(scrollable_frame, text="Быстрые переключатели (для открытых окон):",
                     font=('Arial', 9, 'bold')).grid(row=21, column=0, columnspan=2, sticky=tk.W, pady=(10, 5))
            
            # Charts Always On Top
            charts_text = "📌 Графики поверх всех ✓" if self.gui_instance.charts_always_on_top else "📌 Графики поверх всех"
            self.charts_on_top_btn = ttk.Button(scrollable_frame, text=charts_text, 
                      command=self._toggle_charts_btn)
            self.charts_on_top_btn.grid(row=22, column=0, sticky=tk.W, pady=2)
            
            # Spread Charts Always On Top
            spread_text = "📊 Графики спреда поверх всех ✓" if self.gui_instance.spread_charts_always_on_top else "📊 Графики спреда поверх всех"
            self.spread_on_top_btn = ttk.Button(scrollable_frame, text=spread_text, 
                      command=self._toggle_spread_btn)
            self.spread_on_top_btn.grid(row=23, column=0, sticky=tk.W, pady=2)
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        
        # Bind mousewheel
        self._bind_mousewheel(canvas, canvas)
        self._bind_mousewheel(scrollable_frame, canvas)
    
    def create_window_sizes_tab(self):
        """Create Window Sizes tab"""
        frame = ttk.Frame(self.notebook, padding="10")
        self.notebook.add(frame, text="📐 Размеры окон")
        
        # Create scrollable frame
        canvas = tk.Canvas(frame)
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Info label
        info_label = ttk.Label(scrollable_frame, 
                              text="⚙️ Это размеры окон ПО УМОЛЧАНИЮ (формат: ШИРИНАxВЫСОТА)",
                              font=('Arial', 9, 'italic'), foreground='#888888')
        info_label.grid(row=0, column=0, columnspan=2, sticky=tk.W, pady=(0, 10))
        
        # Main Windows
        ttk.Label(scrollable_frame, text="Основные окна:",
                 font=('Arial', 9, 'bold')).grid(row=1, column=0, columnspan=2, sticky=tk.W, pady=(5, 5))
        
        self.add_text_field(scrollable_frame, "MAIN_WINDOW_SIZE",
                           "Размер главного окна", 2,
                           "Формат: ШИРИНАxВЫСОТА (напр., 1500x700)")
        
        self.add_text_field(scrollable_frame, "MAIN_WINDOW_SIZE",
                           "Размер главного окна", 2,
                           "Формат: ШИРИНАxВЫСОТА (напр., 1500x700)")
        
        ttk.Label(scrollable_frame, text="Габариты графиков PyQt:",
                 font=('Arial', 9, 'bold')).grid(row=5, column=0, columnspan=2, sticky=tk.W, pady=(10, 5))
        
        self.add_number_field(scrollable_frame, "PYQT_CHART_WINDOW_WIDTH",
                             "Ширина графика PyQt (px)", 5,
                             "Ширина в пикселях")
        
        self.add_number_field(scrollable_frame, "PYQT_CHART_WINDOW_HEIGHT",
                             "Высота графика PyQt (px)", 6,
                             "Высота в пикселях")
        
        # Dialog Sizes
        ttk.Label(scrollable_frame, text="Размеры диалогов:",
                 font=('Arial', 9, 'bold')).grid(row=7, column=0, columnspan=2, sticky=tk.W, pady=(10, 5))
        self.add_text_field(scrollable_frame, "TOKEN_DIALOG_SIZE",
                           "Окно токена", 8,
                           "Формат: ШИРИНАxВЫСОТА")
        
        self.add_text_field(scrollable_frame, "BLACKLIST_DIALOG_SIZE",
                           "Окно черного списка", 9,
                           "Формат: ШИРИНАxВЫСОТА")
        
        self.add_text_field(scrollable_frame, "MONITOR_SETTINGS_DIALOG_SIZE",
                           "Окно настроек монитора", 10,
                           "Формат: ШИРИНАxВЫСОТА")
        
        self.add_text_field(scrollable_frame, "COLOR_SETTINGS_DIALOG_SIZE",
                           "Окно настроек цвета", 11,
                           "Формат: ШИРИНАxВЫСОТА")
        
        self.add_text_field(scrollable_frame, "SETTINGS_DIALOG_SIZE",
                           "Окно общих настроек", 12,
                           "Размер этого окна (ШИРИНАxВЫСОТА)")
        
        self.add_text_field(scrollable_frame, "SPREAD_CHART_WINDOW_SIZE",
                           "Окно графика спреда", 13,
                           "Формат: ШИРИНАxВЫСОТА")
        
        # Tiling Layout Settings
        ttk.Label(scrollable_frame, text="Настройки сетки (Тайлинг):",
                 font=('Arial', 9, 'bold')).grid(row=13, column=0, columnspan=2, sticky=tk.W, pady=(10, 5))
        
        self.add_number_field(scrollable_frame, "WINDOW_H_PADDING",
                             "Горизонтальный отступ", 14,
                             "Горизонтальное расстояние между колонками окон")
        
        self.add_number_field(scrollable_frame, "WINDOW_V_PADDING",
                             "Вертикальный отступ", 15,
                             "Вертикальное расстояние между строками окон (отрицательное для наложения заголовков)")
        
        self.add_number_field(scrollable_frame, "TRADING_WINDOW_VERTICAL_OFFSET",
                             "Смещение окна торговли", 16,
                             "Вертикальное смещение окна торговли (отрицательное — вверх)")
        
        self.add_number_field(scrollable_frame, "TILING_MAX_COLUMNS",
                             "Макс. колонок (0=авто)", 17,
                             "Принудительное количество колонок в сетке")
        
        self.add_number_field(scrollable_frame, "TILING_MAX_ROWS",
                             "Макс. строк (0=авто)", 18,
                             "Принудительное количество строк в сетке")
        
        self.add_number_field(scrollable_frame, "WINDOW_TOP_MARGIN",
                             "Верхний отступ окна", 19,
                             "Верхний отступ для плиточных окон")
        
        self.add_number_field(scrollable_frame, "WINDOW_LEFT_MARGIN",
                             "Левый отступ окна", 20,
                             "Левый отступ для плиточных окон")
        
        self.add_number_field(scrollable_frame, "MONITOR_WINDOW_WIDTH",
                             "Ширина окна монитора", 21,
                             "Ширина окон мониторинга")
        
        self.add_number_field(scrollable_frame, "MONITOR_WINDOW_HEIGHT",
                             "Высота окна монитора", 22,
                             "Высота окон мониторинга")
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        
        # Bind mousewheel
        self._bind_mousewheel(canvas, canvas)
        self._bind_mousewheel(scrollable_frame, canvas)
    
    def create_performance_tab(self):
        """Create Performance tab"""
        frame = ttk.Frame(self.notebook, padding="10")
        self.notebook.add(frame, text="⚡ Производительность")
        
        # Create scrollable frame
        canvas = tk.Canvas(frame)
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Info label
        info_label = ttk.Label(scrollable_frame, 
                              text="⚙️ Это настройки производительности ПО УМОЛЧАНИЮ",
                              font=('Arial', 9, 'italic'), foreground='#888888')
        info_label.grid(row=0, column=0, columnspan=2, sticky=tk.W, pady=(0, 10))
        
        # Queue and refresh intervals
        ttk.Label(scrollable_frame, text="Интервалы обновления:",
                 font=('Arial', 9, 'bold')).grid(row=1, column=0, columnspan=2, sticky=tk.W, pady=(5, 5))
        
        self.add_number_field(scrollable_frame, "QUEUE_POLL_INTERVAL",
                             "Опрос очереди (мс)", 2,
                             "Интервал опроса очереди в миллисекундах")
        
        self.add_number_field(scrollable_frame, "TABLE_REFRESH_INTERVAL",
                             "Обновление таблицы (сек)", 3,
                             "Интервал обновления таблицы (0 = мгновенно)")

        # Table Performance Tuning
        ttk.Label(scrollable_frame, text="Отзывчивость таблицы (Продвинутое):",
                 font=('Arial', 9, 'bold')).grid(row=4, column=0, columnspan=2, sticky=tk.W, pady=(10, 5))
        
        self.add_number_field(scrollable_frame, "TABLE_REFRESH_LOOP_INTERVAL", 
                             "Цикл обновления (мс)", 5,
                             "Как часто обновлять данные в таблице (меньше = быстрее)")

        self.add_number_field(scrollable_frame, "TABLE_RENDER_CHUNK_DELAY", 
                             "Задержка отрисовки (мс)", 6,
                             "Задержка между отрисовкой строк (рекомендуется 1-5 мс)")

        self.add_number_field(scrollable_frame, "TABLE_SORT_INTERVAL", 
                             "Интервал сортировки (мс)", 7,
                             "Как часто пересортировывать строки (рекомендуется 1000-2000 мс)")

        
        # PyQt Chart Performance
        ttk.Label(scrollable_frame, text="Производительность графиков PyQt:",
                 font=('Arial', 9, 'bold')).grid(row=8, column=0, columnspan=2, sticky=tk.W, pady=(10, 5))
        
        self.add_number_field(scrollable_frame, "PYQT_CHART_FPS",
                             "Кадров в секунду (FPS)", 9,
                             "Частота обновления графика")
        
        self.add_number_field(scrollable_frame, "PYQT_CHART_WINDOW_SECONDS",
                             "Окно истории графика (сек)", 10,
                             "История в секундах (600 = 10 минут)")
        
        self.add_number_field(scrollable_frame, "PYQT_CHART_MAX_POINTS",
                             "Макс. точек на графике", 11,
                             "Максимальное количество исторических точек на биржу")
        
        self.add_number_field(scrollable_frame, "ALERT_DUPLICATE_WINDOW",
                             "Окно дубликатов алертов (сек)", 12,
                             "Секунды для предотвращения дублей алертов в GUI")
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        
        # Bind mousewheel
        self._bind_mousewheel(canvas, canvas)
        self._bind_mousewheel(scrollable_frame, canvas)

    def create_sharding_tab(self):
        """Create Sharding/Distributed monitoring tab"""
        frame = ttk.Frame(self.notebook, padding="10")
        self.notebook.add(frame, text="🌐 Шардинг")
        
        # Info label
        info_label = ttk.Label(frame, 
                              text="⚙️ Распределенный мониторинг (Шардинг)",
                              font=('Arial', 9, 'bold'))
        info_label.grid(row=0, column=0, sticky=tk.W, pady=(0, 5))
        
        desc_label = ttk.Label(frame, 
                              text="Использование внешних серверов для расчетов.\nЭкономит трафик и CPU на вашем компьютере.",
                              font=('Arial', 9), foreground='#888888', justify=tk.LEFT)
        desc_label.grid(row=1, column=0, sticky=tk.W, pady=(0, 15))
        
        # Checkbox
        self.add_checkbox_field(frame, "USE_MASTER_NODES",
                               "Использовать мастер-ноды (Шардинг)", 2,
                               "Если включено, GUI будет получать готовые расчеты с серверов")
                               
        self.add_checkbox_field(frame, "SHARDING_INCLUDE_DEX",
                               "Включать данные DEX из шардинга (Экспериментально)", 3,
                               "Если включено, DEX данные будут приходить от нод (туннелирование).\nПолезно, если прямое подключение заблокировано.")
        
        # Master Nodes List info
        ttk.Label(frame, text="\nСписок активных нод:", font=('Arial', 9, 'bold')).grid(row=4, column=0, sticky=tk.W, pady=(10, 0))
        
        nodes = self.current_settings.get('MASTER_DATA_NODES', [])
        nodes_text = "\n".join([f"• {n}" for n in nodes])
        ttk.Label(frame, text=nodes_text, foreground='#00aa00', justify=tk.LEFT).grid(row=5, column=0, sticky=tk.W, padx=10)
        
        # History Fetch Limit
        ttk.Label(frame, text="\nНастройки истории:", font=('Arial', 9, 'bold')).grid(row=6, column=0, sticky=tk.W, pady=(10, 0))
        self.add_number_field(frame, "HISTORY_FETCH_SECONDS",
                             "Длительность загрузки истории (сек)", 7,
                             "За сколько секунд в прошлом запрашивать историю у ноды при ПЕРВОМ открытии")

        self.add_number_field(frame, "HISTORY_LAZY_FETCH_SECONDS",
                             "Длительность подгрузки кусками (сек)", 8,
                             "За сколько секунд в прошлом запрашивать историю при прокрутке назад")
    
    def add_number_field(self, parent, setting_name, label, row, tooltip=""):
        """Add a numeric input field"""
        ttk.Label(parent, text=label + ":").grid(row=row, column=0, sticky=tk.W, pady=5, padx=(0, 10))
        
        var = tk.StringVar(value=str(self.current_settings.get(setting_name, "")))
        entry = ttk.Entry(parent, textvariable=var, width=20)
        entry.grid(row=row, column=1, sticky=tk.W, pady=5)
        
        if tooltip:
            self.create_tooltip(entry, tooltip)
        
        # Store reference
        if not hasattr(self, 'setting_vars'):
            self.setting_vars = {}
        self.setting_vars[setting_name] = var
    
    def add_text_field(self, parent, setting_name, label, row, tooltip=""):
        """Add a text input field"""
        ttk.Label(parent, text=label + ":").grid(row=row, column=0, sticky=tk.W, pady=5, padx=(0, 10))
        
        var = tk.StringVar(value=str(self.current_settings.get(setting_name, "")))
        entry = ttk.Entry(parent, textvariable=var, width=20)
        entry.grid(row=row, column=1, sticky=tk.W, pady=5)
        
        if tooltip:
            self.create_tooltip(entry, tooltip)
        
        # Store reference
        if not hasattr(self, 'setting_vars'):
            self.setting_vars = {}
        self.setting_vars[setting_name] = var
    
    def add_checkbox_field(self, parent, setting_name, label, row, tooltip=""):
        """Add a checkbox field"""
        var = tk.BooleanVar(value=self.current_settings.get(setting_name, False))
        check = ttk.Checkbutton(parent, text=label, variable=var)
        check.grid(row=row, column=0, columnspan=2, sticky=tk.W, pady=5)
        
        if tooltip:
            self.create_tooltip(check, tooltip)
        
        # Store reference
        if not hasattr(self, 'setting_vars'):
            self.setting_vars = {}
        self.setting_vars[setting_name] = var
    
    def add_dropdown_field(self, parent, setting_name, label, row, options, tooltip=""):
        """Add a dropdown field"""
        ttk.Label(parent, text=label + ":").grid(row=row, column=0, sticky=tk.W, pady=5, padx=(0, 10))
        
        var = tk.StringVar(value=str(self.current_settings.get(setting_name, options[0])))
        combo = ttk.Combobox(parent, textvariable=var, values=options, state='readonly', width=17)
        combo.grid(row=row, column=1, sticky=tk.W, pady=5)
        
        if tooltip:
            self.create_tooltip(combo, tooltip)
        
        # Store reference
        if not hasattr(self, 'setting_vars'):
            self.setting_vars = {}
        self.setting_vars[setting_name] = var
    
    def create_tooltip(self, widget, text):
        """Create a tooltip for a widget"""
        def on_enter(event):
            tooltip = tk.Toplevel()
            tooltip.wm_overrideredirect(True)
            tooltip.wm_geometry(f"+{event.x_root+10}+{event.y_root+10}")
            label = ttk.Label(tooltip, text=text, background="#ffffe0", relief=tk.SOLID, borderwidth=1, padding=5)
            label.pack()
            widget.tooltip = tooltip
        
        def on_leave(event):
            if hasattr(widget, 'tooltip'):
                widget.tooltip.destroy()
                del widget.tooltip
        
        widget.bind("<Enter>", on_enter)
        widget.bind("<Leave>", on_leave)
    
    def apply_settings(self):
        """Apply and save settings"""
        # Collect all settings
        new_settings = {}
        
        for setting_name, var in self.setting_vars.items():
            value = var.get()
            
            # Convert to appropriate type
            if isinstance(value, bool):
                new_settings[setting_name] = value
            elif isinstance(value, str):
                # Try to convert to number if it looks like one
                try:
                    if '.' in value:
                        new_settings[setting_name] = float(value)
                    else:
                        new_settings[setting_name] = int(value)
                except ValueError:
                    # Keep as string
                    new_settings[setting_name] = value
            else:
                new_settings[setting_name] = value
        
        # Add exchange visibility
        if hasattr(self, 'visibility_vars'):
            visibility = {}
            for exchange, var in self.visibility_vars.items():
                visibility[exchange] = var.get()
            new_settings['DEFAULT_EXCHANGE_VISIBILITY'] = visibility
            
        # Add excluded exchanges
        if hasattr(self, 'excluded_vars'):
            excluded = []
            for exchange, var in self.excluded_vars.items():
                if var.get():
                    excluded.append(exchange)
            new_settings['DEFAULT_EXCLUDED_EXCHANGES'] = excluded
            
        # Add on-demand chart exchanges
        if hasattr(self, 'on_demand_vars'):
            on_demand = []
            for exchange, var in self.on_demand_vars.items():
                if var.get():
                    on_demand.append(exchange)
            new_settings['CHART_ON_DEMAND_EXCHANGES'] = on_demand
            
        # Add volume presets
        if hasattr(self, 'preset_vars'):
            presets = []
            for var in self.preset_vars:
                try:
                    presets.append(int(var.get()))
                except:
                    presets.append(0)
            new_settings['MEXC_TRADING_VOLUME_PRESETS'] = presets
        
        # Save MEXC Futures API method to keys.json
        if hasattr(self, 'mexc_api_method_var'):
            try:
                import os, json as _json
                # Find keys.json path
                base_dir = os.path.dirname(os.path.abspath(__file__))
                root_dir = os.path.dirname(base_dir)
                keys_path = os.path.join(root_dir, 'config', 'keys.json')
                if not os.path.exists(keys_path):
                    keys_path = os.path.join(root_dir, 'keys.json')
                
                if os.path.exists(keys_path):
                    with open(keys_path, 'r', encoding='utf-8') as f:
                        keys = _json.load(f)
                    keys['mexc_futures_api_method'] = self.mexc_api_method_var.get()
                    with open(keys_path, 'w', encoding='utf-8') as f:
                        _json.dump(keys, f, indent=4, ensure_ascii=False)
            except Exception as e:
                print(f"[SettingsDialog] Failed to save API method: {e}")
            
        # Add custom alerts
        if hasattr(self, 'custom_alerts'):
            new_settings['CUSTOM_ALERTS'] = self.custom_alerts
            
        # Apply immediate changes if gui_instance is available
        if self.gui_instance:
            if 'CHARTS_ALWAYS_ON_TOP_DEFAULT' in new_settings:
                self.gui_instance.toggle_charts_always_on_top(new_settings['CHARTS_ALWAYS_ON_TOP_DEFAULT'])
            if 'SPREAD_CHARTS_ALWAYS_ON_TOP_DEFAULT' in new_settings:
                self.gui_instance.toggle_spread_charts_always_on_top(new_settings['SPREAD_CHARTS_ALWAYS_ON_TOP_DEFAULT'])
            if 'MEXC_TRADING_ALWAYS_ON_TOP_DEFAULT' in new_settings:
                self.gui_instance.toggle_mexc_trading_always_on_top(new_settings['MEXC_TRADING_ALWAYS_ON_TOP_DEFAULT'])
            
            if 'PYQT_CHART_DOUBLE_CLICK_SPREADS' in new_settings:
                self.gui_instance.double_click_spreads = new_settings['PYQT_CHART_DOUBLE_CLICK_SPREADS']
                self.gui_instance.restart_warm_chart_process()
            
            # Reload hotkey if changed
            if 'QUICK_TRADE_HOTKEY' in new_settings:
                self.gui_instance.reload_hotkey()
            
            # Update background monitor settings
            if hasattr(self.gui_instance, 'background_monitor'):
                self.gui_instance.background_monitor.update_settings(
                    spread_threshold=new_settings.get('MONITOR_SPREAD_THRESHOLD'),
                    monitor_interval=new_settings.get('MONITOR_INTERVAL'),
                    auto_open_charts=new_settings.get('AUTO_OPEN_CHARTS'),
                    disable_alerts=new_settings.get('DISABLE_ALERTS_DEFAULT'),
                    max_tokens=new_settings.get('MONITOR_MAX_TOKENS'),
                    alert_reset_threshold=new_settings.get('MONITOR_ALERT_RESET_THRESHOLD'),
                    optimize_history=new_settings.get('OPTIMIZE_HISTORY'),
                    alert_mode=new_settings.get('ALERT_MODE'),
                    chart_on_demand_exchanges=new_settings.get('CHART_ON_DEMAND_EXCHANGES'),
                    custom_alerts=new_settings.get('CUSTOM_ALERTS'),
                    sigma_threshold=new_settings.get('MONITOR_SIGMA_THRESHOLD'),
                    sigma_min_history=new_settings.get('MONITOR_SIGMA_HISTORY_WINDOW'),
                    sigma_min_change=new_settings.get('MONITOR_SIGMA_MIN_CHANGE'),
                    sigma_noise_floor=new_settings.get('MONITOR_SIGMA_NOISE_FLOOR'),
                    enable_alert_sound=new_settings.get('ENABLE_ALERT_SOUND')
                )
            
            # Apply Table Performance Settings
            if 'TABLE_REFRESH_LOOP_INTERVAL' in new_settings:
                # Update instance variable if it exists (requires chart_gui update)
                if hasattr(self.gui_instance, 'table_refresh_loop_interval'):
                    self.gui_instance.table_refresh_loop_interval = int(new_settings['TABLE_REFRESH_LOOP_INTERVAL'])
            
            if 'TABLE_RENDER_CHUNK_DELAY' in new_settings:
                if hasattr(self.gui_instance, 'table_render_chunk_delay'):
                    self.gui_instance.table_render_chunk_delay = int(new_settings['TABLE_RENDER_CHUNK_DELAY'])
            
            if 'TABLE_SORT_INTERVAL' in new_settings:
                if hasattr(self.gui_instance, 'table_sort_interval'):
                    self.gui_instance.table_sort_interval = int(new_settings['TABLE_SORT_INTERVAL'])

            
        # Try to parse lists and dicts from strings
        for key, value in new_settings.items():
            if isinstance(value, str) and (value.startswith('[') or value.startswith('{')):
                try:
                    new_settings[key] = ast.literal_eval(value)
                except:
                    pass
        
        # Save to file
        if save_settings(new_settings):
            messagebox.showinfo(
                "Настройки сохранены",
                "Настройки успешно сохранены!\n\n"
                "⚠️ Некоторые изменения могут потребовать перезапуска приложения.",
                parent=self
            )
            self.modified = True
        else:
            messagebox.showerror(
                "Ошибка",
                "Не удалось сохранить настройки в config/settings.py",
                parent=self
            )
    
    def load_defaults(self):
        """Load default settings"""
        if messagebox.askyesno(
            "Сброс на настройки по умолчанию",
            "Это сбросит все настройки к их значениям по умолчанию.\n\nПродолжить?",
            parent=self
        ):
            defaults = get_default_settings()
            
            # Update UI with defaults
            for setting_name, value in defaults.items():
                if setting_name in self.setting_vars:
                    self.setting_vars[setting_name].set(value)
            
            messagebox.showinfo(
                "Настройки сброшены",
                "Значения по умолчанию загружены.\n\nНажмите 'Применить', чтобы сохранить их.",
                parent=self
            )



class CustomAlertAddDialog(tk.Toplevel):
    """Диалог добавления алерта с выбором бирж галочками"""
    def __init__(self, parent, exchanges):
        super().__init__(parent)
        self.title("➕ Добавить правило алерта")
        self.geometry("600x500")
        self.attributes('-topmost', True)
        self.result = None
        
        # Данные
        self.exchanges = exchanges
        self.vars1 = {} # Группа 1
        self.vars2 = {} # Группа 2
        
        self.create_widgets()
        self.center_window()
        
    def center_window(self):
        self.update_idletasks()
        x = (self.winfo_screenwidth() // 2) - (self.winfo_width() // 2)
        y = (self.winfo_screenheight() // 2) - (self.winfo_height() // 2)
        self.geometry(f"+{x}+{y}")

    def create_widgets(self):
        main_frame = ttk.Frame(self, padding=10)
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # --- Числовые параметры ---
        params_frame = ttk.LabelFrame(main_frame, text="Параметры алерта", padding=5)
        params_frame.pack(fill=tk.X, pady=(0, 10))
        
        ttk.Label(params_frame, text="Порог (%) :").grid(row=0, column=0, sticky=tk.W)
        self.thresh_var = tk.DoubleVar(value=1.0)
        ttk.Entry(params_frame, textvariable=self.thresh_var, width=10).grid(row=0, column=1, sticky=tk.W, padx=5)
        
        ttk.Label(params_frame, text="Окно (сек) :").grid(row=0, column=2, sticky=tk.W)
        self.window_var = tk.IntVar(value=5)
        ttk.Entry(params_frame, textvariable=self.window_var, width=10).grid(row=0, column=3, sticky=tk.W, padx=5)
        
        ttk.Label(params_frame, text="Кулдаун (сек) :").grid(row=0, column=4, sticky=tk.W)
        self.cooldown_var = tk.IntVar(value=60)
        ttk.Entry(params_frame, textvariable=self.cooldown_var, width=10).grid(row=0, column=5, sticky=tk.W, padx=5)
        
        # --- Выбор бирж ---
        exch_container = ttk.Frame(main_frame)
        exch_container.pack(fill=tk.BOTH, expand=True)
        
        # Группа 1
        g1_frame = ttk.LabelFrame(exch_container, text="Группа 1 (С чего ловим)", padding=5)
        g1_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=2)
        
        self._create_exch_list(g1_frame, self.vars1)
        
        # Группа 2
        g2_frame = ttk.LabelFrame(exch_container, text="Группа 2 (Против чего)", padding=5)
        g2_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=2)
        
        self._create_exch_list(g2_frame, self.vars2)
        
        # Buttons
        btn_frame = ttk.Frame(main_frame, padding=(0, 10, 0, 0))
        btn_frame.pack(fill=tk.X)
        
        ttk.Button(btn_frame, text="✅ Добавить", command=self.on_save).pack(side=tk.RIGHT, padx=5)
        ttk.Button(btn_frame, text="Отмена", command=self.destroy).pack(side=tk.RIGHT)

    def _create_exch_list(self, parent, var_dict):
        # Алиасы
        alias_frame = ttk.Frame(parent)
        alias_frame.pack(fill=tk.X, pady=2)
        
        def set_all(val):
            for v in var_dict.values(): v.set(val)
            
        ttk.Button(alias_frame, text="Все", width=5, command=lambda: set_all(True)).pack(side=tk.LEFT, padx=1)
        ttk.Button(alias_frame, text="Никто", width=5, command=lambda: set_all(False)).pack(side=tk.LEFT, padx=1)
        
        # Прокрутка
        canvas = tk.Canvas(parent, width=150)
        sb = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        scroll_f = ttk.Frame(canvas)
        
        scroll_f.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0,0), window=scroll_f, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        
        # ✅ Bind mousewheel
        self._bind_mousewheel(canvas, canvas)
        self._bind_mousewheel(scroll_f, canvas)
        
        # Список бирж
        # Сначала алиасы внутри списка для удобства
        for alias in ['CEX', 'DEX']:
             var = tk.BooleanVar(value=False)
             var_dict[alias.lower()] = var
             ttk.Checkbutton(scroll_f, text=f"🌟 {alias}", variable=var).pack(anchor=tk.W)
             
        ttk.Separator(scroll_f, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=5)
        
        for ex in sorted(self.exchanges):
            if ex == 'dex': continue # Уже есть в алиасах
            var = tk.BooleanVar(value=False)
            var_dict[ex] = var
            ttk.Checkbutton(scroll_f, text=ex, variable=var).pack(anchor=tk.W)

    def on_save(self):
        set1 = [ex for ex, v in self.vars1.items() if v.get()]
        set2 = [ex for ex, v in self.vars2.items() if v.get()]
        
        # Если ничего не выбрано в группе = ANY
        if 'any' in set1: set1 = []
        if 'any' in set2: set2 = []
        
        self.result = {
            "threshold": self.thresh_var.get(),
            "window": self.window_var.get(),
            "cooldown": self.cooldown_var.get(),
            "set1": set1,
            "set2": set2
        }
        self.destroy()

    def _on_mousewheel(self, event, canvas):
        """Handle mouse wheel scrolling"""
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
        if sys.platform == 'linux':
            widget.bind("<Button-4>", lambda e: self._on_mousewheel(e, canvas), add="+")
            widget.bind("<Button-5>", lambda e: self._on_mousewheel(e, canvas), add="+")
        else:
            widget.bind("<MouseWheel>", lambda e: self._on_mousewheel(e, canvas), add="+")
        
        for child in widget.winfo_children():
            self._bind_mousewheel(child, canvas)

# Test the dialog
if __name__ == "__main__":
    root = tk.Tk()
    root.withdraw()
    dialog = SettingsDialog(root)
    root.mainloop()
