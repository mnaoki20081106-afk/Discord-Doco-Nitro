"""購入フローの中核ロジック。

購入パネル → URL入力 → 画像と価格を提示 → 支払い方法（PayPay送金リンク / LTC）
→ 入金確認 → Decos 仕入れ → 購入者の DM にギフトリンク（取引終了）
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

import discord

from config import PAYMENT_TIMEOUT_MINUTES, Config
from db import models as m
from db.orders import OrderRepo, now_iso
from services.currency import eur_to_jpy
from services.decos import DecosClient, DecosError
from services.ltc import LtcClient, LtcError, fmt_ltc
from services.paypay import (
    UNCERTAIN_KINDS, PayPayPaymentError, PayPayService, PayPayTemporaryHold,
)
from utils.parser import InvalidInputError, normalize_sku

if TYPE_CHECKING:
    from bot.main import DecoBot

log = logging.getLogger(__name__)

CONFIRM_TIMEOUT_MINUTES = 15
COLOR_MAIN = 0x5865F2
COLOR_OK = 0x57F287
COLOR_WARN = 0xFEE75C
COLOR_ERR = 0xED4245

# settings キー
S_SALES_ENABLED = "sales_enabled"
S_EUR_JPY = "eur_jpy_rate"
S_FEE = "fee_rate"
S_LTC_CONF = "ltc_confirmations"
S_PANEL_CH = "panel_channel_id"
S_PANEL_MSG = "panel_message_id"
S_ADMIN_CH = "admin_channel_id"
S_ADMIN_MSG = "admin_message_id"


class ShopError(Exception):
    """ユーザーにそのまま見せるエラー。"""


class Shop:
    def __init__(self, bot: "DecoBot", cfg: Config, repo: OrderRepo, decos: DecosClient,
                 paypay: PayPayService, ltc: LtcClient):
        self.bot = bot
        self.cfg = cfg
        self.repo = repo
        self.decos = decos
        self.paypay = paypay
        self.ltc = ltc
        self._tasks: set[asyncio.Task] = set()
        self._fulfilling: set[str] = set()
        self._order_locks: dict[str, asyncio.Lock] = {}

    def spawn(self, coro: Any) -> None:
        t = asyncio.create_task(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    def lock(self, order_id: str) -> asyncio.Lock:
        return self._order_locks.setdefault(order_id, asyncio.Lock())

    # ------------------------------------------------------------------ 設定
    async def sales_enabled(self) -> bool:
        return await self.repo.get_setting(S_SALES_ENABLED, "1") == "1"

    async def pricing(self) -> tuple[float, float]:
        rate = float(await self.repo.get_setting(S_EUR_JPY, str(self.cfg.default_eur_jpy_rate)))
        fee = float(await self.repo.get_setting(S_FEE, str(self.cfg.default_fee_rate)))
        return rate, fee

    async def ltc_confirmations(self) -> int:
        return int(await self.repo.get_setting(S_LTC_CONF, "1"))

    async def available_methods(self) -> list[str]:
        methods = []
        if self.paypay.ready():
            methods.append(m.METHOD_PAYPAY)
        if await self.repo.wallets():
            methods.append(m.METHOD_LTC)
        return methods

    # ------------------------------------------------------------------ 表示・通知
    @staticmethod
    def order_embed(order: dict[str, Any], *, title: str, description: str | None = None,
                    color: int = COLOR_MAIN, image: bool = False) -> discord.Embed:
        e = discord.Embed(title=title, description=description, color=color)
        e.add_field(name="商品", value=order.get("item_name") or "-", inline=False)
        e.add_field(name="価格", value=f"**{order['price_jpy']:,}円**", inline=True)
        e.add_field(name="SKU", value=f"`{order['sku']}`", inline=True)
        if order.get("image_url"):
            if image:
                e.set_image(url=order["image_url"])
            else:
                e.set_thumbnail(url=order["image_url"])
        return e

    async def notify_admin(self, content: str) -> None:
        ch_id = await self.repo.get_setting(S_ADMIN_CH)
        if not ch_id:
            log.warning("管理パネル未設置のため通知できません: %s", content)
            return
        try:
            ch = self.bot.get_channel(int(ch_id)) or await self.bot.fetch_channel(int(ch_id))
            await ch.send(content)  # type: ignore[union-attr]
        except discord.HTTPException as e:
            log.error("管理者通知失敗: %s", e)

    async def dm(self, user_id: int | str, content: str | None = None, *,
                 embed: discord.Embed | None = None) -> bool:
        try:
            user = self.bot.get_user(int(user_id)) or await self.bot.fetch_user(int(user_id))
            await user.send(content=content, embed=embed)
            return True
        except discord.HTTPException as e:
            log.warning("DM送信失敗 user=%s: %s", user_id, e)
            return False

    # ------------------------------------------------------------------ 入力 → 画像と価格
    async def create_quote(self, user_id: int, raw_input: str) -> dict[str, Any]:
        if not await self.sales_enabled():
            raise ShopError("現在販売を停止しています。")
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
        rate, fee = await self.pricing()
        return await self.repo.create(
            user_id=user_id, sku=sku, original_input=raw_input[:500], item_name=quote.name,
            image_url=image_url, price_eur=quote.price_eur, price_jpy=eur_to_jpy(quote.price_eur, rate, fee),
        )

    async def cancel(self, order_id: str, user_id: int) -> None:
        await self._owned(order_id, user_id)
        if not await self.repo.transition(order_id, (m.PENDING_CONFIRM, m.PENDING_PAYMENT), m.CANCELLED):
            raise ShopError("この注文はキャンセルできません。")

    async def _ensure_dm(self, order: dict[str, Any]) -> None:
        """入金を受ける前に、ギフトを届ける DM が送れるか確認する。"""
        ok = await self.dm(order["discord_user_id"], embed=self.order_embed(
            order, title="🧾 ご注文を受け付けました",
            description="お支払いが確認されると、このDMにギフトリンクが届きます。"))
        if not ok:
            raise ShopError("DMを送信できませんでした。ギフトはDMで届けるため、"
                            "サーバーのプライバシー設定で「ダイレクトメッセージを許可」をONにしてから再度お試しください。")

    # ------------------------------------------------------------------ PayPay（送金リンク）
    async def pay_with_paypay(self, order_id: str, user_id: int, link: str) -> str:
        """送金リンクを受け取る。戻り値はユーザーへの結果メッセージ。"""
        async with self.lock(order_id):
            order = await self._owned(order_id, user_id)
            if order["status"] not in (m.PENDING_CONFIRM, m.PENDING_PAYMENT):
                raise ShopError("この注文は支払いを受け付けられない状態です。")
            if order["status"] == m.PENDING_PAYMENT and order["payment_method"] != m.METHOD_PAYPAY:
                raise ShopError("この注文は別の支払い方法を選択済みです。")
            if not self.paypay.ready():
                await self.notify_admin("⚠️ PayPay がログアウト状態のため、購入者が支払いできません。管理パネルから再ログインしてください。")
                raise ShopError("現在 PayPay でのお支払いを受け付けできません。時間をおいてお試しください。")
            if order["status"] == m.PENDING_CONFIRM:
                await self._ensure_dm(order)
                await self.repo.transition(order_id, m.PENDING_CONFIRM, m.PENDING_PAYMENT,
                                           payment_method=m.METHOD_PAYPAY, payment_expires_at=self._expiry())

            try:
                payment_id = await self.paypay.receive(link, order["price_jpy"], order_id)
            except PayPayTemporaryHold as e:
                await self.repo.transition(order_id, m.PENDING_PAYMENT, m.PAYMENT_HOLD,
                                           paypay_payment_id=e.payment_id, note=f"hold {e.provider_code}")
                await self.notify_admin(f"⚠️ PayPay一時保留 注文 `{order_id}` <@{user_id}> code={e.provider_code}")
                return f"⚠️ {e.public_message}"
            except PayPayPaymentError as e:
                if e.kind in UNCERTAIN_KINDS:
                    await self.repo.transition(order_id, m.PENDING_PAYMENT, m.PAYMENT_REVIEW, note=e.kind)
                    await self.notify_admin(f"⚠️ PayPay受取結果不明 注文 `{order_id}` <@{user_id}> ({e.kind})")
                    return f"⚠️ {e.public_message}"
                if e.kind == "login_required":
                    await self.notify_admin("⚠️ PayPay がログアウト状態です。管理パネルから再ログインしてください。")
                    raise ShopError("現在 PayPay でのお支払いを受け付けできません。時間をおいてお試しください。") from None
                raise ShopError(e.public_message) from None

            await self.repo.transition(order_id, m.PENDING_PAYMENT, m.PAID,
                                       paypay_payment_id=payment_id, paid_at=now_iso())
        self.spawn(self.fulfill(order_id))
        return "✅ お支払いを確認しました。ギフトリンクをDMにお送りします（1〜数分）。"

    # ------------------------------------------------------------------ LTC
    async def pay_with_ltc(self, order_id: str, user_id: int) -> dict[str, Any]:
        async with self.lock(order_id):
            order = await self._owned(order_id, user_id)
            if order["status"] == m.PENDING_PAYMENT and order["payment_method"] == m.METHOD_LTC:
                return order
            if order["status"] != m.PENDING_CONFIRM:
                raise ShopError("この注文は支払いを受け付けられない状態です。")
            wallets = await self.repo.wallets()
            if not wallets:
                raise ShopError("現在 LTC でのお支払いを受け付けできません。")
            try:
                rate = await self.ltc.jpy_rate()
            except LtcError as e:
                log.warning("LTCレート取得失敗: %s", e)
                raise ShopError("LTCレートを取得できませんでした。時間をおいてお試しください。") from None
            await self._ensure_dm(order)

            base = self.ltc.base_sats(order["price_jpy"], rate)
            for _ in range(20):
                address = wallets[self.ltc.unique_offset() % len(wallets)]["address"]
                sats = base + self.ltc.unique_offset()
                if not await self.repo.ltc_amount_in_use(address, sats):
                    break
            else:
                raise ShopError("混み合っています。時間をおいてお試しください。")
            await self.repo.transition(order_id, m.PENDING_CONFIRM, m.PENDING_PAYMENT,
                                       payment_method=m.METHOD_LTC, ltc_address=address,
                                       ltc_amount_sats=sats, payment_expires_at=self._expiry())
            order = await self.repo.get(order_id)
            assert order
            await self.dm(user_id, embed=self.ltc_embed(order, await self.ltc_confirmations()))
            return order

    @staticmethod
    def ltc_embed(order: dict[str, Any], confirmations: int) -> discord.Embed:
        expires = int(datetime.fromisoformat(order["payment_expires_at"]).timestamp())
        e = Shop.order_embed(order, title="🪙 LTC でのお支払い", color=COLOR_WARN, description=(
            f"下記アドレスに **ちょうど {fmt_ltc(order['ltc_amount_sats'])} LTC** を送金してください。\n"
            f"```\n{order['ltc_address']}\n```"
            f"送金額 ```\n{fmt_ltc(order['ltc_amount_sats'])}\n```"
            f"⚠️ 金額が1単位でも違うと自動確認できません（手数料は送金側負担）。\n"
            f"支払い期限: <t:{expires}:R>　/　{confirmations}承認で自動処理されます。"
        ))
        return e

    async def check_ltc_payments(self) -> None:
        orders = await self.repo.pending_ltc()
        if not orders:
            return
        need = await self.ltc_confirmations()
        try:
            tip = await self.ltc.tip_height()
        except LtcError as e:
            log.warning("LTC確認失敗: %s", e)
            return
        txs_cache: dict[str, list[dict]] = {}
        for o in orders:
            addr = o["ltc_address"]
            try:
                if addr not in txs_cache:
                    txs_cache[addr] = await self.ltc.address_txs(addr)
            except LtcError as e:
                log.warning("LTC確認失敗 %s: %s", addr, e)
                continue
            pay = self.ltc.find_payment(txs_cache[addr], addr, o["ltc_amount_sats"], tip)
            if pay is None:
                continue
            created = datetime.fromisoformat(o["created_at"]).timestamp()
            if pay.block_time is not None and pay.block_time < created - 600:
                continue  # 注文より前の取引
            if o["ltc_txid"] != pay.txid:
                if await self.repo.ltc_txid_used(pay.txid):
                    continue  # 他の注文で使用済み
                await self.repo.update(o["id"], ltc_txid=pay.txid)
                if not o["ltc_txid"]:
                    await self.dm(o["discord_user_id"], f"🔎 LTC の送金を検知しました。{need}承認後に自動で処理します。")
            if pay.confirmations >= need:
                if await self.repo.transition(o["id"], m.PENDING_PAYMENT, m.PAID, paid_at=now_iso()):
                    await self.dm(o["discord_user_id"], "✅ LTC のお支払いを確認しました。ギフトリンクをお送りします（1〜数分）。")
                    self.spawn(self.fulfill(o["id"]))

    # ------------------------------------------------------------------ 仕入れ → 納品
    async def fulfill(self, order_id: str) -> None:
        if order_id in self._fulfilling:
            return
        self._fulfilling.add(order_id)
        try:
            await self._fulfill(order_id)
        except Exception as e:  # noqa: BLE001
            log.exception("fulfill 予期しないエラー order=%s", order_id)
            await self.notify_admin(f"🚨 注文 `{order_id}` 処理中の予期しないエラー: `{e.__class__.__name__}`")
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
            decos_order_id = order["decos_order_id"]  # 再起動時: 発注済み注文の追跡を再開
        else:
            return

        try:
            link = await self.decos.get_gift_link(decos_order_id)
        except DecosError as e:
            await self._fail(order, f"ギフトリンク取得失敗 (Decos order_id={decos_order_id}): {e}")
            return

        await self.repo.update(order_id, gift_link=link)
        e = self.order_embed(order, title="🎁 ご購入ありがとうございます！", color=COLOR_OK, description=(
            f"**ギフトリンク:** {link}\n\n"
            "⚠️ リンクは約47時間で失効します。お早めにお受け取りください。\n"
            "⚠️ このリンクは他人に見せないでください。"))
        sent = await self.dm(uid, embed=e)
        await self.repo.transition(order_id, m.ORDERING, m.DELIVERED, delivered_at=now_iso())
        if not sent:
            await self.notify_admin(f"⚠️ 注文 `{order_id}` ギフトDM送信失敗 <@{uid}>")

    async def _fail(self, order: dict[str, Any], reason: str) -> None:
        log.error("仕入れ失敗 order=%s: %s", order["id"], reason)
        await self.repo.transition(order["id"], m.ORDERING, m.FAILED, note=reason[:500])
        await self.notify_admin(f"🚨 注文 `{order['id']}` <@{order['discord_user_id']}> {reason}")
        await self.dm(order["discord_user_id"], "❌ デコの準備に失敗しました。運営からご連絡します。")

    # ------------------------------------------------------------------ 管理: 要対応注文
    async def admin_confirm_paid(self, order_id: str) -> None:
        """PayPay保留・受取結果不明の注文を、運営が入金確認したうえで仕入れに進める。"""
        if not await self.repo.transition(order_id, (m.PAYMENT_HOLD, m.PAYMENT_REVIEW), m.PAID, paid_at=now_iso()):
            raise ShopError("この注文は対象外です。")
        self.spawn(self.fulfill(order_id))

    async def admin_close(self, order_id: str) -> None:
        if not await self.repo.transition(order_id, (*m.NEEDS_ATTENTION,), m.CANCELLED):
            raise ShopError("この注文は対象外です。")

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
        await self.check_ltc_payments()

    async def paypay_keepalive(self) -> None:
        before = self.paypay.ready()
        result = await self.paypay.refresh()
        if result in ("otp_required", "failed") and before:
            await self.notify_admin(f"⚠️ PayPay のセッション更新に失敗しました（{result}）。管理パネルから再ログインしてください。")

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _expiry() -> str:
        return (datetime.now(timezone.utc) + timedelta(minutes=PAYMENT_TIMEOUT_MINUTES)).isoformat(timespec="seconds")

    async def _owned(self, order_id: str, user_id: int) -> dict[str, Any]:
        order = await self.repo.get(order_id)
        if not order or order["discord_user_id"] != str(user_id):
            raise ShopError("注文が見つかりません。")
        return order
