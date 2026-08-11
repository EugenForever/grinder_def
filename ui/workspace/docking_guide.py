from PyQt5.QtWidgets import QWidget, QHBoxLayout, QVBoxLayout, QPushButton, QFrame, QLabel
from PyQt5.QtCore import Qt, pyqtSignal, QPoint, QRect
from PyQt5.QtGui import QColor, QPainter, QPen, QBrush, QRegion

class DockingGuideMarker(QWidget):
    """The 'Cross' visual that appeared in the user's screenshot."""
    zone_hovered = pyqtSignal(str) # "top", "bottom", "left", "right", "center", "none"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(160, 160)
        # Use Tool window, keep on top, ignore mouse events
        self.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        
        # Hardcoded True Mask for the 160x160 Cross Shape
        # Vertical bar: 55, 0, 50, 160
        # Horizontal bar: 0, 55, 160, 50
        mask = QRegion(55, 0, 50, 160)
        mask = mask.united(QRegion(0, 55, 160, 50))
        self.setMask(mask)
        
        self.hide()
        
        self.zones = {
            "top": QRect(60, 10, 40, 40),
            "bottom": QRect(60, 110, 40, 40),
            "left": QRect(10, 60, 40, 40),
            "right": QRect(110, 60, 40, 40),
            "center": QRect(60, 60, 40, 40)
        }
        self.current_hover = "none"

    def update_hover(self, pos):
        old_hover = self.current_hover
        self.current_hover = "none"
        for zone, rect in self.zones.items():
            if rect.contains(pos):
                self.current_hover = zone
                break
        
        if self.current_hover != old_hover:
            self.zone_hovered.emit(self.current_hover)
            self.update()

    def leaveEvent(self, event):
        self.current_hover = "none"
        self.zone_hovered.emit("none")
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        
        # Since we use setMask, the OS will only draw where the mask is 1.
        # So we can safely clear the background to our base color.
        painter.fillRect(self.rect(), QColor(235, 235, 235, 250))
        
        # Border for the cross base
        painter.setPen(QPen(QColor(180, 180, 180), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(55, 0, 50, 160, 4, 4)
        painter.drawRoundedRect(0, 55, 160, 50, 4, 4)

        for zone, rect in self.zones.items():
            is_hover = (self.current_hover == zone)
            
            # 2. Zone box
            if is_hover:
                painter.setBrush(QBrush(QColor(0, 120, 215, 240)))
                painter.setPen(QPen(Qt.white, 2))
            else:
                painter.setBrush(QBrush(Qt.white))
                painter.setPen(QPen(QColor(160, 160, 160), 1))
            
            painter.drawRoundedRect(rect, 2, 2)
            
            # 3. High-fidelity Icon (Matching Chrome/VS style)
            if not is_hover:
                # Icon background (White window with blue header)
                icon_rect = rect.adjusted(4, 4, -4, -4)
                # Header
                painter.setPen(Qt.NoPen)
                painter.setBrush(QBrush(QColor(0, 120, 215, 220))) # Blue header
                
                header_rect = QRect(icon_rect.left(), icon_rect.top(), icon_rect.width(), 6)
                painter.drawRect(header_rect)
                
                # Window body contents (dotted line)
                painter.setPen(QPen(QColor(180, 180, 180), 1, Qt.DashLine))
                painter.setBrush(Qt.NoBrush)
                if zone == "top": 
                    painter.drawLine(icon_rect.left()+2, icon_rect.center().y(), icon_rect.right()-2, icon_rect.center().y())
                elif zone == "bottom":
                    painter.drawLine(icon_rect.left()+2, icon_rect.center().y(), icon_rect.right()-2, icon_rect.center().y())
                elif zone == "left":
                    painter.drawLine(icon_rect.center().x(), icon_rect.top()+8, icon_rect.center().x(), icon_rect.bottom()-2)
                elif zone == "right":
                    painter.drawLine(icon_rect.center().x(), icon_rect.top()+8, icon_rect.center().x(), icon_rect.bottom()-2)
                elif zone == "center":
                    painter.drawRect(icon_rect.adjusted(2, 8, -2, -2))
            else:
                # Simple white icon for hover state
                painter.setPen(QPen(Qt.white, 2))
                painter.setBrush(Qt.NoBrush)
                cx, cy = rect.center().x(), rect.center().y()
                if zone == "top": painter.drawRect(cx-6, cy-6, 12, 12); painter.drawLine(cx-6, cy-2, cx+6, cy-2)
                elif zone == "bottom": painter.drawRect(cx-6, cy-6, 12, 12); painter.drawLine(cx-6, cy-2, cx+6, cy-2)
                elif zone == "left": painter.drawRect(cx-6, cy-6, 12, 12); painter.drawLine(cx-2, cy-6, cx-2, cy+6)
                elif zone == "right": painter.drawRect(cx-6, cy-6, 12, 12); painter.drawLine(cx-2, cy-6, cx-2, cy+6)
                elif zone == "center": painter.drawRect(cx-6, cy-6, 12, 12); painter.drawRect(cx-3, cy+2, 6, 2)

class EdgeMarker(QWidget):
    """A small marker that appears at the edges of the workspace."""
    hovered = pyqtSignal(bool)
    
    def __init__(self, direction="left", parent=None):
        super().__init__(parent)
        self.direction = direction # "left", "right", "top", "bottom"
        self.setFixedSize(32, 32)
        # No window flags - child widget
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._is_hovered = False
        self.hide()
        
    def update_hover(self, is_hover):
        if self._is_hovered != is_hover:
            self._is_hovered = is_hover
            self.hovered.emit(is_hover)
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        
        # Border
        painter.setPen(QPen(QColor(80, 80, 80), 1))
        color = QColor(0, 120, 215, 240) if self._is_hovered else QColor(245, 245, 245, 230)
        painter.setBrush(QBrush(color))
        painter.drawRoundedRect(self.rect().adjusted(1,1,-1,-1), 3, 3)
        
        # Icon (arrow pointing inward)
        painter.setPen(QPen(Qt.white if self._is_hovered else QColor(30, 30, 30), 2))
        cx, cy = self.width()//2, self.height()//2
        if self.direction == "left": 
            painter.drawLine(cx+3, cy-5, cx-3, cy); painter.drawLine(cx+3, cy+5, cx-3, cy)
        elif self.direction == "right": 
            painter.drawLine(cx-3, cy-5, cx+3, cy); painter.drawLine(cx-3, cy+5, cx+3, cy)
        elif self.direction == "top": 
            painter.drawLine(cx-5, cy+3, cx, cy-3); painter.drawLine(cx+5, cy+3, cx, cy-3)
        elif self.direction == "bottom": 
            painter.drawLine(cx-5, cy-3, cx, cy+3); painter.drawLine(cx+5, cy-3, cx, cy+3)

class DockingPreview(QWidget):
    """A translucent blue rectangle showing where the window will dock."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowTransparentForInput)
        self.setWindowOpacity(0.4)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.hide()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 120, 215)) # Solid blue
        painter.setPen(QPen(QColor(255, 255, 255), 2))
        painter.drawRect(self.rect().adjusted(1, 1, -2, -2))
