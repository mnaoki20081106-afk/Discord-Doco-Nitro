"""管理用総括パネル（/admin panel で設置）。

- PayPay ログイン（電話番号・パスワード → SMS OTP）/ 状態表示
- LTC 受取ウォレットの追加・削除、必要承認数
- 購入パネルの設置
- 販売 ON/OFF、価格設定（EUR→円レート・手数料率）
- 注文一覧、要対応注文（PayPay保留・受取結果不明・仕入れ失敗）の処理
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import discord

from bot import emojis
from bot.shop import (
    COLOR_MAIN, S_ADMIN_CH, S_ADMIN_MSG, S_EUR_JPY, S_FEE, S_LTC_CONF, S_PANEL_CH, S_PANEL_MSG,
    S_SALES_ENABLED, Shop, ShopError,
)
from db import models as m
from services.ltc import LtcError, fmt_ltc
from services.paypay import PayPayAuthError

from .common import error_embed, shop_of
from .purchase import PurchasePanel, purchase_panel_embed

log = logging.getLogger(__name__)


def is_admin(interaction: discord.Interaction) -> bool:
    return isinstance(interaction.user, discord.Member) and interaction.user.guild_permissions.administrator


async def _deny(interaction: discord.Interaction) -> bool:
    if is_admin(interaction):
        return False
    await interaction.response.send_message(embed=error_embed("管理者のみ操作できます。"), ephemeral=True)
    return True


def _ts(epoch: float) -> str:
    return f"<t:{int(epoch)}:R>" if epoch else "-"


# ---------------------------------------------------------------------- パネル本体
async def admin_embed(shop: Shop) -> discord.Embed:
    sales = await shop.sales_enabled()
    rate, fee = await shop.pricing()
    st = shop.paypay.status()
    wallets = await shop.repo.wallets()
    need = await shop.ltc_confirmations()
    panel_ch = await shop.repo.get_setting(S_PANEL_CH)
    attention = await shop.repo.list_by_status(*m.NEEDS_ATTENTION)
    summary = await shop.repo.sales_summary()

    e = discord.Embed(title="🛠️ 自販機 管理パネル", color=COLOR_MAIN,
                      timestamp=datetime.now(timezone.utc))
    e.add_field(name="販売", value="🟢 販売中" if sales else "🔴 停止中", inline=True)
    e.add_field(name="購入パネル", value=f"<#{panel_ch}>" if panel_ch else "未設置", inline=True)
    e.add_field(name="価格設定", value=f"1€ = {rate:g}円 / 手数料 {fee * 100:g}%", inline=True)

    if st.get("payment_ready"):
        pp = f"🟢 受取可能（有効期限 {_ts(st.get('expires_at', 0))}）"
    elif st.get("registered"):
        pp = f"🟡 要再ログイン（{st.get('last_error') or '期限切れ'}）"
    else:
        pp = "🔴 未ログイン"
    e.add_field(name="PayPay", value=f"{emojis.paypay()} {pp}", inline=False)

    wl = "\n".join(f"{emojis.ltc()} `{w['address']}` {w['label'] or ''}" for w in wallets) or f"{emojis.ltc()} 未登録"
    e.add_field(name=f"LTC 受取ウォレット（{need}承認で確定）", value=wl[:1024], inline=False)

    e.add_field(name="要対応注文", value=f"{len(attention)} 件", inline=True)
    e.add_field(name="納品済み", value=f"{summary['count']} 件 / {summary['jpy']:,}円", inline=True)
    e.add_field(name="仕入れ合計", value=f"€{summary['eur']:.2f}", inline=True)
    return e


async def refresh_admin_panel(shop: Shop) -> None:
    ch_id = await shop.repo.get_setting(S_ADMIN_CH)
    msg_id = await shop.repo.get_setting(S_ADMIN_MSG)
    if not ch_id or not msg_id:
        return
    try:
        ch = shop.bot.get_channel(int(ch_id)) or await shop.bot.fetch_channel(int(ch_id))
        msg = await ch.fetch_message(int(msg_id))  # type: ignore[union-attr]
        await msg.edit(embed=await admin_embed(shop), view=AdminPanel())
    except discord.HTTPException as e:
        log.warning("管理パネル更新失敗: %s", e)


async def place_admin_panel(shop: Shop, channel: discord.abc.Messageable) -> None:
    await _delete_old(shop, S_ADMIN_CH, S_ADMIN_MSG)
    msg = await channel.send(embed=await admin_embed(shop), view=AdminPanel())
    await shop.repo.set_setting(S_ADMIN_CH, str(msg.channel.id))
    await shop.repo.set_setting(S_ADMIN_MSG, str(msg.id))


async def place_purchase_panel(shop: Shop, channel: discord.abc.Messageable) -> None:
    await _delete_old(shop, S_PANEL_CH, S_PANEL_MSG)
    msg = await channel.send(embed=purchase_panel_embed(), view=PurchasePanel())
    await shop.repo.set_setting(S_PANEL_CH, str(msg.channel.id))
    await shop.repo.set_setting(S_PANEL_MSG, str(msg.id))


async def _delete_old(shop: Shop, ch_key: str, msg_key: str) -> None:
    ch_id = await shop.repo.get_setting(ch_key)
    msg_id = await shop.repo.get_setting(msg_key)
    if not ch_id or not msg_id:
        return
    try:
        ch = shop.bot.get_channel(int(ch_id)) or await shop.bot.fetch_channel(int(ch_id))
        msg = await ch.fetch_message(int(msg_id))  # type: ignore[union-attr]
        await msg.delete()
    except discord.HTTPException:
        pass


class AdminPanel(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)
        self.paypay_login.emoji = emojis.paypay()
        self.ltc_add.emoji = emojis.ltc()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return not await _deny(interaction)

    # row 0: PayPay
    @discord.ui.button(label="PayPay ログイン", style=discord.ButtonStyle.danger, custom_id="adm:pp_login", row=0)
    async def paypay_login(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.send_modal(PayPayLoginModal())

    @discord.ui.button(label="OTP 入力", style=discord.ButtonStyle.secondary, emoji="🔢",
                       custom_id="adm:pp_otp", row=0)
    async def paypay_otp(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.send_modal(OtpModal())

    # row 1: LTC
    @discord.ui.button(label="LTC ウォレット追加", style=discord.ButtonStyle.primary, custom_id="adm:ltc_add", row=1)
    async def ltc_add(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.send_modal(LtcAddModal())

    @discord.ui.button(label="LTC ウォレット削除", style=discord.ButtonStyle.secondary, emoji="🗑️",
                       custom_id="adm:ltc_del", row=1)
    async def ltc_del(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        wallets = await shop_of(interaction).repo.wallets()
        if not wallets:
            await interaction.response.send_message("登録済みのウォレットはありません。", ephemeral=True)
            return
        v = discord.ui.View(timeout=180)
        v.add_item(LtcRemoveSelect(wallets))
        await interaction.response.send_message("削除するウォレットを選んでください。", view=v, ephemeral=True)

    @discord.ui.button(label="LTC 承認数", style=discord.ButtonStyle.secondary, emoji="⛓️",
                       custom_id="adm:ltc_conf", row=1)
    async def ltc_conf(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.send_modal(ConfirmationsModal(await shop_of(interaction).ltc_confirmations()))

    # row 2: 購入パネル設置
    @discord.ui.select(cls=discord.ui.ChannelSelect, placeholder="📌 購入パネルを設置するチャンネルを選択",
                       channel_types=[discord.ChannelType.text], custom_id="adm:place", row=2)
    async def place(self, interaction: discord.Interaction, select: discord.ui.ChannelSelect) -> None:
        shop = shop_of(interaction)
        await interaction.response.defer(ephemeral=True)
        channel = select.values[0].resolve() or await select.values[0].fetch()
        try:
            await place_purchase_panel(shop, channel)  # type: ignore[arg-type]
        except discord.HTTPException as e:
            await interaction.followup.send(embed=error_embed(f"設置できませんでした（Botの権限を確認）: {e}"), ephemeral=True)
            return
        await interaction.followup.send(f"{channel.mention} に購入パネルを設置しました。", ephemeral=True)
        await refresh_admin_panel(shop)

    # row 3: 運用
    @discord.ui.button(label="販売 ON/OFF", style=discord.ButtonStyle.success, emoji="⏯️",
                       custom_id="adm:sales", row=3)
    async def sales(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        shop = shop_of(interaction)
        now = await shop.sales_enabled()
        await shop.repo.set_setting(S_SALES_ENABLED, "0" if now else "1")
        await interaction.response.send_message("販売を停止しました。" if now else "販売を再開しました。", ephemeral=True)
        await refresh_admin_panel(shop)

    @discord.ui.button(label="価格設定", style=discord.ButtonStyle.secondary, emoji="💹",
                       custom_id="adm:pricing", row=3)
    async def pricing(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        rate, fee = await shop_of(interaction).pricing()
        await interaction.response.send_modal(PricingModal(rate, fee))

    @discord.ui.button(label="注文一覧", style=discord.ButtonStyle.secondary, emoji="📜",
                       custom_id="adm:orders", row=3)
    async def orders(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        rows = await shop_of(interaction).repo.list_recent(20)
        if not rows:
            await interaction.response.send_message("注文はまだありません。", ephemeral=True)
            return
        lines = [
            f"`{o['id'][:8]}` {m.STATUS_LABEL.get(o['status'], o['status'])} | {o['price_jpy']:,}円 "
            f"{(o['payment_method'] or '-').upper()} | <@{o['discord_user_id']}> | {(o['item_name'] or o['sku'])[:24]}"
            for o in rows
        ]
        await interaction.response.send_message(
            embed=discord.Embed(title="📜 注文一覧（最新20件）", description="\n".join(lines)[:4000], color=COLOR_MAIN),
            ephemeral=True)

    @discord.ui.button(label="要対応注文", style=discord.ButtonStyle.danger, emoji="⚠️",
                       custom_id="adm:attention", row=3)
    async def attention(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        rows = await shop_of(interaction).repo.list_by_status(*m.NEEDS_ATTENTION)
        if not rows:
            await interaction.response.send_message("要対応の注文はありません。", ephemeral=True)
            return
        v = discord.ui.View(timeout=300)
        v.add_item(AttentionSelect(rows[:25]))
        await interaction.response.send_message("対応する注文を選んでください。", view=v, ephemeral=True)

    @discord.ui.button(label="更新", style=discord.ButtonStyle.secondary, emoji="🔄", custom_id="adm:refresh", row=3)
    async def refresh(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.edit_message(embed=await admin_embed(shop_of(interaction)), view=AdminPanel())


# ---------------------------------------------------------------------- PayPay
class PayPayLoginModal(discord.ui.Modal, title="PayPay ログイン"):
    phone = discord.ui.TextInput(label="電話番号", placeholder="09012345678", max_length=20)
    password = discord.ui.TextInput(label="パスワード", max_length=128)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        shop = shop_of(interaction)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            res = await shop.paypay.start_login(str(self.phone), str(self.password))
        except (PayPayAuthError, ValueError) as e:
            hint = getattr(e, "reason_hint", None) or getattr(e, "reason", None) or str(e)
            await interaction.followup.send(embed=error_embed(f"ログイン失敗: {hint}"), ephemeral=True)
            return
        if res["status"] == "otp_required":
            v = discord.ui.View(timeout=600)
            b = discord.ui.Button(label="OTP を入力", style=discord.ButtonStyle.primary, emoji="🔢")

            async def open_otp(i: discord.Interaction) -> None:
                await i.response.send_modal(OtpModal())
            b.callback = open_otp
            v.add_item(b)
            await interaction.followup.send(
                f"SMS に届いた認証コードを入力してください（コード先頭: `{res['otp_prefix']}`）。", view=v, ephemeral=True)
            return
        await _login_done(interaction, res)


class OtpModal(discord.ui.Modal, title="PayPay 認証コード"):
    code = discord.ui.TextInput(label="SMS の4桁コード", min_length=4, max_length=4)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        shop = shop_of(interaction)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            res = await shop.paypay.submit_otp(str(self.code).strip())
        except PayPayAuthError as e:
            msg = "先に「PayPay ログイン」を行ってください。" if e.reason == "no_pending_otp" else \
                f"認証失敗: {e.reason_hint or e.reason}（もう一度ログインからやり直してください）"
            await interaction.followup.send(embed=error_embed(msg), ephemeral=True)
            return
        await _login_done(interaction, res)


async def _login_done(interaction: discord.Interaction, res: dict) -> None:
    msg = "✅ PayPay にログインしました。" if res.get("payment_ready") else \
        "⚠️ ログインは成功しましたが、送金リンク受取用のセッションが取得できませんでした。"
    await interaction.followup.send(msg, ephemeral=True)
    await refresh_admin_panel(shop_of(interaction))


# ---------------------------------------------------------------------- LTC
class LtcAddModal(discord.ui.Modal, title="LTC 受取ウォレット追加"):
    address = discord.ui.TextInput(label="LTC アドレス", min_length=26, max_length=100)
    label = discord.ui.TextInput(label="メモ（任意）", required=False, max_length=50)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        shop = shop_of(interaction)
        await interaction.response.defer(ephemeral=True, thinking=True)
        addr = str(self.address).strip()
        try:
            valid = await shop.ltc.is_valid_address(addr)
        except LtcError as e:
            await interaction.followup.send(embed=error_embed(f"アドレスを確認できませんでした: {e}"), ephemeral=True)
            return
        if not valid:
            await interaction.followup.send(embed=error_embed("有効な LTC アドレスではありません。"), ephemeral=True)
            return
        if not await shop.repo.add_wallet(addr, str(self.label).strip()):
            await interaction.followup.send(embed=error_embed("登録済みのアドレスです。"), ephemeral=True)
            return
        await interaction.followup.send(f"✅ `{addr}` を追加しました。", ephemeral=True)
        await refresh_admin_panel(shop)


class LtcRemoveSelect(discord.ui.Select):
    def __init__(self, wallets: list[dict]):
        super().__init__(placeholder="削除するウォレット", options=[
            discord.SelectOption(label=w["address"][:100], description=(w["label"] or None), value=w["address"])
            for w in wallets[:25]
        ])

    async def callback(self, interaction: discord.Interaction) -> None:
        shop = shop_of(interaction)
        addr = self.values[0]
        await shop.repo.remove_wallet(addr)
        await interaction.response.edit_message(content=f"🗑️ `{addr}` を削除しました。", view=None)
        await refresh_admin_panel(shop)


class ConfirmationsModal(discord.ui.Modal, title="LTC 必要承認数"):
    count = discord.ui.TextInput(label="何承認で入金確定するか（1〜6）", max_length=1)

    def __init__(self, current: int):
        super().__init__()
        self.count.default = str(current)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        v = str(self.count).strip()
        if not v.isdigit() or not 1 <= int(v) <= 6:
            await interaction.response.send_message(embed=error_embed("1〜6 で入力してください。"), ephemeral=True)
            return
        shop = shop_of(interaction)
        await shop.repo.set_setting(S_LTC_CONF, v)
        await interaction.response.send_message(f"LTC は {v} 承認で入金確定にしました。", ephemeral=True)
        await refresh_admin_panel(shop)


# ---------------------------------------------------------------------- 価格
class PricingModal(discord.ui.Modal, title="価格設定"):
    rate = discord.ui.TextInput(label="1€ あたりの円", max_length=10)
    fee = discord.ui.TextInput(label="手数料率（%）", max_length=6)

    def __init__(self, rate: float, fee: float):
        super().__init__()
        self.rate.default = f"{rate:g}"
        self.fee.default = f"{fee * 100:g}"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            rate = float(str(self.rate))
            fee = float(str(self.fee)) / 100
            if rate <= 0 or fee < 0:
                raise ValueError
        except ValueError:
            await interaction.response.send_message(embed=error_embed("数値を正しく入力してください。"), ephemeral=True)
            return
        shop = shop_of(interaction)
        await shop.repo.set_setting(S_EUR_JPY, str(rate))
        await shop.repo.set_setting(S_FEE, str(fee))
        await interaction.response.send_message(f"価格設定を更新しました: 1€={rate:g}円 / 手数料 {fee * 100:g}%",
                                                ephemeral=True)
        await refresh_admin_panel(shop)


# ---------------------------------------------------------------------- 要対応注文
class AttentionSelect(discord.ui.Select):
    def __init__(self, rows: list[dict]):
        super().__init__(placeholder="注文を選択", options=[
            discord.SelectOption(
                label=f"{m.STATUS_LABEL[o['status']]} {o['price_jpy']:,}円 {(o['item_name'] or o['sku'])[:40]}"[:100],
                description=f"{o['id'][:8]} / {(o['payment_method'] or '-').upper()} / {o['note'] or ''}"[:100],
                value=o["id"])
            for o in rows
        ])

    async def callback(self, interaction: discord.Interaction) -> None:
        shop = shop_of(interaction)
        o = await shop.repo.get(self.values[0])
        if not o:
            await interaction.response.edit_message(content="注文が見つかりません。", view=None)
            return
        e = Shop.order_embed(o, title=f"注文 {o['id'][:8]}（{m.STATUS_LABEL.get(o['status'])}）")
        e.add_field(name="購入者", value=f"<@{o['discord_user_id']}>", inline=True)
        e.add_field(name="支払い", value=(o["payment_method"] or "-").upper(), inline=True)
        if o.get("ltc_txid"):
            e.add_field(name="LTC", value=f"{fmt_ltc(o['ltc_amount_sats'])} / `{o['ltc_txid']}`", inline=False)
        if o.get("decos_order_id"):
            e.add_field(name="Decos注文ID", value=f"`{o['decos_order_id']}`", inline=False)
        if o.get("note"):
            e.add_field(name="メモ", value=o["note"][:1000], inline=False)
        await interaction.response.edit_message(content=None, embed=e, view=AttentionActions(o))


class AttentionActions(discord.ui.View):
    def __init__(self, order: dict):
        super().__init__(timeout=300)
        self.oid = order["id"]
        if order["status"] not in (m.PAYMENT_HOLD, m.PAYMENT_REVIEW):
            self.remove_item(self.confirm_paid)

    @discord.ui.button(label="入金を確認した → 仕入れて納品", style=discord.ButtonStyle.success)
    async def confirm_paid(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self._run(interaction, "paid")

    @discord.ui.button(label="取引終了", style=discord.ButtonStyle.secondary)
    async def close(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self._run(interaction, "close")

    async def _run(self, interaction: discord.Interaction, action: str) -> None:
        shop = shop_of(interaction)
        try:
            if action == "paid":
                await shop.admin_confirm_paid(self.oid)
                msg = "仕入れを開始しました。完了すると購入者のDMにギフトが届きます。"
            else:
                await shop.admin_close(self.oid)
                msg = "取引を終了しました。"
        except ShopError as e:
            await interaction.response.edit_message(content=f"❌ {e}", embed=None, view=None)
            return
        await interaction.response.edit_message(content=f"✅ {msg}", embed=None, view=None)
        await refresh_admin_panel(shop)
