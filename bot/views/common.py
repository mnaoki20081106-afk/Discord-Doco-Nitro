from __future__ import annotations

from typing import TYPE_CHECKING

import discord

if TYPE_CHECKING:
    from bot.shop import Shop

OID = r"D[0-9A-F]{8}"


def shop_of(interaction: discord.Interaction) -> "Shop":
    return interaction.client.shop  # type: ignore[attr-defined]


async def reply(interaction: discord.Interaction, content: str | None = None, **kwargs) -> None:
    """応答済みかどうかに関係なくエフェメラルで返す。"""
    kwargs.setdefault("ephemeral", True)
    if interaction.response.is_done():
        await interaction.followup.send(content, **kwargs)
    else:
        await interaction.response.send_message(content, **kwargs)
