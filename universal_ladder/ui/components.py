import json
import time
from datetime import datetime
from urllib.parse import urlencode

from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFrame, 
                             QPushButton, QDialog, QLineEdit, QListWidget, 
                             QAbstractItemView, QSpinBox, QDoubleSpinBox, QGraphicsDropShadowEffect, 
                             QStyle, QColorDialog, QTabWidget, QSizeGrip, QMenu, QScrollArea, QCheckBox,
                             QComboBox)
from PyQt5.QtCore import Qt, pyqtSignal, QTimer, QPoint, QRect
from PyQt5.QtGui import QFont, QColor, QBrush, QPen, QPainter, QFontMetrics, QPainterPath, QKeySequence

def get_ladder_win(widget):
    """Finds the parent LadderWidget for any child/layer."""
    curr = widget
    while curr:
        if hasattr(curr, 'tick_size'): # Characteristic of LadderWidget
            return curr
        curr = curr.parent()
    return widget.window() # Fallback

class TokenSelectorDialog(QDialog):
    symbol_selected = pyqtSignal(str)

    def __init__(self, tokens, current_symbol, parent=None):
        super().__init__(parent)
        self.tokens = tokens
        self.setWindowTitle("Select Token")
        self.setFixedSize(400, 500)
        self.setStyleSheet("""
            QDialog { background: #111; border: 1px solid #333; }
            QLineEdit { 
                background: #1a1a1a; color: #fff; border: 1px solid #444; 
                padding: 10px; font-size: 16px; border-radius: 5px; margin: 10px;
            }
            QListWidget { 
                background: #111; color: #ccc; border: none; font-size: 14px; outline: none;
            }
            QListWidget::item { padding: 8px 15px; border-bottom: 1px solid #222; }
            QListWidget::item:selected { background: #0066cc; color: #fff; }
            QListWidget::item:hover { background: #222; }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0); layout.setSpacing(0)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search token... (e.g. BTC, SOL, TRUMP)")
        self.search_input.textChanged.connect(self.filter_tokens)
        layout.addWidget(self.search_input)

        self.list_widget = QListWidget()
        self.list_widget.itemDoubleClicked.connect(self.on_item_double_clicked)
        layout.addWidget(self.list_widget)

        self.populate_list(self.tokens)
        
        # Center selection on current symbol if list is long
        items = self.list_widget.findItems(current_symbol, Qt.MatchExactly)
        if items:
            self.list_widget.setCurrentItem(items[0])
            self.list_widget.scrollToItem(items[0], QAbstractItemView.PositionAtCenter)

        self.search_input.setFocus()

    def populate_list(self, tokens):
        self.list_widget.clear()
        self.list_widget.addItems(tokens)
        if self.list_widget.count() > 0:
            self.list_widget.setCurrentRow(0)

    def filter_tokens(self, text):
        text = text.upper()
        filtered = [t for t in self.tokens if text in t]
        self.populate_list(filtered)

    def on_item_double_clicked(self, item):
        self.symbol_selected.emit(item.text())
        self.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Enter or event.key() == Qt.Key_Return:
            current = self.list_widget.currentItem()
            if current:
                self.symbol_selected.emit(current.text())
                self.accept()
        elif event.key() == Qt.Key_Escape:
            self.reject()
        elif event.key() == Qt.Key_Down:
            self.list_widget.setCurrentRow((self.list_widget.currentRow() + 1) % self.list_widget.count())
        elif event.key() == Qt.Key_Up:
            self.list_widget.setCurrentRow((self.list_widget.currentRow() - 1) % self.list_widget.count())
        else:
            super().keyPressEvent(event)

class PinButton(QPushButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(45, 22)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet("QPushButton { background: transparent; border: none; } QPushButton:hover { background: #333; }")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        
        color = QColor("#ffffff")
        painter.setPen(QPen(color, 1.5))
        
        if self.isChecked():
            painter.setBrush(QBrush(color))
        else:
            painter.setBrush(Qt.NoBrush)

        cx, cy = 22, 11
        # Pin head
        painter.drawRoundedRect(cx - 4, cy - 6, 8, 4, 1, 1)
        # Pin body
        path = QPainterPath()
        path.moveTo(cx - 5, cy - 2)
        path.lineTo(cx + 5, cy - 2)
        path.lineTo(cx + 3, cy + 2)
        path.lineTo(cx - 3, cy + 2)
        path.closeSubpath()
        painter.drawPath(path)
        # Pin needle
        painter.drawLine(cx, cy + 2, cx, cy + 8)

class WindowControlButton(QPushButton):
    def __init__(self, type_="close", parent=None):
        super().__init__(parent)
        self.type = type_ # "min", "max", "close"
        self.setFixedSize(45, 22)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet("QPushButton { border: none; background: transparent; }")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        
        # Background on hover
        is_hover = self.underMouse()
        if is_hover:
            if self.type == "close":
                painter.fillRect(self.rect(), QColor("#cc0000"))
            else:
                painter.fillRect(self.rect(), QColor("#333333"))
        
        # Icon color
        color = QColor("#ffffff") if is_hover else QColor("#888888")
        pen = QPen(color, 1.25)
        painter.setPen(pen)
        
        w, h = self.width(), self.height()
        cx, cy = w // 2, h // 2
        
        if self.type == "min":
            painter.drawLine(cx - 5, cy, cx + 5, cy)
        elif self.type == "max":
            # Draw a simple square for maximize
            painter.drawRect(cx - 5, cy - 5, 10, 10)
        elif self.type == "close":
            painter.drawLine(cx - 5, cy - 5, cx + 5, cy + 5)
            painter.drawLine(cx + 5, cy - 5, cx - 5, cy + 5)

class LinkGroupButton(QPushButton):
    group_changed = pyqtSignal(str)
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self.groups = ['---'] + [f'{i:03}' for i in range(1, 21)]
        base_colors = ['#ff4444', '#44ff44', '#44aaff', '#ffff44', '#ff44ff', 
                       '#ff8844', '#44ff88', '#8844ff', '#ff4488', '#88ff44']
        self.colors = ['#555555'] + (base_colors * 2)[:20]
        self.current_idx = 0
        
        self.setFixedSize(35, 20)
        self.setCursor(Qt.PointingHandCursor)
        self.clicked.connect(self.cycle_group)
        self.update_style()
        self.setToolTip("Window Link Group (Right-click for menu)")

    def cycle_group(self):
        new_idx = (self.current_idx + 1) % len(self.groups)
        self.set_group(self.groups[new_idx])

    def set_group(self, group_name):
        if group_name in self.groups:
            self.current_idx = self.groups.index(group_name)
            self.update_style()
            self.group_changed.emit(group_name)
        
    def update_style(self):
        text = self.groups[self.current_idx]
        color = self.colors[self.current_idx]
        self.setText(text)
        if text == '---':
            self.setStyleSheet(f"QPushButton {{ background: transparent; color: {color}; border: 1px solid #333; font-size: 10px; font-weight: bold; border-radius: 2px; margin-top: 1px; margin-bottom: 1px; }} QPushButton:hover {{ background: #222; }}")
        else:
            self.setStyleSheet(f"QPushButton {{ background: {color}33; color: {color}; border: 1px solid {color}; font-size: 10px; font-weight: bold; border-radius: 2px; margin-top: 1px; margin-bottom: 1px; }} QPushButton:hover {{ background: {color}66; }}")

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu { 
                background-color: #0c0c0c; 
                border: 1px solid #333;
                color: #ffffff;
                font-size: 11px;
                font-weight: bold;
            }
            QMenu::item {
                padding: 4px 25px 4px 15px;
                background-color: transparent;
            }
            QMenu::item:selected {
                background-color: #1a1a1a;
                color: #00ff88;
            }
            QMenu::separator {
                height: 1px;
                background: #222;
                margin: 4px 0px;
            }
        """)
        
        a_cancel = menu.addAction("Cancel link")
        menu.addSeparator()
        
        actions = {}
        for g in self.groups[1:]:
            act = menu.addAction(g)
            actions[act] = g
            if g == self.groups[self.current_idx]:
                act.setCheckable(True)
                act.setChecked(True)
                
        action = menu.exec_(event.globalPos())
        if action == a_cancel:
            self.set_group('---')
        elif action in actions:
            self.set_group(actions[action])

class ExchangeButton(QPushButton):
    rightClicked = pyqtSignal()
    def mousePressEvent(self, event):
        if event.button() == Qt.RightButton:
            self.rightClicked.emit()
        else:
            super().mousePressEvent(event)

class MarketTypeButton(QPushButton):
    type_changed = pyqtSignal(str) # "spot" or "futures"
    
    def __init__(self, initial_type="futures", parent=None):
        super().__init__(parent)
        self.market_type = initial_type.lower()
        self.setFixedSize(35, 20)
        self.setCursor(Qt.PointingHandCursor)
        self.clicked.connect(self.toggle_type)
        self.update_style()
        self.setToolTip("Market Type: S (Spot) / F (Futures)")

    def toggle_type(self):
        new_type = "spot" if self.market_type == "futures" else "futures"
        self.set_type(new_type)

    def set_type(self, market_type):
        self.market_type = market_type.lower()
        self.update_style()
        self.type_changed.emit(self.market_type)
        
    def update_style(self):
        text = "S" if self.market_type == "spot" else "F"
        # Spot: Green/Emerald, Futures: Orange/Gold
        color = "#00ff88" if self.market_type == "spot" else "#ffaa00"
        self.setText(text)
        self.setStyleSheet(f"""
            QPushButton {{ 
                background: transparent; 
                color: {color}; 
                border: 1px solid {color}; 
                font-size: 10px; 
                font-weight: bold; 
                border-radius: 2px; 
                margin-top: 1px; 
                margin-bottom: 1px; 
            }} 
            QPushButton:hover {{ background: {color}33; }}
        """)

class CustomTitleBar(QWidget):
    detach_requested = pyqtSignal()
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(22) 
        self.setStyleSheet("background-color: #000000; border-bottom: 1px solid #333;")
        
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 0, 5, 0)
        layout.setSpacing(0)

        self.btn_settings = QPushButton("SETTINGS")
        self.btn_settings.setFixedSize(100, 22)
        self.btn_settings.setStyleSheet("""
            QPushButton { 
                background: transparent; color: #eee; border: none; 
                font-size: 12px; font-weight: bold; margin-left: 5px; text-align: left;
            }
            QPushButton:hover { color: #00ff88; }
        """)
        self.btn_settings.setCursor(Qt.PointingHandCursor)
        self.btn_settings.clicked.connect(self.on_settings_clicked)
        layout.addWidget(self.btn_settings)
        
        layout.addStretch()

        # Market Type Toggle (S/F)
        self.btn_market = MarketTypeButton()
        # Initial type should be set by the window later or via env
        layout.addWidget(self.btn_market)
        layout.addSpacing(5)

        self.btn_link = LinkGroupButton()
        self.btn_link.group_changed.connect(self.on_link_group_changed)
        layout.addWidget(self.btn_link)

        btn_style = "QPushButton { background: transparent; border: none; } QPushButton:hover { background: #333; }"
        close_style = "QPushButton { background: transparent; border: none; } QPushButton:hover { background: #cc0000; }"

        self.btn_pin = PinButton()
        self.btn_pin.clicked.connect(self.toggle_pin)
        layout.addWidget(self.btn_pin)

        self.btn_min = WindowControlButton("min")
        self.btn_min.clicked.connect(self.window().showMinimized)
        layout.addWidget(self.btn_min)

        self.btn_max = WindowControlButton("max")
        self.btn_max.clicked.connect(self.toggle_max)
        layout.addWidget(self.btn_max)

        self.btn_close = WindowControlButton("close")
        self.btn_close.clicked.connect(get_ladder_win(self).close if hasattr(get_ladder_win(self), 'close') else self.window().close)
        layout.addWidget(self.btn_close)

        self._is_dragging = False
        self._drag_start_pos = QPoint()

    def on_link_group_changed(self, group):
        import sys
        print(f"[IPC] LINK_GROUP:{group}", flush=True)

    def on_settings_clicked(self):
        win = get_ladder_win(self)
        if hasattr(win, 'open_settings'):
            win.open_settings()

    def toggle_pin(self):
        win = get_ladder_win(self)
        is_pinned = self.btn_pin.isChecked()
        
        # Pin logic usually works on top-level window, but modular widgets might stay inside
        root = win.window()
        if is_pinned:
            root.setWindowFlags(root.windowFlags() | Qt.WindowStaysOnTopHint)
            self.btn_pin.setToolTip("Unpin window")
        else:
            root.setWindowFlags(root.windowFlags() & ~Qt.WindowStaysOnTopHint)
            self.btn_pin.setToolTip("Pin window")
            
        root.show()

    def toggle_max(self):
        if self.window().isMaximized():
            self.window().showNormal()
            self.btn_max.setIcon(self.style().standardIcon(QStyle.SP_TitleBarMaxButton))
        else:
            self.window().showMaximized()
            self.btn_max.setIcon(self.style().standardIcon(QStyle.SP_TitleBarNormalButton))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._is_dragging = True
            self._drag_start_pos = event.globalPos()

    def mouseMoveEvent(self, event):
        if self._is_dragging:
            delta = event.globalPos() - self._drag_start_pos
            if delta.manhattanLength() > 20:
                self.detach_requested.emit()
                import sys
                print("[IPC] DETACH_REQUESTED", flush=True)
                self._is_dragging = False

    def mouseReleaseEvent(self, event):
        self._is_dragging = False

class HotkeyButton(QPushButton):
    key_changed = pyqtSignal(int, int) # q_key, native_key

    def __init__(self, key_data, parent=None):
        super().__init__(parent)
        # key_data can be int (old) or dict {'key': int, 'native': int}
        if isinstance(key_data, dict):
            self.q_key = key_data.get('key', 0)
            self.native_key = key_data.get('native', 0)
        else:
            self.q_key = key_data
            self.native_key = 0
            
        self.waiting_for_key = False
        self.update_text()
        self.clicked.connect(self.start_assignment)
        self.setFixedWidth(120)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet("""
            QPushButton { 
                background: #1a1a1a; color: #00ff88; border: 1px solid #333; 
                padding: 5px; font-weight: bold; border-radius: 3px; 
            }
            QPushButton:hover { background: #222; border-color: #00ff88; }
        """)

    def start_assignment(self):
        self.waiting_for_key = True
        self.setText("Press Key...")
        self.setStyleSheet("QPushButton { background: #333; color: white; border: 1px solid #00ff88; }")
        self.setFocus()

    def update_text(self):
        # Force explicit labels for modifiers to avoid weird glyphs
        if self.q_key == Qt.Key_Shift: text = "Shift"
        elif self.q_key == Qt.Key_Control: text = "Ctrl"
        elif self.q_key == Qt.Key_Alt: text = "Alt"
        elif self.q_key == Qt.Key_Space: text = "Space"
        else:
            text = QKeySequence(self.q_key).toString()
            if not text:
                text = f"Key:{self.q_key}"
        self.setText(text)

    def keyPressEvent(self, event):
        if self.waiting_for_key:
            key = event.key()
            native = event.nativeVirtualKey()
            if key == Qt.Key_Escape:
                self.waiting_for_key = False
                self.update_text()
                self.setStyleSheet("QPushButton { background: #1a1a1a; color: #00ff88; border: 1px solid #333; }")
                return
            
            self.q_key = key
            self.native_key = native
            self.waiting_for_key = False
            self.update_text()
            self.setStyleSheet("QPushButton { background: #1a1a1a; color: #00ff88; border: 1px solid #333; }")
            self.key_changed.emit(key, native)
        else:
            super().keyPressEvent(event)

class SettingsDialog(QDialog):
    def __init__(self, parent=None, presets=None, bubble_size=15, tape_spacing=42, volume_weight=100, collapse_btn_width=60, collapse_btn_height=15, multi_tape=False):
        super().__init__(parent)
        self.parent_window = parent
        self.multi_tape = multi_tape
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Dialog)
        self.resize(450, 600)
        self.presets = presets or [10, 5, 50, 250, 1000]
        self.setStyleSheet("""
            QDialog { background-color: #050505; border: 1px solid #333; }
            QLabel { color: #aaa; font-weight: bold; margin-top: 5px; font-size: 11px; }
            QSpinBox, QLineEdit { background-color: #1a1a1a; color: #eee; border: 1px solid #333; padding: 4px; font-size: 11px; }
            QPushButton#ColorBtn { border: 1px solid #444; border-radius: 2px; min-height: 20px; }
            QTabWidget::pane { border: 1px solid #333; background: #050505; top: -1px; }
            QTabBar::tab { background: #111; color: #888; padding: 8px 12px; border: 1px solid #333; border-bottom: none; border-top-left-radius: 4px; border-top-right-radius: 4px; margin-right: 2px; font-size: 10px; font-weight: bold; }
            QTabBar::tab:selected { background: #1a1a1a; color: #00ff88; border-bottom: 2px solid #00ff88; }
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
        self.layout.setContentsMargins(1, 1, 1, 1)
        
        container = QWidget()
        container.setObjectName("SettingsContainer")
        container.setStyleSheet("QWidget#SettingsContainer { background-color: #050505; border: 1px solid #333; }")
        self.layout.addWidget(container)
        
        self.inner_layout = QVBoxLayout(container)
        self.inner_layout.setContentsMargins(5, 5, 5, 5)
        
        shadow = QGraphicsDropShadowEffect()
        shadow.setBlurRadius(20)
        shadow.setXOffset(0)
        shadow.setYOffset(0)
        shadow.setColor(QColor(0, 0, 0, 180))
        container.setGraphicsEffect(shadow)
        
        title_layout = QHBoxLayout()
        title_lbl = QLabel("SETTINGS")
        title_lbl.setStyleSheet("color: #eee; font-size: 11px; font-weight: bold; letter-spacing: 1px; margin-left: 5px;")
        title_layout.addWidget(title_lbl)
        title_layout.addStretch()
        
        self.btn_close = WindowControlButton("close")
        self.btn_close.setFixedSize(32, 22) # Slightly wider/shorter to fit nicely
        self.btn_close.clicked.connect(self.accept)
        title_layout.addWidget(self.btn_close)
        self.inner_layout.addLayout(title_layout)
        
        self.tabs = QTabWidget()
        self.inner_layout.addWidget(self.tabs)
        
        # --- TAB 1: GENERAL ---
        self.tab_general = QWidget()
        self.gen_scroll = QScrollArea()
        self.gen_scroll.setWidgetResizable(True)
        self.gen_scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        self.gen_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.gen_scroll.viewport().setStyleSheet("background: transparent;")
        self.gen_content = QWidget()
        self.gen_content.setStyleSheet("background: transparent;")
        self.gen_layout = QVBoxLayout(self.gen_content)
        self.gen_layout.addWidget(QLabel("ПРЕСЕТЫ ОБЪЕМА (USD)"))
        self.inputs = []
        for i, val in enumerate(self.presets):
            row = QHBoxLayout()
            lbl = QLabel(f"Объем {i+1}:")
            lbl.setMinimumWidth(50)
            row.addWidget(lbl)
            sb = QSpinBox()
            sb.setRange(1, 1000000); sb.setValue(val); sb.valueChanged.connect(self.auto_save)
            row.addWidget(sb); self.inputs.append(sb)
            self.gen_layout.addLayout(row)
            
        self.gen_layout.addSpacing(10)
        self.gen_layout.addWidget(QLabel("НАСТРОЙКИ ЛЕНТЫ"))
        self.sb_bubble_size = self._create_spin_row(self.gen_layout, "Миним. размер пузыря:", 1, 50, bubble_size, 
                                                   "Минимальный диаметр кружка сделки в пикселях.")
        self.sb_spacing = self._create_spin_row(self.gen_layout, "Отступ ленты:", 0, 150, tape_spacing,
                                               "Расстояние (шаг) между кружками сделок в ленте (горизонтальный интервал).")
        self.sb_weight = self._create_spin_row(self.gen_layout, "Множитель объема (%):", 1, 500, volume_weight,
                                              "Общий масштаб всех пузырьков сделок. Увеличьте, чтобы сделать ленту крупнее.")
        self.sb_tape_v_power = self._create_double_spin_row(self.gen_layout, "Степень объема:", 0.1, 1.0, getattr(self.parent_window, 'tape_volume_power', 0.4),
                                                         "Коэффициент масштабирования. Чем выше, тем сильнее видна разница между мелкими и крупными сделками.")
        self.sb_tape_a_speed = self._create_double_spin_row(self.gen_layout, "Скорость анимации:", 0.1, 0.9, getattr(self.parent_window, 'tape_anim_speed', 0.7),
                                                         "Как долго сделка остается видимой на экране. Меньше значение — дольше держится.")
        self.cb_adaptive_tape = QCheckBox("Адаптивный размер (ликвидность)")
        self.cb_adaptive_tape.setToolTip("Автоматически подстраивает размеры пузырей под текущую волатильность и ликвидность монеты (на базе 5м свечей).")
        self.cb_adaptive_tape.setChecked(getattr(self.parent_window, 'tape_adaptive_sizing', False))
        self.cb_adaptive_tape.setStyleSheet("QCheckBox { color: #00ff88; font-weight: bold; margin-top: 5px; } "
                                         "QCheckBox::indicator { border: 1px solid #444; width: 14px; height: 14px; background: #1a1a1a; } "
                                         "QCheckBox::indicator:checked { background: #00ff88; }")
        self.cb_adaptive_tape.stateChanged.connect(self.auto_save)
        self.gen_layout.addWidget(self.cb_adaptive_tape)

        self.gen_layout.addSpacing(10)
        self.gen_layout.addWidget(QLabel("КНОПКИ S/H (Show/Hide)"))
        self.sb_collapse_w = self._create_spin_row(self.gen_layout, "Ширина:", 10, 100, collapse_btn_width,
                                                  "Ширина кнопок сворачивания боковых панелей (Биржи/Объемы).")
        self.sb_collapse_h = self._create_spin_row(self.gen_layout, "Высота:", 10, 50, collapse_btn_height,
                                                  "Высота кнопок сворачивания боковых панелей.")
        
        self.gen_layout.addSpacing(10)
        self.gen_layout.addWidget(QLabel("НАСТРОЙКИ СТАКАНА (ORDER BOOK)"))
        self.sb_row_h = self._create_spin_row(self.gen_layout, "Высота ячейки:", 1, 40, getattr(self.parent_window, 'row_height', 20),
                                             "Высота одной строки цены в стакане. Рекомендуется 18-22.")
        self.sb_density_top_pct = self._create_spin_row(self.gen_layout, "Топ стакана % (1-50):", 1, 50, getattr(self.parent_window, 'density_top_pct', 5),
                                                       "Процент лучших заявок от края стакана для расчета средней плотности.")
        self.sb_density_mult = self._create_double_spin_row(self.gen_layout, "Множитель плотности (1.0-10.0):", 1.0, 10.0, getattr(self.parent_window, 'density_book_multiplier', 2.0),
                                                        "На сколько объем должен превышать средний, чтобы строка подсветилась цветом.")
        
        self.gen_layout.addSpacing(15)
        mt_row = QHBoxLayout()
        self.cb_multi_tape = QCheckBox("Показать все ленты (Mixed)")
        self.cb_multi_tape.setChecked(self.multi_tape)
        self.cb_multi_tape.setToolTip("Отображать сделки со всех подключенных бирж одновременно в одной ленте.")
        self.cb_multi_tape.setStyleSheet("QCheckBox { color: #00ff88; font-weight: bold; } QCheckBox::indicator { border: 1px solid #444; width: 14px; height: 14px; background: #1a1a1a; } QCheckBox::indicator:checked { background: #00ff88; }")
        self.cb_multi_tape.stateChanged.connect(self.auto_save)
        mt_row.addWidget(self.cb_multi_tape)

        mt_row.addSpacing(10)
        self.combo_multi_mode = QComboBox()
        self.combo_multi_mode.addItems(["Объединенная", "Раздельная"])
        curr_mode = getattr(self.parent_window, 'multi_tape_mode', 'Объединенная')
        if curr_mode == 'Consolidated': curr_mode = 'Объединенная'
        elif curr_mode == 'Independent': curr_mode = 'Раздельная'
        self.combo_multi_mode.setCurrentText(curr_mode)
        self.combo_multi_mode.setToolTip("Объединенная: все биржи в один ряд. Раздельная: каждая биржа в своей колонке.")
        self.combo_multi_mode.setStyleSheet("QComboBox { background: #1a1a1a; color: #fff; border: 1px solid #444; padding: 4px 8px; font-size: 11px; min-width: 140px; }")
        self.combo_multi_mode.currentTextChanged.connect(self.auto_save)
        mt_row.addWidget(self.combo_multi_mode)
        mt_row.addStretch()
        self.gen_layout.addLayout(mt_row)

        self.gen_layout.addStretch()
        self.gen_scroll.setWidget(self.gen_content)
        final_gen_layout = QVBoxLayout(self.tab_general)
        final_gen_layout.setContentsMargins(0, 0, 0, 0)
        final_gen_layout.addWidget(self.gen_scroll)
        self.tabs.addTab(self.tab_general, "GENERAL")
        
        # --- TAB 2: COLORS ---
        self.tab_colors = QWidget()
        self.colors_scroll = QScrollArea()
        self.colors_scroll.setWidgetResizable(True)
        self.colors_scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        self.colors_scroll.viewport().setStyleSheet("background: transparent;")
        
        self.colors_content = QWidget()
        self.colors_content.setStyleSheet("background: transparent; color: #eee;")
        self.colors_layout = QVBoxLayout(self.colors_content)
        
        self.colors_layout.addWidget(QLabel("MAIN COLORS"))
        self.btn_buy_col = self._add_color_row(self.colors_layout, "Buy Color:", getattr(self.parent_window, 'color_buy', '#00ff88'), "buy")
        self.btn_sell_col = self._add_color_row(self.colors_layout, "Sell Color:", getattr(self.parent_window, 'color_sell', '#ff4444'), "sell")
        self.btn_bg_col = self._add_color_row(self.colors_layout, "BG Color:", getattr(self.parent_window, 'color_bg', '#050505'), "bg")
        
        self.colors_layout.addSpacing(15)
        self.colors_layout.addWidget(QLabel("EXCHANGE LIMIT COLORS"))
        self.btn_mexc_col = self._add_color_row(self.colors_layout, "MEXC:", getattr(self.parent_window, 'color_mexc', '#00ff88'), "mexc")
        self.btn_binance_col = self._add_color_row(self.colors_layout, "Binance:", getattr(self.parent_window, 'color_binance', '#F3BA2F'), "binance")
        self.btn_okx_col = self._add_color_row(self.colors_layout, "OKX:", getattr(self.parent_window, 'color_okx', '#ffffff'), "okx")
        self.btn_bybit_col = self._add_color_row(self.colors_layout, "Bybit:", getattr(self.parent_window, 'color_bybit', '#00aaff'), "bybit")
        self.btn_gate_col = self._add_color_row(self.colors_layout, "Gate.io:", getattr(self.parent_window, 'color_gate', '#f78e1e'), "gate")
        self.btn_bitget_col = self._add_color_row(self.colors_layout, "Bitget:", getattr(self.parent_window, 'color_bitget', '#00f0ff'), "bitget")
        
        self.colors_layout.addSpacing(15)
        self.colors_layout.addWidget(QLabel("MY ORDERS"))
        self.btn_my_buy_border_col = self._add_color_row(self.colors_layout, "My Buy Border:", getattr(self.parent_window, 'color_my_buy_border', '#00ff88'), "my_buy_border")
        self.btn_my_buy_bg_col = self._add_color_row(self.colors_layout, "My Buy BG:", getattr(self.parent_window, 'color_my_buy_bg', 'rgba(0, 255, 136, 30)'), "my_buy_bg")
        self.btn_my_sell_border_col = self._add_color_row(self.colors_layout, "My Sell Border:", getattr(self.parent_window, 'color_my_sell_border', '#ff4444'), "my_sell_border")
        self.btn_my_sell_bg_col = self._add_color_row(self.colors_layout, "My Sell BG:", getattr(self.parent_window, 'color_my_sell_bg', 'rgba(255, 68, 68, 30)'), "my_sell_bg")
        
        self.colors_layout.addSpacing(15)
        self.colors_layout.addWidget(QLabel("BEST BID/ASK"))
        self.btn_best_bid_col = self._add_color_row(self.colors_layout, "Best Bid:", getattr(self.parent_window, 'color_best_bid', 'rgba(0, 255, 136, 40)'), "best_bid")
        self.btn_best_ask_col = self._add_color_row(self.colors_layout, "Best Ask:", getattr(self.parent_window, 'color_best_ask', 'rgba(255, 77, 77, 40)'), "best_ask")
        
        self.colors_layout.addStretch()
        self.colors_scroll.setWidget(self.colors_content)
        
        final_colors_layout = QVBoxLayout(self.tab_colors)
        final_colors_layout.addWidget(self.colors_scroll)
        self.tabs.addTab(self.tab_colors, "COLORS")
        
        # --- TAB: TRADING ---
        self.tab_trading = QWidget()
        self.trading_layout = QVBoxLayout(self.tab_trading)
        self.tabs.addTab(self.tab_trading, "TRADING")
        
        self.trading_content = QWidget()
        self.trading_inner_layout = QVBoxLayout(self.trading_content)
        self.trading_inner_layout.setContentsMargins(10, 10, 10, 10); self.trading_inner_layout.setSpacing(10)
        
        # Deferred Order Slippage
        row_slip = QHBoxLayout()
        lbl_slip = QLabel("Deferred Slippage (ticks):")
        lbl_slip.setToolTip("0 = Market Order, >0 = Stop Limit with offset")
        row_slip.addWidget(lbl_slip)
        self.sb_pending_slippage = QSpinBox()
        self.sb_pending_slippage.setRange(0, 500)
        self.sb_pending_slippage.setValue(getattr(self.parent_window, "pending_slippage", 0))
        self.sb_pending_slippage.setStyleSheet("background: #1a1a1a; color: #fff; border: 1px solid #333; padding: 4px;")
        def on_slip_changed(v):
            self.parent_window.pending_slippage = v
            self.auto_save()
        self.sb_pending_slippage.valueChanged.connect(on_slip_changed)
        row_slip.addWidget(self.sb_pending_slippage)
        self.trading_inner_layout.addLayout(row_slip)
        
        self.trading_inner_layout.addStretch()
        self.trading_layout.addWidget(self.trading_content)
        
        # --- TAB 3: PROXY ---
        self.tab_proxy = QWidget()
        self.proxy_scroll = QScrollArea()
        self.proxy_scroll.setWidgetResizable(True)
        self.proxy_scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        
        self.proxy_content = QWidget()
        self.proxy_layout = QVBoxLayout(self.proxy_content)
        self.proxy_layout.setContentsMargins(10, 10, 10, 10)
        
        def add_proxy_section(exchange_name, attr_prefix):
            self.proxy_layout.addWidget(QLabel(f"{exchange_name.upper()} PROXY"))
            
            # Proxy URL
            row_url = QHBoxLayout()
            row_url.addWidget(QLabel("URL:"))
            edit = QLineEdit()
            edit.setPlaceholderText("http://user:pass@ip:port")
            val = getattr(self.parent_window, f"{attr_prefix}proxy_url", "") if attr_prefix else getattr(self.parent_window, "proxy_url", "")
            edit.setText(val)
            def on_url_changed(text, p=attr_prefix):
                attr = f"{p}proxy_url" if p else "proxy_url"
                setattr(self.parent_window, attr, text)
                self.auto_save()
            edit.textChanged.connect(on_url_changed)
            row_url.addWidget(edit)
            self.proxy_layout.addLayout(row_url)
            
            # Proxy Mode
            row_mode = QHBoxLayout()
            row_mode.addWidget(QLabel("Mode:"))
            combo = QComboBox()
            combo.addItems(["Disabled", "Private Only", "All Connections"])
            combo.setStyleSheet("""
                QComboBox { background: #1a1a1a; color: #fff; border: 1px solid #333; padding: 4px; font-size: 11px; }
                QComboBox QAbstractItemView { background: #1a1a1a; color: #fff; selection-background-color: #333; }
            """)
            mode_val = getattr(self.parent_window, f"{attr_prefix}proxy_mode", "Private Only") if attr_prefix else getattr(self.parent_window, "proxy_mode", "Private Only")
            combo.setCurrentText(mode_val)
            def on_mode_changed(text, p=attr_prefix):
                attr = f"{p}proxy_mode" if p else "proxy_mode"
                setattr(self.parent_window, attr, text)
                self.auto_save()
            combo.currentTextChanged.connect(on_mode_changed)
            row_mode.addWidget(combo)
            self.proxy_layout.addLayout(row_mode)
            self.proxy_layout.addSpacing(10)

        add_proxy_section("MEXC (Global)", "")
        add_proxy_section("Binance", "binance_")
        add_proxy_section("OKX", "okx_")
        add_proxy_section("Bybit", "bybit_")
        add_proxy_section("Gate", "gate_")
        add_proxy_section("Bitget", "bitget_")
        
        self.proxy_layout.addStretch()
        self.proxy_scroll.setWidget(self.proxy_content)
        final_proxy_layout = QVBoxLayout(self.tab_proxy)
        final_proxy_layout.addWidget(self.proxy_scroll)
        # Only show PROXY tab in standalone mode; workspace manages proxy via ConnectionManager
        if not getattr(self.parent_window, 'is_embedded', False):
            self.tabs.addTab(self.tab_proxy, "PROXY")
        
        # --- TAB 2: CONNECTIONS (REMOVED) ---
        
        # --- TAB 2: CONNECTIONS (REMOVED PART 2) ---
        
        # BYBIT REMOVED
        
        # GATE REMOVED

        # BITGET_KEY_REMOVED

        # BITGET_SECRET_REMOVED

        # BITGET_PASS_REMOVED
        
        # TAB REMOVED

        # --- TAB 3: HOTKEYS ---
        self.tab_keys = QWidget()
        self.keys_layout = QVBoxLayout(self.tab_keys)
        self.keys_layout.setContentsMargins(10, 10, 10, 10)
        
        # Helper to add hotkey row
        def add_key_row(label, attr_name):
            row = QHBoxLayout()
            lbl = QLabel(label)
            lbl.setStyleSheet("color: #ccc; font-weight: normal; margin-top: 5px;")
            row.addWidget(lbl)
            row.addStretch()
            
            curr_key_data = Qt.Key_F
            if isinstance(self.parent_window.hotkeys, dict):
                curr_key_data = self.parent_window.hotkeys.get(attr_name, Qt.Key_F)
            
            btn = HotkeyButton(curr_key_data)
            btn.key_changed.connect(lambda k, n: self.update_hotkey(attr_name, k, n))
            row.addWidget(btn)
            self.keys_layout.addLayout(row)
            return btn

        def add_category(text):
            lbl = QLabel(text)
            lbl.setStyleSheet("color: #00ff88; font-weight: bold; font-size: 10px; margin-top: 15px; border-bottom: 1px solid #222; padding-bottom: 3px;")
            self.keys_layout.addWidget(lbl)

        add_category("TRADING HOTKEYS")
        add_key_row("Cancel All Orders:", "cancel_all")
        add_key_row("Market Buy:", "market_buy")
        add_key_row("Market Sell:", "market_sell")
        add_key_row("Close Position:", "close_position")
        add_key_row("SL/TP Mode (Hold):", "sl_tp")
        add_key_row("Deferred Entry (Hold):", "pendings")
        
        add_category("NAVIGATION")
        add_key_row("Recenter Ladder:", "recenter")
        add_key_row("Token Selector:", "tokens")
        add_key_row("Scale/Zoom Mode:", "scale")
        
        self.keys_layout.addStretch()
        self.tabs.addTab(self.tab_keys, "HOTKEYS")
        
        # Add a size grip for resizability in frameless mode
        self.size_grip_layout = QHBoxLayout()
        self.size_grip_layout.addStretch()
        self.size_grip = QSizeGrip(self)
        self.size_grip.setStyleSheet("background: transparent;")
        self.size_grip_layout.addWidget(self.size_grip)
        self.inner_layout.addLayout(self.size_grip_layout)

    def _create_spin_row(self, layout, label_text, min_v, max_v, curr_v, tooltip=""):
        row = QHBoxLayout()
        lbl = QLabel(label_text)
        if tooltip: 
            lbl.setToolTip(tooltip)
            lbl.setStyleSheet("border-bottom: 1px dotted #555;") # Индикация наличия подсказки
        row.addWidget(lbl)
        sb = QSpinBox()
        sb.setRange(min_v, max_v); sb.setValue(curr_v); sb.valueChanged.connect(self.auto_save)
        if tooltip: sb.setToolTip(tooltip)
        row.addWidget(sb)
        layout.addLayout(row)
        return sb

    def _create_double_spin_row(self, layout, label_text, min_v, max_v, curr_v, tooltip=""):
        row = QHBoxLayout()
        lbl = QLabel(label_text)
        if tooltip: 
            lbl.setToolTip(tooltip)
            lbl.setStyleSheet("border-bottom: 1px dotted #555;")
        row.addWidget(lbl)
        sb = QDoubleSpinBox()
        from PyQt5.QtCore import QLocale
        sb.setLocale(QLocale(QLocale.English, QLocale.UnitedStates))
        sb.setRange(min_v, max_v); sb.setSingleStep(0.1); sb.setValue(curr_v); sb.valueChanged.connect(self.auto_save)
        if tooltip: sb.setToolTip(tooltip)
        row.addWidget(sb)
        layout.addLayout(row)
        return sb

    def _add_color_row(self, layout, label, color, type_):
        row = QHBoxLayout()
        row.addWidget(QLabel(label))
        btn = QPushButton()
        btn.setObjectName("ColorBtn")
        btn.setFixedWidth(60)
        btn.setStyleSheet(f"background-color: {color};")
        btn.clicked.connect(lambda: self.pick_color(type_, btn))
        row.addWidget(btn)
        layout.addLayout(row)
        return btn

    def pick_color(self, type_, btn):
        style = btn.styleSheet()
        try:
            curr_hex = style.split(":")[1].strip().replace(";", "")
            curr_col = QColor(curr_hex)
        except:
            curr_col = QColor("#ffffff")
            
        color = QColorDialog.getColor(curr_col, self, "Select Color")
        if color.isValid():
            hex_col = color.name()
            btn.setStyleSheet(f"background-color: {hex_col};")
            if type_ == "buy": self.parent_window.color_buy = hex_col
            elif type_ == "sell": self.parent_window.color_sell = hex_col
            elif type_ == "bg": self.parent_window.color_bg = hex_col
            elif type_ == "mexc": self.parent_window.color_mexc = hex_col
            elif type_ == "binance": self.parent_window.color_binance = hex_col
            elif type_ == "okx": self.parent_window.color_okx = hex_col
            elif type_ == "bybit": self.parent_window.color_bybit = hex_col
            elif type_ == "gate": self.parent_window.color_gate = hex_col
            elif type_ == "bitget": self.parent_window.color_bitget = hex_col
            elif type_ == "my_buy_border": self.parent_window.color_my_buy_border = hex_col
            elif type_ == "my_buy_bg": self.parent_window.color_my_buy_bg = hex_col
            elif type_ == "my_sell_border": self.parent_window.color_my_sell_border = hex_col
            elif type_ == "my_sell_bg": self.parent_window.color_my_sell_bg = hex_col
            elif type_ == "best_bid": self.parent_window.color_best_bid = hex_col
            elif type_ == "best_ask": self.parent_window.color_best_ask = hex_col
            self.auto_save()

    def update_hotkey(self, attr_name, q_key, n_key):
        if not self.parent_window: return
        if not hasattr(self.parent_window, 'hotkeys'):
            self.parent_window.hotkeys = {}
        
        # We now store as dict to be layout-independent
        self.parent_window.hotkeys[attr_name] = {"key": q_key, "native": n_key}
        self.auto_save()

    def auto_save(self):
        if not self.parent_window: return
        self.parent_window.volume_presets = [sb.value() for sb in self.inputs]
        self.parent_window.bubble_size = self.sb_bubble_size.value()
        self.parent_window.tape_spacing = self.sb_spacing.value()
        self.parent_window.volume_weight = self.sb_weight.value()
        self.parent_window.collapse_btn_width = self.sb_collapse_w.value()
        self.parent_window.collapse_btn_height = self.sb_collapse_h.value()
        self.parent_window.density_top_pct = self.sb_density_top_pct.value()
        self.parent_window.density_book_multiplier = self.sb_density_mult.value()
        
        mode_val = self.combo_multi_mode.currentText()
        if mode_val == "Объединенная": mode_val = "Consolidated"
        elif mode_val == "Раздельная": mode_val = "Independent"
        self.parent_window.multi_tape_mode = mode_val
        
        # Hotkeys are updated via lambda Signals in update_hotkey
        
        if hasattr(self.parent_window, 'apply_settings'):
            # The method signature for apply_settings expects ALL these parameters
            # and we add the new multi_tape_mode at the end.
            # NOTE: We must ensure ladder_app.py apply_settings matches this!
            self.parent_window.apply_settings(
                self.parent_window.volume_presets, 
                self.parent_window.bubble_size,
                self.parent_window.tape_spacing,
                self.parent_window.volume_weight,
                self.sb_row_h.value(),
                self.parent_window.color_buy,
                self.parent_window.color_sell,
                self.parent_window.color_bg,
                self.parent_window.color_mexc,
                self.parent_window.color_binance,
                self.parent_window.color_okx,
                self.parent_window.color_bybit,
                self.parent_window.color_gate,
                self.parent_window.color_bitget,
                self.parent_window.color_my_buy_border,
                self.parent_window.color_my_buy_bg,
                self.parent_window.color_my_sell_border,
                self.parent_window.color_my_sell_bg,
                self.parent_window.color_best_bid,
                self.parent_window.color_best_ask,
                self.parent_window.collapse_btn_width,
                self.parent_window.collapse_btn_height,
                self.parent_window.density_top_pct,
                self.parent_window.density_book_multiplier,
                self.cb_multi_tape.isChecked(),
                self.parent_window.multi_tape_mode,
                tape_volume_power=self.sb_tape_v_power.value(),
                tape_anim_speed=self.sb_tape_a_speed.value(),
                tape_adaptive_sizing=self.cb_adaptive_tape.isChecked()
            )
        
        # Save keys to keys.json (spot_ prefix) immediately on any change
        if hasattr(self.parent_window, 'save_config'):
            self.parent_window.save_config()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.drag_pos = event.globalPos()
    def mouseMoveEvent(self, event):
        if hasattr(self, 'drag_pos') and event.buttons() == Qt.LeftButton:
            self.move(self.pos() + event.globalPos() - self.drag_pos)
            self.drag_pos = event.globalPos()

class VolumeOverlay(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("VolumeOverlay")
        self.setFixedWidth(72)
        self.setMinimumHeight(220)
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(6, 8, 6, 8)
        self.layout.setSpacing(6)
        self.setStyleSheet("""
            QWidget#VolumeOverlay { 
                background: rgba(10, 10, 10, 230); 
                border: 1px solid #444;
                border-radius: 8px; 
            }
            QPushButton.ExchangeBtn {
                margin-bottom: 2px;
                min-height: 35px;
                font-size: 11px;  
            }
            QPushButton#CollapseBtn {
                background: transparent;
                border: none;
                border-top: 1px solid #444;
                border-bottom: 1px solid #444;
                border-radius: 0px;
                margin: 5px 0;
                font-size: 10px;
            }
            QPushButton#CollapseBtn:hover {
                border-color: #00ff88;
                background: rgba(0, 255, 136, 10);
            }
            QPushButton.ExchangeBtn:checked[source="MEXC"] { background: #00ff88; color: black; border-color: #00ff88; }
            QPushButton.ExchangeBtn:checked[source="BINANCE"] { background: #F3BA2F; color: black; border-color: #F3BA2F; }
            QPushButton.ExchangeBtn:checked[source="OKX"] { background: #ffffff; color: black; border-color: #ffffff; }
            QPushButton.ExchangeBtn:checked[source="BYBIT"] { background: #00aaff; color: black; border-color: #00aaff; }
            QPushButton.ExchangeBtn:checked[source="GATE"] { background: #f78e1e; color: black; border-color: #f78e1e; }
            QPushButton.ExchangeBtn:checked[source="BITGET"] { background: #00f0ff; color: black; border-color: #00f0ff; }
            QPushButton.ExchangeBtn:checked[source="KUCOIN"] { background: #24ae8f; color: black; border-color: #24ae8f; }
            QPushButton.ExchangeBtn:checked[source="ASTER"] { background: #ffcc99; color: black; border-color: #ffcc99; }
            QPushButton.ExchangeBtn[hidden="true"] {
                color: #555 !important;
                background-color: #0c0c0c !important;
                border-color: #222 !important;
            }
            QPushButton {
                background-color: #1a1a1a;
                border: 1px solid #444;
                border-radius: 4px;
                color: #eee;
                font-weight: bold;
                padding: 6px;
                min-height: 28px;
            }
            QPushButton:hover { 
                background-color: #2a2a2a; 
                border-color: #00ff88; 
                color: #00ff88; 
            }
            QLabel { 
                color: #00ff88; 
                font-size: 13px; 
                font-weight: bold; 
                qproperty-alignment: AlignCenter; 
                background: transparent; 
                border: none; 
            }
        """)
        self.btn_widgets = []
        self.exchange_widgets = []
        self.volume_widgets = []
        self.is_collapsed = False
        self.is_vol_collapsed = False

    def rebuild_buttons(self, presets):
        while self.layout.count():
            item = self.layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        
        self.btn_widgets = []
        self.exchange_widgets = []
        self.volume_widgets = []
        
        self.btn_mexc = ExchangeButton("MEXC")
        self.btn_binance = ExchangeButton("BINANCE")
        self.btn_okx = ExchangeButton("OKX")
        self.btn_bybit = ExchangeButton("BYBIT")
        self.btn_gate = ExchangeButton("GATE")
        self.btn_bitget = ExchangeButton("BITGET")
        self.btn_kucoin = ExchangeButton("KUCOIN")
        self.btn_aster = ExchangeButton("ASTER")
        exchanges = [
            (self.btn_mexc, "MEXC"), 
            (self.btn_binance, "BINANCE"), 
            (self.btn_okx, "OKX"), 
            (self.btn_bybit, "BYBIT"),
            (self.btn_gate, "GATE"),
            (self.btn_bitget, "BITGET"),
            (self.btn_kucoin, "KUCOIN"),
            (self.btn_aster, "ASTER")
        ]
        for b, src in exchanges:
            b.setProperty("class", "ExchangeBtn")
            b.setProperty("source", src)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda checked, s=src: get_ladder_win(self).switch_exchange(s))
            if hasattr(b, 'rightClicked'):
                b.rightClicked.connect(lambda s=src: get_ladder_win(self).toggle_tape_visibility(s))
            self.layout.addWidget(b)
            self.exchange_widgets.append(b)
        
        # Clickable separator
        self.btn_collapse = QPushButton("---")
        self.btn_collapse.setObjectName("CollapseBtn")
        self.btn_collapse.setCursor(Qt.PointingHandCursor)
        self.btn_collapse.clicked.connect(self.toggle_collapse)
        self.layout.addWidget(self.btn_collapse, 0, Qt.AlignLeft)
        
        # Clickable separator for volumes
        self.btn_vol_collapse = QPushButton("---")
        self.btn_vol_collapse.setObjectName("CollapseBtn")
        self.btn_vol_collapse.setCursor(Qt.PointingHandCursor)
        self.btn_vol_collapse.clicked.connect(self.toggle_vol_collapse)
        self.layout.addWidget(self.btn_vol_collapse, 0, Qt.AlignLeft)
        
        self.apply_button_sizes()
        
        for val in presets:
            btn = QPushButton(str(val))
            btn.clicked.connect(lambda checked, v=val: get_ladder_win(self).set_volume(v))
            self.layout.addWidget(btn)
            self.btn_widgets.append(btn)
            self.volume_widgets.append(btn)
            
        self.layout.addStretch()
        self.layout.addStretch()
        
    def apply_button_sizes(self):
        win = get_ladder_win(self)
        if win:
            w = getattr(win, 'collapse_btn_width', 60)
            h = getattr(win, 'collapse_btn_height', 15)
            self.btn_collapse.setFixedSize(w, h)
            self.btn_vol_collapse.setFixedSize(w, h)
        else:
            self.btn_collapse.setFixedSize(60, 15)
            self.btn_vol_collapse.setFixedSize(60, 15)
        win = self.window()
        if win:
            self.btn_mexc.setChecked(getattr(win, 'active_source', '') == "MEXC")
            self.btn_binance.setChecked(getattr(win, 'active_source', '') == "BINANCE")
            self.btn_okx.setChecked(getattr(win, 'active_source', '') == "OKX")
            self.btn_bybit.setChecked(getattr(win, 'active_source', '') == "BYBIT")
            self.btn_gate.setChecked(getattr(win, 'active_source', '') == "GATE")
            self.btn_bitget.setChecked(getattr(win, 'active_source', '') == "BITGET")
            self.btn_kucoin.setChecked(getattr(win, 'active_source', '') == "KUCOIN")
            self.btn_aster.setChecked(getattr(win, 'active_source', '') == "ASTER")

        win = self.window()
        if win:
            self.is_collapsed = getattr(win, 'is_exchanges_collapsed', False)
            self.is_vol_collapsed = getattr(win, 'is_vol_collapsed', False)
            
        for btn in self.exchange_widgets:
            btn.setVisible(not self.is_collapsed)
            src = btn.property("source").lower() if btn.property("source") else ""
            is_hidden = src in getattr(win, 'hidden_tapes', [])
            btn.setProperty("hidden", "true" if is_hidden else "false")
            btn.setStyle(btn.style())
        self.btn_collapse.setText("EXCH" if self.is_collapsed else "---")
        
        for w in self.volume_widgets:
            w.setVisible(not self.is_vol_collapsed)
        self.btn_vol_collapse.setText("VOL" if self.is_vol_collapsed else "---")
        
        self.adjustSize()

    def toggle_collapse(self):
        self.is_collapsed = not self.is_collapsed
        win = get_ladder_win(self)
        if win:
            win.is_exchanges_collapsed = self.is_collapsed
            win.save_config()
            
        for w in self.exchange_widgets:
            w.setVisible(not self.is_collapsed)
        self.btn_collapse.setText("EXCH" if self.is_collapsed else "---")
        self.adjustSize()
        
        # Re-position to keep bottom aligned
        win = get_ladder_win(self)
        if win and hasattr(win, 'position_vol_overlay'):
            win.position_vol_overlay()

        if self.parent():
            self.parent().adjustSize()

    def toggle_vol_collapse(self):
        self.is_vol_collapsed = not self.is_vol_collapsed
        win = get_ladder_win(self)
        if win:
            win.is_vol_collapsed = self.is_vol_collapsed
            win.save_config()
            
        for w in self.volume_widgets:
            w.setVisible(not self.is_vol_collapsed)
        self.btn_vol_collapse.setText("VOL" if self.is_vol_collapsed else "---")
        self.adjustSize()
        
        win = get_ladder_win(self)
        if win and hasattr(win, 'position_vol_overlay'):
            win.position_vol_overlay()

        if self.parent():
            self.parent().adjustSize()
