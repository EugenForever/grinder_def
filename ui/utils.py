import json
import os
import hashlib
import logging
from typing import Dict, Any, Tuple

logger = logging.getLogger(__name__)

def compute_visibility_signature(visibility: Dict[str, Any]) -> Tuple:
    """Предрасчёт хеша видимости для кеша (на основе кортежа включенных бирж)"""
    return tuple(sorted(key for key, value in visibility.items() if value))

def filters_to_tuple(filters: Dict[str, Any]) -> Tuple:
    """Преобразование фильтров в кортеж для кеша"""
    if not filters:
        return ()
    return (
        filters.get('show_only', False),
        frozenset(filters.get('excluded_exchanges', set())),
        float(filters.get('min_spread', 0.0)),
        int(filters.get('max_rows', 0)),
        filters.get('search_text', '')
    )

def load_json_data(file_path: str) -> Any:
    """Безопасная загрузка JSON данных"""
    try:
        if os.path.exists(file_path):
            with open(file_path, 'r', encoding='utf-8') as f:
                return json.load(f)
    except Exception as e:
        logger.error(f"Error loading JSON from {file_path}: {e}")
    return None

def save_json_data(file_path: str, data: Any) -> bool:
    """Безопасное сохранение JSON данных"""
    try:
        with open(file_path, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=4, ensure_ascii=False)
        return True
    except Exception as e:
        logger.error(f"Error saving JSON to {file_path}: {e}")
    return False
