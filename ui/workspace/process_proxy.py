from PyQt5.QtWidgets import QWidget, QVBoxLayout, QLabel, QFrame
from PyQt5.QtCore import Qt, QProcess, QTimer, pyqtSignal, QPoint
from PyQt5.QtGui import QWindow
import ctypes
from ctypes import wintypes
import os
import sys
import uuid
import time

# Win32 API pointers
user32 = ctypes.windll.user32

class ProcessLadderProxy(QWidget):
    close_requested = pyqtSignal(object)
    detach_requested = pyqtSignal(object, QPoint)
    resize_requested = pyqtSignal(int)
    symbol_changed = pyqtSignal(object, str)
    ladder_type_changed = pyqtSignal(object, str)
    link_group_changed = pyqtSignal(object, str)
    
    def __init__(self, ladder_type="futures", state=None, parent=None):
        super().__init__(parent)
        self.ladder_type = ladder_type
        self.state = state or {}
        self.process = None
        self.container = None
        self.embedded_window = None
        self.link_group = '---'
        self.unique_id = str(uuid.uuid4())[:8]
        self.target_title = f"Grinder_{self.unique_id}"
        
        self.setMinimumWidth(50)
        
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(0, 0, 0, 0)
        
        self.loading_lbl = QLabel(f"Launching {ladder_type} process...")
        self.loading_lbl.setAlignment(Qt.AlignCenter)
        self.loading_lbl.setStyleSheet("color: #666; background: #050505; font-size: 14px;")
        self.layout.addWidget(self.loading_lbl)
        
        self.find_timer = QTimer(self)
        self.find_timer.timeout.connect(self.try_embed)
        
        # Start the process with a delay to ensure parent is ready
        QTimer.singleShot(100, self.start_process)

    def start_process(self):
        script_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        script_path = os.path.join(script_dir, "universal_ladder", "ladder_app.py")
            
        python_exe = sys.executable 
        root_dir = script_dir
        
        args = ["-u", script_path, "--mode", "embedded"]
        
        # Pass state if available
        if 'symbol' in self.state:
            args.extend(["--symbol", self.state['symbol']])
        if 'compression' in self.state:
            args.extend(["--compression", str(self.state['compression'])])
        if 'active_source' in self.state:
            args.extend(["--exchange", self.state['active_source']])
        if 'link_group' in self.state and self.state['link_group'] != '---':
            args.extend(["--link-group", self.state['link_group']])
            
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.MergedChannels)
        self.process.setWorkingDirectory(root_dir)
        
        # Set environment variable to help the child identify itself
        env = self.process.processEnvironment()
        env.insert("GRINDER_EMBED_TITLE", self.target_title)
        env.insert("GRINDER_LADDER_TYPE", self.ladder_type)
        
        # CRITICAL: Add root_dir to PYTHONPATH so imports like 'from mexc_spot_ladder...' work
        current_python_path = env.value("PYTHONPATH", "")
        if current_python_path:
            env.insert("PYTHONPATH", f"{root_dir}{os.pathsep}{current_python_path}")
        else:
            env.insert("PYTHONPATH", root_dir)
            
        self.process.setProcessEnvironment(env)
        
        # Connect finished signal to notify parent for cleanup
        self.process.finished.connect(self.on_process_finished)
        self.process.readyReadStandardOutput.connect(self.on_ready_read_stdout)
        
        # print(f"[Proxy] Launching: {python_exe} {' '.join(args)}")
        self.process.start(python_exe, args)
        
        # Start looking for the window
        self.find_timer.start(500)

    def on_process_finished(self):
        # print(f"[Proxy] Process {self.unique_id} finished. Requesting closure.")
        self.close_requested.emit(self)

    def on_ready_read_stdout(self):
        if not self.process:
            return
        data = self.process.readAllStandardOutput().data()
        try:
            text = data.decode('utf-8', errors='ignore')
            
            for line in text.splitlines():
                if "[IPC] DETACH_REQUESTED" in line:
                    pos = QPoint(0, 0)
                    try:
                        if ":" in line:
                            coords = line.split(":")[1].strip().split(",")
                            pos = QPoint(int(coords[0]), int(coords[1]))
                    except: pass
                    print(f"[Proxy] Intercepted detach request from process {self.unique_id} at {pos}")
                    self.detach_requested.emit(self, pos)
                elif "[IPC] CLOSE_REQUESTED" in line:
                    print(f"[Proxy] Intercepted close request from process {self.unique_id}")
                    self.close_requested.emit(self)
                elif "[IPC] RESIZE_REQUEST:" in line:
                    try:
                        val = line.split("[IPC] RESIZE_REQUEST:")[1].strip()
                        edge_code = int(val)
                        self.resize_requested.emit(edge_code)
                    except (ValueError, IndexError): pass
                elif "[IPC] LINK_GROUP:" in line:
                    try:
                        group = line.split("[IPC] LINK_GROUP:")[1].strip()
                        self.link_group = group
                        self.link_group_changed.emit(self, group)
                    except IndexError: pass
                elif "[IPC] SYMBOL_CHANGED:" in line:
                    try:
                        sym = line.split("[IPC] SYMBOL_CHANGED:")[1].strip()
                        # Update local state
                        self.state['symbol'] = sym
                        self.symbol_changed.emit(self, sym)
                    except IndexError: pass
                elif "[IPC] COMPRESSION_CHANGED:" in line:
                    try:
                        val = line.split("[IPC] COMPRESSION_CHANGED:")[1].strip()
                        self.state['compression'] = int(val)
                    except (ValueError, IndexError): pass
                elif "[IPC] MARKET_TYPE_CHANGED:" in line:
                    try:
                        new_type = line.split("[IPC] MARKET_TYPE_CHANGED:")[1].strip()
                        self.ladder_type = new_type
                        self.ladder_type_changed.emit(self, new_type)
                    except IndexError: pass
                    except (ValueError, IndexError): pass
                elif "[IPC] EXCHANGE_CHANGED:" in line:
                    try:
                        source = line.split("[IPC] EXCHANGE_CHANGED:")[1].strip()
                        self.state['active_source'] = source
                    except IndexError: pass
                else:
                    sys.stdout.write(line + '\n')
                    
            sys.stdout.flush()
        except Exception as e:
            print(f"[Proxy] Error reading stdout: {e}")

    def try_embed(self):
        # We look for a window that has our target title or substring
        # Actually, since we can't easily change the title from outside before it starts,
        # we might need the child process to set its title to our unique_id.
        # But for now, let's just find "MEXC Pro DOM" or "MEXC Spot DOM" and check if it's new.
        # A better way: The child sets its title based on the env var we passed.
        
        hwnd = self.find_hwnd_by_env_title()
        if hwnd:
            self.find_timer.stop()
            self.embed_window(hwnd)

    def find_hwnd_by_env_title(self):
        # We'll use EnumWindows to find the window with the matching title
        found_hwnd = []
        
        # Define callback inside to access self.target_title
        def enum_callback(hwnd, lParam):
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buff = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buff, length + 1)
                title = buff.value
                if self.target_title in title:
                    # print(f"[Proxy] Found matching window: '{title}' HWND: {hwnd}")
                    found_hwnd.append(hwnd)
                    return False # Stop enumerating
            return True

        # Keep a reference to the callback to prevent GC
        self._enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)(enum_callback)
        user32.EnumWindows(self._enum_proc, 0)
        
        return found_hwnd[0] if found_hwnd else None

    def embed_window(self, hwnd):
        if self.embedded_window: return
        try:
            # print(f"[Proxy] Embedding HWND: {hwnd}")
            
            # Ensure the window is visible before embedding
            user32.ShowWindow(hwnd, 5) # SW_SHOW
            
            self.embedded_window = QWindow.fromWinId(hwnd)
            if not self.embedded_window:
                print("[Proxy] Failed to create QWindow from HWND")
                return

            self.container = QWidget.createWindowContainer(self.embedded_window, self)
            from PyQt5.QtWidgets import QSizePolicy
            self.container.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            
            # Remove loading label
            if hasattr(self, 'loading_lbl') and self.loading_lbl:
                self.layout.removeWidget(self.loading_lbl)
                self.loading_lbl.setParent(None)
                self.loading_lbl.deleteLater()
                self.loading_lbl = None
            
            self.layout.addWidget(self.container)
            self.container.show()
            
            # print(f"[Proxy] Success embedding {self.unique_id}")
            
        except Exception as e:
            print(f"[Proxy] Embedding error: {e}")
            if self.loading_lbl:
                self.loading_lbl.setText(f"Embedding failed: {e}")

    def stop(self):
        p = self.process
        self.process = None
        if p:
            p.terminate()
            # Wait for maximum 100ms instead of 1000ms to prevent UI freezing
            if not p.waitForFinished(100):
                # print(f"[Proxy] Process {self.unique_id} did not terminate quickly, killing it.")
                try:
                    p.kill()
                except Exception:
                    pass

    def get_state(self):
        # This is tricky because the state is in another process.
        # We might need to ask the child or just return the last known state.
        self.state['link_group'] = self.link_group
        return self.state

    def apply_state(self, state):
        self.state.update(state)
        # We'd need to send this to the child process

    def set_symbol(self, symbol):
        self.state['symbol'] = symbol
        if self.process:
            self.process.write(f"SYMBOL:{symbol}\n".encode())
            
    def closeEvent(self, event):
        self.stop()
        super().closeEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, 'embedded_window', None):
            hwnd = int(self.embedded_window.winId())
            if hwnd:
                user32.MoveWindow(hwnd, 0, 0, self.width(), self.height(), True)
