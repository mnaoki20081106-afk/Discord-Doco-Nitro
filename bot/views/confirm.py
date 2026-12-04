"""価格確認（OK / キャンセル）ボタン。再起動後も有効な DynamicItem。"""
from __future__ import annotations

import re

import discord

from bot.shop import COLOR_ERR, COLOR_MAIN, Shop, ShopError

from .common import OID, shop_of


class ConfirmButton(discord.ui.DynamicItem[discord.ui.Button], template=rf"cf:(?P<act>ok|no):(?P<oid>{OID})"):
    def __init__(self, act: str, oid: str):
        if act == "ok":
            btn = discord.ui.Button(label="OK", style=discord.ButtonStyle.success, emoji="✅",
                                    custom_id=f"cf:ok:{oid}")
        else:
            btn = discord.ui.Button(label="キャンセル", style=discord.ButtonStyle.secondary,
                                    custom_id=f"cf:no:{oid}")
        super().__init__(btn)
        self.act = act
        self.oid = oid

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str]):
        return cls(match["act"], match["oid"])

    async def callback(self, interaction: discord.Interaction) -> None:
        shop = shop_of(interaction)
        await interaction.response.defer()
        try:
            if self.act == "no":
                await shop.cancel(self.oid, interaction.user.id)
                await interaction.edit_original_response(content="キャンセルしました。", embed=None, view=None)
                return
            order = await shop.confirm(self.oid, interaction.user.id)
        except ShopError as e:
            await interaction.edit_original_response(
                content=None, view=None, embed=discord.Embed(description=f"❌ {e}", color=COLOR_ERR))
            return
        e = Shop.order_embed(order, title="📩 DMに支払いページを送りました",
                             description="DMを確認してお支払いください。", color=COLOR_MAIN)
        await interaction.edit_original_response(content=None, embed=e, view=None)


def confirm_view(oid: str) -> discord.ui.View:
    v = discord.ui.View(timeout=None)
    v.add_item(ConfirmButton("ok", oid))
    v.add_item(ConfirmButton("no", oid))
    return v
