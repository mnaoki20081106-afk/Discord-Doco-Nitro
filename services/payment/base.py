"""支払いプロバイダの共通インターフェース。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime


@dataclass
class PaymentRequest:
    """ユーザーへ提示する支払い情報。"""
    reference_id: str          # プロバイダ側ID (PayPay なら merchantPaymentId)
    instructions: str          # DMに表示する案内文
    pay_url: str | None        # 支払いURL（あれば）
    expires_at: datetime
    requires_user_report: bool  # True: ユーザーが「支払い完了」を報告→管理者承認


class PaymentProvider(ABC):
    name: str

    @abstractmethod
    async def create(self, order_id: str, amount_jpy: int, description: str) -> PaymentRequest: ...

    @abstractmethod
    async def is_paid(self, reference_id: str) -> bool | None:
        """支払い済みなら True、未払い False、判定不能(手動)なら None。"""

    async def cancel(self, reference_id: str) -> None:
        return None

    async def close(self) -> None:
        return None
