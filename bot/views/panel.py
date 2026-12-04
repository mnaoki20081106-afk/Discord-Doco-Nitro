"""購入パネル（常設ボタン → 入力モーダル → 価格確認）。"""
from __future__ import annotations

import discord

from bot.shop import COLOR_ERR, COLOR_MAIN, Shop, ShopError

from .common import shop_of
from .confirm import confirm_view


class BuyModal(discord.ui.Modal, title="デコを購入"):
    item = discord.ui.TextInput(
        label="SKU ID または Discord Shop の URL",
        placeholder="例: 1207048049571139584 / https://discord.com/shop#itemSkuId=...",
        max_length=300,
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            order, image_url = await shop_of(interaction).create_quote(interaction.user.id, str(self.item))
        except ShopError as e:
            await interaction.followup.send(embed=discord.Embed(description=f"❌ {e}", color=COLOR_ERR),
                                            ephemeral=True)
            return
        e = Shop.order_embed(order, title="🛒 ご注文内容の確認",
                             description=f"値段 **{order['price_jpy']:,}円**、このデコでよろしいですか？")
        if image_url:
            e.set_image(url=image_url)
        await interaction.followup.send(embed=e, view=confirm_view(order["id"]), ephemeral=True)


class PurchasePanel(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(label="デコを購入する", style=discord.ButtonStyle.success, emoji="🛒",
                       custom_id="panel:buy")
    async def buy(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.send_modal(BuyModal())


def panel_embed() -> discord.Embed:
    return discord.Embed(
        title="🎨 デコ自動販売機",
        description=(
            "「デコを購入する」を押して SKU ID または Discord Shop の URL を入力してください。\n\n"
            "1️⃣ 価格を確認して OK\n"
            "2️⃣ DMに届く支払いページでお支払い\n"
            "3️⃣ お支払い確認後、ギフトリンクが自動でDMに届きます\n\n"
            "⚠️ ギフトはDMで届くため、サーバーからのDMを許可してください。"
        ),
        color=COLOR_MAIN,
    )


async def ensure_panel(shop: Shop) -> None:
    """PANEL_CHANNEL_ID に購入パネルを設置する。既に設置済みなら更新する。"""
    channel = shop.bot.get_channel(shop.cfg.panel_channel_id) or await shop.bot.fetch_channel(
        shop.cfg.panel_channel_id)
    msg_id = await shop.repo.get_setting("panel_message_id")
    if msg_id:
        try:
            msg = await channel.fetch_message(int(msg_id))  # type: ignore[union-attr]
            await msg.edit(embed=panel_embed(), view=PurchasePanel())
            return
        except discord.NotFound:
            pass
    msg = await channel.send(embed=panel_embed(), view=PurchasePanel())  # type: ignore[union-attr]
    await shop.repo.set_setting("panel_message_id", str(msg.id))
