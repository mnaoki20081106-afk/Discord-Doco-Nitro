"""エントリーポイント: python -m bot.main"""
from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands, tasks

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot import emojis  # noqa: E402
from bot.shop import Shop  # noqa: E402
from bot.views.admin_panel import AdminPanel, is_admin, place_admin_panel, refresh_admin_panel  # noqa: E402
from bot.views.purchase import MethodButton, PurchasePanel  # noqa: E402
from config import Config, load_config  # noqa: E402
from db.orders import OrderRepo  # noqa: E402
from services.decos import DecosClient  # noqa: E402
from services.ltc import LtcClient  # noqa: E402
from services.paypay import PayPayService  # noqa: E402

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


admin_group = app_commands.Group(
    name="admin", description="自販機の管理", guild_only=True,
    default_permissions=discord.Permissions(administrator=True),
)


@admin_group.command(name="panel", description="このチャンネルに管理用総括パネルを設置")
async def admin_panel_cmd(interaction: discord.Interaction) -> None:
    if not is_admin(interaction):
        await interaction.response.send_message("管理者のみ使用できます。", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    await place_admin_panel(interaction.client.shop, interaction.channel)  # type: ignore[attr-defined,arg-type]
    await interaction.followup.send("管理パネルを設置しました。通知もこのチャンネルに届きます。", ephemeral=True)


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
        self.shop = Shop(self, cfg, repo, DecosClient(cfg.decos_api_key), PayPayService(), LtcClient())

        await emojis.load(self)
        self.add_view(PurchasePanel())
        self.add_view(AdminPanel())
        self.add_dynamic_items(MethodButton)

        self.tree.add_command(admin_group)
        await self.tree.sync()

        self.housekeeping.start()
        self.paypay_keepalive.start()
        self.admin_refresh.start()

    async def on_ready(self) -> None:
        log.info("ログイン: %s", self.user)
        await self.shop.resume_pending()

    @tasks.loop(seconds=30)
    async def housekeeping(self) -> None:
        try:
            await self.shop.housekeeping()
        except Exception:  # noqa: BLE001
            log.exception("housekeeping 失敗")

    @tasks.loop(seconds=60)
    async def paypay_keepalive(self) -> None:
        # 1時間ごとのセッション更新（ライブラリ側で due 判定）
        try:
            await self.shop.paypay_keepalive()
        except Exception:  # noqa: BLE001
            log.exception("PayPay セッション更新失敗")

    @tasks.loop(minutes=5)
    async def admin_refresh(self) -> None:
        await refresh_admin_panel(self.shop)

    @housekeeping.before_loop
    @paypay_keepalive.before_loop
    @admin_refresh.before_loop
    async def _wait_ready(self) -> None:
        await self.wait_until_ready()

    async def close(self) -> None:
        for t in (self.housekeeping, self.paypay_keepalive, self.admin_refresh):
            t.cancel()
        if hasattr(self, "shop"):
            await self.shop.decos.close()
            await self.shop.ltc.close()
            await self.shop.paypay.close()
            await self.shop.repo.close()
        await super().close()


def main() -> None:
    cfg = load_config()
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(_RedactFilter([cfg.discord_token, cfg.decos_api_key]))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(DecoBot(cfg).start(cfg.discord_token))


if __name__ == "__main__":
    main()
