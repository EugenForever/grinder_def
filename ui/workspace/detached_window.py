from PyQt5.QtWidgets import QMainWindow, QWidget, QVBoxLayout, QSizeGrip
from PyQt5.QtCore import Qt, QPoint, QTimer
from ui.workspace.dock_manager import DockManager
import ctypes
from ctypes import wintypes

class DetachedWindow(QMainWindow):
    def __init__(self, content_widget, parent=None):
        super().__init__(parent)
        self.content_widget = content_widget
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_DeleteOnClose)
        # Красим подложку открепленного окна в ЯРКО-РОЗОВЫЙ цвет для теста
        self.setStyleSheet("QMainWindow { background-color: #FF00FF; }")
        
        self.central = QWidget()
        self.setCentralWidget(self.central)
        self.layout = QVBoxLayout(self.central)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setSpacing(0)
        
        self.layout.addWidget(content_widget)
        content_widget.show()
        
        # Register with DockManager
        DockManager.get_instance().register_detached(self)
        
        # Border width for resizing
        self.border_width = 8
        
        # Add resize grip
        self.size_grip = QSizeGrip(self)
        self.size_grip.setFixedSize(16, 16)
        self.size_grip.setCursor(Qt.SizeFDiagCursor)
        self.size_grip.setStyleSheet("background: transparent;")
        
        # Connect close signal if the widget has one
        if hasattr(content_widget, 'close_requested'):
            content_widget.close_requested.connect(self.close)
            
        # Connect detach_requested to native drag
        if hasattr(content_widget, 'detach_requested'):
            content_widget.detach_requested.connect(lambda proxy: self.start_native_drag())
            
        # Connect resize_requested to native resize
        if hasattr(content_widget, 'resize_requested'):
            content_widget.resize_requested.connect(self.start_native_resize)

    def start_native_resize(self, edge_code):
        """Triggers a native Windows resize based on the edge code."""
        # Convert WinAPI HT codes to Qt.Edges
        edges = Qt.Edges()
        if edge_code in (10, 13, 16): edges |= Qt.LeftEdge
        if edge_code in (11, 14, 17): edges |= Qt.RightEdge
        if edge_code in (12, 13, 14): edges |= Qt.TopEdge
        if edge_code in (15, 16, 17): edges |= Qt.BottomEdge
        
        if edges:
            # Short delay to ensure mouse button state is ready
            QTimer.singleShot(10, lambda: self.windowHandle().startSystemResize(edges))

    def start_native_drag(self):
        """Triggers a native Windows drag for the whole window."""
        # WM_NCLBUTTONDOWN = 0x00A1, HTCAPTION = 2
        # We use a timer to ensure the window is fully ready
        def do_drag():
            try:
                # In PyQt5, accessing methods of a deleted C++ object raises RuntimeError
                handle = self.windowHandle()
                if handle:
                    handle.startSystemMove()
            except RuntimeError:
                pass # Object was deleted before the timer fired

        QTimer.singleShot(1, do_drag)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.size_grip.move(self.width() - 16, self.height() - 16)

    def nativeEvent(self, event_type, message):
        retval, result = super().nativeEvent(event_type, message)
        if event_type == "windows_generic_MSG":
            msg = wintypes.MSG.from_address(message.__int__())
            if msg.message == 0x0084:  # WM_NCHITTEST
                # Calculate coordinates correctly
                x = (msg.lParam & 0xFFFF)
                if x > 32767: x -= 65536
                y = (msg.lParam >> 16) & 0xFFFF
                if y > 32767: y -= 65536

                pos = self.mapFromGlobal(QPoint(x, y))
                lx, ly = pos.x(), pos.y()
                w, h = self.width(), self.height()
                
                # Use a larger border width since we're passing it up from the child
                bw = 8
                
                # Resizing edges
                if lx < bw and ly < bw: return True, 13 # HTTOPLEFT
                if lx > w - bw and ly < bw: return True, 14 # HTTOPRIGHT
                if lx < bw and ly > h - bw: return True, 16 # HTBOTTOMLEFT
                if lx > w - bw and ly > h - bw: return True, 17 # HTBOTTOMRIGHT
                if ly < bw: return True, 12 # HTTOP
                if ly > h - bw: return True, 15 # HTBOTTOM
                if lx < bw: return True, 10 # HTLEFT
                if lx > w - bw: return True, 11 # HTRIGHT
                
                if ly < 22:
                    # If there's a button at this position, let Qt handle mouse clicks
                    child = self.childAt(pos)
                    if child and ("Button" in child.metaObject().className()):
                        return False, 0
                    return True, 2  # HTCAPTION (Move)

            elif msg.message == 0x0216: # WM_MOVING (Drag in progress)
                cursor_pos = self.cursor().pos()
                DockManager.get_instance().check_docking(self, cursor_pos, is_dropping=False)

            elif msg.message == 0x0232: # WM_EXITSIZEMOVE
                # Drag/Resize finished. Check for docking!
                cursor_pos = self.cursor().pos()
                DockManager.get_instance().check_docking(self, cursor_pos, is_dropping=True)

        return retval, result

    def extract_widget(self):
        """Removes and returns the content widget for docking."""
        if self.content_widget:
            w = self.content_widget
            self.layout.removeWidget(w)
            w.setParent(None)
            self.content_widget = None
            return w
        return None

    def closeEvent(self, event):
        DockManager.get_instance().unregister_detached(self)
        if hasattr(self.content_widget, 'stop'):
            self.content_widget.stop()
        super().closeEvent(event)
