import json

import httpx
import pytest

from services.currency import eur_to_jpy
from services.decos import DecosClient, DecosError, DecosSpecPending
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
    c._http = httpx.AsyncClient(base_url="https://decos.gift", transport=httpx.MockTransport(handler))
    return c


async def test_quote():
    def handler(req):
        assert req.url.path == "/api/v1/quote"
        assert json.loads(req.content) == {"links": SKU}
        return httpx.Response(200, json={"items": [{"sku": SKU, "name": "Some Decoration Name", "price": 1.45}]})

    q = await make_client(handler).quote(SKU)
    assert (q.name, q.price_eur) == ("Some Decoration Name", 1.45)


async def test_quote_errors():
    c = make_client(lambda req: httpx.Response(400, text="bad"))
    with pytest.raises(DecosError):
        await c.quote(SKU)
    c = make_client(lambda req: httpx.Response(200, json={"items": []}))
    with pytest.raises(DecosError):
        await c.quote(SKU)


async def test_pending_specs():
    c = make_client(lambda req: httpx.Response(200, json={}))
    with pytest.raises(DecosSpecPending):
        await c.get_gift_link({})
    with pytest.raises(DecosSpecPending):
        await c.get_image_url(SKU)
