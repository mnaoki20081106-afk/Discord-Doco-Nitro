"""環境変数から設定を読み込む。"""
from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


def _int(name: str, default: int | None = None) -> int | None:
    v = os.getenv(name, "").strip()
    return int(v) if v else default


def _float(name: str, default: float) -> float:
    v = os.getenv(name, "").strip()
    return float(v) if v else default


@dataclass(frozen=True)
class Config:
    discord_token: str
    guild_id: int | None
    admin_channel_id: int | None
    admin_role_id: int | None

    decos_api_key: str
    decos_base_url: str
    decos_order_status_path: str
    decos_balance_path: str
    decos_poll_interval: int
    decos_poll_timeout: int
    decos_low_balance_eur: float

    eur_jpy_rate: float
    fee_rate: float
    min_price_jpy: int

    payment_provider: str
    payment_timeout_minutes: int
    manual_payment_instructions: str

    paypay_api_key: str
    paypay_api_secret: str
    paypay_merchant_id: str

    database_path: str
    image_map_path: str


def load_config() -> Config:
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token:
        raise RuntimeError("DISCORD_TOKEN が設定されていません (.env を確認)")
    api_key = os.getenv("DECOS_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("DECOS_API_KEY が設定されていません (.env を確認)")

    return Config(
        discord_token=token,
        guild_id=_int("DISCORD_GUILD_ID"),
        admin_channel_id=_int("ADMIN_CHANNEL_ID"),
        admin_role_id=_int("ADMIN_ROLE_ID"),
        decos_api_key=api_key,
        decos_base_url=os.getenv("DECOS_BASE_URL", "https://decos.gift").rstrip("/"),
        decos_order_status_path=os.getenv("DECOS_ORDER_STATUS_PATH", "/api/v1/order/{order_id}"),
        decos_balance_path=os.getenv("DECOS_BALANCE_PATH", "/api/v1/balance"),
        decos_poll_interval=_int("DECOS_POLL_INTERVAL", 15),
        decos_poll_timeout=_int("DECOS_POLL_TIMEOUT", 900),
        decos_low_balance_eur=_float("DECOS_LOW_BALANCE_EUR", 10.0),
        eur_jpy_rate=_float("EUR_JPY_RATE", 160.0),
        fee_rate=_float("FEE_RATE", 0.15),
        min_price_jpy=_int("MIN_PRICE_JPY", 100),
        payment_provider=os.getenv("PAYMENT_PROVIDER", "manual").strip().lower(),
        payment_timeout_minutes=_int("PAYMENT_TIMEOUT_MINUTES", 30),
        manual_payment_instructions=os.getenv(
            "MANUAL_PAYMENT_INSTRUCTIONS",
            "PayPayで {amount}円 を送金してください。\\n"
            "メッセージ欄に注文ID `{order_id}` を記入し、送金後に「支払い完了を報告」ボタンを押してください。",
        ).replace("\\n", "\n"),
        paypay_api_key=os.getenv("PAYPAY_API_KEY", ""),
        paypay_api_secret=os.getenv("PAYPAY_API_SECRET", ""),
        paypay_merchant_id=os.getenv("PAYPAY_MERCHANT_ID", ""),
        database_path=os.getenv("DATABASE_PATH", "./bot.db"),
        image_map_path=os.getenv("IMAGE_MAP_PATH", "./data/sku_images.json"),
    )
