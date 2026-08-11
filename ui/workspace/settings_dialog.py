from PyQt5.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, 
                             QPushButton, QFrame, QTabWidget, QWidget, QScrollArea, QLineEdit, QCheckBox, QComboBox)
from PyQt5.QtCore import Qt, pyqtSignal, QPoint
from PyQt5.QtGui import QColor, QPainter, QPen
import os
import json

class WindowControlButton(QPushButton):
    def __init__(self, type_="close", parent=None):
        super().__init__(parent)
        self.type = type_ 
        self.setFixedSize(45, 22)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet("QPushButton { border: none; background: transparent; }")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        
        is_hover = self.underMouse()
        if is_hover:
            if self.type == "close":
                painter.fillRect(self.rect(), QColor("#cc0000"))
            else:
                painter.fillRect(self.rect(), QColor("#333333"))
        
        color = QColor("#ffffff") if is_hover else QColor("#888888")
        pen = QPen(color, 1.25)
        painter.setPen(pen)
        
        w, h = self.width(), self.height()
        cx, cy = w // 2, h // 2
        
        if self.type == "min":
            painter.drawLine(cx - 5, cy, cx + 5, cy)
        elif self.type == "close":
            painter.drawLine(cx - 5, cy - 5, cx + 5, cy + 5)
            painter.drawLine(cx + 5, cy - 5, cx - 5, cy + 5)

class ConnectionRow(QFrame):
    toggle_requested = pyqtSignal(str, bool)

    def __init__(self, exchange_name, conn_mgr, parent=None):
        super().__init__(parent)
        self.exchange_name = exchange_name
        self.conn_mgr = conn_mgr
        self.is_connected = False
        self.is_expanded = False
        self.api_fields_created = False
        
        self.exchange = exchange_name.upper().replace("_SPOT", "")
        self.is_futures = "_SPOT" not in exchange_name.upper()
        
        self.setStyleSheet("""
            QFrame#MainRow { background: #1a1a1a; border: 1px solid #333; border-radius: 4px; padding: 5px; }
            QLineEdit.api-input {
                background: #151515;
                border: 1px solid #333;
                color: #ccc;
                padding: 4px;
                border-radius: 3px;
                font-family: Consolas, monospace;
            }
            QLineEdit.api-input:focus {
                border-color: #555;
                background: #1a1a1a;
            }
        """)
        self.setObjectName("MainRow")
        
        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self.main_layout.setSpacing(0)
        
        # Top Header Area
        self.header = QFrame()
        self.header_layout = QHBoxLayout(self.header)
        self.header_layout.setContentsMargins(10, 5, 10, 5)
        
        display_name = exchange_name.replace("_SPOT", " (Spot)")
        self.name_lbl = QLabel(display_name)
        self.name_lbl.setStyleSheet("color: white; font-weight: bold; font-size: 14px;")
        self.header_layout.addWidget(self.name_lbl)
        
        # Pencil / Settings button
        self.btn_edit = QPushButton("✎")
        self.btn_edit.setFixedSize(24, 24)
        self.btn_edit.setStyleSheet("QPushButton { color: #888; border: none; font-size: 16px; background: transparent; } QPushButton:hover { color: #00ff88; }")
        self.btn_edit.clicked.connect(self.toggle_expand)
        self.header_layout.addWidget(self.btn_edit)
        
        self.header_layout.addStretch()

        # Dynamic "View Only" badge — shown when view_only is enabled
        self.view_only_badge = QLabel("View Only")
        self.view_only_badge.setStyleSheet("color: #ffcc99; font-size: 9px; font-weight: bold; padding: 2px 6px; border: 1px solid #ffcc99; border-radius: 3px; background: transparent;")
        is_vo = self.conn_mgr.get_view_only(self.exchange_name)
        self.view_only_badge.setVisible(is_vo)
        self.header_layout.addWidget(self.view_only_badge)

        # Single toggle button handling both action and status text
        self.btn_toggle = QPushButton("Connect")
        self.btn_toggle.setFixedWidth(100) # Slightly wider to fit "Connecting..."
        self.btn_toggle.setStyleSheet("QPushButton { background: #004422; color: #00ff88; border: 1px solid #00ff88; padding: 3px; border-radius: 3px; font-size: 11px; font-weight: bold;}")
        self.btn_toggle.clicked.connect(self._on_toggle_clicked)
        self.header_layout.addWidget(self.btn_toggle)
        
        self.main_layout.addWidget(self.header)
        
        # API Settings Area (Initially empty for performance)
        self.settings_area = QFrame()
        self.settings_area.setStyleSheet("background: #121212; border-top: 1px solid #222; border-bottom-left-radius: 4px; border-bottom-right-radius: 4px;")
        self.settings_area_layout = QVBoxLayout(self.settings_area)
        self.settings_area_layout.setContentsMargins(15, 10, 15, 10)
        self.settings_area_layout.setSpacing(8)
        
        self.settings_area.hide()
        self.main_layout.addWidget(self.settings_area)
        
        self.set_connected(False)

    def _load_api_method(self):
        """Load MEXC Futures API method from keys.json"""
        try:
            base_dir = os.path.dirname(os.path.abspath(__file__))
            root_dir = os.path.dirname(os.path.dirname(base_dir))
            keys_path = os.path.join(root_dir, 'config', 'keys.json')
            if not os.path.exists(keys_path):
                keys_path = os.path.join(root_dir, 'keys.json')
            if os.path.exists(keys_path):
                with open(keys_path, 'r', encoding='utf-8') as f:
                    keys = json.load(f)
                return keys.get('mexc_futures_api_method', 'metascalp')
        except Exception:
            pass
        return 'metascalp'

    def _save_api_method(self, method):
        """Save MEXC Futures API method to keys.json"""
        try:
            base_dir = os.path.dirname(os.path.abspath(__file__))
            root_dir = os.path.dirname(os.path.dirname(base_dir))
            keys_path = os.path.join(root_dir, 'config', 'keys.json')
            if not os.path.exists(keys_path):
                keys_path = os.path.join(root_dir, 'keys.json')
            if os.path.exists(keys_path):
                with open(keys_path, 'r', encoding='utf-8') as f:
                    keys = json.load(f)
                keys['mexc_futures_api_method'] = method
                with open(keys_path, 'w', encoding='utf-8') as f:
                    json.dump(keys, f, indent=4, ensure_ascii=False)
        except Exception as e:
            print(f"[ConnectionRow] Failed to save API method: {e}")

    def _on_api_method_changed(self, index):
        """Handle API method change"""
        method = "metascalp" if index == 0 else "official"
        self._save_api_method(method)

    def _get_json_key(self, type):
        prefix = "spot" if "_SPOT" in self.exchange_name.upper() else "futures"
        ex = self.exchange_name.upper().replace("_SPOT", "")
        
        if ex == "MEXC":
            # MEXC is special in original keys.json: futures_api_key vs spot_api_key
            if prefix == "futures": return f"futures_{type}_key"
            else: return f"spot_{type}_key"
            
        return f"{prefix}_{ex.lower()}_{type}_key" if type != "passphrase" else f"{prefix}_{ex.lower()}_passphrase"

    def _add_api_field(self, label_text, key_name, is_password=False):
        row_layout = QHBoxLayout()
        row_layout.setSpacing(10)
        
        label = QLabel(label_text)
        label.setFixedWidth(80)
        label.setStyleSheet("color: #888; font-size: 11px;")
        
        field = QLineEdit()
        val = self.conn_mgr.get_key_value(self.exchange, self.is_futures, key_name)
        field.setText(val or "")
        
        if is_password:
            field.setEchoMode(QLineEdit.Password)
        
        field.setProperty("class", "api-input")
        # Global style will handle the rest
        
        field.editingFinished.connect(lambda: self.conn_mgr.set_key_value(
            self.exchange, self.is_futures, key_name, field.text()
        ))
        
        row_layout.addWidget(label)
        row_layout.addWidget(field)
        self.settings_area_layout.addLayout(row_layout)
        return field

    def _add_api_fields(self):
        # API Fields
        self.field_key = self._add_api_field("API Key", "api")
        self.field_secret = self._add_api_field("API Secret", "secret", is_password=True)
        
        requires_pass = self.exchange.upper() in ["OKX", "BITGET"]
        if requires_pass:
            self.field_pass = self._add_api_field("Passphrase", "passphrase")
            
        requires_uid = self.exchange.upper() == "MEXC" and self.is_futures
        if requires_uid:
            self.field_uid = self._add_api_field("U_ID", "uid")
            
            # API Method selector for MEXC Futures
            api_method_label = QLabel("API Method")
            api_method_label.setFixedWidth(80)
            api_method_label.setStyleSheet("color: #888; font-size: 11px;")
            
            self.api_method_combo = QComboBox()
            self.api_method_combo.setStyleSheet("""
                QComboBox { background: #151515; border: 1px solid #333; color: #ffffff; border-radius: 3px; padding: 2px; }
                QComboBox::drop-down { border: none; }
                QComboBox QAbstractItemView {
                    background-color: #151515;
                    color: #ffffff;
                    selection-background-color: #333;
                }
            """)
            self.api_method_combo.addItems(["MetaScalp/KingLab (U_ID)", "Official Open-API (без U_ID)"])
            
            # Load current method from keys.json
            current_method = self._load_api_method()
            self.api_method_combo.setCurrentIndex(0 if current_method == "metascalp" else 1)
            
            api_method_row = QHBoxLayout()
            api_method_row.setSpacing(10)
            api_method_row.addWidget(api_method_label)
            api_method_row.addWidget(self.api_method_combo)
            self.settings_area_layout.addLayout(api_method_row)
            
            self.api_method_combo.currentIndexChanged.connect(self._on_api_method_changed)
            
        # Proxy Section
        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setStyleSheet("background-color: #333;")
        self.settings_area_layout.addWidget(line)

        self.field_proxy = self._add_api_field("Proxy URL", "proxy_url")
        self.field_proxy.setPlaceholderText("http://user:pass@ip:port")

        proxy_mode_layout = QHBoxLayout()
        proxy_mode_layout.setSpacing(10)
        mode_label = QLabel("Proxy Mode")
        mode_label.setFixedWidth(80)
        mode_label.setStyleSheet("color: #888; font-size: 11px;")

        self.proxy_mode_combo = QComboBox()
        self.proxy_mode_combo.setStyleSheet("""
            QComboBox { background: #151515; border: 1px solid #333; color: #ffffff; border-radius: 3px; padding: 2px; }
            QComboBox::drop-down { border: none; }
            QComboBox QAbstractItemView {
                background-color: #151515;
                color: #ffffff;
                selection-background-color: #333;
            }
        """)
        self.proxy_mode_combo.addItems(["Disabled", "Private Only", "All Connections"])

        current_mode = self.conn_mgr.get_key_value(self.exchange, self.is_futures, "proxy_mode") or "Disabled"
        self.proxy_mode_combo.setCurrentText(current_mode)
        self.proxy_mode_combo.currentTextChanged.connect(
            lambda text: self.conn_mgr.set_key_value(self.exchange, self.is_futures, "proxy_mode", text)
        )

        proxy_mode_layout.addWidget(mode_label)
        proxy_mode_layout.addWidget(self.proxy_mode_combo)
        self.settings_area_layout.addLayout(proxy_mode_layout)

        # ✅ Auto-connect checkbox
        self.auto_conn_cb = QCheckBox("Автоподключение")
        self.auto_conn_cb.setStyleSheet("""
            QCheckBox { color: #888; font-size: 11px; margin-top: 5px; }
            QCheckBox::indicator { width: 14px; height: 14px; background: #151515; border: 1px solid #333; border-radius: 2px; }
            QCheckBox::indicator:checked { background: #00ff88; border-color: #00ff88; image: url(ui/resources/check.png); }
        """)
        # Initialize state
        current_val = self.conn_mgr.get_auto_connect(self.exchange_name)
        self.auto_conn_cb.setChecked(current_val)
        
        # Connect signal
        self.auto_conn_cb.stateChanged.connect(
            lambda state: self.conn_mgr.set_auto_connect(self.exchange_name, state == Qt.Checked)
        )
        
        self.settings_area_layout.addWidget(self.auto_conn_cb)

        # 👁 View Only checkbox (connect without API keys, public data only)
        self.view_only_cb = QCheckBox("Только просмотр (View Only)")
        self.view_only_cb.setStyleSheet("""
            QCheckBox { color: #888; font-size: 11px; margin-top: 2px; }
            QCheckBox::indicator { width: 14px; height: 14px; background: #151515; border: 1px solid #333; border-radius: 2px; }
            QCheckBox::indicator:checked { background: #ffcc99; border-color: #ffcc99; image: url(ui/resources/check.png); }
        """)
        current_vo = self.conn_mgr.get_view_only(self.exchange_name)
        self.view_only_cb.setChecked(current_vo)

        self.view_only_cb.stateChanged.connect(self._on_view_only_changed)

        self.settings_area_layout.addWidget(self.view_only_cb)

    def toggle_expand(self):
        self.is_expanded = not self.is_expanded
        
        if self.is_expanded and not self.api_fields_created:
            # Lazy creation on first expand
            self._add_api_fields()
            self.api_fields_created = True

        self.settings_area.setVisible(self.is_expanded)
        self.btn_edit.setText("✖" if self.is_expanded else "✎")
        self.btn_edit.setStyleSheet(f"QPushButton {{ color: {'#ff4444' if self.is_expanded else '#888'}; border: none; font-size: 16px; background: transparent; }}")

    def _on_toggle_clicked(self):
        target = not self.is_connected
        # Set button state FIRST — before emit, because the slot runs synchronously
        # and may already call set_connected() before we reach set_disconnecting()
        if target:
            self.set_connecting()
        else:
            self.set_disconnecting()
        self.toggle_requested.emit(self.exchange_name, target)

    def _on_view_only_changed(self, state):
        enabled = state == Qt.Checked
        self.conn_mgr.set_view_only(self.exchange_name, enabled)
        self.view_only_badge.setVisible(enabled)

    def set_connecting(self):
        self.btn_toggle.setText("Connecting...")
        self.btn_toggle.setStyleSheet("QPushButton { background: #443300; color: #ffaa00; border: 1px solid #ffaa00; padding: 3px; border-radius: 3px; font-size: 11px; font-weight: bold;}")
        self.btn_toggle.setEnabled(False)

    def set_disconnecting(self):
        self.btn_toggle.setText("Disconnecting...")
        self.btn_toggle.setStyleSheet("QPushButton { background: #330011; color: #ff6666; border: 1px solid #ff6666; padding: 3px; border-radius: 3px; font-size: 11px; font-weight: bold;}")
        self.btn_toggle.setEnabled(False)

    def set_connected(self, connected):
        self.is_connected = connected
        self.btn_toggle.setEnabled(True)
        if connected:
            self.btn_toggle.setText("Disconnect")
            self.btn_toggle.setStyleSheet("QPushButton { background: #441111; color: #ff4444; border: 1px solid #ff4444; padding: 3px; border-radius: 3px; font-size: 11px; font-weight: bold;}")
        else:
            self.btn_toggle.setText("Connect")
            self.btn_toggle.setStyleSheet("QPushButton { background: #004422; color: #00ff88; border: 1px solid #00ff88; padding: 3px; border-radius: 3px; font-size: 11px; font-weight: bold;}")

class WorkspaceSettingsDialog(QDialog):
    def __init__(self, connection_manager, parent=None):
        super().__init__(parent)
        self.conn_mgr = connection_manager
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Dialog)
        self.setFixedSize(500, 700)
        self.setStyleSheet("""
            QDialog { background-color: #050505; border: 1px solid #333; }
            QTabWidget::pane { border: 1px solid #333; background: #050505; top: -1px; }
            QTabBar::tab { background: #111; color: #888; padding: 10px 15px; border: 1px solid #333; border-bottom: none; margin-right: 2px; }
            QTabBar::tab:selected { background: #050505; color: #00ff88; border-bottom: 2px solid #00ff88; }
            QScrollArea { border: none; background: transparent; }
            QScrollBar:vertical {
                background: #050505;
                width: 8px;
                margin: 0px;
            }
            QScrollBar::handle:vertical {
                background: #333;
                min-height: 20px;
                border-radius: 4px;
            }
            QScrollBar::handle:vertical:hover {
                background: #444;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 0px;
            }
        """)
        
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(1, 1, 1, 1) # Show the dialog border
        
        # Container to hold everything (to allow shadow/margins if needed)
        self.container = QWidget()
        self.container_layout = QVBoxLayout(self.container)
        self.container_layout.setContentsMargins(0, 0, 0, 0)
        self.container_layout.setSpacing(0)
        self.layout.addWidget(self.container)

        # Custom Title Bar
        self.title_bar = QFrame()
        self.title_bar.setFixedHeight(30)
        self.title_bar.setStyleSheet("background: #000; border-bottom: 1px solid #222;")
        self.title_layout = QHBoxLayout(self.title_bar)
        self.title_layout.setContentsMargins(10, 0, 0, 0)
        
        self.title_lbl = QLabel("SETTINGS")
        self.title_lbl.setStyleSheet("color: #eee; font-weight: bold; font-size: 11px; letter-spacing: 1px;")
        self.title_layout.addWidget(self.title_lbl)
        
        self.title_layout.addStretch()
        
        self.btn_close_top = WindowControlButton("close")
        self.btn_close_top.clicked.connect(self.accept)
        self.title_layout.addWidget(self.btn_close_top)
        
        self.container_layout.addWidget(self.title_bar)
        
        self.tabs = QTabWidget()
        self.container_layout.addWidget(self.tabs)
        
        # Connections Tab
        self.conn_tab = QWidget()
        self.conn_tab.setStyleSheet("background: #050505;")
        self.conn_layout = QVBoxLayout(self.conn_tab)
        self.conn_layout.setContentsMargins(10, 10, 10, 10)
        
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setStyleSheet("""
            QScrollArea { border: none; background: #050505; }
            QScrollBar:vertical {
                background: #050505;
                width: 8px;
                margin: 0px;
            }
            QScrollBar::handle:vertical {
                background: #333;
                min-height: 20px;
                border-radius: 4px;
            }
            QScrollBar::handle:vertical:hover {
                background: #444;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 0px;
            }
        """)
        
        scroll_content = QWidget()
        scroll_content.setStyleSheet("background: #050505;")
        self.scroll_layout = QVBoxLayout(scroll_content)
        self.scroll_layout.setAlignment(Qt.AlignTop)
        self.scroll_layout.setContentsMargins(5, 5, 5, 5)
        
        self.rows = {}
        
        # Futures Section
        self.scroll_layout.addWidget(self._create_header("FUTURES CONNECTIONS"))
        futures = ["MEXC", "BINANCE", "OKX", "BYBIT", "GATE", "BITGET", "BINGX", "ASTER", "KUCOIN"]
        for ex in futures:
            self._add_row(ex)
            
        self.scroll_layout.addSpacing(20)
        
        # Spot Section
        self.scroll_layout.addWidget(self._create_header("SPOT CONNECTIONS"))
        spots = ["MEXC_SPOT", "BINANCE_SPOT", "OKX_SPOT", "BYBIT_SPOT", "GATE_SPOT", "BITGET_SPOT", "BINGX_SPOT", "ASTER_SPOT", "KUCOIN_SPOT"]
        for ex in spots:
            self._add_row(ex)
            
        scroll.setWidget(scroll_content)
        self.conn_layout.addWidget(scroll)
        
        self.tabs.addTab(self.conn_tab, "Connections")
        self.layout.addWidget(self.tabs)
        
        # Connect to manager signals
        self.conn_mgr.status_changed.connect(self.update_row_status)

    def _create_header(self, text):
        lbl = QLabel(text)
        lbl.setStyleSheet("color: #00ff88; font-weight: bold; font-size: 11px; margin-top: 10px; margin-bottom: 5px;")
        return lbl

    def _add_row(self, ex):
        row = ConnectionRow(ex, self.conn_mgr)
        row.toggle_requested.connect(self._handle_toggle)
        row.set_connected(self.conn_mgr.is_connected(ex))
        self.scroll_layout.addWidget(row)
        self.rows[ex] = row

    def _handle_toggle(self, ex, target_state):
        if target_state:
            self.conn_mgr.start_exchange(ex)
        else:
            self.conn_mgr.stop_exchange(ex)

    def update_row_status(self, exchange, connected):
        # print(f"[WorkspaceSettings] Status update for {exchange}: connected={connected}")
        row_key = exchange.upper()
        if row_key in self.rows:
            # print(f"[WorkspaceSettings] Matching row for {row_key}. Setting connected: {connected}")
            self.rows[row_key].set_connected(connected)
        else:
            # print(f"[WorkspaceSettings] WARNING: Exchange {row_key} not found in UI rows! (Available: {list(self.rows.keys())})")
            pass

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.drag_pos = event.globalPos()

    def mouseMoveEvent(self, event):
        if hasattr(self, 'drag_pos') and event.buttons() == Qt.LeftButton:
            self.move(self.pos() + event.globalPos() - self.drag_pos)
            self.drag_pos = event.globalPos()
