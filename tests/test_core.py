import asyncio
import json

import httpx
import pytest

from services.currency import eur_to_jpy
from services.decos import DecosClient, DecosError, InsufficientBalanceError
from utils.parser import InvalidInputError, normalize_sku

SKU = "1207048049571139584"


@pytest.mark.parametrize("raw", [
    SKU,
    f" {SKU} ",
    f"https://discord.com/shop#itemSkuId={SKU}",
    f"<https://discord.com/shop#itemSkuId={SKU}>",
    f"https://discord.com/shop/{SKU}",
    f"https://canary.discord.com/shop#itemSkuId={SKU}&foo=1",
])
def test_normalize_ok(raw):
    assert normalize_sku(raw) == SKU


@pytest.mark.parametrize("raw", ["", "abc", "12345", "https://discord.com/shop", "https://example.com/?itemSkuId=1"])
def test_normalize_ng(raw):
    with pytest.raises(InvalidInputError):
        normalize_sku(raw)


def test_currency():
    assert eur_to_jpy(1.45, 160, 0.15) == 267  # 1.45*160*1.15 = 266.8
    assert eur_to_jpy(1.0, 100, 0.0) == 100
    assert eur_to_jpy(0.1, 160, 0.15, min_jpy=100) == 100


def make_client(handler):
    c = DecosClient("deco_test", "https://decos.test", "/api/v1/order/{order_id}", "/api/v1/balance")
    c._http = httpx.AsyncClient(base_url="https://decos.test", transport=httpx.MockTransport(handler),
                                headers={"X-API-Key": "deco_test"})
    return c


async def test_quote_and_order_flow(monkeypatch):
    calls = {"status": 0}

    def handler(req: httpx.Request):
        assert req.headers["X-API-Key"] == "deco_test"
        if req.url.path == "/api/v1/quote":
            assert json.loads(req.content) == {"links": SKU}
            return httpx.Response(200, json={"items": [{"sku": SKU, "name": "Cool Deco", "price": 1.45}]})
        if req.url.path == "/api/v1/order":
            return httpx.Response(200, json={"order": {"id": "ord_1", "status": "processing"}})
        if req.url.path == "/api/v1/order/ord_1":
            calls["status"] += 1
            if calls["status"] < 2:
                return httpx.Response(200, json={"status": "processing", "items": [{"gift_link": None}]})
            return httpx.Response(200, json={"status": "completed", "items": [{"gift_link": "https://discord.gift/AbC123xyz"}]})
        if req.url.path == "/api/v1/balance":
            return httpx.Response(200, json={"balance": "42.5"})
        return httpx.Response(404)

    c = make_client(handler)
    q = await c.quote(SKU)
    assert (q.name, q.price_eur) == ("Cool Deco", 1.45)
    o = await c.create_order(SKU)
    assert o.order_id == "ord_1" and not o.gift_links
    link = await c.wait_for_gift_link(o, interval=0, timeout=5)
    assert link == "https://discord.gift/AbC123xyz"
    assert await c.get_balance() == 42.5


async def test_errors():
    def handler(req):
        if req.url.path == "/api/v1/quote":
            return httpx.Response(400, json={"error": "Unknown SKU"})
        return httpx.Response(402, json={"error": "Insufficient balance"})

    c = make_client(handler)
    with pytest.raises(DecosError, match="Unknown SKU"):
        await c.quote(SKU)
    with pytest.raises(InsufficientBalanceError):
        await c.create_order(SKU)
