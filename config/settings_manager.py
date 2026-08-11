"""Settings manager for reading and writing config/settings.py"""
import re
import os
import sys
from typing import Dict, Any


def load_settings() -> Dict[str, Any]:
    """Load current settings from config/settings.py"""
    settings = {}
    settings_file = os.path.join('config', 'settings.py')
    
    if not os.path.exists(settings_file):
        return settings
    
    try:
        # Use exec to load the settings.py file
        # This handles multi-line assignments, imports, etc.
        settings_abs = os.path.abspath(settings_file)
        namespace = {"os": os, "sys": sys, "__file__": settings_abs}
        with open(settings_file, 'r', encoding='utf-8') as f:
            content = f.read()
        exec(content, namespace)
        
        # Filter only uppercase variables (constants)
        for k, v in namespace.items():
            if k.isupper():
                settings[k] = v
    except Exception as e:
        print(f"Error loading settings: {e}")
        # Fallback to simple parsing if exec fails
        with open(settings_file, 'r', encoding='utf-8') as f:
            content = f.read()
        
        pattern = r'^([A-Z_]+)\s*=\s*(.+?)(?:\s*#.*)?$'
        for line in content.split('\n'):
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            match = re.match(pattern, line)
            if match:
                var_name = match.group(1)
                value_str = match.group(2).strip()
                try:
                    settings[var_name] = eval(value_str)
                except:
                    settings[var_name] = value_str
    
    return settings


def save_settings(settings: Dict[str, Any]) -> bool:
    """Save settings back to config/settings.py, preserving comments and structure"""
    import ast
    settings_file = os.path.join('config', 'settings.py')
    
    if not os.path.exists(settings_file):
        return False
    
    with open(settings_file, 'r', encoding='utf-8') as f:
        content = f.read()
    
    lines = content.splitlines(keepends=True)
    
    try:
        # Parse the file to find assignment ranges
        tree = ast.parse(content)
        assignments = {}
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id.isupper():
                        # Skip assignments whose value is a function call (e.g. ROOT_DIR = get_root())
                        # These are computed at runtime and must not be overwritten with their evaluated result
                        if isinstance(node.value, ast.Call):
                            continue
                        # Store start and end line (1-indexed)
                        # end_lineno is available in Python 3.8+
                        end_line = getattr(node, 'end_lineno', node.lineno)
                        assignments[target.id] = (node.lineno, end_line)
        
        # Sort assignments by line number in reverse to replace from bottom up
        sorted_vars = sorted(assignments.keys(), key=lambda x: assignments[x][0], reverse=True)
        
        new_lines = list(lines)
        for var_name in sorted_vars:
            if var_name in settings:
                start_line, end_line = assignments[var_name]
                idx_start = start_line - 1
                idx_end = end_line
                
                # Format new value
                new_value = settings[var_name]
                if isinstance(new_value, str):
                    # Always use repr() for strings to properly escape backslashes etc.
                    formatted_value = repr(new_value)
                else:
                    formatted_value = repr(new_value)
                
                # Preserve indentation and comment from the first line
                first_line = lines[idx_start]
                indent = len(first_line) - len(first_line.lstrip())
                comment_match = re.search(r'#.*$', first_line)
                comment = f"  {comment_match.group(0)}" if comment_match else ""
                
                new_line = ' ' * indent + f'{var_name} = {formatted_value}{comment}\n'
                
                # Replace the whole range
                new_lines[idx_start:idx_end] = [new_line]
        
        # Write back to file
        with open(settings_file, 'w', encoding='utf-8') as f:
            f.writelines(new_lines)
        return True
        
    except Exception as e:
        print(f"Error saving settings: {e}")
        # Fallback to the old line-by-line method if AST fails
        new_lines = []
        pattern = r'^([A-Z_]+)\s*=\s*(.+?)(\s*#.*)?$'
        for line in lines:
            match = re.match(pattern, line.strip())
            if match:
                var_name = match.group(1)
                if var_name in settings:
                    new_value = settings[var_name]
                    formatted_value = repr(new_value) if not isinstance(new_value, str) else f'"{new_value}"'
                    indent = len(line) - len(line.lstrip())
                    new_lines.append(' ' * indent + f'{var_name} = {formatted_value}{match.group(3) or ""}\n')
                else:
                    new_lines.append(line)
            else:
                new_lines.append(line)
        
        try:
            with open(settings_file, 'w', encoding='utf-8') as f:
                f.writelines(new_lines)
            return True
        except:
            return False


def get_default_settings() -> Dict[str, Any]:
    """Return hardcoded default settings"""
    return {
        # Window sizes
        'MAIN_WINDOW_SIZE': '1800x700',
        'CHART_WINDOW_SIZE': '500x350',
        'PYQT_CHART_WINDOW_WIDTH': 700,
        'PYQT_CHART_WINDOW_HEIGHT': 400,
        'TOKEN_DIALOG_SIZE': '400x300',
        'BLACKLIST_DIALOG_SIZE': '800x750',
        'MONITOR_SETTINGS_DIALOG_SIZE': '450x450',
        'COLOR_SETTINGS_DIALOG_SIZE': '600x700',
        'SPREAD_CHART_WINDOW_SIZE': '800x600',
        
        # PyQt Chart settings
        'PYQT_CHART_FPS': 60,
        'PYQT_CHART_WINDOW_SECONDS': 600.0,
        'PYQT_CHART_MAX_POINTS': 6000,
        'PYQT_CHART_ENABLE_CROSSHAIR': True,
        'PYQT_CHART_DOUBLE_CLICK_SPREADS': True,
        'PYQT_CHART_AUTO_CLOSE_ENABLED': False,
        'PYQT_CHART_AUTO_CLOSE_SECONDS': 60,
        
        # Monitoring
        'MONITOR_SPREAD_THRESHOLD': 5.0,
        'MONITOR_ALERT_RESET_THRESHOLD': 3.0,
        'MONITOR_INTERVAL': 2.0,
        'MONITOR_MAX_TOKENS': 2000,
        'MONITOR_HISTORY_DURATION': 1800,
        'ALERT_MODE': 'change',
        'SPREAD_CHANGE_THRESHOLD': 5,
        'SPREAD_CHANGE_WINDOW': 60,
        'SPREAD_CHANGE_COOLDOWN': 300,
        'CUSTOM_ALERTS': [
            {"threshold": 5.0, "window": 60, "cooldown": 300},
            {"threshold": 1.0, "window": 5, "cooldown": 60}
        ],
        'DISABLE_ALERTS_DEFAULT': False,
        'AUTO_OPEN_CHARTS': True,
        'TOKEN_ALERT_COOLDOWN': 5.0,
        
        # UI Preferences
        'CHARTS_ALWAYS_ON_TOP_DEFAULT': True,
        'SPREAD_CHARTS_ALWAYS_ON_TOP_DEFAULT': True,
        'USE_EXTERNAL_CHART': True,
        'SHOW_ONLY_WITH_SPREAD_DEFAULT': True,
        'MIN_SPREAD_FILTER_DEFAULT': 2,
        'MAX_ROWS_DISPLAY_DEFAULT': 200,
        'DEFAULT_EXCLUDED_EXCHANGES': ['binance', 'bybit', 'okx'],
        
        # Performance
        'QUEUE_POLL_INTERVAL': 60,
        'TABLE_REFRESH_INTERVAL': 0.0,
        'TABLE_REFRESH_LOOP_INTERVAL': 50,
        'TABLE_RENDER_CHUNK_DELAY': 1,
        'TABLE_SORT_INTERVAL': 2000,
        
        # File paths
        'TOKENS_FILE_DEFAULT': 'all_futures_new_format.json',
        
        # MEXC Trading
        'ENABLE_MEXC_TRADING_WINDOW': False,
        'MEXC_TRADING_DEFAULT_VOLUME': 10,
        'MEXC_TRADING_VOLUME_PRESETS': [10, 20, 50, 100],
        'MEXC_TRADING_WINDOW_SIZE': '300x250',
        'MEXC_TRADING_ALWAYS_ON_TOP_DEFAULT': True,
        'SHOW_MEXC_BROWSER': False,
        
        # Tiling Layout
        'WINDOW_H_PADDING': 10,
        'WINDOW_V_PADDING': -38,
        'WINDOW_TOP_MARGIN': 40,
        'WINDOW_LEFT_MARGIN': 0,
        'TILING_MAX_COLUMNS': 4,
        'TILING_MAX_ROWS': 0,
        'MONITOR_WINDOW_WIDTH': 100,
        'MONITOR_WINDOW_HEIGHT': 100,
        
        # Throttling
        'ALERT_DUPLICATE_WINDOW': 1.0,
    }
