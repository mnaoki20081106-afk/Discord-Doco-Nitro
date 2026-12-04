"""Shop の一連のフロー (manual 支払い) を偽の Discord / Decos で通す。"""
import asyncio
from dataclasses import replace

import httpx
import pytest

import config
from bot.shop import Shop, ShopError
from db import models as m
from db.orders import OrderRepo
from services.image_resolver import ImageResolver
from services.payment import build_provider
from tests.test_core import SKU, make_client


class FakeUser:
    def __init__(self, closed=False):
        self.sent = []
        self.closed = closed

    async def send(self, content=None, **kw):
        if self.closed:
            import discord
            raise discord.Forbidden(type("R", (), {"status": 403, "reason": "x"})(), "closed")
        self.sent.append((content, kw))


class FakeBot:
    def __init__(self, user):
        self.user = user
        self.admin = FakeUser()

    def get_user(self, _):
        return self.user

    def get_channel(self, _):
        return self.admin


def cfg(tmp_path):
    import os
    os.environ.update(DISCORD_TOKEN="x", DECOS_API_KEY="deco_test")
    c = config.load_config()
    return replace(c, database_path=str(tmp_path / "t.db"), image_map_path=str(tmp_path / "img.json"),
                   admin_channel_id=1, decos_poll_interval=0, payment_provider="manual")


def decos_handler(req: httpx.Request):
    p = req.url.path
    if p == "/api/v1/quote":
        return httpx.Response(200, json={"items": [{"sku": SKU, "name": "Cool Deco", "price": 2.0}]})
    if p == "/api/v1/order":
        return httpx.Response(200, json={"id": "o9", "status": "pending"})
    if p == "/api/v1/order/o9":
        return httpx.Response(200, json={"status": "done", "gifts": ["https://discord.gift/ZZZ999"]})
    if p == "/api/v1/balance":
        return httpx.Response(200, json={"balance": 100})
    return httpx.Response(404)


async def build(tmp_path, user):
    c = cfg(tmp_path)
    repo = OrderRepo(c.database_path)
    await repo.connect()
    images = ImageResolver(c.image_map_path)
    images.save_mapping(SKU, "a_abc")
    shop = Shop(FakeBot(user), c, repo, make_client(decos_handler), images, build_provider(c))
    return shop


async def test_full_manual_flow(tmp_path):
    user = FakeUser()
    shop = await build(tmp_path, user)
    o = await shop.create_quote(42, f"https://discord.com/shop#itemSkuId={SKU}")
    assert o["status"] == m.PENDING_CONFIRM and o["price_jpy"] == 368  # 2*160*1.15
    assert "a_abc" in o["image_url"]

    with pytest.raises(ShopError):
        await shop.confirm(o["id"], 999)  # 他人
    await shop.confirm(o["id"], 42)
    assert (await shop.repo.get(o["id"]))["status"] == m.PENDING_PAYMENT
    assert "368" in user.sent[-1][1]["embed"].description

    await shop.report_payment(o["id"], 42)
    assert (await shop.repo.get(o["id"]))["status"] == m.PAYMENT_REPORTED
    assert shop.bot.admin.sent  # 管理者に承認依頼

    await shop.approve_payment(o["id"], 1)
    with pytest.raises(ShopError):
        await shop.approve_payment(o["id"], 1)  # 二重承認不可
    for _ in range(50):
        if (await shop.repo.get(o["id"]))["status"] == m.DELIVERED:
            break
        await asyncio.sleep(0.02)
    final = await shop.repo.get(o["id"])
    assert final["status"] == m.DELIVERED
    assert final["gift_link"] == "https://discord.gift/ZZZ999"
    assert final["decos_order_id"] == "o9"
    assert "ZZZ999" in user.sent[-1][1]["embed"].description
    await shop.repo.close()


async def test_dm_closed_cancels(tmp_path):
    shop = await build(tmp_path, FakeUser(closed=True))
    o = await shop.create_quote(42, SKU)
    with pytest.raises(ShopError, match="DM"):
        await shop.confirm(o["id"], 42)
    assert (await shop.repo.get(o["id"]))["status"] == m.CANCELLED
    await shop.repo.close()


async def test_expiry(tmp_path):
    user = FakeUser()
    shop = await build(tmp_path, user)
    o = await shop.create_quote(42, SKU)
    await shop.confirm(o["id"], 42)
    await shop.repo.update(o["id"], payment_expires_at="2000-01-01T00:00:00+00:00")
    await shop.housekeeping()
    assert (await shop.repo.get(o["id"]))["status"] == m.EXPIRED
    await shop.repo.close()
