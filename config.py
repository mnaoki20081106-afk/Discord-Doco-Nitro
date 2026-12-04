"""環境変数から設定を読み込む。運用設定は管理パネル（DB）で変更する。"""
from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()

DECOS_BASE_URL = "https://decos.gift"
PAYMENT_TIMEOUT_MINUTES = 30


def _required(name: str) -> str:
    v = os.getenv(name, "").strip()
    if not v:
        raise RuntimeError(f"{name} が設定されていません (.env を確認)")
    return v


@dataclass(frozen=True)
class Config:
    discord_token: str
    decos_api_key: str
    database_path: str
    default_eur_jpy_rate: float
    default_fee_rate: float


def load_config() -> Config:
    return Config(
        discord_token=_required("DISCORD_TOKEN"),
        decos_api_key=_required("DECOS_API_KEY"),
        database_path=os.getenv("DATABASE_PATH", "./bot.db"),
        default_eur_jpy_rate=float(os.getenv("EUR_JPY_RATE") or 160.0),
        default_fee_rate=float(os.getenv("FEE_RATE") or 0.15),
    )
