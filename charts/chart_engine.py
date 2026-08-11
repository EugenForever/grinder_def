from __future__ import annotations
import math
from dataclasses import dataclass
from typing import Dict, Any, Optional

@dataclass
class PriceSnapshot:
    timestamp: float
    prices: Dict[str, float]
    dex_liquidity: Optional[float] = None
    dex_volume: Optional[float] = None

@dataclass
class VisibilityUpdate:
    visibility: Dict[str, bool]

@dataclass
class HistoryMarker:
    type: str  # "start" or "end"
    is_lazy: bool = False

@dataclass
class ActivationCommand:
    token: str
    params: Dict[str, Any]

def sanitize_prices(prices: Dict[str, Any]) -> Dict[str, float]:
    sanitized: Dict[str, float] = {}
    for exchange, value in prices.items():
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            continue
        if numeric <= 0 or not math.isfinite(numeric):
            continue
        sanitized[str(exchange)] = numeric
    return sanitized
