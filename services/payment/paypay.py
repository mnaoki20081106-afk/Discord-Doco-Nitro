"""PayPay Web Payment（API仕様変更のため保留中）。

API情報を受け取り次第 create() / is_paid() を実装する。
"""
from __future__ import annotations

from .base import PaymentProvider, PaymentRequest, PaymentUnavailable


class PayPayProvider(PaymentProvider):
    def __init__(self, api_key: str, api_secret: str, merchant_id: str, timeout_minutes: int):
        self.api_key = api_key
        self.api_secret = api_secret
        self.merchant_id = merchant_id
        self.timeout_minutes = timeout_minutes

    async def create(self, order_id: str, amount_jpy: int, description: str) -> PaymentRequest:
        raise PaymentUnavailable("決済機能は準備中です。")

    async def is_paid(self, reference_id: str) -> bool:
        raise PaymentUnavailable("決済機能は準備中です。")
