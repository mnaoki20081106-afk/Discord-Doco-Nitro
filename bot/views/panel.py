"""自販機パネル（常設ボタン → 入力モーダル）。"""
from __future__ import annotations

import discord

from .confirm import start_purchase


class BuyModal(discord.ui.Modal, title="デコを購入"):
    item = discord.ui.TextInput(
        label="SKU ID または Discord Shop の URL",
        placeholder="例: 1207048049571139584 / https://discord.com/shop#itemSkuId=...",
        max_length=300,
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await start_purchase(interaction, str(self.item))


class VendingPanel(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(label="デコを購入する", style=discord.ButtonStyle.success, emoji="🛒", custom_id="vend:buy")
    async def buy(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.send_modal(BuyModal())

    @discord.ui.button(label="注文履歴", style=discord.ButtonStyle.secondary, emoji="📜", custom_id="vend:orders")
    async def orders(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        from bot.cogs.buy import orders_embed
        shop = interaction.client.shop  # type: ignore[attr-defined]
        await interaction.response.send_message(embed=await orders_embed(shop, interaction.user.id), ephemeral=True)


def panel_embed(rate: float, fee: float) -> discord.Embed:
    e = discord.Embed(
        title="🎨 デコ自動販売機",
        description=(
            "Discordショップのアバターデコ・ネームプレート等を購入できます。\n\n"
            "**購入の流れ**\n"
            "1️⃣ 「デコを購入する」を押して SKU ID か ショップURL を入力\n"
            "2️⃣ 価格と画像を確認して注文\n"
            "3️⃣ DMの案内に従ってお支払い\n"
            "4️⃣ 入金確認後、ギフトリンクがDMに届きます\n\n"
            "⚠️ ギフトはDMで届くため、サーバーからのDMを許可してください。\n"
            "💡 ショップでデコを右クリック/長押し →「リンクをコピー」でURLを取得できます。"
        ),
        color=0x5865F2,
    )
    return e
