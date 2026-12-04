"""注文フローの中核ロジック（Discord UI から独立させた処理群）。"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

import discord

from config import Config
from db import models as m
from db.orders import OrderRepo, now_iso
from services.currency import eur_to_jpy
from services.decos import DecosClient, DecosError, InsufficientBalanceError
from services.image_resolver import ImageResolver
from services.payment import PaymentProvider, PayPayNotAvailable
from utils.parser import InvalidInputError, normalize_sku

if TYPE_CHECKING:
    from bot.main import DecoBot

log = logging.getLogger(__name__)

MAX_ACTIVE_ORDERS_PER_USER = 3
COLOR_MAIN = 0x5865F2
COLOR_OK = 0x57F287
COLOR_WARN = 0xFEE75C
COLOR_ERR = 0xED4245


class ShopError(Exception):
    """ユーザーにそのまま見せてよいエラー。"""


class Shop:
    def __init__(self, bot: "DecoBot", cfg: Config, repo: OrderRepo, decos: DecosClient,
                 images: ImageResolver, payment: PaymentProvider):
        self.bot = bot
        self.cfg = cfg
        self.repo = repo
        self.decos = decos
        self.images = images
        self.payment = payment
        self._locks: dict[str, asyncio.Lock] = {}
        self._tasks: set[asyncio.Task] = set()
        self._fulfilling: set[str] = set()

    def lock(self, order_id: str) -> asyncio.Lock:
        return self._locks.setdefault(order_id, asyncio.Lock())

    def spawn(self, coro: Any) -> None:
        t = asyncio.create_task(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    # ------------------------------------------------------------------ 表示
    def price_jpy(self, price_eur: float) -> int:
        return eur_to_jpy(price_eur, self.cfg.eur_jpy_rate, self.cfg.fee_rate, self.cfg.min_price_jpy)

    @staticmethod
    def order_embed(order: dict[str, Any], *, title: str, description: str | None = None,
                    color: int = COLOR_MAIN, show_image: bool = True) -> discord.Embed:
        e = discord.Embed(title=title, description=description, color=color)
        e.add_field(name="商品", value=order.get("item_name") or "-", inline=False)
        e.add_field(name="価格", value=f"**{order['price_jpy']:,}円**", inline=True)
        e.add_field(name="注文ID", value=f"`{order['id']}`", inline=True)
        e.add_field(name="SKU", value=f"`{order['sku']}`", inline=True)
        if show_image and order.get("image_url"):
            e.set_thumbnail(url=order["image_url"])
        return e

    async def notify_admin(self, content: str | None = None, *, embed: discord.Embed | None = None,
                           view: discord.ui.View | None = None) -> None:
        if not self.cfg.admin_channel_id:
            log.warning("ADMIN_CHANNEL_ID 未設定のため管理者通知をスキップ: %s", content)
            return
        ch = self.bot.get_channel(self.cfg.admin_channel_id)
        if ch is None:
            try:
                ch = await self.bot.fetch_channel(self.cfg.admin_channel_id)
            except discord.HTTPException:
                log.error("管理者チャンネルを取得できません")
                return
        try:
            kwargs: dict[str, Any] = {"content": content, "embed": embed}
            if view is not None:
                kwargs["view"] = view
            await ch.send(**kwargs)  # type: ignore[union-attr]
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

    # ------------------------------------------------------------------ 見積もり
    async def create_quote(self, user_id: int, raw_input: str) -> dict[str, Any]:
        try:
            sku = normalize_sku(raw_input)
        except InvalidInputError as e:
            raise ShopError(str(e)) from None

        if await self.repo.count_active_for_user(user_id) >= MAX_ACTIVE_ORDERS_PER_USER:
            raise ShopError("進行中の注文が多すぎます。完了またはキャンセルしてから再度お試しください。（`/orders` で確認）")

        try:
            quote = await self.decos.quote(sku)
        except DecosError as e:
            log.info("quote失敗 sku=%s: %s", sku, e)
            if e.retryable:
                raise ShopError("仕入れ先に接続できませんでした。時間をおいて再度お試しください。") from None
            raise ShopError(f"この商品は取り扱いできません。\n`{e}`") from None

        image_url = await self.images.resolve(sku)
        return await self.repo.create(
            user_id=user_id, sku=sku, original_input=raw_input[:500], item_name=quote.name,
            image_url=image_url, price_eur=quote.price_eur, price_jpy=self.price_jpy(quote.price_eur),
        )

    # ------------------------------------------------------------------ 確認→支払い
    async def confirm(self, order_id: str, user_id: int) -> dict[str, Any]:
        """OK押下: 支払いを作成して DM で案内する。戻り値は更新後の注文。"""
        async with self.lock(order_id):
            order = await self._owned(order_id, user_id)
            if order["status"] != m.PENDING_CONFIRM:
                raise ShopError(f"この注文はすでに処理されています（{m.STATUS_LABEL.get(order['status'])}）。")
            try:
                req = await self.payment.create(order_id, order["price_jpy"], order["item_name"] or order["sku"])
            except PayPayNotAvailable as e:
                await self.repo.transition(order_id, m.PENDING_CONFIRM, m.CANCELLED, error=str(e))
                raise ShopError(str(e)) from None

            ok = await self.repo.transition(
                order_id, m.PENDING_CONFIRM, m.PENDING_PAYMENT,
                payment_provider=self.payment.name,
                paypay_merchant_payment_id=req.reference_id if self.payment.name == "paypay" else None,
                payment_expires_at=req.expires_at.isoformat(timespec="seconds"),
            )
            if not ok:
                raise ShopError("この注文はすでに処理されています。")
            order = await self.repo.get(order_id)
            assert order

            from bot.views.payment import payment_view  # 循環import回避

            expires = int(req.expires_at.timestamp())
            desc = req.instructions + f"\n\n支払い期限: <t:{expires}:R>（<t:{expires}:t>）"
            if req.pay_url:
                desc += f"\n\n[▶ 支払いページを開く]({req.pay_url})"
            embed = self.order_embed(order, title="💳 お支払いのご案内", description=desc, color=COLOR_WARN)
            sent = await self.dm(user_id, embed=embed, view=payment_view(order_id, req.requires_user_report))
            if not sent:
                await self.repo.transition(order_id, m.PENDING_PAYMENT, m.CANCELLED, error="DM拒否")
                raise ShopError(
                    "DMを送信できませんでした。ギフトはDMで届けるため、"
                    "サーバーのプライバシー設定で「ダイレクトメッセージを許可」をONにして再度お試しください。"
                )
            return order

    async def cancel(self, order_id: str, user_id: int) -> None:
        async with self.lock(order_id):
            order = await self._owned(order_id, user_id)
            ok = await self.repo.transition(order_id, (m.PENDING_CONFIRM, m.PENDING_PAYMENT), m.CANCELLED)
            if not ok:
                raise ShopError(f"この注文はキャンセルできません（{m.STATUS_LABEL.get(order['status'])}）。")
            if order.get("paypay_merchant_payment_id"):
                try:
                    await self.payment.cancel(order["paypay_merchant_payment_id"])
                except Exception:  # noqa: BLE001
                    log.exception("支払いキャンセル失敗")

    async def report_payment(self, order_id: str, user_id: int) -> dict[str, Any]:
        """manual: ユーザーが支払い完了を報告 → 管理者へ承認依頼。"""
        async with self.lock(order_id):
            order = await self._owned(order_id, user_id)
            if order["status"] == m.EXPIRED:
                raise ShopError("支払い期限が切れています。送金済みの場合は管理者に注文IDをお伝えください。")
            ok = await self.repo.transition(order_id, m.PENDING_PAYMENT, m.PAYMENT_REPORTED)
            if not ok:
                raise ShopError(f"この注文は報告できない状態です（{m.STATUS_LABEL.get(order['status'])}）。")
            order = await self.repo.get(order_id)
            assert order

        from bot.views.admin import admin_review_view

        e = self.order_embed(order, title="🔔 入金確認依頼", color=COLOR_WARN)
        e.add_field(name="ユーザー", value=f"<@{order['discord_user_id']}> (`{order['discord_user_id']}`)", inline=False)
        e.add_field(name="仕入れ値", value=f"€{order['price_eur']:.2f}", inline=True)
        await self.notify_admin(embed=e, view=admin_review_view(order_id))
        return order

    async def approve_payment(self, order_id: str, admin_id: int) -> None:
        async with self.lock(order_id):
            order = await self.repo.get(order_id)
            if not order:
                raise ShopError("注文が見つかりません。")
            ok = await self.repo.transition(
                order_id, (m.PAYMENT_REPORTED, m.PENDING_PAYMENT, m.EXPIRED), m.PAID, paid_at=now_iso()
            )
            if not ok:
                raise ShopError(f"承認できない状態です（{m.STATUS_LABEL.get(order['status'])}）。")
        log.info("入金承認 order=%s by=%s", order_id, admin_id)
        await self.dm(order["discord_user_id"], f"✅ 注文 `{order_id}` の入金を確認しました。デコを仕入れ中です…（数分かかります）")
        self.spawn(self.fulfill(order_id))

    async def reject_payment(self, order_id: str, admin_id: int, reason: str) -> None:
        async with self.lock(order_id):
            order = await self.repo.get(order_id)
            if not order:
                raise ShopError("注文が見つかりません。")
            ok = await self.repo.transition(
                order_id, (m.PAYMENT_REPORTED, m.PENDING_PAYMENT), m.CANCELLED, error=f"入金否認: {reason}"
            )
            if not ok:
                raise ShopError(f"否認できない状態です（{m.STATUS_LABEL.get(order['status'])}）。")
        log.info("入金否認 order=%s by=%s", order_id, admin_id)
        await self.dm(order["discord_user_id"],
                      f"❌ 注文 `{order_id}` の入金が確認できなかったためキャンセルされました。\n理由: {reason}")

    async def mark_paid_by_provider(self, order_id: str) -> None:
        """PayPay等の自動入金検知から呼ぶ。"""
        ok = await self.repo.transition(order_id, (m.PENDING_PAYMENT, m.PAYMENT_REPORTED), m.PAID, paid_at=now_iso())
        if ok:
            order = await self.repo.get(order_id)
            assert order
            await self.dm(order["discord_user_id"], f"✅ 注文 `{order_id}` の入金を確認しました。デコを仕入れ中です…")
            self.spawn(self.fulfill(order_id))

    # ------------------------------------------------------------------ 仕入れ→納品
    async def fulfill(self, order_id: str) -> None:
        # 同一注文の仕入れ処理は同時に1本だけ（状態遷移はDB側でも原子的に判定）
        if order_id in self._fulfilling:
            return
        self._fulfilling.add(order_id)
        try:
            await self._fulfill(order_id)
        except Exception as e:  # noqa: BLE001
            log.exception("fulfill 予期しないエラー order=%s", order_id)
            await self.notify_admin(f"🚨 注文 `{order_id}` の処理中に予期しないエラー: `{e.__class__.__name__}: {e}`")
        finally:
            self._fulfilling.discard(order_id)

    async def _fulfill(self, order_id: str) -> None:
        order = await self.repo.get(order_id)
        if not order:
            return
        uid = order["discord_user_id"]

        if order["status"] == m.PAID:
            bal = await self.decos.get_balance()
            if bal is not None and bal < order["price_eur"]:
                await self.notify_admin(
                    f"🚨 Decos残高不足で注文 `{order_id}` を仕入れできません（残高 €{bal:.2f} / 必要 €{order['price_eur']:.2f}）。"
                    f"\nチャージ後 `/admin retry order_id:{order_id}` を実行してください。"
                )
                await self.dm(uid, f"⏳ 注文 `{order_id}` は在庫補充待ちです。しばらくお待ちください。")
                return

            if not await self.repo.transition(order_id, m.PAID, m.ORDERING):
                return
            try:
                result = await self.decos.create_order(order["sku"])
            except InsufficientBalanceError as e:
                await self.repo.transition(order_id, m.ORDERING, m.PAID, error=str(e))
                await self.notify_admin(f"🚨 Decos残高不足: 注文 `{order_id}`。チャージ後 `/admin retry` してください。\n`{e}`")
                await self.dm(uid, f"⏳ 注文 `{order_id}` は在庫補充待ちです。しばらくお待ちください。")
                return
            except DecosError as e:
                if e.retryable:
                    # 接続エラー等: 注文が通ったか不明。二重注文を避けるため要手動確認
                    await self.repo.update(order_id, error=f"注文結果不明: {e}")
                    await self.notify_admin(
                        f"⚠️ 注文 `{order_id}` の Decos 発注結果が不明です（{e}）。Decos 管理画面を確認し、"
                        f"\n未発注なら `/admin retry order_id:{order_id} force_reorder:True`、"
                        f"発注済みなら `/admin deliver order_id:{order_id} gift_link:...` で手動納品してください。"
                    )
                    await self.dm(uid, f"⏳ 注文 `{order_id}` の処理に時間がかかっています。完了次第お届けします。")
                    return
                await self.repo.transition(order_id, m.ORDERING, m.FAILED, error=str(e))
                await self.notify_admin(f"🚨 注文 `{order_id}` の Decos 発注失敗（要返金）: `{e}`")
                await self.dm(uid, f"❌ 注文 `{order_id}` の仕入れに失敗しました。返金対応のため管理者からご連絡します。")
                return

            await self.repo.update(order_id, decos_order_id=result.order_id)
            self.spawn(self._check_balance())
        elif order["status"] == m.ORDERING:
            # 再開: decos_order_id があればポーリング再開
            if order.get("gift_link"):
                await self._deliver(order_id, order["gift_link"])
                return
            if not order.get("decos_order_id"):
                await self.notify_admin(
                    f"⚠️ 注文 `{order_id}` は発注中のまま Decos 注文IDがありません。Decos 側を確認してください。"
                )
                return
            from services.decos import OrderResult
            result = OrderResult(order["decos_order_id"], None, [], False, None)
        else:
            return

        try:
            link = await self.decos.wait_for_gift_link(
                result, self.cfg.decos_poll_interval, self.cfg.decos_poll_timeout
            )
        except DecosError as e:
            if e.retryable:
                await self.repo.update(order_id, error=str(e))
                await self.notify_admin(
                    f"⚠️ 注文 `{order_id}` のギフトリンク取得がタイムアウト（Decos注文ID `{result.order_id}`）。"
                    f"\n`/admin retry order_id:{order_id}` でポーリングを再開できます。"
                )
                await self.dm(uid, f"⏳ 注文 `{order_id}` のギフト生成に時間がかかっています。完了次第お届けします。")
            else:
                await self.repo.transition(order_id, m.ORDERING, m.FAILED, error=str(e))
                await self.notify_admin(f"🚨 注文 `{order_id}` ギフトリンク取得失敗（要確認・返金）: `{e}`")
                await self.dm(uid, f"❌ 注文 `{order_id}` のギフト生成に失敗しました。管理者からご連絡します。")
            return

        await self.repo.update(order_id, gift_link=link)
        await self._deliver(order_id, link)

    async def _deliver(self, order_id: str, link: str) -> None:
        order = await self.repo.get(order_id)
        assert order
        e = self.order_embed(
            order, title="🎁 ご購入ありがとうございます！",
            description=(
                f"**ギフトリンク:** {link}\n\n"
                "リンクを開いて「受け取る」を押すとデコが追加されます。\n"
                "⚠️ リンクは約47時間で失効します。お早めにお受け取りください。\n"
                "⚠️ このリンクは他人に見せないでください。"
            ),
            color=COLOR_OK,
        )
        sent = await self.dm(order["discord_user_id"], embed=e)
        await self.repo.update(
            order_id, status=m.DELIVERED, delivered_at=now_iso(),
            error=None if sent else "DM送信失敗（/orders で受取可）",
        )
        if not sent:
            await self.notify_admin(
                f"⚠️ 注文 `{order_id}` のギフトDM送信に失敗。ユーザー <@{order['discord_user_id']}> は `/orders` で受け取れます。"
            )
        else:
            log.info("納品完了 order=%s", order_id)

    async def manual_deliver(self, order_id: str, link: str) -> None:
        async with self.lock(order_id):
            order = await self.repo.get(order_id)
            if not order:
                raise ShopError("注文が見つかりません。")
            if order_id in self._fulfilling:
                raise ShopError("自動仕入れ処理が進行中です。完了またはタイムアウトを待ってください。")
            if order["status"] in (m.DELIVERED, m.CANCELLED, m.REFUNDED):
                raise ShopError(f"納品できない状態です（{m.STATUS_LABEL.get(order['status'])}）。")
            await self.repo.update(order_id, gift_link=link)
            await self._deliver(order_id, link)

    async def retry(self, order_id: str, force_reorder: bool = False) -> str:
        order = await self.repo.get(order_id)
        if not order:
            raise ShopError("注文が見つかりません。")
        st = order["status"]
        if st == m.PAID:
            self.spawn(self.fulfill(order_id))
            return "仕入れを再実行します。"
        if st == m.ORDERING and order.get("decos_order_id") and not force_reorder:
            self.spawn(self.fulfill(order_id))
            return "ギフトリンクのポーリングを再開します。"
        if st in (m.ORDERING, m.FAILED) and (force_reorder or not order.get("decos_order_id")):
            if not force_reorder and st == m.ORDERING:
                raise ShopError("発注結果が不明な注文です。Decos側を確認し、未発注なら force_reorder:True を指定してください。")
            await self.repo.update(order_id, status=m.PAID, decos_order_id=None, error=None)
            self.spawn(self.fulfill(order_id))
            return "新規に再発注します。"
        if st == m.FAILED and order.get("decos_order_id"):
            await self.repo.update(order_id, status=m.ORDERING, error=None)
            self.spawn(self.fulfill(order_id))
            return "Decos注文のポーリングを再開します。"
        raise ShopError(f"この状態では再実行できません（{m.STATUS_LABEL.get(st, st)}）。")

    # ------------------------------------------------------------------ 定期処理
    async def resume_pending(self) -> None:
        for o in await self.repo.list_by_status(m.PAID, m.ORDERING):
            log.info("起動時再開 order=%s status=%s", o["id"], o["status"])
            self.spawn(self.fulfill(o["id"]))

    async def housekeeping(self) -> None:
        for o in await self.repo.expired_pending():
            if await self.repo.transition(o["id"], m.PENDING_PAYMENT, m.EXPIRED):
                await self.dm(o["discord_user_id"],
                              f"⌛ 注文 `{o['id']}` は支払い期限切れのためキャンセルされました。"
                              "\n送金済みの場合は管理者に注文IDをお伝えください。")
        for o in await self.repo.stale_confirm(15):
            await self.repo.transition(o["id"], m.PENDING_CONFIRM, m.CANCELLED, error="確認タイムアウト")

        if self.payment.name != "manual":
            for o in await self.repo.list_by_status(m.PENDING_PAYMENT):
                ref = o.get("paypay_merchant_payment_id")
                if not ref:
                    continue
                try:
                    if await self.payment.is_paid(ref):
                        await self.mark_paid_by_provider(o["id"])
                except PayPayNotAvailable:
                    break
                except Exception:  # noqa: BLE001
                    log.exception("入金確認失敗 order=%s", o["id"])

    async def _check_balance(self) -> None:
        bal = await self.decos.get_balance()
        if bal is None:
            return
        low = bal < self.cfg.decos_low_balance_eur
        flagged = (await self.repo.get_setting("low_balance_alerted")) == "1"
        if low and not flagged:
            await self.notify_admin(f"⚠️ Decos残高が少なくなっています: **€{bal:.2f}**（閾値 €{self.cfg.decos_low_balance_eur:.2f}）")
            await self.repo.set_setting("low_balance_alerted", "1")
        elif not low and flagged:
            await self.repo.set_setting("low_balance_alerted", "0")

    async def balance_watch(self) -> None:
        await self._check_balance()

    # ------------------------------------------------------------------ helpers
    async def _owned(self, order_id: str, user_id: int) -> dict[str, Any]:
        order = await self.repo.get(order_id)
        if not order:
            raise ShopError("注文が見つかりません。")
        if order["discord_user_id"] != str(user_id):
            raise ShopError("これはあなたの注文ではありません。")
        return order


def fmt_time(iso: str | None) -> str:
    if not iso:
        return "-"
    try:
        return f"<t:{int(datetime.fromisoformat(iso).replace(tzinfo=timezone.utc).timestamp())}:f>"
    except ValueError:
        return iso
