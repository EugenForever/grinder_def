"""
Hybrid Price Chart Application - Refactored Version
Main entry point for the cryptocurrency price monitoring and charting application
"""

import sys
import os
import logging

# --- ULTRA-EARLY ENVIRONMENT DIAGNOSTICS ---
# Мы используем print() вместо logger, так как логгер может быть еще не настроен
def _early_setup():
    print("\n" + "="*60)
    print("      --- ULTRA-EARLY ENVIRONMENT DIAGNOSTICS ---")
    print(f"sys.executable: {sys.executable}")
    print(f"sys.argv[0]:    {sys.argv[0]}")
    print(f"os.getcwd():    {os.getcwd()}")
    
    # 1. Сканируем PATH на наличие Python
    print("\n--- SYSTEM PATH SCAN ---")
    path_dirs = os.environ.get("PATH", "").split(os.pathsep)
    found_pythons = []
    for d in path_dirs:
        for cmd in ["python.exe", "python"]:
            p = os.path.join(d, cmd)
            if os.path.exists(p):
                found_pythons.append(p)
    if found_pythons:
        print(f"Found {len(found_pythons)} pythons in PATH:")
        for p in found_pythons[:10]: # Ограничиваем вывод
            print(f"  -> {p}")
    else:
        print("NO pythons found in PATH!")

    # 2. Логируем переменные Nuitka/Onefile
    print("\n--- NUITKA / ONEFILE ENV VARS ---")
    has_nuitka_vars = False
    for k, v in os.environ.items():
        if "NUITKA" in k or "ONEFILE" in k:
            print(f"  {k} = {v}")
            has_nuitka_vars = True
    if not has_nuitka_vars:
        print("  (No Nuitka variables found)")

    print("="*60 + "\n")

    # 4. Настройка логирования
    os.makedirs('logs', exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s',
        handlers=[
            logging.FileHandler('logs/app.log', encoding='utf-8'),
            logging.StreamHandler(sys.stdout)
        ]
    )

# Вызываем СРАЗУ при загрузке модуля
_early_setup()
logger = logging.getLogger(__name__)

# Теперь импортируем всё остальное
from ui.chart_gui import ChartGUI
from utils.helpers import get_project_root

def main():
    """Main application entry point"""
    logger.info("Application starting...")
    
    try:
        # Launch GUI application
        root = get_project_root()
        logger.info(f"Using project root: {root}")
        
        app = ChartGUI()
        # В ChartGUI есть метод run(), если нет - используем mainloop()
        if hasattr(app, 'run'):
            app.run()
        else:
            app.root.mainloop()
            
    except KeyboardInterrupt:
        logger.info("Application interrupted by user")
    except Exception as e:
        logger.error(f"FATAL ERROR during execution: {e}", exc_info=True)
        input(f"Error: {e}\nPress Enter to exit...")
    finally:
        logger.info("Application terminated")

if __name__ == "__main__":
    main()
