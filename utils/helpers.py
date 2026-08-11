"""Helper utility functions"""
import os
import sys
import logging
from ctypes import windll, byref, c_int

logger = logging.getLogger(__name__)


def get_project_root():
    """
    Возвращает корень проекта. 
    В standalone-режиме это просто папка, где лежит EXE.
    """
    # 1. Standalone / Frozen mode (Nuitka or PyInstaller)
    if getattr(sys, 'frozen', False) or '__compiled__' in globals() or hasattr(sys, 'nuitka_version_info'):
        # В автономном режиме корень - это всегда папка с исполняемым файлом
        # sys.executable более надежен для Nuitka в разных режимах запуска
        root = os.path.dirname(os.path.abspath(sys.executable))
        return root

    # 2. Режим разработки
    try:
        # Идем вверх от текущего файла и ищем маркеры
        current = os.path.dirname(os.path.abspath(__file__))
        
        # Если мы попали в .pyd файл в папке dist, но по какой-то причине frozen=False,
        # мы все равно должны проверить, не находимся ли мы в папке с EXE
        executable_path = os.path.dirname(os.path.abspath(sys.executable))
        if os.path.exists(os.path.join(executable_path, 'main_refactored.exe')):
            return executable_path

        for _ in range(3):
            # run.bat - хороший маркер корня проекта разработки
            if os.path.exists(os.path.join(current, 'run.bat')):
                return current
            parent = os.path.dirname(current)
            if parent == current: break
            current = parent
    except: pass

    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

def get_python_executable():
    """
    Находит настоящий интерпретатор Python, игнорируя Nuitka shims.
    """
    # ПРИНУДИТЕЛЬНО ПЕЧАТАЕМ В КОНСОЛЬ
    print("[HELPERS] Starting AGGRESSIVE Python discovery...")
    
    # ПАПКА ДИСТРИБУТИВА (её мы игнорируем, там "заглушка" python.exe)
    # Используем normcase и abspath для надежного сравнения (обход ~1 в Windows)
    exe_dir = os.path.normcase(os.path.abspath(os.path.dirname(sys.argv[0])))
    print(f"[HELPERS] Blacklisting directory: {exe_dir}")

    # 1. Прямая проверка путей (эти пути обычно "честные")
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    program_files = os.environ.get("ProgramFiles", "C:\\Program Files")
    
    fixed_paths = [
        os.path.join(local_app_data, r"Programs\Python\Python312\python.exe"),
        os.path.join(local_app_data, r"Programs\Python\Python311\python.exe"),
        os.path.join(local_app_data, r"Programs\Python\Python313\python.exe"),
        os.path.join(local_app_data, r"Programs\Python\Python314\python.exe"),
        os.path.join(program_files, r"Python312\python.exe"),
        os.path.join(program_files, r"Python311\python.exe"),
        r"C:\Windows\py.exe",
    ]
    
    for p in fixed_paths:
        if os.path.exists(p):
            print(f"[HELPERS] SUCCESS: Found Python via fixed path: {p}")
            return p

    # 2. Сканируем PATH
    path_dirs = os.environ.get("PATH", "").split(os.pathsep)
    print(f"[HELPERS] Scanning PATH (found {len(path_dirs)} entries)...")
    for directory in path_dirs:
        for cmd in ["python.exe", "python", "py.exe"]:
            full_path = os.path.normpath(os.path.join(directory, cmd))
            if os.path.exists(full_path):
                # НОРМАЛИЗАЦИЯ ДЛЯ СРАВНЕНИЯ
                p_abs = os.path.normcase(os.path.abspath(full_path))
                
                # Игнорируем всё, что в Temp, Nuitka или в папке нашего дистрибутива
                if 'temp' in p_abs or 'onefile' in p_abs or 'nuitka' in p_abs or p_abs.startswith(exe_dir):
                    continue
                
                print(f"[HELPERS] SUCCESS: Found candidate Python in PATH: {full_path}")
                return full_path
            
    # 3. Расширенный поиск по версиям
    for v in ["312", "311", "313", "310", "314", "39"]:
        paths = [
            os.path.normpath(os.path.join(local_app_data, f"Programs\\Python\\Python{v}\\python.exe")),
            os.path.normpath(os.path.join(program_files, f"Python{v}\\python.exe"))
        ]
        for p in paths:
            if os.path.exists(p):
                print(f"[HELPERS] SUCCESS: Found Python via version scan ({v}): {p}")
                return p

    # 4. Проверяем текущий sys.executable (если он не в черном списке)
    curr_py = os.path.normcase(os.path.abspath(sys.executable))
    if 'temp' not in curr_py and 'onefile' not in curr_py and not curr_py.startswith(exe_dir):
        print(f"[HELPERS] Using current executable: {sys.executable}")
        return sys.executable

    print("[HELPERS] !!! EXHAUSTED all Python discovery methods. Defaulting to 'python' !!!")
    return "python"


def enable_dark_title_bar(tk_window):
    """Enable dark title bar for Windows applications"""
    if os.name != 'nt':
        return
    try:
        hwnd = tk_window.winfo_id()
        use_dark = c_int(1)
        # 20 — Windows 10 2004+/11, 19 — Windows 10 1809+
        for attr in (20, 19):
            windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, byref(use_dark), 4)
    except Exception as e:
        logger.error(f"Failed to enable dark title bar: {e}")

_IN_SETTINGS_RELOAD = False

def apply_external_settings(globals_dict):
    """
    Применяет настройки из внешнего файла config/settings.py к переданному словарю globals_dict.
    Это необходимо для поддержки динамических настроек в скомпилированном EXE.
    """
    global _IN_SETTINGS_RELOAD
    if _IN_SETTINGS_RELOAD:
        return
    
    _IN_SETTINGS_RELOAD = True
    try:
        # Находим корень проекта (там где EXE или главный скрипт)
        if getattr(sys, 'frozen', False):
            base_dir = os.path.dirname(os.path.abspath(sys.argv[0]))
        else:
            # Для режима скрипта поднимаемся на уровень выше из utils/
            base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            
        settings_path = os.path.join(base_dir, 'config', 'settings.py')
        
        if os.path.exists(settings_path):
            with open(settings_path, 'r', encoding='utf-8') as f:
                content = f.read()
                # Мы не хотим, чтобы exec опять вызывал apply_external_settings
                # ns будет содержать результаты выполнения, но мы не даем ему доступ к reload
                ns = {'__name__': '__reload__'}
                exec(content, ns, ns)
                
                count = 0
                for k, v in ns.items():
                    if k.isupper():
                        globals_dict[k] = v
                        count += 1
                
                if count > 0:
                    # print(f"[RELOAD] Applied {count} settings from: {settings_path}")
                    pass
    except Exception as e:
        # print(f"[RELOAD] Error applying settings: {e}")
        pass
    finally:
        _IN_SETTINGS_RELOAD = False


def get_random_user_agent():
    """Returns a random modern User-Agent string with randomized version numbers"""
    import random
    
    chrome_version = f"{random.randint(118, 121)}.0.{random.randint(5000, 6000)}.{random.randint(100, 200)}"
    safari_version = f"537.{random.randint(30, 40)}"
    
    user_agents = [
        f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/{safari_version} (KHTML, like Gecko) Chrome/{chrome_version} Safari/{safari_version}",
        f"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/{safari_version} (KHTML, like Gecko) Chrome/{chrome_version} Safari/{safari_version}",
        f"Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/{safari_version} (KHTML, like Gecko) Chrome/{chrome_version} Safari/{safari_version}",
        f"Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:{random.randint(115, 121)}.0) Gecko/20100101 Firefox/{random.randint(115, 121)}.0"
    ]
    return random.choice(user_agents)

def parse_proxy_url(proxy_url):
    """
    Parses a proxy URL string into components for websocket-client.
    Supports: http://host:port, http://user:pass@host:port, etc.
    Returns: (host, port, auth, proxy_type)
    """
    if not proxy_url:
        return None, None, None, None
    
    try:
        from urllib.parse import urlparse
        parsed = urlparse(proxy_url)
        
        proxy_host = parsed.hostname
        proxy_port = parsed.port
        proxy_auth = None
        
        if parsed.username and parsed.password:
            proxy_auth = (parsed.username, parsed.password)
        elif parsed.username:
            proxy_auth = (parsed.username, "")
            
        proxy_type = parsed.scheme if parsed.scheme in ["http", "https", "socks4", "socks5"] else "http"
        return proxy_host, proxy_port, proxy_auth, proxy_type
    except:
        return None, None, None, None

