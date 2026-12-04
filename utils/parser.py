"""ユーザー入力 (SKU / Discord Shop URL) を SKU に正規化する（設計書 3章）。"""
from __future__ import annotations

import re

_SKU_RE = re.compile(r"\d+")
_URL_SKU_RE = re.compile(r"itemSkuId=(\d+)")


class InvalidInputError(ValueError):
    pass


def normalize_sku(raw: str) -> str:
    text = (raw or "").strip().strip("<>")
    if _SKU_RE.fullmatch(text):
        return text
    m = _URL_SKU_RE.search(text)
    if text.startswith("https://discord.com/shop") and m:
        return m.group(1)
    raise InvalidInputError(
        "SKU ID または Discord Shop の URL を入力してください。\n"
        "例: `1207048049571139584` / `https://discord.com/shop#itemSkuId=1207048049571139584`"
    )
