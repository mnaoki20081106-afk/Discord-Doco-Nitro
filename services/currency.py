"""EUR -> JPY 換算。"""
from __future__ import annotations

import math


def eur_to_jpy(price_eur: float, rate: float, fee_rate: float, min_jpy: int = 0) -> int:
    """price_jpy = ceil(price_eur * rate * (1 + fee_rate))、最低額で下限を切る。"""
    jpy = math.ceil(round(price_eur * rate * (1 + fee_rate), 6))
    return max(jpy, min_jpy)
