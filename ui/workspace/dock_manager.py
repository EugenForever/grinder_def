from PyQt5.QtCore import QObject, QPoint, QTimer, QRect
from ui.workspace.docking_guide import DockingGuideMarker, DockingPreview, EdgeMarker

class DockManager(QObject):
    _instance = None
    
    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            cls._instance = DockManager()
        return cls._instance

    def __init__(self):
        super().__init__()
        self.workspace = None
        self.detached_windows = []
        
        self.guide = None
        self.preview = None
        self.edge_markers = {} # "left", "right", "top", "bottom"
        self.current_zone = "none"
        self.active_detached = None

    def register_workspace(self, workspace):
        self.workspace = workspace

    def register_detached(self, dw):
        if dw not in self.detached_windows:
            self.detached_windows.append(dw)

    def unregister_detached(self, dw):
        if dw in self.detached_windows:
            self.detached_windows.remove(dw)

    def check_docking(self, dw, global_pos, is_dropping=False):
        if not self.workspace: return False
        
        tl = self.workspace.mapToGlobal(QPoint(0, 0))
        ws_rect = QRect(tl.x(), tl.y(), self.workspace.width(), self.workspace.height())
        
        if ws_rect.contains(global_pos):
            # 1. Edge Markers Logic (Workspace Level) - Kept/Hidden or Refined?
            # User wants IDE style: prioritize widget-level docking.
            # But edge docking to workspace is still valid.
            
            # --- FIND TARGET WIDGET ---
            # EXCLUDE the dragging window from hit test
            target_widget = self.find_dock_target(global_pos, ignore_widget=dw)
            self.active_target = target_widget # Store for drop
            
            # If no specific target (e.g. empty space), fallback to workspace center
            center_rect = ws_rect
            if target_widget:
                # Map target widget to global
                t_tl = target_widget.mapToGlobal(QPoint(0, 0))
                center_rect = QRect(t_tl.x(), t_tl.y(), target_widget.width(), target_widget.height())

            # 2. Central Cross Logic (Relative to target or workspace)
            if not self.guide:
                self.guide = DockingGuideMarker()
                self.guide.zone_hovered.connect(self.on_zone_hovered) 
                self.preview = DockingPreview()
            
            gx = center_rect.x() + center_rect.width() // 2 - 80
            gy = center_rect.y() + center_rect.height() // 2 - 80
            
            # Move guide using global coordinates (it's now a top-level window)
            self.guide.move(QPoint(gx, gy))
            
            # Show cross if near target center or hovered
            # For IDE feel: always show if over a dockable widget
            if target_widget or ws_rect.contains(global_pos):
                if not self.guide.isVisible(): self.guide.show()
                self.guide.raise_()
                
                # Update hover state
                # Mouse pos in guide's local coordinates
                guide_p = self.guide.mapFromGlobal(global_pos)
                self.guide.update_hover(guide_p)
                
                if self.guide.current_hover != "none":
                    self.on_zone_hovered(self.guide.current_hover)
                else:
                    self.on_zone_hovered("none") # Clear preview if not on zone
            else:
                self.guide.hide()

            self.active_detached = dw
            
            if is_dropping:
                if self.current_zone != "none":
                    widget = dw.extract_widget()
                    if widget:
                        # Pass target_widget to workspace (None = workspace root)
                        self.workspace.dock_to_target(widget, self.current_zone, target_widget)
                        self.cleanup_ui()
                        dw.close()
                        return True
                self.cleanup_ui()
        else:
            self.cleanup_ui()
        return False

    def find_dock_target(self, global_pos, ignore_widget=None):
        """Finds the specific dockable widget (Child of workspace) under mouse using geometric intersection.
        This fixes the issue where embedded external process windows block QApplication.widgetAt()."""
        if not self.workspace: return None
        
        def find_deepest_target(parent, g_pos):
            deepest = None
            for child in parent.children():
                if not hasattr(child, 'isWidgetType') or not child.isWidgetType() or not child.isVisible():
                    continue
                    
                # Skip the ignored window and its contents
                if ignore_widget and (child == ignore_widget or getattr(ignore_widget, 'content_widget', None) == child):
                    continue
                    
                try:
                    child_tl = child.mapToGlobal(QPoint(0, 0))
                    child_rect = QRect(child_tl.x(), child_tl.y(), child.width(), child.height())
                    
                    if child_rect.contains(g_pos):
                        if hasattr(child, 'detach_requested'):
                            deepest = child
                        
                        deeper = find_deepest_target(child, g_pos)
                        if deeper:
                            deepest = deeper
                except Exception:
                    pass
            return deepest

        return find_deepest_target(self.workspace, global_pos)

    def on_zone_hovered(self, zone):
        self.current_zone = zone
        if not self.workspace or not self.preview: return
        
        if zone == "none":
            self.preview.hide()
            return
            
        # Preview is now a top-level tool window, so use global coordinates
        ws_tl = self.workspace.mapToGlobal(QPoint(0, 0))
        rect_base = QRect(ws_tl.x(), ws_tl.y(), self.workspace.width(), self.workspace.height())
        
        if hasattr(self, 'active_target') and self.active_target:
            # Get target rect in global coordinates
            t_tl = self.active_target.mapToGlobal(QPoint(0,0))
            rect_base = QRect(t_tl.x(), t_tl.y(), self.active_target.width(), self.active_target.height())
        
        w, h = rect_base.width(), rect_base.height()
        x, y = rect_base.x(), rect_base.y()
        
        target_rect = QRect(x, y, w, h)
        
        if zone == "left":
            target_rect = QRect(x, y, w // 2, h)
        elif zone == "right":
            target_rect = QRect(x + w // 2, y, w // 2, h)
        elif zone == "top":
            target_rect = QRect(x, y, w, h // 2)
        elif zone == "bottom":
            target_rect = QRect(x, y + h // 2, w, h // 2)
        elif zone == "center":
            target_rect = rect_base # Center / Tabify = Full rect
        
        self.preview.setGeometry(target_rect)
        self.preview.show()
        self.preview.raise_()

    def cleanup_ui(self):
        if self.guide: self.guide.hide()
        if self.preview: self.preview.hide()
        for m in self.edge_markers.values(): m.hide()
        self.current_zone = "none"
        self.active_detached = None
        self.active_target = None
