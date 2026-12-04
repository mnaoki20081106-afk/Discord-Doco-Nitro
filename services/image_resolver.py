"""SKU -> デコ画像URL の解決。

優先順:
  1. ローカルマッピング (data/sku_images.json)
  2. Discord collectibles API (公開エンドポイント; 失敗しても無視)
  3. None (名前 + 価格のみで表示)
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

import httpx

log = logging.getLogger(__name__)

CDN = "https://cdn.discordapp.com"
DECO_URL = CDN + "/avatar-decoration-presets/{asset}.png?size=256&passthrough=true"
NAMEPLATE_URL = CDN + "/assets/collectibles/{asset}static.png"


class ImageResolver:
    def __init__(self, map_path: str, bot_token: str | None = None):
        self._path = Path(map_path)
        self._map: dict[str, Any] = {}
        self._cache: dict[str, tuple[float, str | None]] = {}
        self._http = httpx.AsyncClient(
            base_url="https://discord.com/api/v9",
            timeout=10.0,
            headers={"User-Agent": "DecoVendingBot/1.0"},
        )
        self.reload()

    def reload(self) -> None:
        if self._path.exists():
            try:
                self._map = json.loads(self._path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                log.warning("画像マッピング読込失敗: %s", e)
                self._map = {}

    def save_mapping(self, sku: str, value: str) -> None:
        self._map[sku] = value
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(self._map, ensure_ascii=False, indent=2), encoding="utf-8")
        self._cache.pop(sku, None)

    async def close(self) -> None:
        await self._http.aclose()

    @staticmethod
    def _from_mapping(value: Any) -> str | None:
        # 値は 完全URL / asset hash / {"type": "...", "asset": "..."} のいずれか
        if isinstance(value, str):
            if value.startswith("http"):
                return value
            return DECO_URL.format(asset=value)
        if isinstance(value, dict):
            if value.get("url"):
                return value["url"]
            asset = value.get("asset")
            if not asset:
                return None
            if value.get("type") == "nameplate":
                return NAMEPLATE_URL.format(asset=asset)
            return DECO_URL.format(asset=asset)
        return None

    async def resolve(self, sku: str) -> str | None:
        if sku in self._map:
            return self._from_mapping(self._map[sku])
        hit = self._cache.get(sku)
        if hit and time.monotonic() - hit[0] < 3600:
            return hit[1]
        url = await self._from_discord(sku)
        self._cache[sku] = (time.monotonic(), url)
        return url

    async def _from_discord(self, sku: str) -> str | None:
        try:
            r = await self._http.get(f"/collectibles-products/{sku}")
            if r.status_code != 200:
                return None
            data = r.json()
        except (httpx.HTTPError, ValueError):
            return None
        return self._extract(data)

    @staticmethod
    def _extract(data: Any) -> str | None:
        items = data.get("items") if isinstance(data, dict) else None
        for it in items or []:
            if not isinstance(it, dict):
                continue
            asset = it.get("asset")
            t = it.get("type")
            if asset and t in (0, None):  # avatar decoration
                return DECO_URL.format(asset=asset)
            if asset and t == 2:  # nameplate
                return NAMEPLATE_URL.format(asset=asset)
            if asset:
                return DECO_URL.format(asset=asset)
        return None
