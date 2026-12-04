"""DMの支払い案内に付くボタン（支払い完了を報告 / キャンセル）。"""
from __future__ import annotations

import re

import discord

from bot.shop import COLOR_ERR, ShopError

from .common import OID, shop_of


class PaymentButton(discord.ui.DynamicItem[discord.ui.Button], template=rf"pay:(?P<act>report|cancel):(?P<oid>{OID})"):
    def __init__(self, act: str, oid: str):
        if act == "report":
            btn = discord.ui.Button(label="支払い完了を報告", style=discord.ButtonStyle.primary,
                                    emoji="💴", custom_id=f"pay:report:{oid}")
        else:
            btn = discord.ui.Button(label="注文をキャンセル", style=discord.ButtonStyle.danger,
                                    custom_id=f"pay:cancel:{oid}")
        super().__init__(btn)
        self.act = act
        self.oid = oid

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str]):
        return cls(match["act"], match["oid"])

    async def callback(self, interaction: discord.Interaction) -> None:
        shop = shop_of(interaction)
        try:
            if self.act == "report":
                await shop.report_payment(self.oid, interaction.user.id)
                msg = "📨 支払い報告を受け付けました。入金確認後、自動でギフトをお届けします。"
            else:
                await shop.cancel(self.oid, interaction.user.id)
                msg = "注文をキャンセルしました。"
        except ShopError as e:
            await interaction.response.send_message(embed=discord.Embed(description=f"❌ {e}", color=COLOR_ERR))
            return
        # ボタンを消して二重押下を防ぐ
        await interaction.response.edit_message(view=None)
        await interaction.followup.send(msg)


def payment_view(oid: str, requires_user_report: bool) -> discord.ui.View:
    v = discord.ui.View(timeout=None)
    if requires_user_report:
        v.add_item(PaymentButton("report", oid))
    v.add_item(PaymentButton("cancel", oid))
    return v
