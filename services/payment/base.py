"""支払いプロバイダの共通インターフェース。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime


class PaymentUnavailable(RuntimeError):
    """決済が利用できない（未実装・停止中）。"""


@dataclass
class PaymentRequest:
    reference_id: str   # PayPay の merchantPaymentId
    pay_url: str        # ユーザーに提示する支払いURL
    expires_at: datetime


class PaymentProvider(ABC):
    @abstractmethod
    async def create(self, order_id: str, amount_jpy: int, description: str) -> PaymentRequest:
        """支払いコードを作成する。"""

    @abstractmethod
    async def is_paid(self, reference_id: str) -> bool:
        """支払い完了ならTrue。"""

    async def close(self) -> None:
        return None
