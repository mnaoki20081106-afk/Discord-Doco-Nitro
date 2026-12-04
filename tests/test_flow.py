"""購入フローの結合テスト（Discord / PayPay / LTC / Decos は偽物）。"""
import asyncio
import os
import time

import httpx
import pytest

import config
from bot.shop import Shop, ShopError
from db import models as m
from db.orders import OrderRepo
from services.ltc import LtcClient
from services.paypay import PayPayPaymentError, PayPayTemporaryHold
from tests.test_core import SKU, make_client


class FakeUser:
    def __init__(self):
        self.sent = []

    async def send(self, content=None, **kw):
        self.sent.append((content, kw))


class FakeBot:
    def __init__(self):
        self.user = FakeUser()

    def get_user(self, _):
        return self.user

    def get_channel(self, _):
        return self.user


class FakePayPay:
    def __init__(self, behavior="ok"):
        self.behavior = behavior
        self.calls = []

    def ready(self):
        return True

    async def receive(self, link, amount, order_id):
        self.calls.append((link, amount, order_id))
        if self.behavior == "hold":
            raise PayPayTemporaryHold("42007013", "digest")
        if self.behavior == "uncertain":
            raise PayPayPaymentError("accept_uncertain", "PayPayの受取結果が不明です。")
        if self.behavior == "mismatch":
            raise PayPayPaymentError("amount_mismatch", "PayPayリンクの送金金額と商品の合計額が一致しません。")
        return "digest"


class FakeLtc(LtcClient):
    def __init__(self):
        super().__init__()
        self.txs = []
        self.tip = 100

    async def jpy_rate(self):
        return 10000.0

    async def tip_height(self):
        return self.tip

    async def address_txs(self, address):
        return self.txs


def decos_handler(req):
    p = req.url.path
    if p == "/api/catalog":
        return httpx.Response(200, json={"items": [{"sku": SKU, "name": "Deco", "image": "https://img/x.png"}]})
    if p == "/api/v1/quote":
        return httpx.Response(200, json={"items": [{"sku": SKU, "name": "Deco", "price": 2.0}], "total": 2.0, "errors": []})
    if p == "/api/v1/order":
        return httpx.Response(200, json={"order_id": "abc", "total": 2.0, "status": "paid"})
    if p == "/api/v1/order/abc":
        return httpx.Response(200, json={"id": "abc", "status": "delivered", "codes": ["https://discord.gift/TEST"], "total": 2.0})
    return httpx.Response(404)


@pytest.fixture
async def shop(tmp_path):
    os.environ.update(DISCORD_TOKEN="x", DECOS_API_KEY="deco_test", DATABASE_PATH=str(tmp_path / "t.db"))
    cfg = config.load_config()
    repo = OrderRepo(cfg.database_path)
    await repo.connect()
    s = Shop(FakeBot(), cfg, repo, make_client(decos_handler), FakePayPay(), FakeLtc())
    yield s
    await repo.close()


async def wait_status(shop, oid, status):
    for _ in range(100):
        if (await shop.repo.get(oid))["status"] == status:
            return await shop.repo.get(oid)
        await asyncio.sleep(0.01)
    raise AssertionError((await shop.repo.get(oid))["status"])


async def test_quote(shop):
    o = await shop.create_quote(42, f"https://discord.com/shop#itemSkuId={SKU}")
    assert o["price_jpy"] == 368 and o["image_url"] == "https://img/x.png"  # 2*160*1.15


async def test_sales_stopped(shop):
    await shop.repo.set_setting("sales_enabled", "0")
    with pytest.raises(ShopError, match="停止"):
        await shop.create_quote(42, SKU)


async def test_paypay_success(shop):
    o = await shop.create_quote(42, SKU)
    msg = await shop.pay_with_paypay(o["id"], 42, "https://pay.paypay.ne.jp/abcdefgh")
    assert "確認しました" in msg
    assert shop.paypay.calls == [("https://pay.paypay.ne.jp/abcdefgh", 368, o["id"])]
    done = await wait_status(shop, o["id"], m.DELIVERED)
    assert done["gift_link"] == "https://discord.gift/TEST" and done["payment_method"] == "paypay"
    assert "discord.gift/TEST" in shop.bot.user.sent[-1][1]["embed"].description


async def test_paypay_bad_link_can_retry(shop):
    shop.paypay.behavior = "mismatch"
    o = await shop.create_quote(42, SKU)
    with pytest.raises(ShopError, match="一致しません"):
        await shop.pay_with_paypay(o["id"], 42, "https://pay.paypay.ne.jp/abcdefgh")
    assert (await shop.repo.get(o["id"]))["status"] == m.PENDING_PAYMENT
    shop.paypay.behavior = "ok"
    await shop.pay_with_paypay(o["id"], 42, "https://pay.paypay.ne.jp/zzzzzzzz")
    await wait_status(shop, o["id"], m.DELIVERED)


@pytest.mark.parametrize("behavior,status", [("hold", m.PAYMENT_HOLD), ("uncertain", m.PAYMENT_REVIEW)])
async def test_paypay_hold_review_then_admin(shop, behavior, status):
    shop.paypay.behavior = behavior
    o = await shop.create_quote(42, SKU)
    msg = await shop.pay_with_paypay(o["id"], 42, "https://pay.paypay.ne.jp/abcdefgh")
    assert msg.startswith("⚠️")
    assert (await shop.repo.get(o["id"]))["status"] == status
    with pytest.raises(ShopError):  # 保留中は再送できない
        await shop.pay_with_paypay(o["id"], 42, "https://pay.paypay.ne.jp/other123")
    await shop.admin_confirm_paid(o["id"])
    await wait_status(shop, o["id"], m.DELIVERED)


async def test_other_user_cannot_pay(shop):
    o = await shop.create_quote(42, SKU)
    with pytest.raises(ShopError):
        await shop.pay_with_paypay(o["id"], 999, "https://pay.paypay.ne.jp/abcdefgh")


async def test_ltc_flow(shop):
    await shop.repo.add_wallet("Laddr", "main")
    o = await shop.create_quote(42, SKU)
    o = await shop.pay_with_ltc(o["id"], 42)
    base = 3_680_000  # 368円 / 10000円 = 0.0368 LTC
    assert o["ltc_address"] == "Laddr" and base < o["ltc_amount_sats"] < base + 10000

    sats = o["ltc_amount_sats"]
    # 金額違いは無視
    shop.ltc.txs = [{"txid": "t0", "status": {"confirmed": False}, "vout": [{"scriptpubkey_address": "Laddr", "value": sats + 1}]}]
    await shop.housekeeping()
    assert (await shop.repo.get(o["id"]))["ltc_txid"] is None
    # 未承認 → 検知のみ
    shop.ltc.txs = [{"txid": "t1", "status": {"confirmed": False}, "vout": [{"scriptpubkey_address": "Laddr", "value": sats}]}]
    await shop.housekeeping()
    cur = await shop.repo.get(o["id"])
    assert cur["ltc_txid"] == "t1" and cur["status"] == m.PENDING_PAYMENT
    # 期限切れでも検知済みなら失効しない
    await shop.repo.update(o["id"], payment_expires_at="2000-01-01T00:00:00+00:00")
    # 1承認 → 入金確定 → 納品
    shop.ltc.txs = [{"txid": "t1", "status": {"confirmed": True, "block_height": 100, "block_time": int(time.time())},
                     "vout": [{"scriptpubkey_address": "Laddr", "value": sats}]}]
    await shop.housekeeping()
    done = await wait_status(shop, o["id"], m.DELIVERED)
    assert done["gift_link"] == "https://discord.gift/TEST"


async def test_ltc_old_tx_ignored(shop):
    await shop.repo.add_wallet("Laddr", "")
    o = await shop.pay_with_ltc((await shop.create_quote(42, SKU))["id"], 42)
    shop.ltc.txs = [{"txid": "old", "status": {"confirmed": True, "block_height": 50, "block_time": 1000},
                     "vout": [{"scriptpubkey_address": "Laddr", "value": o["ltc_amount_sats"]}]}]
    await shop.housekeeping()
    cur = await shop.repo.get(o["id"])
    assert cur["status"] == m.PENDING_PAYMENT and cur["ltc_txid"] is None


async def test_expiry(shop):
    o = await shop.create_quote(42, SKU)
    shop.paypay.behavior = "mismatch"
    with pytest.raises(ShopError):
        await shop.pay_with_paypay(o["id"], 42, "https://pay.paypay.ne.jp/abcdefgh")
    await shop.repo.update(o["id"], payment_expires_at="2000-01-01T00:00:00+00:00")
    await shop.housekeeping()
    assert (await shop.repo.get(o["id"]))["status"] == m.EXPIRED


def test_ltc_find_payment():
    txs = [{"txid": "a", "status": {"confirmed": True, "block_height": 98, "block_time": 5},
            "vout": [{"scriptpubkey_address": "X", "value": 7}, {"scriptpubkey_address": "Y", "value": 1}]}]
    p = LtcClient.find_payment(txs, "X", 7, 100)
    assert p.txid == "a" and p.confirmations == 3
    assert LtcClient.find_payment(txs, "Y", 7, 100) is None
