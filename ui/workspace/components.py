from PyQt5.QtWidgets import QWidget, QHBoxLayout, QPushButton, QLabel, QVBoxLayout, QFrame, QMenu, QDialog, QLineEdit, QListWidget, QAbstractItemView
from PyQt5.QtCore import Qt, pyqtSignal, QPoint
from PyQt5.QtGui import QPainter, QColor, QPen, QIcon, QBrush, QPainterPath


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
        
        # 1. Standard filter
        filtered = [t for t in self.tokens if text in t]
        
        # 2. If no results, try transliteration (Cyrillic -> Latin)
        if not filtered:
            # Simple mapping for common layout (QWERTY <-> ЙЦУКЕН)
            ru_layout = "ЙЦУКЕНГШЩЗХЪФЫВАПРОЛДЖЭЯЧСМИТЬБЮ"
            en_layout = "QWERTYUIOP{}ASDFGHJKL:\"ZXCVBNM<>"
            trans_table = str.maketrans(ru_layout, en_layout)
            text_en = text.translate(trans_table)
            
            if text_en != text:
                filtered = [t for t in self.tokens if text_en in t]
        
        self.populate_list(filtered)

    def showEvent(self, event):
        # Force focus to input after dialog is shown
        super().showEvent(event)
        self.search_input.setFocus()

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
        elif self.type == "max":
            painter.drawRect(cx - 5, cy - 5, 10, 10)
        elif self.type == "close":
            painter.drawLine(cx - 5, cy - 5, cx + 5, cy + 5)
            painter.drawLine(cx + 5, cy - 5, cx - 5, cy + 5)

class WorkspaceTitleBar(QWidget):
    add_requested = pyqtSignal(str) # "tab", "ladder", "chart"
    settings_requested = pyqtSignal()
    screener_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(20) # Уменьшено в 2 раза по запросу
        # Возвращаем стандартные цвета
        self.setStyleSheet("background-color: #444444; border-bottom: 2px solid #555555;")
        
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 0, 0, 0)
        layout.setSpacing(0)
        
        self.title_lbl = QLabel("GRINDER PRO WORKSPACE")
        self.title_lbl.setStyleSheet("color: #888; font-size: 10px; font-weight: bold; letter-spacing: 1px;")
        layout.addWidget(self.title_lbl)
        
        # Add (+) Button
        self.btn_add = QPushButton("+")
        self.btn_add.setFixedSize(25, 18) 
        self.btn_add.setCursor(Qt.PointingHandCursor)
        self.btn_add.setStyleSheet("""
            QPushButton { 
                background: transparent; color: #aaa; border: none; 
                font-size: 14px; font-weight: bold;
                margin-left: 5px;
            }
            QPushButton:hover { color: #fff; background: #222; border-radius: 2px; }
        """)
        self.btn_add.clicked.connect(self.show_add_menu)
        layout.addWidget(self.btn_add)
        
        # Add Settings Button
        self.btn_settings = QPushButton("SETTINGS")
        self.btn_settings.setFixedSize(70, 18)
        self.btn_settings.setCursor(Qt.PointingHandCursor)
        self.btn_settings.setStyleSheet("""
            QPushButton { 
                background: transparent; color: #aaa; border: none; 
                font-size: 10px; font-weight: bold; margin-left: 10px;
            }
            QPushButton:hover { color: #00ff88; background: #222; border-radius: 2px; }
        """)
        self.btn_settings.clicked.connect(self.settings_requested.emit)
        layout.addWidget(self.btn_settings)

        # Add Screener Button
        self.btn_screener = QPushButton("SCREENER")
        self.btn_screener.setFixedSize(70, 18)
        self.btn_screener.setCursor(Qt.PointingHandCursor)
        self.btn_screener.setStyleSheet("""
            QPushButton { 
                background: transparent; color: #aaa; border: none; 
                font-size: 10px; font-weight: bold; margin-left: 10px;
            }
            QPushButton:hover { color: #ffaa00; background: #222; border-radius: 2px; }
        """)
        self.btn_screener.clicked.connect(self.screener_requested.emit)
        layout.addWidget(self.btn_screener)
        
        layout.addStretch()
        
        # Global Status Indicator: Л0 С0 П0
        self.status_lbl = QLabel("Л0 С0 П0")
        self.status_lbl.setStyleSheet("color: #bbb; font-size: 10px; font-weight: bold; margin-right: 10px; letter-spacing: 1px;")
        layout.addWidget(self.status_lbl)
        
        self.btn_min = WindowControlButton("min")
        self.btn_min.clicked.connect(self.window().showMinimized)
        layout.addWidget(self.btn_min)

        self.btn_max = WindowControlButton("max")
        self.btn_max.clicked.connect(self.toggle_max)
        layout.addWidget(self.btn_max)

        self.btn_close = WindowControlButton("close")
        self.btn_close.clicked.connect(self.window().close)
        layout.addWidget(self.btn_close)

        self.add_menu = None

    def update_status(self, l, s, p, tooltip_str=""):
        """Update the L S P counts in the header."""
        self.status_lbl.setText(f"Л{l} С{s} П{p}")
        self.status_lbl.setToolTip(tooltip_str)

    def show_add_menu(self):
        # print("[DEBUG] show_add_menu click detected")
        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu { 
                background-color: #0c0c0c; 
                border: 1px solid #333;
                color: #ffffff;
                font-size: 13px;
                font-weight: 500;
            }
            QMenu::item {
                padding: 10px 30px 10px 20px;
                background-color: transparent;
            }
            QMenu::item:selected {
                background-color: #1a1a1a;
            }
        """)
        
        ladder_menu = QMenu("Стакан", menu)
        a_spot = ladder_menu.addAction("Spot")
        a_futures = ladder_menu.addAction("Futures")
        menu.addMenu(ladder_menu)
        
        a_chart = menu.addAction("График")
        
        # Position menu below the button
        gp = self.btn_add.mapToGlobal(QPoint(0, self.btn_add.height()))
        selected = menu.exec_(gp)
        
        if selected == a_spot: self.add_requested.emit("ladder_spot")
        elif selected == a_futures: self.add_requested.emit("ladder_futures")
        elif selected == a_chart: self.add_requested.emit("chart")

    def toggle_max(self):
        if self.window().isMaximized():
            self.window().showNormal()
        else:
            self.window().showMaximized()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            # Explicitly check if we are NOT clicking any of our buttons
            # This is more robust than childAt for small buttons
            pos = event.pos()
            if not self.btn_add.geometry().contains(pos) and \
               not self.btn_min.geometry().contains(pos) and \
               not self.btn_max.geometry().contains(pos) and \
               not self.btn_close.geometry().contains(pos):
                self.window().window_handle.startSystemMove()
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        self.toggle_max()
        super().mouseDoubleClickEvent(event)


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
        # Display groups in two columns or just a simple list (user screenshot shows a vertical scrollable list)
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


class CustomTitleBar(QWidget):
    """Generic custom title bar for any widget (Ladder, Chart) that can be detached."""
    detach_requested = pyqtSignal(QPoint)
    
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
        # Hide settings by default if parent doesn't support it
        # But for UI consistency we can keep it or disable
        layout.addWidget(self.btn_settings)
        
        layout.addStretch()

        self.btn_link = LinkGroupButton()
        layout.addWidget(self.btn_link)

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
        # Default close behavior; parent can override signal connection
        self.btn_close.clicked.connect(self.window().close)
        layout.addWidget(self.btn_close)

        self._is_dragging = False
        self._drag_start_pos = QPoint()

    def on_settings_clicked(self):
        # Generic handling: try to call open_settings on parent widget (not window, but logical parent)
        # Use simple traversal to find a method
        p = self.parent()
        while p:
            if hasattr(p, 'open_settings'):
                p.open_settings()
                break
            p = p.parent()

    def toggle_pin(self):
        root = self.window()
        is_pinned = self.btn_pin.isChecked()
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
            self.btn_max.setIcon(self.style().standardIcon(30)) # standardIcon(QStyle.SP_TitleBarMaxButton)
        else:
            self.window().showMaximized()
            self.btn_max.setIcon(self.style().standardIcon(20)) # Normal

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._is_dragging = True
            self._drag_start_pos = event.globalPos()
            
    def mouseMoveEvent(self, event):
        if self._is_dragging:
            delta = event.globalPos() - self._drag_start_pos
            if delta.manhattanLength() > 20:
                self.detach_requested.emit(self._drag_start_pos)
                self._is_dragging = False

    def mouseReleaseEvent(self, event):
        self._is_dragging = False
