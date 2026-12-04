"""管理者コマンド: /admin ..."""
from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from bot.shop import COLOR_MAIN, Shop, ShopError, fmt_time
from bot.views.admin import is_admin
from bot.views.panel import VendingPanel, panel_embed
from db import models as m
from services.decos import GIFT_LINK_RE

STATUS_CHOICES = [app_commands.Choice(name=f"{v} ({k})", value=k) for k, v in m.STATUS_LABEL.items()]


def admin_only():
    async def pred(interaction: discord.Interaction) -> bool:
        if not is_admin(interaction):
            raise app_commands.CheckFailure("管理者のみ使用できます。")
        return True
    return app_commands.check(pred)


@app_commands.guild_only()
@admin_only()
class AdminCog(commands.GroupCog, group_name="admin", group_description="自販機の管理"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        super().__init__()

    @property
    def shop(self) -> Shop:
        return self.bot.shop  # type: ignore[attr-defined]

    async def cog_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        msg = str(error) if isinstance(error, app_commands.CheckFailure) else f"エラー: {error}"
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)

    @app_commands.command(name="panel", description="このチャンネルに自販機パネルを設置")
    async def panel(self, interaction: discord.Interaction) -> None:
        await interaction.channel.send(  # type: ignore[union-attr]
            embed=panel_embed(self.shop.cfg.eur_jpy_rate, self.shop.cfg.fee_rate), view=VendingPanel())
        await interaction.response.send_message("自販機パネルを設置しました。", ephemeral=True)

    @app_commands.command(name="approve", description="入金を承認して仕入れを実行")
    async def approve(self, interaction: discord.Interaction, order_id: str) -> None:
        await interaction.response.defer(ephemeral=True)
        try:
            await self.shop.approve_payment(order_id.upper(), interaction.user.id)
        except ShopError as e:
            await interaction.followup.send(f"❌ {e}", ephemeral=True)
            return
        await interaction.followup.send(f"✅ `{order_id.upper()}` を承認しました。仕入れを開始します。", ephemeral=True)

    @app_commands.command(name="reject", description="入金を否認して注文をキャンセル")
    async def reject(self, interaction: discord.Interaction, order_id: str,
                     reason: str = "入金が確認できませんでした") -> None:
        try:
            await self.shop.reject_payment(order_id.upper(), interaction.user.id, reason)
        except ShopError as e:
            await interaction.response.send_message(f"❌ {e}", ephemeral=True)
            return
        await interaction.response.send_message(f"`{order_id.upper()}` を否認しました。", ephemeral=True)

    @app_commands.command(name="retry", description="失敗・停止した注文の仕入れ/ポーリングを再実行")
    @app_commands.describe(force_reorder="Decos に新規発注し直す（二重発注に注意）")
    async def retry(self, interaction: discord.Interaction, order_id: str, force_reorder: bool = False) -> None:
        try:
            msg = await self.shop.retry(order_id.upper(), force_reorder)
        except ShopError as e:
            await interaction.response.send_message(f"❌ {e}", ephemeral=True)
            return
        await interaction.response.send_message(f"🔁 `{order_id.upper()}`: {msg}", ephemeral=True)

    @app_commands.command(name="deliver", description="ギフトリンクを手動で納品（DM送信）")
    async def deliver(self, interaction: discord.Interaction, order_id: str, gift_link: str) -> None:
        if not GIFT_LINK_RE.fullmatch(gift_link.strip()):
            await interaction.response.send_message("❌ ギフトリンクの形式が不正です。", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await self.shop.manual_deliver(order_id.upper(), gift_link.strip())
        except ShopError as e:
            await interaction.followup.send(f"❌ {e}", ephemeral=True)
            return
        await interaction.followup.send(f"🎁 `{order_id.upper()}` を納品しました。", ephemeral=True)

    @app_commands.command(name="refund", description="返金済みとしてマーク（返金自体は手動で実施）")
    async def refund(self, interaction: discord.Interaction, order_id: str, note: str = "") -> None:
        oid = order_id.upper()
        order = await self.shop.repo.get(oid)
        if not order:
            await interaction.response.send_message("❌ 注文が見つかりません。", ephemeral=True)
            return
        await self.shop.repo.update(oid, status=m.REFUNDED, error=note or order.get("error"))
        await self.shop.dm(order["discord_user_id"], f"💴 注文 `{oid}` の返金処理を行いました。{note}")
        await interaction.response.send_message(f"`{oid}` を返金済みにしました。", ephemeral=True)

    @app_commands.command(name="order", description="注文の詳細を表示")
    async def order(self, interaction: discord.Interaction, order_id: str) -> None:
        o = await self.shop.repo.get(order_id.upper())
        if not o:
            await interaction.response.send_message("❌ 注文が見つかりません。", ephemeral=True)
            return
        e = Shop.order_embed(o, title=f"注文 {o['id']}", color=COLOR_MAIN)
        e.add_field(name="状態", value=m.STATUS_LABEL.get(o["status"], o["status"]), inline=True)
        e.add_field(name="ユーザー", value=f"<@{o['discord_user_id']}>", inline=True)
        e.add_field(name="仕入れ値", value=f"€{o['price_eur']:.2f}", inline=True)
        e.add_field(name="入力", value=f"`{o['original_input'][:200]}`", inline=False)
        e.add_field(name="Decos注文ID", value=o.get("decos_order_id") or "-", inline=True)
        e.add_field(name="作成", value=fmt_time(o["created_at"]), inline=True)
        e.add_field(name="入金", value=fmt_time(o.get("paid_at")), inline=True)
        e.add_field(name="納品", value=fmt_time(o.get("delivered_at")), inline=True)
        if o.get("gift_link"):
            e.add_field(name="ギフトリンク", value=f"||{o['gift_link']}||", inline=False)
        if o.get("error"):
            e.add_field(name="エラー", value=o["error"][:1000], inline=False)
        await interaction.response.send_message(embed=e, ephemeral=True)

    @app_commands.command(name="orders", description="注文一覧（最新20件）")
    @app_commands.choices(status=STATUS_CHOICES)
    async def orders(self, interaction: discord.Interaction,
                     status: app_commands.Choice[str] | None = None,
                     user: discord.User | None = None) -> None:
        rows = await self.shop.repo.list_recent(20, user_id=user.id if user else None,
                                                status=status.value if status else None)
        if not rows:
            await interaction.response.send_message("該当する注文はありません。", ephemeral=True)
            return
        lines = [
            f"`{o['id']}` {m.STATUS_LABEL.get(o['status'], o['status'])} | {o['price_jpy']:,}円 "
            f"(€{o['price_eur']:.2f}) | <@{o['discord_user_id']}> | {(o['item_name'] or o['sku'])[:30]}"
            for o in rows
        ]
        await interaction.response.send_message(
            embed=discord.Embed(title="注文一覧", description="\n".join(lines)[:4000], color=COLOR_MAIN),
            ephemeral=True)

    @app_commands.command(name="balance", description="Decos残高と売上を表示")
    async def balance(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        bal = await self.shop.decos.get_balance()
        s = await self.shop.repo.sales_summary()
        e = discord.Embed(title="💰 残高・売上", color=COLOR_MAIN)
        e.add_field(name="Decos残高", value=f"€{bal:.2f}" if bal is not None else "取得失敗", inline=False)
        e.add_field(name="納品数", value=str(s["count"]), inline=True)
        e.add_field(name="売上", value=f"{s['jpy']:,}円", inline=True)
        e.add_field(name="仕入れ", value=f"€{s['eur']:.2f}", inline=True)
        gross = s["jpy"] - s["eur"] * self.shop.cfg.eur_jpy_rate
        e.add_field(name="粗利(概算)", value=f"{gross:,.0f}円", inline=True)
        e.add_field(name="レート / 手数料",
                    value=f"1€={self.shop.cfg.eur_jpy_rate}円 / {self.shop.cfg.fee_rate * 100:.0f}%", inline=True)
        await interaction.followup.send(embed=e, ephemeral=True)

    @app_commands.command(name="quote", description="SKUの仕入れ値・販売価格を確認（注文は作成しない）")
    async def quote(self, interaction: discord.Interaction, input: str) -> None:
        from services.decos import DecosError
        from utils.parser import InvalidInputError, normalize_sku
        await interaction.response.defer(ephemeral=True)
        try:
            sku = normalize_sku(input)
            q = await self.shop.decos.quote(sku)
        except (InvalidInputError, DecosError) as e:
            await interaction.followup.send(f"❌ {e}", ephemeral=True)
            return
        img = await self.shop.images.resolve(sku)
        e = discord.Embed(title=q.name, color=COLOR_MAIN,
                          description=f"SKU `{sku}`\n仕入れ €{q.price_eur:.2f} → 販売 **{self.shop.price_jpy(q.price_eur):,}円**")
        if img:
            e.set_thumbnail(url=img)
        await interaction.followup.send(embed=e, ephemeral=True)

    @app_commands.command(name="setimage", description="SKUの画像を登録（asset hash または 画像URL）")
    @app_commands.choices(kind=[app_commands.Choice(name="アバターデコ", value="decoration"),
                                app_commands.Choice(name="ネームプレート", value="nameplate")])
    async def setimage(self, interaction: discord.Interaction, sku: str, asset_or_url: str,
                       kind: app_commands.Choice[str] | None = None) -> None:
        v = asset_or_url.strip()
        value = {"url": v} if v.startswith("http") else {"type": kind.value if kind else "decoration", "asset": v}
        self.shop.images.save_mapping(sku.strip(), value)  # type: ignore[arg-type]
        url = await self.shop.images.resolve(sku.strip())
        e = discord.Embed(description=f"SKU `{sku}` の画像を登録しました。", color=COLOR_MAIN)
        if url:
            e.set_image(url=url)
        await interaction.response.send_message(embed=e, ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(AdminCog(bot))
