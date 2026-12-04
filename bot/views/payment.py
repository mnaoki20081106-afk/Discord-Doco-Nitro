"""DMの支払い案内に付くキャンセルボタン。"""
from __future__ import annotations

import re

import discord

from bot.shop import ShopError

from .common import OID, shop_of


class PaymentCancelButton(discord.ui.DynamicItem[discord.ui.Button], template=rf"pay:cancel:(?P<oid>{OID})"):
    def __init__(self, oid: str):
        super().__init__(discord.ui.Button(label="注文をキャンセル", style=discord.ButtonStyle.danger,
                                           custom_id=f"pay:cancel:{oid}"))
        self.oid = oid

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str]):
        return cls(match["oid"])

    async def callback(self, interaction: discord.Interaction) -> None:
        try:
            await shop_of(interaction).cancel(self.oid, interaction.user.id)
        except ShopError as e:
            await interaction.response.send_message(f"❌ {e}")
            return
        await interaction.response.edit_message(view=None)
        await interaction.followup.send("注文をキャンセルしました。")


def payment_view(oid: str) -> discord.ui.View:
    v = discord.ui.View(timeout=None)
    v.add_item(PaymentCancelButton(oid))
    return v
