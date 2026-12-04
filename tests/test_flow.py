"""パネル入力 → 確認 → 支払い → 自動仕入れ → DM納品 の流れ（テスト用の偽決済・偽Decos）。"""
import asyncio
import os
from datetime import datetime, timedelta, timezone

import httpx

import config
from bot.shop import Shop
from db import models as m
from db.orders import OrderRepo
from services.payment import PaymentProvider, PaymentRequest, PayPayProvider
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


class FakePayment(PaymentProvider):
    paid = False

    async def create(self, order_id, amount_jpy, description):
        return PaymentRequest("mp-" + order_id, "https://pay.example/x",
                              datetime.now(timezone.utc) + timedelta(minutes=30))

    async def is_paid(self, reference_id):
        return self.paid


def quote_handler(req):
    if req.url.path == "/api/catalog":
        return httpx.Response(200, json={"items": [{"sku": SKU, "name": "Deco", "image": "https://img/x.png"}]})
    if req.url.path == "/api/v1/order":
        return httpx.Response(200, json={"order_id": "abc", "total": 2.0, "status": "paid"})
    if req.url.path == "/api/v1/quote":
        return httpx.Response(200, json={"items": [{"sku": SKU, "name": "Deco", "price": 2.0}]})
    return httpx.Response(200, json={"ok": True})


async def make_shop(tmp_path, payment):
    os.environ.update(DISCORD_TOKEN="x", DECOS_API_KEY="deco_test", PANEL_CHANNEL_ID="1",
                      DATABASE_PATH=str(tmp_path / "t.db"))
    cfg = config.load_config()
    repo = OrderRepo(cfg.database_path)
    await repo.connect()
    return Shop(FakeBot(), cfg, repo, make_client(quote_handler), payment)


async def test_auto_flow(tmp_path):
    pay = FakePayment()
    shop = await make_shop(tmp_path, pay)

    async def fake_link(decos_order_id):
        return "https://discord.gift/TEST"
    shop.decos.get_gift_link = fake_link

    order, image = await shop.create_quote(42, SKU)
    assert order["price_jpy"] == 368 and image == "https://img/x.png"
    await shop.confirm(order["id"], 42)
    assert (await shop.repo.get(order["id"]))["status"] == m.PENDING_PAYMENT

    await shop.housekeeping()  # 未払い
    assert (await shop.repo.get(order["id"]))["status"] == m.PENDING_PAYMENT
    pay.paid = True
    await shop.housekeeping()  # 入金検知 → 自動仕入れ
    for _ in range(50):
        if (await shop.repo.get(order["id"]))["status"] == m.DELIVERED:
            break
        await asyncio.sleep(0.02)
    o = await shop.repo.get(order["id"])
    assert o["decos_order_id"] == "abc"
    assert o["status"] == m.DELIVERED and o["gift_link"] == "https://discord.gift/TEST"
    assert "discord.gift/TEST" in shop.bot.user.sent[-1][1]["embed"].description
    await shop.repo.close()


async def test_paypay_pending_cancels(tmp_path):
    shop = await make_shop(tmp_path, PayPayProvider("", "", "", 30))
    order, _ = await shop.create_quote(42, SKU)
    try:
        await shop.confirm(order["id"], 42)
    except Exception as e:
        assert "準備中" in str(e)
    assert (await shop.repo.get(order["id"]))["status"] == m.CANCELLED
    await shop.repo.close()
