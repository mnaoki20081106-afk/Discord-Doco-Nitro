"""管理者チャンネルの入金承認 / 否認ボタン。"""
from __future__ import annotations

import re

import discord

from bot.shop import COLOR_ERR, COLOR_OK, ShopError

from .common import OID, shop_of


def is_admin(interaction: discord.Interaction) -> bool:
    shop = shop_of(interaction)
    member = interaction.user
    if not isinstance(member, discord.Member):
        return False
    if member.guild_permissions.manage_guild:
        return True
    rid = shop.cfg.admin_role_id
    return bool(rid and any(r.id == rid for r in member.roles))


class RejectModal(discord.ui.Modal, title="入金を否認"):
    reason = discord.ui.TextInput(label="理由（ユーザーに通知されます）", default="入金が確認できませんでした",
                                  max_length=200)

    def __init__(self, oid: str, message: discord.Message | None):
        super().__init__()
        self.oid = oid
        self.message = message

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            await shop_of(interaction).reject_payment(self.oid, interaction.user.id, str(self.reason))
        except ShopError as e:
            await interaction.response.send_message(f"❌ {e}", ephemeral=True)
            return
        await interaction.response.send_message(f"注文 `{self.oid}` を否認しました。", ephemeral=True)
        if self.message:
            await _stamp(self.message, f"❌ 否認: {interaction.user.mention}（{self.reason}）", COLOR_ERR)


async def _stamp(message: discord.Message, text: str, color: int) -> None:
    emb = message.embeds[0] if message.embeds else discord.Embed()
    emb.color = color
    emb.add_field(name="処理結果", value=text, inline=False)
    try:
        await message.edit(embed=emb, view=None)
    except discord.HTTPException:
        pass


class AdminReviewButton(discord.ui.DynamicItem[discord.ui.Button], template=rf"adm:(?P<act>ok|ng):(?P<oid>{OID})"):
    def __init__(self, act: str, oid: str):
        if act == "ok":
            btn = discord.ui.Button(label="入金確認OK（仕入れ実行）", style=discord.ButtonStyle.success,
                                    custom_id=f"adm:ok:{oid}")
        else:
            btn = discord.ui.Button(label="否認", style=discord.ButtonStyle.danger, custom_id=f"adm:ng:{oid}")
        super().__init__(btn)
        self.act = act
        self.oid = oid

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str]):
        return cls(match["act"], match["oid"])

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not is_admin(interaction):
            await interaction.response.send_message("管理者のみ操作できます。", ephemeral=True)
            return False
        return True

    async def callback(self, interaction: discord.Interaction) -> None:
        if self.act == "ng":
            await interaction.response.send_modal(RejectModal(self.oid, interaction.message))
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await shop_of(interaction).approve_payment(self.oid, interaction.user.id)
        except ShopError as e:
            await interaction.followup.send(f"❌ {e}", ephemeral=True)
            return
        if interaction.message:
            await _stamp(interaction.message, f"✅ 承認: {interaction.user.mention} → 仕入れ開始", COLOR_OK)
        await interaction.followup.send(f"注文 `{self.oid}` を承認しました。仕入れを開始します。", ephemeral=True)


def admin_review_view(oid: str) -> discord.ui.View:
    v = discord.ui.View(timeout=None)
    v.add_item(AdminReviewButton("ok", oid))
    v.add_item(AdminReviewButton("ng", oid))
    return v
