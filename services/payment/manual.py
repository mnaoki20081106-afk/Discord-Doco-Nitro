"""手動入金確認プロバイダ。

PayPay API 保留中の運用。ユーザーは案内に従って送金 → 「支払い完了を報告」
→ 管理者チャンネルで承認すると入金済みとして自動仕入れが走る。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from .base import PaymentProvider, PaymentRequest


class ManualPaymentProvider(PaymentProvider):
    name = "manual"

    def __init__(self, instructions_template: str, timeout_minutes: int):
        self._tpl = instructions_template
        self._timeout = timeout_minutes

    async def create(self, order_id: str, amount_jpy: int, description: str) -> PaymentRequest:
        return PaymentRequest(
            reference_id=order_id,
            instructions=self._tpl.format(amount=f"{amount_jpy:,}", order_id=order_id),
            pay_url=None,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=self._timeout),
            requires_user_report=True,
        )

    async def is_paid(self, reference_id: str) -> bool | None:
        return None
