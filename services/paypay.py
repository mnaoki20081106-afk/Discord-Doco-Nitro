"""PayPay 受け取り（vendor/paypaython の PayPayWebClient をラップ）。

購入者が PayPay アプリで作った「送金リンク」を受け取る方式。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "vendor" / "paypaython"))

from paypaython_web_mobile import (  # noqa: E402
    PayPayAuthError, PayPayPaymentError, PayPayTemporaryHold, PayPayWebClient,
)

__all__ = ["PayPayService", "PayPayAuthError", "PayPayPaymentError", "PayPayTemporaryHold"]

# 受取操作後で結果が確定しないもの（自動で再試行してはいけない）
UNCERTAIN_KINDS = frozenset({"accept_http", "accept_unconfirmed", "accept_uncertain"})


class PayPayService:
    def __init__(self) -> None:
        self.client = PayPayWebClient()

    def status(self) -> dict:
        try:
            return self.client.status()
        except PayPayAuthError as e:
            return {"registered": False, "payment_ready": False, "valid": False, "last_error": e.reason}

    def ready(self) -> bool:
        return bool(self.status().get("payment_ready"))

    async def start_login(self, phone: str, password: str) -> dict:
        return await self.client.start_login(phone, password)

    async def submit_otp(self, code: str) -> dict:
        return await self.client.submit_otp(code)

    async def refresh(self) -> str:
        return await self.client.refresh(due_only=True)

    async def receive(self, link: str, amount_jpy: int, order_id: str) -> str:
        """送金リンクを受け取る。成功時は台帳IDを返す。"""
        return await self.client.accept_link(link, expected_amount=amount_jpy, purchase_id=order_id)

    async def close(self) -> None:
        await self.client.close()
