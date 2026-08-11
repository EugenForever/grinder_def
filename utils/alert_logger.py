import os
import logging
from utils.helpers import get_project_root

# Настройка логгера для алертов
def setup_alert_logger():
    # Находим корень проекта
    root = get_project_root()
    logs_dir = os.path.join(root, 'logs')
    
    # Создаем папку logs если её нет
    if not os.path.exists(logs_dir):
        os.makedirs(logs_dir)
        
    logger = logging.getLogger('alert_logger')
    logger.setLevel(logging.INFO)
    
    # Чтобы логи не дублировались в основной логгер приложения
    logger.propagate = False
    
    # Удаляем старые хендлеры если они есть
    if logger.handlers:
        logger.handlers.clear()
        
    # Создаем хендлер для файла (АБСОЛЮТНЫЙ ПУТЬ)
    log_file = os.path.join(logs_dir, 'high_spreads.log')
    file_handler = logging.FileHandler(log_file, encoding='utf-8')
    
    # Простейший форматтер
    formatter = logging.Formatter('[%(asctime)s] %(message)s', datefmt='%Y-%m-%d %H:%M:%S')
    file_handler.setFormatter(formatter)
    
    logger.addHandler(file_handler)
    return logger

# Создаем глобальный экземпляр
alert_logger = setup_alert_logger()
alert_logger.info("--- ALERT LOGGER SESSION STARTED ---")

def log_high_spread(token, ex1, ex2, spread, p1, p2, mode="absolute", delta=None, window=None, threshold=None, z_score=None, mean=None, std=None):
    """Записывает данные об алерте в файл"""
    msg = f"ALERT ({mode}): {token} ({ex1} vs {ex2}) | SPREAD: {spread:.2f}%"
    
    if mode == "change" and delta is not None:
        msg += f" | DELTA: +{delta:.2f}%"
        if window and threshold:
            msg += f" (Rule: {threshold}% in {window}s)"
    elif mode == "sigma" and z_score is not None:
        msg += f" | Z-SCORE: {z_score:.2f}σ"
        if mean is not None and std is not None:
             msg += f" (Base: {mean:.2f}% ± {std:.2f}%)"
            
    msg += f" | P1: {p1} | P2: {p2}"
    alert_logger.info(msg)
    # Убрали принудительный flush - Python сам решает, когда сбрасывать буфер

