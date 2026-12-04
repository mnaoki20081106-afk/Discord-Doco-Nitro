import json

import httpx
import pytest

from services.currency import eur_to_jpy
from services.decos import DecosClient, DecosError
from utils.parser import InvalidInputError, normalize_sku

SKU = "1207048049571139584"


@pytest.mark.parametrize("raw", [SKU, f" {SKU} ", f"https://discord.com/shop#itemSkuId={SKU}",
                                 f"<https://discord.com/shop#itemSkuId={SKU}>"])
def test_normalize_ok(raw):
    assert normalize_sku(raw) == SKU


@pytest.mark.parametrize("raw", ["", "abc", "https://discord.com/shop", "https://example.com/?itemSkuId=1"])
def test_normalize_ng(raw):
    with pytest.raises(InvalidInputError):
        normalize_sku(raw)


def test_currency():
    assert eur_to_jpy(1.45, 160, 0.15) == 267  # 1.45*160*1.15 = 266.8


def make_client(handler):
    c = DecosClient("deco_test")
    t = httpx.MockTransport(handler)
    c._api = httpx.AsyncClient(base_url="https://decos.gift", transport=t)
    c._public = httpx.AsyncClient(base_url="https://decos.gift", transport=t)
    return c


async def test_quote():
    def handler(req):
        assert req.url.path == "/api/v1/quote"
        assert json.loads(req.content) == {"links": SKU}
        return httpx.Response(200, json={"items": [{"sku": SKU, "name": "Some Decoration Name", "price": 1.45}]})

    q = await make_client(handler).quote(SKU)
    assert (q.name, q.price_eur) == ("Some Decoration Name", 1.45)


async def test_quote_errors():
    c = make_client(lambda req: httpx.Response(400, json={"err": "no valid items", "errors": [SKU]}))
    with pytest.raises(DecosError, match="取り扱い"):
        await c.quote(SKU)
    c = make_client(lambda req: httpx.Response(401, json={"err": "invalid api key"}))
    with pytest.raises(DecosError, match="invalid api key"):
        await c.quote(SKU)


async def test_order_and_poll(monkeypatch):
    import services.decos as d
    monkeypatch.setattr(d, "POLL_INTERVAL", 0)
    n = {"i": 0}

    def handler(req):
        if req.method == "POST" and req.url.path == "/api/v1/order":
            assert json.loads(req.content) == {"links": SKU}
            return httpx.Response(200, json={"order_id": "3f2a", "total": 1.21, "status": "paid"})
        assert req.url.path == "/api/v1/order/3f2a"
        n["i"] += 1
        if n["i"] < 3:
            return httpx.Response(200, json={"id": "3f2a", "status": "processing", "codes": [], "total": 1.21})
        return httpx.Response(200, json={"id": "3f2a", "status": "delivered",
                                         "codes": ["https://discord.gift/YJWx"], "total": 1.21})

    c = make_client(handler)
    oid = await c.create_order(SKU)
    assert oid == "3f2a"
    assert await c.get_gift_link(oid) == "https://discord.gift/YJWx"


async def test_order_failed(monkeypatch):
    c = make_client(lambda req: httpx.Response(200, json={"id": "x", "status": "failed", "codes": [], "total": 1}))
    with pytest.raises(DecosError, match="failed"):
        await c.get_gift_link("x")
    c = make_client(lambda req: httpx.Response(402, json={"err": "insufficient balance", "needed": 1.2}))
    with pytest.raises(DecosError, match="insufficient balance"):
        await c.create_order(SKU)


async def test_image_from_catalog():
    def handler(req):
        assert req.url.path == "/api/catalog" and req.url.params["q"] == "Earth"
        assert "X-API-Key" not in req.headers
        return httpx.Response(200, json={"items": [
            {"sku": SKU, "name": "Earth", "image": "https://cdn.discordapp.com/avatar-decoration-presets/a_x.png"}],
            "total": 1, "page": 1, "pages": 1})

    assert await make_client(handler).get_image_url(SKU, "Earth") == \
        "https://cdn.discordapp.com/avatar-decoration-presets/a_x.png"
    assert await make_client(handler).get_image_url("999", "Earth") is None
