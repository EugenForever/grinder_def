"""
MEXC Futures - Просмотр открытых позиций
Показывает все текущие открытые позиции на фьючерсах
"""

import requests
import json
import time
import hmac
import hashlib
from urllib.parse import urlencode

# Цвета для консоли
GREEN = '\033[92m'
RED = '\033[91m'
YELLOW = '\033[93m'
BLUE = '\033[94m'
RESET = '\033[0m'
BOLD = '\033[1m'


def load_account_config():
    """Загрузить конфиг первого аккаунта из config.json"""
    try:
        with open('config.json', 'r', encoding='utf-8') as f:
            config = json.load(f)
            if isinstance(config, list) and len(config) > 0:
                return config[0]
            elif isinstance(config, dict):
                return config
            return None
    except FileNotFoundError:
        print(f"{RED}❌ Файл config.json не найден!{RESET}")
        return None
    except Exception as e:
        print(f"{RED}❌ Ошибка загрузки config.json: {e}{RESET}")
        return None


def generate_signature(api_key, secret_key, timestamp, params_string=""):
    """
    Генерация подписи для MEXC API
    Формат: HMAC-SHA256(accessKey + timestamp + paramsString, secretKey)
    """
    # Создаем строку для подписи: accessKey + timestamp + paramsString
    sign_string = api_key + str(timestamp) + params_string
    
    # Создаем HMAC SHA256 подпись
    signature = hmac.new(
        secret_key.encode('utf-8'),
        sign_string.encode('utf-8'),
        hashlib.sha256
    ).hexdigest()
    
    return signature


def get_open_positions(api_key, secret_key, proxy=None):
    """Получить все открытые позиции"""
    
    base_url = "https://contract.mexc.com"
    endpoint = "/api/v1/private/position/open_positions"
    
    # Параметры запроса (для GET запроса без параметров - пустая строка)
    timestamp = int(time.time() * 1000)
    params_string = ""  # Для GET без параметров
    
    # Генерируем подпись
    signature = generate_signature(api_key, secret_key, timestamp, params_string)
    
    # Заголовки согласно документации
    headers = {
        'ApiKey': api_key,
        'Request-Time': str(timestamp),
        'Signature': signature,
        'Content-Type': 'application/json'
    }
    
    # Отправляем запрос (без параметров в URL для GET)
    url = f"{base_url}{endpoint}"
    
    try:
        proxies = {"http": proxy, "https": proxy} if proxy else None
        response = requests.get(url, headers=headers, timeout=10, proxies=proxies)
        
        if response.status_code == 200:
            data = response.json()
            return data
        else:
            print(f"{RED}❌ Ошибка API: {response.status_code}{RESET}")
            print(f"Response: {response.text}")
            return None
            
    except Exception as e:
        print(f"{RED}❌ Ошибка запроса: {e}{RESET}")
        return None


def display_positions(positions_data):
    """Красиво отобразить позиции"""
    
    if not positions_data:
        print(f"{YELLOW}⚠️ Нет данных о позициях{RESET}")
        return
    
    # Проверяем успешность запроса
    if not positions_data.get('success'):
        print(f"{RED}❌ API вернул ошибку:{RESET}")
        print(f"Code: {positions_data.get('code')}")
        print(f"Message: {positions_data.get('message', 'Unknown error')}")
        return
    
    positions = positions_data.get('data', [])
    
    if not positions:
        print(f"{GREEN}✅ Нет открытых позиций{RESET}")
        return
    
    print(f"\n{BOLD}{'='*80}{RESET}")
    print(f"{BOLD}{BLUE}📊 ОТКРЫТЫЕ ПОЗИЦИИ НА MEXC FUTURES{RESET}")
    print(f"{BOLD}{'='*80}{RESET}\n")
    
    total_pnl = 0
    
    for i, pos in enumerate(positions, 1):
        symbol = pos.get('symbol', 'UNKNOWN')
        side = pos.get('positionType', 0)  # 1 = LONG, 2 = SHORT
        side_text = f"{GREEN}LONG 📈{RESET}" if side == 1 else f"{RED}SHORT 📉{RESET}"
        
        volume = float(pos.get('holdVol', 0))
        avg_price = float(pos.get('holdAvgPrice', 0))
        current_price = float(pos.get('fairPrice', 0))
        
        # PNL
        unrealized_pnl = float(pos.get('unrealised', 0))
        total_pnl += unrealized_pnl
        
        pnl_color = GREEN if unrealized_pnl >= 0 else RED
        pnl_symbol = "+" if unrealized_pnl >= 0 else ""
        
        # Ликвидация
        liquidation_price = float(pos.get('liquidatePrice', 0))
        
        # Маржа
        margin = float(pos.get('im', 0))
        leverage = int(pos.get('leverage', 1))
        
        print(f"{BOLD}#{i} {symbol}{RESET}")
        print(f"   Направление: {side_text}")
        print(f"   Объем: {YELLOW}{volume}{RESET} контрактов")
        print(f"   Средняя цена входа: {BLUE}{avg_price:.6f}{RESET}")
        print(f"   Текущая цена: {BLUE}{current_price:.6f}{RESET}")
        print(f"   Нереализованный PNL: {pnl_color}{pnl_symbol}{unrealized_pnl:.2f} USDT{RESET}")
        print(f"   Плечо: {leverage}x")
        print(f"   Маржа: {margin:.2f} USDT")
        print(f"   Цена ликвидации: {RED}{liquidation_price:.6f}{RESET}")
        print(f"{BOLD}{'-'*80}{RESET}\n")
    
    # Итого
    total_color = GREEN if total_pnl >= 0 else RED
    total_symbol = "+" if total_pnl >= 0 else ""
    
    print(f"{BOLD}{'='*80}{RESET}")
    print(f"{BOLD}Всего позиций: {len(positions)}{RESET}")
    print(f"{BOLD}Общий PNL: {total_color}{total_symbol}{total_pnl:.2f} USDT{RESET}")
    print(f"{BOLD}{'='*80}{RESET}\n")


def main():
    """Главная функция"""
    print(f"{BOLD}{BLUE}🚀 MEXC Futures Position Viewer{RESET}\n")
    
    # Загружаем конфиг
    acc_config = load_account_config()
    
    if not acc_config:
        print(f"{RED}❌ Не удалось загрузить конфиг{RESET}")
        return
    
    api_key = acc_config.get('api_key')
    secret_key = acc_config.get('secret_key')
    proxy = acc_config.get('proxy')
    
    if not api_key or not secret_key:
        print(f"{RED}❌ API ключи не найдены{RESET}")
        return
    
    print(f"{GREEN}✅ Конфиг загружен{RESET}")
    if proxy:
        print(f"{BLUE}🌐 Используем прокси: {proxy}{RESET}")
    print(f"{YELLOW}📡 Получаем открытые позиции...{RESET}\n")
    
    # Получаем позиции
    positions_data = get_open_positions(api_key, secret_key, proxy=proxy)
    
    # Отображаем
    display_positions(positions_data)


if __name__ == "__main__":
    main()
