"""ユーザー入力 (SKU / Discord Shop URL) を SKU に正規化する。"""
from __future__ import annotations

import re

_SKU_RE = re.compile(r"^\d{17,20}$")
_URL_PARAM_RE = re.compile(r"itemSkuId=(\d{17,20})")
_URL_PATH_RE = re.compile(r"discord(?:app)?\.com/shop/(?:[^\s?#]*/)?(\d{17,20})")


class InvalidInputError(ValueError):
    pass


def normalize_sku(raw: str) -> str:
    """SKU ID または Discord Shop URL から SKU を取り出す。失敗時は InvalidInputError。"""
    text = (raw or "").strip().strip("<>")
    if not text:
        raise InvalidInputError("入力が空です。")
    if _SKU_RE.fullmatch(text):
        return text
    if "discord" in text and ("/shop" in text or "itemSkuId" in text):
        m = _URL_PARAM_RE.search(text) or _URL_PATH_RE.search(text)
        if m:
            return m.group(1)
        raise InvalidInputError("Discord Shop の URL から SKU を取り出せませんでした。")
    raise InvalidInputError(
        "SKU ID（17〜20桁の数字）または Discord Shop の URL を入力してください。\n"
        "例: `1207048049571139584` / `https://discord.com/shop#itemSkuId=1207048049571139584`"
    )
