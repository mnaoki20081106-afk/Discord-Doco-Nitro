"""LTC 受け取り。

- レート: CoinGecko  GET https://api.coingecko.com/api/v3/simple/price?ids=litecoin&vs_currencies=jpy
          -> {"litecoin": {"jpy": 6140.35}}
- 着金確認: litecoinspace.org（Esplora API）
    GET /api/address/{addr}       … 200 / 不正なアドレスは 400 "Invalid Litecoin address"
    GET /api/address/{addr}/txs   … [{"txid", "status": {"confirmed", "block_height", "block_time"},
                                      "vout": [{"scriptpubkey_address", "value"(litoshi)}]}]
    GET /api/blocks/tip/height    … 最新ブロック高
"""
from __future__ import annotations

import math
import secrets
from dataclasses import dataclass

import httpx

LITOSHI = 100_000_000
ESPLORA = "https://litecoinspace.org/api"
COINGECKO = "https://api.coingecko.com/api/v3/simple/price"


class LtcError(Exception):
    pass


@dataclass
class LtcPayment:
    txid: str
    confirmations: int
    block_time: int | None


class LtcClient:
    def __init__(self) -> None:
        self._http = httpx.AsyncClient(timeout=20.0)

    async def close(self) -> None:
        await self._http.aclose()

    async def _get(self, url: str, **params) -> httpx.Response:
        try:
            return await self._http.get(url, params=params or None)
        except httpx.HTTPError as e:
            raise LtcError(f"通信エラー ({e.__class__.__name__})") from None

    async def jpy_rate(self) -> float:
        r = await self._get(COINGECKO, ids="litecoin", vs_currencies="jpy")
        if r.status_code != 200:
            raise LtcError(f"LTCレート取得失敗 HTTP {r.status_code}")
        return float(r.json()["litecoin"]["jpy"])

    async def is_valid_address(self, address: str) -> bool:
        r = await self._get(f"{ESPLORA}/address/{address}")
        if r.status_code == 400:
            return False
        if r.status_code != 200:
            raise LtcError(f"アドレス確認失敗 HTTP {r.status_code}")
        return True

    @staticmethod
    def base_sats(price_jpy: int, rate_jpy: float) -> int:
        return math.ceil(price_jpy / rate_jpy * LITOSHI)

    @staticmethod
    def unique_offset() -> int:
        """同じアドレスで注文を区別するための端数（1〜9999 litoshi）。"""
        return secrets.randbelow(9999) + 1

    async def tip_height(self) -> int:
        r = await self._get(f"{ESPLORA}/blocks/tip/height")
        if r.status_code != 200:
            raise LtcError(f"ブロック高取得失敗 HTTP {r.status_code}")
        return int(r.text)

    async def address_txs(self, address: str) -> list[dict]:
        r = await self._get(f"{ESPLORA}/address/{address}/txs")
        if r.status_code != 200:
            raise LtcError(f"取引履歴取得失敗 HTTP {r.status_code}")
        return r.json()

    @staticmethod
    def find_payment(txs: list[dict], address: str, sats: int, tip: int) -> LtcPayment | None:
        """address 宛てにちょうど sats を送った取引を探す。"""
        for tx in txs:
            if any(o.get("scriptpubkey_address") == address and o.get("value") == sats for o in tx["vout"]):
                st = tx["status"]
                if st.get("confirmed"):
                    return LtcPayment(tx["txid"], tip - st["block_height"] + 1, st.get("block_time"))
                return LtcPayment(tx["txid"], 0, None)
        return None


def fmt_ltc(sats: int) -> str:
    return f"{sats / LITOSHI:.8f}"
