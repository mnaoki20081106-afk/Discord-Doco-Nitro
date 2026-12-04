"""環境変数から設定を読み込む。"""
from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()

DECOS_BASE_URL = "https://decos.gift"


def _int(name: str) -> int | None:
    v = os.getenv(name, "").strip()
    return int(v) if v else None


def _required(name: str) -> str:
    v = os.getenv(name, "").strip()
    if not v:
        raise RuntimeError(f"{name} が設定されていません (.env を確認)")
    return v


@dataclass(frozen=True)
class Config:
    discord_token: str
    panel_channel_id: int
    admin_channel_id: int | None
    decos_api_key: str
    eur_jpy_rate: float
    fee_rate: float
    payment_timeout_minutes: int
    paypay_api_key: str
    paypay_api_secret: str
    paypay_merchant_id: str
    database_path: str


def load_config() -> Config:
    return Config(
        discord_token=_required("DISCORD_TOKEN"),
        panel_channel_id=int(_required("PANEL_CHANNEL_ID")),
        admin_channel_id=_int("ADMIN_CHANNEL_ID"),
        decos_api_key=_required("DECOS_API_KEY"),
        eur_jpy_rate=float(os.getenv("EUR_JPY_RATE") or 160.0),
        fee_rate=float(os.getenv("FEE_RATE") or 0.15),
        payment_timeout_minutes=int(os.getenv("PAYMENT_TIMEOUT_MINUTES") or 30),
        paypay_api_key=os.getenv("PAYPAY_API_KEY", ""),
        paypay_api_secret=os.getenv("PAYPAY_API_SECRET", ""),
        paypay_merchant_id=os.getenv("PAYPAY_MERCHANT_ID", ""),
        database_path=os.getenv("DATABASE_PATH", "./bot.db"),
    )
