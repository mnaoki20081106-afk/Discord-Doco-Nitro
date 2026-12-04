from __future__ import annotations

from config import Config

from .base import PaymentProvider, PaymentRequest
from .manual import ManualPaymentProvider
from .paypay import PayPayNotAvailable, PayPayProvider

__all__ = ["PaymentProvider", "PaymentRequest", "PayPayNotAvailable", "build_provider"]


def build_provider(cfg: Config) -> PaymentProvider:
    if cfg.payment_provider == "paypay":
        return PayPayProvider(cfg.paypay_api_key, cfg.paypay_api_secret, cfg.paypay_merchant_id,
                              cfg.payment_timeout_minutes)
    return ManualPaymentProvider(cfg.manual_payment_instructions, cfg.payment_timeout_minutes)
