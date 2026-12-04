"""EUR -> JPY 換算（設計書 6章 Step 2）。"""
from __future__ import annotations

import math


def eur_to_jpy(price_eur: float, rate: float, fee_rate: float) -> int:
    # price_jpy = math.ceil(price_eur * EUR_JPY_RATE * (1 + FEE_RATE))
    return math.ceil(round(price_eur * rate * (1 + fee_rate), 6))
