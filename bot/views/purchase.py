"""購入パネル。

デコを購入する → URL入力 → 画像と価格 → [PayPay][LTC][キャンセル]
  PayPay → 送金リンク入力 → 受取 → 仕入れ → DM
  LTC    → 送金先と金額を表示 → 着金確認 → 仕入れ → DM
"""
from __future__ import annotations

import re

import discord

from bot import emojis
from bot.shop import COLOR_MAIN, COLOR_OK, Shop, ShopError
from db import models as m

from .common import OID, error_embed, shop_of


# ---------------------------------------------------------------------- 常設パネル
class PurchasePanel(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(label="デコを購入する", style=discord.ButtonStyle.success, emoji="🛒",
                       custom_id="panel:buy")
    async def buy(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if not await shop_of(interaction).sales_enabled():
            await interaction.response.send_message(embed=error_embed("現在販売を停止しています。"), ephemeral=True)
            return
        await interaction.response.send_modal(UrlModal())


def purchase_panel_embed() -> discord.Embed:
    return discord.Embed(
        title="🎨 デコ自動販売機",
        description=(
            "「デコを購入する」を押して、デコの URL（または SKU ID）を入力してください。\n\n"
            "1️⃣ 画像と価格を確認\n"
            "2️⃣ PayPay（送金リンク）または LTC でお支払い\n"
            "3️⃣ 入金確認後、ギフトリンクが自動でDMに届きます\n\n"
            "⚠️ ギフトはDMで届くため、サーバーからのDMを許可してください。"
        ),
        color=COLOR_MAIN,
    )


class UrlModal(discord.ui.Modal, title="デコを購入"):
    url = discord.ui.TextInput(
        label="デコの URL または SKU ID",
        placeholder="https://discord.com/shop#itemSkuId=1207048049571139584",
        max_length=300,
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        shop = shop_of(interaction)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            order = await shop.create_quote(interaction.user.id, str(self.url))
        except ShopError as e:
            await interaction.followup.send(embed=error_embed(str(e)), ephemeral=True)
            return
        methods = await shop.available_methods()
        if not methods:
            await shop.repo.transition(order["id"], m.PENDING_CONFIRM, m.CANCELLED)
            await interaction.followup.send(embed=error_embed("現在お支払い方法を受け付けていません。"), ephemeral=True)
            return
        e = Shop.order_embed(order, title="🛒 ご注文内容の確認", image=True,
                             description=f"値段 **{order['price_jpy']:,}円**、このデコでよろしいですか？\n"
                                         "お支払い方法を選んでください。")
        await interaction.followup.send(embed=e, view=method_view(order["id"], methods), ephemeral=True)


# ---------------------------------------------------------------------- 支払い方法
class MethodButton(discord.ui.DynamicItem[discord.ui.Button], template=rf"pm:(?P<act>paypay|ltc|no):(?P<oid>{OID})"):
    def __init__(self, act: str, oid: str):
        if act == "paypay":
            btn = discord.ui.Button(label="PayPay で支払う", style=discord.ButtonStyle.danger,
                                    emoji=emojis.paypay(), custom_id=f"pm:paypay:{oid}")
        elif act == "ltc":
            btn = discord.ui.Button(label="LTC で支払う", style=discord.ButtonStyle.primary,
                                    emoji=emojis.ltc(), custom_id=f"pm:ltc:{oid}")
        else:
            btn = discord.ui.Button(label="キャンセル", style=discord.ButtonStyle.secondary,
                                    custom_id=f"pm:no:{oid}")
        super().__init__(btn)
        self.act = act
        self.oid = oid

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str]):
        return cls(match["act"], match["oid"])

    async def callback(self, interaction: discord.Interaction) -> None:
        shop = shop_of(interaction)
        if self.act == "paypay":
            order = await shop.repo.get(self.oid)
            if not order:
                await interaction.response.send_message(embed=error_embed("注文が見つかりません。"), ephemeral=True)
                return
            await interaction.response.send_modal(PayPayLinkModal(self.oid, order["price_jpy"]))
            return

        await interaction.response.defer()
        try:
            if self.act == "no":
                await shop.cancel(self.oid, interaction.user.id)
                await interaction.edit_original_response(content="キャンセルしました。", embed=None, view=None)
                return
            order = await shop.pay_with_ltc(self.oid, interaction.user.id)
        except ShopError as e:
            await interaction.followup.send(embed=error_embed(str(e)), ephemeral=True)
            return
        v = discord.ui.View(timeout=None)
        v.add_item(MethodButton("no", self.oid))
        await interaction.edit_original_response(
            embed=Shop.ltc_embed(order, await shop.ltc_confirmations()), view=v)


def method_view(oid: str, methods: list[str]) -> discord.ui.View:
    v = discord.ui.View(timeout=None)
    if m.METHOD_PAYPAY in methods:
        v.add_item(MethodButton("paypay", oid))
    if m.METHOD_LTC in methods:
        v.add_item(MethodButton("ltc", oid))
    v.add_item(MethodButton("no", oid))
    return v


class PayPayLinkModal(discord.ui.Modal, title="PayPay 送金リンク"):
    link = discord.ui.TextInput(label="送金リンク", placeholder="https://pay.paypay.ne.jp/xxxxxxxxxxxx",
                                max_length=500)

    def __init__(self, oid: str, amount: int):
        super().__init__()
        self.oid = oid
        self.link.label = f"送金リンク（{amount:,}円ちょうど）"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        shop = shop_of(interaction)
        await interaction.response.defer()
        try:
            result = await shop.pay_with_paypay(self.oid, interaction.user.id, str(self.link))
        except ShopError as e:
            # 支払い前のエラー（リンク不正・金額不一致など）は同じ画面から再入力できる
            await interaction.followup.send(embed=error_embed(str(e)), ephemeral=True)
            return
        order = await shop.repo.get(self.oid)
        assert order
        ok = order["status"] in (m.PAID, m.ORDERING, m.DELIVERED)
        await interaction.edit_original_response(
            embed=Shop.order_embed(order, title="お支払い" + ("完了" if ok else "の確認中"), description=result,
                                   color=COLOR_OK if ok else 0xFEE75C),
            view=None)
