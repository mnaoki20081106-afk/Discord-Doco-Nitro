"""Decos.gift Reseller API クライアント。

レスポンス形式の揺れに耐えるよう、パースは寛容に実装している。
注文ステータス / 残高のパスは .env で変更可能。
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from typing import Any

import httpx

log = logging.getLogger(__name__)

GIFT_LINK_RE = re.compile(r"https?://(?:www\.)?discord(?:app)?\.(?:gift|com/gifts)/[A-Za-z0-9]+")


class DecosError(Exception):
    """Decos 呼び出しの失敗。retryable=True なら一時的エラー。"""

    def __init__(self, message: str, *, status: int | None = None, retryable: bool = False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


class InsufficientBalanceError(DecosError):
    pass


@dataclass
class QuoteItem:
    sku: str
    name: str
    price_eur: float
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class OrderResult:
    order_id: str | None
    status: str | None
    gift_links: list[str]
    failed: bool
    raw: Any


def _find_gift_links(obj: Any) -> list[str]:
    found: list[str] = []

    def walk(o: Any) -> None:
        if isinstance(o, str):
            found.extend(GIFT_LINK_RE.findall(o))
        elif isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(obj)
    return list(dict.fromkeys(found))


def _pick(d: dict[str, Any], *keys: str) -> Any:
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return None


_FAILED_STATES = {"failed", "error", "cancelled", "canceled", "refunded", "rejected"}


class DecosClient:
    def __init__(self, api_key: str, base_url: str, status_path: str, balance_path: str):
        self._status_path = status_path
        self._balance_path = balance_path
        self._http = httpx.AsyncClient(
            base_url=base_url,
            headers={"X-API-Key": api_key, "Content-Type": "application/json", "Accept": "application/json"},
            timeout=httpx.Timeout(30.0, connect=10.0),
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def _request(self, method: str, path: str, *, json: Any = None, retries: int = 2) -> Any:
        last: Exception | None = None
        for attempt in range(retries + 1):
            try:
                resp = await self._http.request(method, path, json=json)
            except httpx.HTTPError as e:
                last = DecosError(f"Decos への接続に失敗: {e.__class__.__name__}", retryable=True)
            else:
                if resp.status_code < 400:
                    try:
                        return resp.json()
                    except ValueError:
                        return {"text": resp.text}
                msg = self._error_message(resp)
                if resp.status_code == 402 or "balance" in msg.lower() or "insufficient" in msg.lower():
                    raise InsufficientBalanceError(msg, status=resp.status_code)
                if resp.status_code in (429,) or resp.status_code >= 500:
                    last = DecosError(msg, status=resp.status_code, retryable=True)
                else:
                    raise DecosError(msg, status=resp.status_code)
            if attempt < retries:
                await asyncio.sleep(2 * (attempt + 1))
        assert last is not None
        raise last

    @staticmethod
    def _error_message(resp: httpx.Response) -> str:
        try:
            data = resp.json()
            if isinstance(data, dict):
                m = _pick(data, "error", "message", "detail")
                if isinstance(m, dict):
                    m = _pick(m, "message", "detail") or str(m)
                if m:
                    return f"HTTP {resp.status_code}: {m}"
        except ValueError:
            pass
        return f"HTTP {resp.status_code}: {resp.text[:200]}"

    # ---- quote ----
    async def quote(self, sku: str) -> QuoteItem:
        data = await self._request("POST", "/api/v1/quote", json={"links": sku})
        items: list[dict[str, Any]] = []
        if isinstance(data, dict):
            raw_items = _pick(data, "items", "quotes", "results", "data")
            if isinstance(raw_items, list):
                items = [i for i in raw_items if isinstance(i, dict)]
            elif isinstance(raw_items, dict):
                items = [raw_items]
            elif _pick(data, "price", "price_eur"):
                items = [data]
        elif isinstance(data, list):
            items = [i for i in data if isinstance(i, dict)]

        item = next((i for i in items if str(_pick(i, "sku", "sku_id", "skuId", "id")) == sku), None)
        if item is None and len(items) == 1:
            item = items[0]
        if item is None:
            raise DecosError("この商品は見つからないか、現在取り扱いできません。")
        if _pick(item, "error", "unavailable") or item.get("available") is False:
            raise DecosError(f"この商品は購入できません: {_pick(item, 'error', 'reason') or '取り扱い不可'}")

        price = _pick(item, "price", "price_eur", "priceEur", "cost", "amount")
        try:
            price_eur = float(price)
        except (TypeError, ValueError):
            raise DecosError("価格を取得できませんでした。") from None
        if price_eur <= 0:
            raise DecosError("価格が不正です。")
        name = str(_pick(item, "name", "title", "item_name") or f"SKU {sku}")
        return QuoteItem(sku=sku, name=name, price_eur=price_eur, raw=item)

    # ---- order ----
    def _parse_order(self, data: Any) -> OrderResult:
        order_id = status = None
        if isinstance(data, dict):
            src = data.get("order") if isinstance(data.get("order"), dict) else data
            oid = _pick(src, "order_id", "orderId", "id")
            order_id = str(oid) if oid is not None else None
            st = _pick(src, "status", "state")
            status = str(st).lower() if st is not None else None
        links = _find_gift_links(data)
        return OrderResult(
            order_id=order_id,
            status=status,
            gift_links=links,
            failed=status in _FAILED_STATES,
            raw=data,
        )

    async def create_order(self, sku: str) -> OrderResult:
        # 注文は二重課金防止のためリトライしない
        data = await self._request("POST", "/api/v1/order", json={"links": sku}, retries=0)
        return self._parse_order(data)

    async def get_order(self, order_id: str) -> OrderResult:
        path = self._status_path.format(order_id=order_id)
        data = await self._request("GET", path)
        return self._parse_order(data)

    async def wait_for_gift_link(self, order: OrderResult, interval: int, timeout: int) -> str:
        """ギフトリンクが出るまでポーリングする。"""
        if order.gift_links:
            return order.gift_links[0]
        if not order.order_id:
            raise DecosError("Decos の注文IDが取得できず、ギフトリンクを追跡できません。")
        elapsed = 0
        while elapsed < timeout:
            await asyncio.sleep(interval)
            elapsed += interval
            try:
                cur = await self.get_order(order.order_id)
            except DecosError as e:
                if e.retryable:
                    log.warning("Decos status poll 一時エラー: %s", e)
                    continue
                raise
            if cur.gift_links:
                return cur.gift_links[0]
            if cur.failed:
                raise DecosError(f"Decos 側で注文が失敗しました (status={cur.status})")
        raise DecosError("ギフトリンクの生成がタイムアウトしました。", retryable=True)

    # ---- balance ----
    async def get_balance(self) -> float | None:
        try:
            data = await self._request("GET", self._balance_path)
        except DecosError as e:
            log.warning("残高取得失敗: %s", e)
            return None
        if isinstance(data, dict):
            v = _pick(data, "balance", "balance_eur", "eur", "amount")
            if isinstance(v, dict):
                v = _pick(v, "eur", "EUR", "amount")
            try:
                return float(v)
            except (TypeError, ValueError):
                return None
        if isinstance(data, (int, float)):
            return float(data)
        return None
