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
from bot.views.admin import AdminReviewButton  # noqa: E402
from bot.views.confirm import ConfirmButton  # noqa: E402
from bot.views.panel import VendingPanel  # noqa: E402
from bot.views.payment import PaymentButton  # noqa: E402
from config import Config, load_config  # noqa: E402
from db.orders import OrderRepo  # noqa: E402
from services.decos import DecosClient  # noqa: E402
from services.image_resolver import ImageResolver  # noqa: E402
from services.payment import build_provider  # noqa: E402

log = logging.getLogger("bot")


class _RedactFilter(logging.Filter):
    """ログにギフトリンクやAPIキーが出ないようにマスクする。"""

    def __init__(self, secrets: list[str]):
        super().__init__()
        self.secrets = [s for s in secrets if s]

    def filter(self, record: logging.LogRecord) -> bool:
        from services.decos import GIFT_LINK_RE
        msg = record.getMessage()
        new = GIFT_LINK_RE.sub("https://discord.gift/***", msg)
        for s in self.secrets:
            new = new.replace(s, "***")
        if new != msg:
            record.msg, record.args = new, None
        return True


class DecoBot(commands.Bot):
    shop: Shop

    def __init__(self, cfg: Config):
        intents = discord.Intents.default()
        super().__init__(command_prefix=commands.when_mentioned, intents=intents)
        self.cfg = cfg

    async def setup_hook(self) -> None:
        cfg = self.cfg
        repo = OrderRepo(cfg.database_path)
        await repo.connect()
        decos = DecosClient(cfg.decos_api_key, cfg.decos_base_url, cfg.decos_order_status_path, cfg.decos_balance_path)
        images = ImageResolver(cfg.image_map_path)
        payment = build_provider(cfg)
        self.shop = Shop(self, cfg, repo, decos, images, payment)

        self.add_view(VendingPanel())
        self.add_dynamic_items(ConfirmButton, PaymentButton, AdminReviewButton)

        await self.load_extension("bot.cogs.buy")
        await self.load_extension("bot.cogs.admin")

        if cfg.guild_id:
            guild = discord.Object(id=cfg.guild_id)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()

        self.housekeeping.start()
        self.balance_watch.start()

    async def on_ready(self) -> None:
        log.info("ログイン: %s (%s) / 支払い: %s", self.user, getattr(self.user, "id", "?"), self.shop.payment.name)
        await self.shop.resume_pending()

    @tasks.loop(seconds=60)
    async def housekeeping(self) -> None:
        try:
            await self.shop.housekeeping()
        except Exception:  # noqa: BLE001
            log.exception("housekeeping 失敗")

    @tasks.loop(minutes=30)
    async def balance_watch(self) -> None:
        try:
            await self.shop.balance_watch()
        except Exception:  # noqa: BLE001
            log.exception("残高監視失敗")

    @housekeeping.before_loop
    @balance_watch.before_loop
    async def _wait_ready(self) -> None:
        await self.wait_until_ready()

    async def close(self) -> None:
        self.housekeeping.cancel()
        self.balance_watch.cancel()
        if hasattr(self, "shop"):
            await self.shop.decos.close()
            await self.shop.images.close()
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

    bot = DecoBot(cfg)
    asyncio.run(bot.start(cfg.discord_token))


if __name__ == "__main__":
    main()
