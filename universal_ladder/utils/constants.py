# --- UI THEME ---
STYLE_SHEET = """
    QMainWindow { background-color: #050505; color: #eee; }
    QWidget { color: #eee; font-family: Segoe UI, sans-serif; }
    QLabel { color: #ccc; font-weight: bold; background: transparent; }
    QLineEdit { background-color: #1a1a1a; color: #eee; border: 1px solid #333; padding: 4px; }
    QSpinBox, QDoubleSpinBox, QAbstractSpinBox { 
        background-color: #1a1a1a; 
        color: #eee; 
        border: 1px solid #333; 
        padding: 2px; 
        font-size: 11px;
        min-height: 18px;
    }
    QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button, QAbstractSpinBox::up-button, QAbstractSpinBox::down-button { 
        background-color: #222; 
        border: none; 
        width: 16px; 
    }
    QSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover, QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover { 
        background-color: #333; 
    }
    
    QPushButton { 
        background-color: #151515; 
        color: #ccc; 
        border: 1px solid #333; 
        padding: 4px 8px; 
        font-weight: bold; 
    }
    QPushButton:hover { background-color: #2a2a2a; border-color: #555; color: #fff; }
    
    /* Dynamic states from Premium theme */
    QPushButton#LockBtn[locked="true"] {
        background-color: #004422;
        border-color: #00ff88;
        color: #fff;
    }
    QPushButton#ModeBtn[variant="qty"] {
        border-color: #0088ff;
        color: #00aaff;
    }
    QPushButton#ModeBtn[variant="usd"] {
        border-color: #ffaa00;
        color: #ffaa00;
    }
    
    QComboBox { background-color: #151515; color: #eee; border: 1px solid #333; padding: 4px; }
    QFrame { border: none; }
    
    /* Overflow Menu Styling */
    QMenu#OverflowMenu {
        background-color: #151515;
        border: 1px solid #333;
        padding: 5px;
    }
    QMenu#OverflowMenu::item {
        padding: 6px 25px 6px 15px;
        color: #eee;
        background-color: transparent;
    }
    QMenu#OverflowMenu::item:selected {
        background-color: #2a2a2a;
        color: #00ff88;
    }
    QMenu#OverflowMenu::separator {
        height: 1px;
        background: #333;
        margin: 4px 0px;
    }
    
    QToolButton#MoreBtn {
        background: #1a1a1a;
        border: 1px solid #333;
        border-radius: 4px;
        padding: 2px;
        color: #ccc;
    }
    QToolButton#MoreBtn:hover {
        background: #2a2a2a;
        border-color: #00ff88;
        color: #fff;
    }
    QToolButton::menu-indicator { image: none; }
"""

# --- DEFAULT COLORS ---
COLOR_BUY = "#00ff88"
COLOR_SELL = "#ff4d4d"
COLOR_BG = "#050505"
COLOR_MEXC = "#00ff88"
COLOR_BINANCE = "#F3BA2F"
COLOR_OKX = "#ffffff"
COLOR_BYBIT = "#00aaff"
COLOR_GATE = "#f78e1e"
COLOR_BITGET = "#00f0ff"
COLOR_KUCOIN = "#24ae8f"
COLOR_ASTER = "#ffcc99" 

# Own orders (Default)
COLOR_MY_BUY_ORDER_BORDER = "#00ff88"
COLOR_MY_BUY_ORDER_BG = "rgba(0, 255, 136, 30)"
COLOR_MY_SELL_ORDER_BORDER = "#ff4d4d"
COLOR_MY_SELL_ORDER_BG = "rgba(255, 77, 77, 30)"

# Best Bid/Ask (Default)
COLOR_BEST_BID = "rgba(0, 255, 136, 40)"
COLOR_BEST_ASK = "rgba(255, 77, 77, 40)"

# --- DEFAULT CONFIG ---
DEFAULT_SYMBOL = "BTC_USDT"
DEFAULT_VOLUME_PRESETS = [10, 5, 50, 250, 1000]
DEFAULT_BUBBLE_SIZE = 15
DEFAULT_TAPE_SPACING = 42
DEFAULT_VOLUME_WEIGHT = 100
DEFAULT_NOISE_PERCENTILE = 95
DEFAULT_NOISE_MULTIPLIER = 2.0
