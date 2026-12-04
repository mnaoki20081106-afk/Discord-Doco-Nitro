"""Decos.gift API クライアント。

仕様: https://decos.gift/docs , https://decos.gift/llms.txt
  - POST /api/v1/quote            {"links"} -> {"items": [{"sku","name","price"}], "total", "errors"}
  - POST /api/v1/order            {"links"} -> {"order_id","total","status":"paid"}
  - GET  /api/v1/order/{order_id} -> {"id","status","codes","total"}
      status: paid / processing / delivered / partial / failed（後ろ3つが終端）
  - エラー: 非2xx + {"err": "..."}（402 insufficient balance, 429 slow down, 503 maintenance ...）
  - 金額は EUR

画像: 公開カタログ（認証不要）
  - GET /api/catalog?q=<名前>&kind=&sort=&page=1&size=24 -> {"items": [{"sku","name","image",...}]}
    ※ q は商品名で検索（SKUでは検索できない）
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

import httpx

from config import DECOS_BASE_URL

log = logging.getLogger(__name__)

POLL_INTERVAL = 2           # ドキュメント推奨: 約2秒ごと
POLL_TIMEOUT = 30 * 60      # 単一キューで処理されるため長めに待つ
TERMINAL = ("delivered", "partial", "failed")


class DecosError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass
class QuoteItem:
    sku: str
    name: str
    price_eur: float


class DecosClient:
    def __init__(self, api_key: str):
        self._api = httpx.AsyncClient(
            base_url=DECOS_BASE_URL,
            headers={"X-API-Key": api_key, "Content-Type": "application/json"},
            timeout=30.0,
        )
        self._public = httpx.AsyncClient(base_url=DECOS_BASE_URL, timeout=15.0)

    async def close(self) -> None:
        await self._api.aclose()
        await self._public.aclose()

    async def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        try:
            resp = await self._api.request(method, path, json=body)
        except httpx.HTTPError as e:
            raise DecosError(f"Decos への接続に失敗しました ({e.__class__.__name__})") from None
        if resp.status_code >= 400:
            try:
                err = resp.json().get("err", "")
            except ValueError:
                err = resp.text[:200]
            raise DecosError(f"{resp.status_code} {err}", status=resp.status_code)
        return resp.json()

    async def quote(self, sku: str) -> QuoteItem:
        try:
            data = await self._call("POST", "/api/v1/quote", {"links": sku})
        except DecosError as e:
            if e.status == 400:
                raise DecosError("この商品は取り扱いがありません。", 400) from None
            raise
        for item in data["items"]:
            if item["sku"] == sku:
                return QuoteItem(sku=sku, name=item["name"], price_eur=float(item["price"]))
        raise DecosError("この商品は取り扱いがありません。")

    async def create_order(self, sku: str) -> str:
        """発注（残高から引き落とし）。order_id を返す。"""
        data = await self._call("POST", "/api/v1/order", {"links": sku})
        return data["order_id"]

    async def get_gift_link(self, order_id: str) -> str:
        """status が終端になるまでポーリングしてギフトリンクを返す。"""
        waited = 0
        while waited < POLL_TIMEOUT:
            try:
                data = await self._call("GET", f"/api/v1/order/{order_id}")
            except DecosError as e:
                if e.status in (429, 503) or e.status is None:  # レート制限・メンテ・通信エラーは待って再取得
                    await asyncio.sleep(10)
                    waited += 10
                    continue
                raise
            status = data["status"]
            if status in TERMINAL:
                if data["codes"]:
                    return data["codes"][0]
                raise DecosError(f"Decos 注文が失敗しました（status={status}、残高は自動返金）")
            await asyncio.sleep(POLL_INTERVAL)
            waited += POLL_INTERVAL
        raise DecosError(f"ギフトリンクの生成がタイムアウトしました（order_id={order_id}）")

    async def get_image_url(self, sku: str, name: str) -> str | None:
        """公開カタログを商品名で検索し、SKU が一致する商品の画像URLを返す。"""
        try:
            resp = await self._public.get(
                "/api/catalog", params={"q": name, "kind": "", "sort": "", "page": 1, "size": 24})
            resp.raise_for_status()
            items = resp.json()["items"]
        except (httpx.HTTPError, ValueError, KeyError) as e:
            log.warning("カタログ取得失敗 sku=%s: %s", sku, e)
            return None
        for item in items:
            if item.get("sku") == sku:
                return item.get("image")
        return None
