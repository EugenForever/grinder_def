from PyQt5.QtWidgets import QMainWindow, QWidget, QVBoxLayout, QSizeGrip, QHBoxLayout, QSplitter
from PyQt5.QtGui import QMouseEvent, QWindow
from PyQt5.QtCore import Qt, QPoint, QTimer, QProcess
import sys
import os
import json

from ui.workspace.components import WorkspaceTitleBar
from ui.workspace.dock_manager import DockManager
from ui.workspace.process_proxy import ProcessLadderProxy
from core.connection_manager import ConnectionManager
from ui.workspace.settings_dialog import WorkspaceSettingsDialog
from ui.workspace.chart_widget import ChartWidget
import ctypes
from ctypes import wintypes
import json
import os

class WorkspaceWindow(QMainWindow):
    def __init__(self):
        super().__init__()

        self.setWindowTitle("Grinder Workspace")
        self.resize(1200, 800)
        self.setWindowFlags(Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        
        
        self.connection_manager = ConnectionManager(self)
        self._settings_dialog = None
        
        # Screener linking support
        self.screener_processes = []
        
        # Delayed creation of settings to not block startup, 
        # but have it ready before user clicks.
        QTimer.singleShot(1000, self._init_settings_dialog)
        
        # Trigger Auto-connect for exchanges marked in settings
        QTimer.singleShot(2000, self.connection_manager.auto_connect_all)
        
        # Border width for resizing
        self.border_width = 5
        
        # Internal handle for system move (startSystemMove)
        self.window_handle = self.windowHandle()
        
        self.central_widget = QWidget()
        # Базовый темный фон
        self.central_widget.setStyleSheet("background-color: #121212;")
        self.setCentralWidget(self.central_widget)
        
        self.layout = QVBoxLayout(self.central_widget)
        self.layout.setContentsMargins(self.border_width, self.border_width, self.border_width, self.border_width)
        self.layout.setSpacing(0)
        
        # Unified Workspace Title Bar
        self.title_bar = WorkspaceTitleBar(self)
        self.layout.addWidget(self.title_bar)
        
        # Handle requests from title bar
        self.title_bar.add_requested.connect(self.on_add_requested)
        self.title_bar.settings_requested.connect(self.open_workspace_settings)
        self.title_bar.screener_requested.connect(self.open_screener)
        
        # Workspace Area (Splitter for tiling)
        self.workspace_splitter = QSplitter(Qt.Horizontal)
        self.workspace_splitter.setOpaqueResize(False)
        self.workspace_splitter.setHandleWidth(5)
        self.workspace_splitter.setStyleSheet("QSplitter::handle { background: #2b2b2b; }")
        
        self.layout.addWidget(self.workspace_splitter)
        
        self.widgets = []
        
        # Register with DockManager
        DockManager.get_instance().register_workspace(self)
        
        # Connect signals for Private WebSockets
        self.connection_manager.balance_updated.connect(self.broadcast_balance)
        self.connection_manager.orders_updated.connect(self.broadcast_orders)
        self.connection_manager.position_updated.connect(self.broadcast_position)
        
        # Global Status Indicator: Л0 С0 П0
        self.connection_manager.global_counts_updated.connect(self.title_bar.update_status)
        
        # Load saved layout
        self.load_layout()

    def _init_settings_dialog(self):
        if not self._settings_dialog:
            # print("[Workspace] Pre-initializing settings dialog...")
            self._settings_dialog = WorkspaceSettingsDialog(self.connection_manager, self)

    def on_add_requested(self, type_):
        # print(f"Workspace received add request: {type_}")
        if type_ == "ladder_spot":
            self.add_ladder(ladder_type="spot")
        elif type_ == "ladder_futures" or type_ == "ladder":
            self.add_ladder(ladder_type="futures")
        elif type_ == "chart":
            self.add_chart()

    def open_workspace_settings(self):
        # print("[Workspace] Opening settings...")
        if not self._settings_dialog:
            self._settings_dialog = WorkspaceSettingsDialog(self.connection_manager, self)
        
        self._settings_dialog.show()
        self._settings_dialog.raise_()
        self._settings_dialog.activateWindow()

    def open_screener(self):
        # print("[Workspace] Launching Screener (main_refactored.py)...")
        try:
            process = QProcess(self)
            python_path = sys.executable
            script_path = os.path.abspath("main_refactored.py")
            
            # Add --workspace flag to enable linking logic in screener
            args = [script_path, "--workspace"]
            
            process.readyReadStandardOutput.connect(lambda p=process: self.on_screener_stdout(p))
            process.readyReadStandardError.connect(lambda p=process: self.on_screener_stderr(p))
            process.finished.connect(lambda exit_code, exit_status, p=process: self.on_screener_finished(p))
            
            process.start(python_path, args)
            self.screener_processes.append(process)
            # print(f"[Workspace] Screener process started (PID: {process.processId()})")
            
        except Exception as e:
            print(f"[Workspace] Failed to launch screener: {e}")

    def on_screener_stdout(self, process):
        """Handler for Screener STDOUT to catch IPC linking commands"""
        data = process.readAllStandardOutput()
        lines = bytes(data).decode('utf-8', errors='ignore').splitlines()
        for line in lines:
            line = line.strip()
            if not line: continue
            
            if "[IPC] SYMBOL_CHANGED:" in line:
                try:
                    parts = line.split(":")
                    symbol = parts[1]
                    group = parts[3]
                    # print(f"[Workspace] Screener requested symbol change: {symbol} for group {group}")
                    self.broadcast_symbol_to_group(symbol, group)
                except Exception as e:
                    print(f"[Workspace] Error parsing Screener IPC: {e}")
            elif "[IPC] LINK_GROUP:" in line:
                 pass # print(f"[Workspace] Screener link group changed: {line}")
            else:
                 pass # print(f"[Screener STDOUT] {line}")

    def on_screener_stderr(self, process):
        """Handler for Screener STDERR to log errors"""
        data = process.readAllStandardError()
        lines = bytes(data).decode('utf-8', errors='ignore').splitlines()
        for line in lines:
            line = line.strip()
            if line:
                print(f"[Screener STDERR] {line}")

    def on_screener_finished(self, process):
        if process in self.screener_processes:
            self.screener_processes.remove(process)
        # print("[Workspace] Screener process finished.")

    def broadcast_symbol_to_group(self, symbol, group):
        """Broadcasts symbol change to all widgets in a specific link group"""
        if group == '---':
            return
        for w in self.widgets:
            if getattr(w, 'link_group', '---') == group:
                if hasattr(w, 'set_symbol'):
                    w.set_symbol(symbol)
                
                # Also notify ConnectionManager to update private WS workers if active
                if hasattr(w, 'active_source'):
                    exc = w.active_source.upper()
                    # Determine if it's spot or futures based on widget type or state
                    is_spot = False
                    if hasattr(w, 'ladder_type'): is_spot = (w.ladder_type == 'spot')
                    elif hasattr(w, 'state'): is_spot = (w.state.get('ladder_type') == 'spot')
                    
                    target_exc = f"{exc}_SPOT" if is_spot else exc
                    # print(f"[Workspace] Notifying ConnectionManager: {target_exc} -> {symbol}")
                    self.connection_manager.set_symbol(target_exc, symbol)

    def broadcast_balance(self, exchange, balance):
        """Send balance updates to all embedded ladder processes via IPC."""
        msg = f"BALANCE:{exchange}:{balance}\n".encode()
        for w in self.widgets:
            if isinstance(w, ProcessLadderProxy) and w.process:
                try:
                    w.process.write(msg)
                except Exception as e:
                    print(f"[Workspace] Error broadcasting balance to {w.unique_id}: {e}")

    def broadcast_orders(self, exchange, orders):
        """Send order list updates to all embedded ladder processes via IPC."""
        # Convert orders list to a compact JSON string on one line
        data_str = json.dumps(orders)
        msg = f"ORDERS:{exchange}:{data_str}\n".encode()
        for w in self.widgets:
            if isinstance(w, ProcessLadderProxy) and w.process:
                try:
                    w.process.write(msg)
                except Exception as e:
                    print(f"[Workspace] Error broadcasting orders to {w.unique_id}: {e}")

    def broadcast_position(self, exchange, position):
        """Send position updates to all embedded ladder processes via IPC."""
        data_str = json.dumps(position)
        msg = f"POSITION:{exchange}:{data_str}\n".encode()
        for w in self.widgets:
            if isinstance(w, ProcessLadderProxy) and w.process:
                try:
                    w.process.write(msg)
                except Exception as e:
                    print(f"[Workspace] Error broadcasting position to {w.unique_id}: {e}")

    def send_initial_state(self, proxy):
        """Send all cached data to a newly started ladder process."""
        if not proxy or not proxy.process:
            return
            
        # print(f"[Workspace] Sending initial state to {proxy.unique_id}...")
        
        # 1. Send all cached balances
        for ex, bal in self.connection_manager.last_balances.items():
            msg = f"BALANCE:{ex}:{bal}\n".encode()
            proxy.process.write(msg)
            
        # 2. Send all cached orders
        for ex, orders in self.connection_manager.last_orders.items():
            data_str = json.dumps(orders)
            msg = f"ORDERS:{ex}:{data_str}\n".encode()
            proxy.process.write(msg)
            
        # 3. Send all cached positions
        for ex, pos in self.connection_manager.last_positions.items():
            data_str = json.dumps(pos)
            msg = f"POSITION:{ex}:{data_str}\n".encode()
            proxy.process.write(msg)
            
        # proxy.process.flush() - Removed: QProcess has no flush() method. write() is buffered.

    def add_chart(self):
        # 1. Capture original sizes BEFORE adding the new widget
        orig_sizes = self.workspace_splitter.sizes()
        
        chart = ChartWidget(parent=self, connection_manager=self.connection_manager)
        chart.close_requested.connect(lambda l=chart: self.remove_widget(l))
        chart.detach_requested.connect(self.detach_widget)
        chart.symbol_changed.connect(self.on_widget_symbol_changed)
        chart.link_group_changed.connect(self.on_widget_link_group_changed)
        
        self.workspace_splitter.addWidget(chart)
        self.widgets.append(chart)
        
        # 2. Distribute space fairly based on 1/N proportion
        if len(orig_sizes) > 0:
            total = sum(orig_sizes)
            if total > 0:
                # Fair share: total / total_count
                new_size = int(total / self.workspace_splitter.count())
                # Shrink others proportionally to leave exactly 'new_size' for the last one
                scale = (total - new_size) / total
                new_sizes = [max(1, int(s * scale)) for s in orig_sizes]
                new_sizes.append(new_size)
                self.workspace_splitter.setSizes(new_sizes)
        else:
            self.workspace_splitter.setSizes([1000])
        # print(f"Added ChartWidget. Total: {len(self.widgets)}")


    def add_ladder(self, ladder_type="futures"):
        # 1. Capture original sizes BEFORE adding
        orig_sizes = self.workspace_splitter.sizes()
        
        # Default to futures, but since it's universal it doesn't matter much
        # The user can switch the mode in the ladder itself.
        ladder = ProcessLadderProxy(ladder_type=ladder_type, parent=self)
        ladder.close_requested.connect(lambda l=ladder: self.remove_widget(l))
        ladder.detach_requested.connect(self.detach_widget)
        ladder.symbol_changed.connect(self.on_widget_symbol_changed)
        ladder.link_group_changed.connect(self.on_widget_link_group_changed)
        
        self.workspace_splitter.addWidget(ladder)
        self.widgets.append(ladder)
        
        # Immediate state injection when process is ready
        QTimer.singleShot(500, lambda: self.send_initial_state(ladder))

        # 2. Fair share based on 1/N
        if len(orig_sizes) > 0:
            total = sum(orig_sizes)
            if total > 0:
                new_size = int(total / self.workspace_splitter.count())
                scale = (total - new_size) / total
                new_sizes = [max(1, int(s * scale)) for s in orig_sizes]
                new_sizes.append(new_size)
                self.workspace_splitter.setSizes(new_sizes)
        else:
            self.workspace_splitter.setSizes([1000])
        # print(f"Added ProcessLadderProxy (Universal). Total: {len(self.widgets)}")

    def _recursive_cleanup_splitter(self, spl):
        """
        Cleans up empty or redundant splitters. 
        A splitter is redundant if it has only one child and is NOT the root workspace_splitter.
        """
        if not spl or spl == self.workspace_splitter:
            return

        parent = spl.parent()
        if not isinstance(parent, QSplitter):
            # If parent is not a splitter (e.g. main window), we are at the top of a detached branch or something
            if spl.count() == 0:
                spl.setParent(None)
                spl.deleteLater()
            return

        # Case 1: Splitter is empty
        if spl.count() == 0:
            spl.setParent(None)
            spl.deleteLater()
            self._recursive_cleanup_splitter(parent)
            
        # Case 2: Splitter has only one child
        elif spl.count() == 1:
            child = spl.widget(0)
            index = parent.indexOf(spl)
            
            # Transfer child to parent splitter at the same index
            # This 'collapses' the redundant hierarchy
            parent.insertWidget(index, child)
            
            # Remove the now-empty redundant splitter
            spl.setParent(None)
            spl.deleteLater()
            
            # Continue cleanup from parent
            self._recursive_cleanup_splitter(parent)

    def detach_widget(self, widget, press_pos=None):
        if widget in self.widgets:
            # print(f"Workspace: Detaching {widget}")
            # 1. Store geometry before detaching
            global_pos = widget.mapToGlobal(QPoint(0, 0))
            orig_size = widget.size()
            
            if not press_pos:
                press_pos = self.cursor().pos()
            
            # 2. Remove from splitter
            parent = widget.parent()
            if isinstance(parent, QSplitter):
                widget.setParent(None)
                # 3. Recursive cleanup to prevent black gaps
                self._recursive_cleanup_splitter(parent)
            else:
                widget.setParent(None)
            
            self.widgets.remove(widget)
            
            # 4. Create DetachedWindow
            from ui.workspace.detached_window import DetachedWindow
            dw = DetachedWindow(widget)
            dw.setGeometry(global_pos.x(), global_pos.y(), orig_size.width(), orig_size.height())
            dw.show()
            dw.start_native_drag()
            
            current_cursor = self.cursor().pos()
            delta_cursor = current_cursor - press_pos
            dw.move(global_pos + delta_cursor)
            
    def attach_widget(self, widget):
        """Re-docks a previously detached widget."""
        # print(f"Workspace: Attaching {widget}")
        if widget not in self.widgets:
            # Add back to splitter and internal list
            self.workspace_splitter.addWidget(widget)
            self.widgets.append(widget)
            # Re-connect signals if necessary (usually they persist)
            if hasattr(widget, 'detach_requested'):
                try: widget.detach_requested.disconnect(self.detach_widget)
                except Exception as e: print(f"[Workspace] disconnect detach_requested error: {e}")
                widget.detach_requested.connect(self.detach_widget)
            
    def remove_widget(self, widget):
        if widget in self.widgets:
            parent = widget.parent()
            widget.stop() # Clean closure
            widget.setParent(None)
            widget.deleteLater()
            self.widgets.remove(widget)
            
            # Clean up hierarchy to prevent black gaps
            if isinstance(parent, QSplitter):
                self._recursive_cleanup_splitter(parent)
                
            # print(f"Removed widget. Remaining: {len(self.widgets)}")

    def dock_to_target(self, widget, zone, target_widget=None):
        """
        Docks 'widget' relative to 'target_widget' using nested splitters.
        If target_widget is None, falls back to root docking.
        """
        # print(f"Workspace: Docking to {zone} relative to {target_widget}")
        
        # Ensure widget is visible and has correct parent
        widget.setParent(self)
        
        # Helper to wire up signals
        def wire_signals(w):
            if hasattr(w, 'detach_requested'):
                try: w.detach_requested.disconnect(self.detach_widget)
                except Exception as e: print(f"[Workspace] wire_signals detach error: {e}")
                w.detach_requested.connect(self.detach_widget)
            if hasattr(w, 'close_requested'):
                try: w.close_requested.disconnect()
                except Exception as e: print(f"[Workspace] wire_signals close error: {e}")
                w.close_requested.connect(lambda l=w: self.remove_widget(l))
            if hasattr(w, 'symbol_changed'):
                try: w.symbol_changed.disconnect(self.on_widget_symbol_changed)
                except Exception: pass
                w.symbol_changed.connect(self.on_widget_symbol_changed)
            if hasattr(w, 'link_group_changed'):
                try: w.link_group_changed.disconnect(self.on_widget_link_group_changed)
                except Exception: pass
                w.link_group_changed.connect(self.on_widget_link_group_changed)

        wire_signals(widget)
        if widget not in self.widgets:
            self.widgets.append(widget)

        # CASE 1: No target -> Dock to root splitter (Legacy behavior)
        if not target_widget or target_widget == self.workspace_splitter:
            orig_sizes = self.workspace_splitter.sizes()
            idx = 0
            if zone == "left":
                self.workspace_splitter.setOrientation(Qt.Horizontal)
                self.workspace_splitter.insertWidget(0, widget)
                idx = 0
            elif zone == "right":
                self.workspace_splitter.setOrientation(Qt.Horizontal)
                self.workspace_splitter.addWidget(widget)
                idx = self.workspace_splitter.count() - 1
            elif zone == "top":
                self.workspace_splitter.setOrientation(Qt.Vertical)
                self.workspace_splitter.insertWidget(0, widget)
                idx = 0
            elif zone == "bottom":
                self.workspace_splitter.setOrientation(Qt.Vertical)
                self.workspace_splitter.addWidget(widget)
                idx = self.workspace_splitter.count() - 1
            else: # Center or fallback
                self.workspace_splitter.addWidget(widget)
                idx = self.workspace_splitter.count() - 1

            # Proportional addition logic for root
            if len(orig_sizes) > 0:
                total = sum(orig_sizes)
                # Fair share: total / total_count
                new_val = int(total / self.workspace_splitter.count())
                scale = (total - new_val) / total
                new_sizes = [max(1, int(s * scale)) for s in orig_sizes]
                new_sizes.insert(idx, new_val)
                self.workspace_splitter.setSizes(new_sizes)
            else:
                self.workspace_splitter.setSizes([1000])

            widget.show()
            return

        # CASE 2: Dock relative to specific target
        parent_splitter = target_widget.parent()
        if not isinstance(parent_splitter, QSplitter):
            print("Error: Target widget parent is not a splitter!")
            # Fallback to root
            self.workspace_splitter.addWidget(widget)
            widget.show()
            return

        # Determine requested orientation
        req_orientation = Qt.Horizontal if zone in ["left", "right"] else Qt.Vertical
        index = parent_splitter.indexOf(target_widget)
        parent_sizes = parent_splitter.sizes() # Capture BEFORE any re-parenting

        # SUB-CASE 2A: Orientation Matches -> Just insert into existing splitter
        if parent_splitter.orientation() == req_orientation:
            if zone in ["left", "top"]:
                parent_splitter.insertWidget(index, widget)
            else:
                parent_splitter.insertWidget(index + 1, widget)
                
            # Split target widget's space using the sizes we captured BEFORE insertion
            target_size = parent_sizes[index]
            new_val = target_size // 2
            new_sizes = list(parent_sizes)
            new_sizes[index] = new_val # Target gets half
            new_sizes.insert(index if zone in ["left", "top"] else index + 1, new_val) # New widget gets half
            parent_splitter.setSizes(new_sizes)

        # SUB-CASE 2B: Orientation Differs -> Must replace target with NEW splitter
        else:
            # 1. Create new nested splitter
            new_splitter = QSplitter(req_orientation)
            new_splitter.setOpaqueResize(False)
            new_splitter.setHandleWidth(5)
            new_splitter.setStyleSheet("QSplitter::handle { background: #1a1a1a; }")
            
            # 2. Add target and new widget to new splitter
            if zone in ["left", "top"]:
                new_splitter.addWidget(widget)
                new_splitter.addWidget(target_widget)
            else: # right, bottom
                new_splitter.addWidget(target_widget)
                new_splitter.addWidget(widget)
                
            # 3. Insert new splitter into parent at target's old index
            parent_splitter.insertWidget(index, new_splitter)
            
            # 4. Restore parent splitter proportions
            # The new_splitter should occupy the exact same space the target_widget had
            parent_splitter.setSizes(parent_sizes)
            
            # 5. Set initial internal distribution for the new splitter (50/50)
            new_splitter.setSizes([500, 500])
            
        widget.show()

    def nativeEvent(self, event_type, message):
        retval, result = super().nativeEvent(event_type, message)
        if event_type == "windows_generic_MSG":
            msg = wintypes.MSG.from_address(message.__int__())
            if msg.message == 0x0084:  # WM_NCHITTEST
                def LOWORD(l):
                    return ctypes.c_short(l & 0xffff).value
                def HIWORD(l):
                    return ctypes.c_short(l >> 16).value

                x = LOWORD(msg.lParam)
                y = HIWORD(msg.lParam)
                # Map global coordinates to window coordinates
                pos = self.mapFromGlobal(QPoint(x, y))
                lx = pos.x()
                ly = pos.y()
                w = self.width()
                h = self.height()
                bw = self.border_width

                # Determine where the mouse is relative to the window borders
                on_left = lx < bw
                on_right = lx > w - bw
                on_top = ly < bw
                on_bottom = ly > h - bw

                # Hit test success codes
                HTLEFT = 10
                HTRIGHT = 11
                HTTOP = 12
                HTTOPLEFT = 13
                HTTOPRIGHT = 14
                HTBOTTOM = 15
                HTBOTTOMLEFT = 16
                HTBOTTOMRIGHT = 17

                if on_top and on_left: return True, HTTOPLEFT
                if on_top and on_right: return True, HTTOPRIGHT
                if on_bottom and on_left: return True, HTBOTTOMLEFT
                if on_bottom and on_right: return True, HTBOTTOMRIGHT
                if on_left: return True, HTLEFT
                if on_right: return True, HTRIGHT
                if on_top: return True, HTTOP
                if on_bottom: return True, HTBOTTOM
                
        return retval, result

    def showEvent(self, event):
        if not self.window_handle:
            self.window_handle = self.windowHandle()
        super().showEvent(event)

    def on_widget_symbol_changed(self, sender_widget, symbol):
        # Notify ConnectionManager so the worker fetches data for the new symbol
        active_source = getattr(sender_widget, 'active_source', None)
        if not active_source and hasattr(sender_widget, 'state') and 'active_source' in sender_widget.state:
            active_source = sender_widget.state['active_source']
            
        if active_source:
            exc = active_source.upper()
            is_spot = False
            if hasattr(sender_widget, 'ladder_type'): is_spot = (sender_widget.ladder_type == 'spot')
            elif hasattr(sender_widget, 'state'): is_spot = (sender_widget.state.get('ladder_type') == 'spot')
            target_exc = f"{exc}_SPOT" if is_spot else exc
            self.connection_manager.set_symbol(target_exc, symbol)

        group = getattr(sender_widget, 'link_group', '---')
        if group == '---':
            return
            
        # print(f"[Workspace] Symbol changed to {symbol} in group {group} by {sender_widget}")
        self.broadcast_symbol_to_group(symbol, group)

    def on_widget_link_group_changed(self, sender_widget, group):
        if group == '---':
            return
        
        # When a window joins a group, sync its symbol to match the rest of the group
        for w in self.widgets:
            if w is not sender_widget and getattr(w, 'link_group', '---') == group:
                # Found another window in this group. Sync to its symbol.
                target_symbol = ""
                if hasattr(w, 'symbol'): 
                    target_symbol = w.symbol
                elif hasattr(w, 'state') and 'symbol' in w.state:
                    target_symbol = w.state.get('symbol', "")
                    
                if target_symbol:
                    if hasattr(sender_widget, 'set_symbol'):
                        sender_widget.set_symbol(target_symbol)
                    break

    def closeEvent(self, event):
        self.save_layout()
        # Ensure all widgets stop workers
        for w in self.widgets:
            if hasattr(w, 'stop'):
                w.stop()
        event.accept()

    def serialize_splitter(self, splitter):
        """Recursively converts a splitter/widget tree into a JSON-serializable dict."""
        data = {
            'type': 'splitter',
            'orientation': 'horizontal' if splitter.orientation() == Qt.Horizontal else 'vertical',
            'sizes': splitter.sizes(),
            'children': []
        }
        for i in range(splitter.count()):
            child = splitter.widget(i)
            if isinstance(child, QSplitter):
                spl_data = self.serialize_splitter(child)
                if len(spl_data['children']) > 0:
                    data['children'].append(spl_data)
            elif isinstance(child, ProcessLadderProxy):
                data['children'].append({
                    'type': 'ladder',
                    'ladder_type': child.ladder_type,
                    'state': child.get_state()
                })
            elif isinstance(child, ChartWidget):
                data['children'].append({
                    'type': 'chart',
                    'state': child.get_state() if hasattr(child, 'get_state') else {}
                })
        return data

    def reconstruct_layout(self, data, parent_splitter):
        """Recursively builds the widget/splitter tree from data."""
        parent_splitter.setOrientation(Qt.Horizontal if data.get('orientation') == 'horizontal' else Qt.Vertical)
        
        for child_data in data.get('children', []):
            ctype = child_data.get('type')
            if ctype == 'splitter':
                # Ignore empty splitters that snuck into the config file previously
                if len(child_data.get('children', [])) == 0:
                    continue
                new_splitter = QSplitter(parent_splitter.orientation())
                new_splitter.setOpaqueResize(False)
                new_splitter.setHandleWidth(5)
                new_splitter.setStyleSheet("QSplitter::handle { background: #1a1a1a; }")
                parent_splitter.addWidget(new_splitter)
                self.reconstruct_layout(child_data, new_splitter)
            elif ctype in ['ladder', 'process_ladder', 'spot_ladder', 'process_spot_ladder']:
                l_type = child_data.get('ladder_type', 'futures')
                ladder = ProcessLadderProxy(ladder_type=l_type, state=child_data.get('state'), parent=self)
                ladder.close_requested.connect(lambda l=ladder: self.remove_widget(l))
                ladder.detach_requested.connect(self.detach_widget)
                ladder.symbol_changed.connect(self.on_widget_symbol_changed)
                ladder.link_group_changed.connect(self.on_widget_link_group_changed)
                # Restore link_group state if present
                if ladder.state and 'link_group' in ladder.state:
                    ladder.link_group = ladder.state['link_group']
                parent_splitter.addWidget(ladder)
                self.widgets.append(ladder)
            elif ctype == 'chart':
                chart = ChartWidget(parent=self, connection_manager=self.connection_manager)
                if 'state' in child_data and child_data['state']:
                    chart.apply_state(child_data['state'])
                    if 'link_group' in child_data['state']:
                        chart.link_group = child_data['state']['link_group']
                chart.close_requested.connect(lambda l=chart: self.remove_widget(l))
                chart.detach_requested.connect(self.detach_widget)
                chart.symbol_changed.connect(self.on_widget_symbol_changed)
                chart.link_group_changed.connect(self.on_widget_link_group_changed)
                parent_splitter.addWidget(chart)
                self.widgets.append(chart)
        
        if 'sizes' in data:
            parent_splitter.setSizes(data['sizes'])

    def save_layout(self):
        """Saves current window and workspace state to JSON."""
        layout_data = {
            'window_geometry': self.saveGeometry().toHex().data().decode(),
            'workspace': self.serialize_splitter(self.workspace_splitter)
        }
        try:
            os.makedirs("config", exist_ok=True)
            with open("config/workspace_layout.json", "w") as f:
                json.dump(layout_data, f, indent=4)
            # print("[Workspace] Layout saved to config/workspace_layout.json")
        except Exception as e:
            print(f"[Workspace] Error saving layout: {e}")

    def load_layout(self):
        """Loads and restores workspace layout from JSON."""
        path = "config/workspace_layout.json"
        if not os.path.exists(path):
            return
            
        try:
            with open(path, "r") as f:
                data = json.load(f)
            
            if 'window_geometry' in data:
                self.restoreGeometry(bytes.fromhex(data['window_geometry']))
            
            if 'workspace' in data:
                # Reconstruct recursively
                self.reconstruct_layout(data['workspace'], self.workspace_splitter)
                # print(f"[Workspace] Restored {len(self.widgets)} widgets from saved layout.")
        except Exception as e:
            print(f"[Workspace] Error loading layout: {e}")
