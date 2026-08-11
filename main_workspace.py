import sys
import os
from PyQt5.QtWidgets import QApplication
from ui.workspace.workspace_window import WorkspaceWindow

def main():
    app = QApplication(sys.argv)

    # Enable High DPI scaling
    app.setAttribute(0)  # Qt.AA_EnableHighDpiScaling if needed

    window = WorkspaceWindow()
    window.show()

    sys.exit(app.exec_())

if __name__ == "__main__":
    main()
