"""注文フローの中核ロジック（設計書 6章）。"""
from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any

import discord

from config import Config
from db import models as m
from db.orders import OrderRepo, now_iso
from services.currency import eur_to_jpy
from services.decos import DecosClient, DecosError
from services.payment import PaymentProvider, PaymentUnavailable
from utils.parser import InvalidInputError, normalize_sku

if TYPE_CHECKING:
    from bot.main import DecoBot

log = logging.getLogger(__name__)

CONFIRM_TIMEOUT_MINUTES = 15
COLOR_MAIN = 0x5865F2
COLOR_OK = 0x57F287
COLOR_WARN = 0xFEE75C
COLOR_ERR = 0xED4245


class ShopError(Exception):
    """ユーザーにそのまま見せるエラー。"""


class Shop:
    def __init__(self, bot: "DecoBot", cfg: Config, repo: OrderRepo, decos: DecosClient,
                 payment: PaymentProvider):
        self.bot = bot
        self.cfg = cfg
        self.repo = repo
        self.decos = decos
        self.payment = payment
        self._tasks: set[asyncio.Task] = set()
        self._fulfilling: set[str] = set()

    def spawn(self, coro: Any) -> None:
        t = asyncio.create_task(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    # ------------------------------------------------------------------ 表示・通知
    @staticmethod
    def order_embed(order: dict[str, Any], *, title: str, description: str | None = None,
                    color: int = COLOR_MAIN) -> discord.Embed:
        e = discord.Embed(title=title, description=description, color=color)
        e.add_field(name="商品", value=order.get("item_name") or "-", inline=False)
        e.add_field(name="価格", value=f"**{order['price_jpy']:,}円**", inline=True)
        e.add_field(name="SKU", value=f"`{order['sku']}`", inline=True)
        return e

    async def notify_admin(self, content: str) -> None:
        if not self.cfg.admin_channel_id:
            log.warning("ADMIN_CHANNEL_ID 未設定: %s", content)
            return
        try:
            ch = self.bot.get_channel(self.cfg.admin_channel_id) or await self.bot.fetch_channel(
                self.cfg.admin_channel_id)
            await ch.send(content)  # type: ignore[union-attr]
        except discord.HTTPException as e:
            log.error("管理者通知失敗: %s", e)

    async def dm(self, user_id: int | str, content: str | None = None, *,
                 embed: discord.Embed | None = None, view: discord.ui.View | None = None) -> bool:
        try:
            user = self.bot.get_user(int(user_id)) or await self.bot.fetch_user(int(user_id))
            kwargs: dict[str, Any] = {"content": content, "embed": embed}
            if view is not None:
                kwargs["view"] = view
            await user.send(**kwargs)
            return True
        except discord.HTTPException as e:
            log.warning("DM送信失敗 user=%s: %s", user_id, e)
            return False

    # ------------------------------------------------------------------ Step 1-2: 入力 → 価格確認
    async def create_quote(self, user_id: int, raw_input: str) -> tuple[dict[str, Any], str | None]:
        try:
            sku = normalize_sku(raw_input)
        except InvalidInputError as e:
            raise ShopError(str(e)) from None
        try:
            quote = await self.decos.quote(sku)
        except DecosError as e:
            log.info("quote失敗 sku=%s: %s", sku, e)
            raise ShopError(f"価格を取得できませんでした。\n`{e}`") from None

        image_url = await self.decos.get_image_url(sku, quote.name)

        order = await self.repo.create(
            user_id=user_id, sku=sku, original_input=raw_input[:500], item_name=quote.name,
            price_eur=quote.price_eur,
            price_jpy=eur_to_jpy(quote.price_eur, self.cfg.eur_jpy_rate, self.cfg.fee_rate),
        )
        return order, image_url

    # ------------------------------------------------------------------ Step 3: 支払い
    async def confirm(self, order_id: str, user_id: int) -> dict[str, Any]:
        order = await self._owned(order_id, user_id)
        if order["status"] != m.PENDING_CONFIRM:
            raise ShopError("この注文はすでに処理されています。")
        try:
            req = await self.payment.create(order_id, order["price_jpy"], order["item_name"])
        except PaymentUnavailable as e:
            await self.repo.transition(order_id, m.PENDING_CONFIRM, m.CANCELLED)
            raise ShopError(str(e)) from None

        if not await self.repo.transition(
            order_id, m.PENDING_CONFIRM, m.PENDING_PAYMENT,
            paypay_merchant_payment_id=req.reference_id,
            payment_expires_at=req.expires_at.isoformat(timespec="seconds"),
        ):
            raise ShopError("この注文はすでに処理されています。")
        order = await self.repo.get(order_id)
        assert order

        from bot.views.payment import payment_view

        expires = int(req.expires_at.timestamp())
        e = self.order_embed(
            order, title="💳 お支払い",
            description=f"[▶ PayPayで支払う]({req.pay_url})\n\n支払い期限: <t:{expires}:R>\n"
                        "お支払いが確認されると、自動でギフトリンクがこのDMに届きます。",
            color=COLOR_WARN,
        )
        if not await self.dm(user_id, embed=e, view=payment_view(order_id)):
            await self.repo.transition(order_id, m.PENDING_PAYMENT, m.CANCELLED)
            raise ShopError(
                "DMを送信できませんでした。ギフトはDMで届けるため、"
                "サーバーのプライバシー設定で「ダイレクトメッセージを許可」をONにしてから再度お試しください。"
            )
        return order

    async def cancel(self, order_id: str, user_id: int) -> None:
        await self._owned(order_id, user_id)
        if not await self.repo.transition(order_id, (m.PENDING_CONFIRM, m.PENDING_PAYMENT), m.CANCELLED):
            raise ShopError("この注文はキャンセルできません。")

    # ------------------------------------------------------------------ Step 4: 入金確認 → 仕入れ → 納品
    async def on_paid(self, order_id: str) -> None:
        if await self.repo.transition(order_id, m.PENDING_PAYMENT, m.PAID, paid_at=now_iso()):
            order = await self.repo.get(order_id)
            assert order
            await self.dm(order["discord_user_id"], "✅ お支払いを確認しました。デコを準備中です…")
            self.spawn(self.fulfill(order_id))

    async def fulfill(self, order_id: str) -> None:
        if order_id in self._fulfilling:
            return
        self._fulfilling.add(order_id)
        try:
            await self._fulfill(order_id)
        finally:
            self._fulfilling.discard(order_id)

    async def _fulfill(self, order_id: str) -> None:
        order = await self.repo.get(order_id)
        if not order:
            return
        uid = order["discord_user_id"]

        if order["status"] == m.PAID:
            if not await self.repo.transition(order_id, m.PAID, m.ORDERING):
                return
            try:
                decos_order_id = await self.decos.create_order(order["sku"])
            except DecosError as e:
                await self._fail(order, f"発注失敗: {e}")
                return
            await self.repo.update(order_id, decos_order_id=decos_order_id)
        elif order["status"] == m.ORDERING and order.get("decos_order_id"):
            decos_order_id = order["decos_order_id"]  # 再起動時: 発注済みの注文を追跡再開
        else:
            return

        try:
            link = await self.decos.get_gift_link(decos_order_id)
        except DecosError as e:
            await self._fail(order, f"ギフトリンク取得失敗 (Decos order_id={decos_order_id}): {e}")
            return

        await self.repo.update(order_id, gift_link=link)
        e = self.order_embed(
            order, title="🎁 ご購入ありがとうございます！",
            description=f"**ギフトリンク:** {link}\n\n"
                        "⚠️ リンクは約47時間で失効します。お早めにお受け取りください。\n"
                        "⚠️ このリンクは他人に見せないでください。",
            color=COLOR_OK,
        )
        sent = await self.dm(uid, embed=e)
        await self.repo.transition(order_id, m.ORDERING, m.DELIVERED, delivered_at=now_iso())
        if not sent:
            await self.notify_admin(f"⚠️ 注文 `{order_id}` ギフトDM送信失敗 <@{uid}>")

    async def _fail(self, order: dict[str, Any], reason: str) -> None:
        log.error("仕入れ失敗 order=%s: %s", order["id"], reason)
        await self.repo.transition(order["id"], m.ORDERING, m.FAILED)
        await self.notify_admin(f"🚨 注文 `{order['id']}` <@{order['discord_user_id']}> {reason}")
        await self.dm(order["discord_user_id"], "❌ デコの準備に失敗しました。運営からご連絡します。")

    # ------------------------------------------------------------------ 定期処理
    async def resume_pending(self) -> None:
        for o in await self.repo.list_by_status(m.PAID, m.ORDERING):
            self.spawn(self.fulfill(o["id"]))

    async def housekeeping(self) -> None:
        for o in await self.repo.expired_pending():
            if await self.repo.transition(o["id"], m.PENDING_PAYMENT, m.EXPIRED):
                await self.dm(o["discord_user_id"], "⌛ 支払い期限が切れたため注文はキャンセルされました。")
        for o in await self.repo.stale_confirm(CONFIRM_TIMEOUT_MINUTES):
            await self.repo.transition(o["id"], m.PENDING_CONFIRM, m.CANCELLED)

        for o in await self.repo.list_by_status(m.PENDING_PAYMENT):
            try:
                if await self.payment.is_paid(o["paypay_merchant_payment_id"]):
                    await self.on_paid(o["id"])
            except PaymentUnavailable:
                return

    async def _owned(self, order_id: str, user_id: int) -> dict[str, Any]:
        order = await self.repo.get(order_id)
        if not order or order["discord_user_id"] != str(user_id):
            raise ShopError("注文が見つかりません。")
        return order
