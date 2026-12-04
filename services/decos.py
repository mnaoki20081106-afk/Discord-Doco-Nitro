"""Decos.gift Reseller API クライアント（設計書 4.1章）。

設計書に仕様があるもの:
  - POST /api/v1/quote  {"links": ...} -> {"items": [{"sku", "name", "price"}]}
  - POST /api/v1/order  {"links": ...}

仕様待ち（API情報を受け取り次第実装）:
  - /order のレスポンス形式
  - ギフトリンク取得（ステータス確認）方法
  - デコ画像の取得方法
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from config import DECOS_BASE_URL


class DecosError(Exception):
    pass


class DecosSpecPending(NotImplementedError):
    """API仕様未確定の箇所。"""


@dataclass
class QuoteItem:
    sku: str
    name: str
    price_eur: float


class DecosClient:
    def __init__(self, api_key: str):
        self._http = httpx.AsyncClient(
            base_url=DECOS_BASE_URL,
            headers={"X-API-Key": api_key, "Content-Type": "application/json"},
            timeout=30.0,
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def _post(self, path: str, body: dict[str, Any]) -> Any:
        try:
            resp = await self._http.post(path, json=body)
        except httpx.HTTPError as e:
            raise DecosError(f"Decos への接続に失敗しました ({e.__class__.__name__})") from None
        if resp.status_code >= 400:
            raise DecosError(f"Decos HTTP {resp.status_code}: {resp.text[:200]}")
        return resp.json()

    async def quote(self, sku: str) -> QuoteItem:
        data = await self._post("/api/v1/quote", {"links": sku})
        for item in data.get("items", []):
            if str(item.get("sku")) == sku:
                return QuoteItem(sku=sku, name=item["name"], price_eur=float(item["price"]))
        raise DecosError("この商品は取り扱いがありません。")

    async def create_order(self, sku: str) -> Any:
        """発注する。残高から即時引き落とし。レスポンスはそのまま返す。"""
        return await self._post("/api/v1/order", {"links": sku})

    async def get_gift_link(self, order_response: Any) -> str:
        """発注レスポンスからギフトリンクを取得するまで待つ。"""
        raise DecosSpecPending("Decos 注文レスポンス / ギフトリンク取得APIの仕様待ち")

    async def get_image_url(self, sku: str) -> str | None:
        """decos.gift からデコ画像を取得する。"""
        raise DecosSpecPending("decos.gift 画像取得の仕様待ち")
