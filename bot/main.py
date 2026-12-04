"""エントリーポイント: python -m bot.main"""
from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

import discord
from discord.ext import commands, tasks

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot.shop import Shop  # noqa: E402
from bot.views.confirm import ConfirmButton  # noqa: E402
from bot.views.panel import PurchasePanel, ensure_panel  # noqa: E402
from bot.views.payment import PaymentCancelButton  # noqa: E402
from config import Config, load_config  # noqa: E402
from db.orders import OrderRepo  # noqa: E402
from services.decos import DecosClient  # noqa: E402
from services.payment import PayPayProvider  # noqa: E402

log = logging.getLogger("bot")


class _RedactFilter(logging.Filter):
    """ログに秘密情報が出ないようマスクする。"""

    def __init__(self, secrets: list[str]):
        super().__init__()
        self.secrets = [s for s in secrets if s]

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        new = msg
        for s in self.secrets:
            new = new.replace(s, "***")
        if new != msg:
            record.msg, record.args = new, None
        return True


class DecoBot(commands.Bot):
    shop: Shop

    def __init__(self, cfg: Config):
        super().__init__(command_prefix=commands.when_mentioned, intents=discord.Intents.default(),
                         help_command=None)
        self.cfg = cfg

    async def setup_hook(self) -> None:
        cfg = self.cfg
        repo = OrderRepo(cfg.database_path)
        await repo.connect()
        payment = PayPayProvider(cfg.paypay_api_key, cfg.paypay_api_secret, cfg.paypay_merchant_id,
                                 cfg.payment_timeout_minutes)
        self.shop = Shop(self, cfg, repo, DecosClient(cfg.decos_api_key), payment)

        self.add_view(PurchasePanel())
        self.add_dynamic_items(ConfirmButton, PaymentCancelButton)
        # コマンドは使わない（登録済みのものがあれば消す）
        await self.tree.sync()
        self.housekeeping.start()

    async def on_ready(self) -> None:
        log.info("ログイン: %s", self.user)
        await ensure_panel(self.shop)
        await self.shop.resume_pending()

    @tasks.loop(seconds=30)
    async def housekeeping(self) -> None:
        try:
            await self.shop.housekeeping()
        except Exception:  # noqa: BLE001
            log.exception("housekeeping 失敗")

    @housekeeping.before_loop
    async def _wait_ready(self) -> None:
        await self.wait_until_ready()

    async def close(self) -> None:
        self.housekeeping.cancel()
        if hasattr(self, "shop"):
            await self.shop.decos.close()
            await self.shop.payment.close()
            await self.shop.repo.close()
        await super().close()


def main() -> None:
    cfg = load_config()
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(_RedactFilter([cfg.discord_token, cfg.decos_api_key, cfg.paypay_api_secret]))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(DecoBot(cfg).start(cfg.discord_token))


if __name__ == "__main__":
    main()
