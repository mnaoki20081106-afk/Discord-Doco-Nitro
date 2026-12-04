"""assets/emoji の GIF を Bot のアプリケーション絵文字として登録し、ボタン等で使う。"""
from __future__ import annotations

import logging
from pathlib import Path

import discord

log = logging.getLogger(__name__)

ASSET_DIR = Path(__file__).resolve().parent.parent / "assets" / "emoji"
# 絵文字名 -> ファイル
FILES = {"deco_paypay": "paypay.gif", "deco_ltc": "ltc.gif"}

_cache: dict[str, discord.Emoji] = {}


async def load(client: discord.Client) -> None:
    """未登録ならアップロードし、登録済みなら再利用する。"""
    try:
        existing = {e.name: e for e in await client.fetch_application_emojis()}
    except discord.HTTPException as e:
        log.warning("アプリ絵文字の取得に失敗: %s", e)
        return
    for name, filename in FILES.items():
        emoji = existing.get(name)
        if emoji is None:
            try:
                emoji = await client.create_application_emoji(name=name, image=(ASSET_DIR / filename).read_bytes())
                log.info("アプリ絵文字を登録: %s", name)
            except (discord.HTTPException, OSError) as e:
                log.warning("アプリ絵文字の登録に失敗 %s: %s", name, e)
                continue
        _cache[name] = emoji


def paypay() -> discord.Emoji | str:
    return _cache.get("deco_paypay", "💴")


def ltc() -> discord.Emoji | str:
    return _cache.get("deco_ltc", "🪙")
