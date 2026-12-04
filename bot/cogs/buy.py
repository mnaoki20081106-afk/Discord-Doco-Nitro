"""ユーザー向けコマンド: /buy /orders"""
from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from bot.shop import COLOR_MAIN, Shop, fmt_time
from bot.views.confirm import start_purchase
from db import models as m


async def orders_embed(shop: Shop, user_id: int) -> discord.Embed:
    rows = await shop.repo.list_recent(10, user_id=user_id)
    e = discord.Embed(title="📜 あなたの注文履歴（最新10件）", color=COLOR_MAIN)
    if not rows:
        e.description = "注文はまだありません。"
        return e
    for o in rows:
        val = f"{o['price_jpy']:,}円 / {m.STATUS_LABEL.get(o['status'], o['status'])} / {fmt_time(o['created_at'])}"
        if o["status"] == m.DELIVERED and o.get("gift_link"):
            val += f"\n🎁 {o['gift_link']}"
        e.add_field(name=f"`{o['id']}` {o['item_name'] or o['sku']}"[:256], value=val[:1024], inline=False)
    e.set_footer(text="この表示はあなたにだけ見えています")
    return e


class BuyCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="buy", description="SKU ID または Discord Shop URL を指定してデコを購入")
    @app_commands.describe(input="SKU ID（例: 1207048049571139584）または Discord Shop の URL")
    async def buy(self, interaction: discord.Interaction, input: str) -> None:
        await start_purchase(interaction, input)

    @app_commands.command(name="orders", description="自分の注文履歴を確認（受け取ったギフトリンクも再表示）")
    async def orders(self, interaction: discord.Interaction) -> None:
        shop: Shop = self.bot.shop  # type: ignore[attr-defined]
        await interaction.response.send_message(embed=await orders_embed(shop, interaction.user.id), ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(BuyCog(bot))
