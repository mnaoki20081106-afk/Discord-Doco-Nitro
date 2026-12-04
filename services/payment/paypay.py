"""PayPay Web Payment プロバイダ（保留中）。

PayPay API の仕様変更待ちのため未実装。インターフェースのみ定義しておき、
仕様確定後に create() / is_paid() を実装して PAYMENT_PROVIDER=paypay で切り替える。

実装予定:
  - POST /v2/codes                              … 支払いコード作成 (merchantPaymentId = 注文ID)
  - GET  /v2/codes/payments/{merchantPaymentId} … 状態確認 (COMPLETED で支払い済み)
  - DELETE /v2/codes/{codeId}                    … キャンセル
  - 認証: HMAC-SHA256 (hmac OPA-Auth:...) ヘッダー
  - Webhook 受信 or 本ファイルの is_paid() を PaymentWatcher からポーリング
"""
from __future__ import annotations

from .base import PaymentProvider, PaymentRequest


class PayPayNotAvailable(RuntimeError):
    pass


class PayPayProvider(PaymentProvider):
    name = "paypay"

    def __init__(self, api_key: str, api_secret: str, merchant_id: str, timeout_minutes: int):
        self.api_key = api_key
        self.api_secret = api_secret
        self.merchant_id = merchant_id
        self.timeout_minutes = timeout_minutes

    async def create(self, order_id: str, amount_jpy: int, description: str) -> PaymentRequest:
        raise PayPayNotAvailable("PayPay 決済は現在準備中です。")

    async def is_paid(self, reference_id: str) -> bool | None:
        raise PayPayNotAvailable("PayPay 決済は現在準備中です。")
