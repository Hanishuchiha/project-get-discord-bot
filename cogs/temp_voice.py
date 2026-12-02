"""Auto-spawning temporary private preview voice & screen-share rooms."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from config import (
    BRAND_NAME,
    CAT_LIVE_DEMOS,
    CH_JOIN_PREVIEW_CALL,
    COLOR_CYAN,
    COLOR_EMERALD,
    COLOR_GOLD,
    ROLE_ACCESS_HIRE,
    ROLE_ACCESS_STORE,
    ROLE_FOUNDER,
    ROLE_MARKETPLACE_BOT,
    ROLE_VERIFIED_CLIENT,
    ROLE_VERIFIED_DEV,
    find_category,
    find_role,
    is_founder,
    safe_respond,
)
from database import TempVoiceRoomRecord

if TYPE_CHECKING:
    from main import OverworldBot

logger = logging.getLogger(__name__)

UNLOCK_VISIBLE_ROLES: tuple[str, ...] = (
    ROLE_ACCESS_HIRE,
    ROLE_ACCESS_STORE,
    ROLE_VERIFIED_CLIENT,
    ROLE_VERIFIED_DEV,
)


def build_temp_vc_embed(room: TempVoiceRoomRecord, owner_mention: str) -> discord.Embed:
    """Build the control-panel embed inside a temporary preview room's text chat."""
    status_badge = (
        "🔒 **Locked (Invite-Only)** — Only invited users & Founder can view/join"
        if room.is_locked
        else "🔓 **Unlocked (Verified & Access Members)** — Server buyers & devs can join"
    )
    embed = discord.Embed(
        title="🎬 Private Live Preview & Screen-Share Room",
        description=(
            f"**Host:** {owner_mention}\n"
            f"**Privacy Status:** {status_badge}\n\n"
            "Use the controls below to **invite a client or developer**, toggle room lock, "
            "or close the room. Empty rooms auto-delete automatically."
        ),
        color=COLOR_CYAN if room.is_locked else COLOR_EMERALD,
    )
    embed.set_footer(text=f"{BRAND_NAME} • 720p Screen-Share Enabled • Dual-Protection Live Proof")
    return embed


def build_temp_vc_view(channel_id: int, *, is_locked: bool) -> discord.ui.View:
    """Construct the control button view for a temporary preview room."""
    view = discord.ui.View(timeout=None)
    view.add_item(ToggleLockRoomButton(channel_id, is_locked=is_locked))
    view.add_item(InviteToRoomButton(channel_id))
    view.add_item(CloseRoomButton(channel_id))
    return view


# ---------------------------------------------------------------------------
# Ephemeral User-Select Invite Flow
# ---------------------------------------------------------------------------


class InviteUserSelect(discord.ui.UserSelect["InviteUserView"]):
    """User picker allowing the room host to grant access to up to 5 members."""

    def __init__(self, channel_id: int) -> None:
        super().__init__(
            placeholder="Select client(s) or developer(s) to invite...",
            min_values=1,
            max_values=5,
        )
        self.channel_id = channel_id

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await safe_respond(interaction, "Must be used inside a server.")
            return

        channel = interaction.guild.get_channel(self.channel_id)
        if not isinstance(channel, discord.VoiceChannel):
            await safe_respond(interaction, "This preview room no longer exists.")
            return

        invited_mentions: list[str] = []
        skipped: list[str] = []
        for selected in self.values:
            member = (
                selected
                if isinstance(selected, discord.Member)
                else interaction.guild.get_member(selected.id)
            )
            if member is None:
                skipped.append(selected.mention)
                continue
            try:
                await channel.set_permissions(
                    member,
                    view_channel=True,
                    connect=True,
                    speak=True,
                    stream=True,
                    read_message_history=True,
                    send_messages=True,
                    reason=f"Invited to preview room by {interaction.user}",
                )
                invited_mentions.append(member.mention)
            except discord.HTTPException as exc:
                logger.warning("Failed to invite member %s to VC %s: %s", member.id, channel.id, exc)
                skipped.append(member.mention)

        msg = ""
        if invited_mentions:
            msg += "✅ Granted preview room access to: " + ", ".join(invited_mentions)
            await channel.send(
                content=f"👋 {', '.join(invited_mentions)} — you've been invited to this live preview call by {interaction.user.mention}!"
            )
        if skipped:
            msg += ("\n" if msg else "") + "⚠️ Could not add: " + ", ".join(skipped)

        await interaction.response.edit_message(content=msg or "No members updated.", view=None)


class InviteUserView(discord.ui.View):
    """Ephemeral view holding the UserSelect for preview room invites."""

    def __init__(self, channel_id: int) -> None:
        super().__init__(timeout=120)
        self.add_item(InviteUserSelect(channel_id))


# ---------------------------------------------------------------------------
# Dynamic Control Buttons
# ---------------------------------------------------------------------------


class ToggleLockRoomButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"overworld:vc_toggle:(?P<channel_id>[0-9]+)",
):
    """Toggles lock/unlock state on a temporary preview voice channel."""

    def __init__(self, channel_id: int, *, is_locked: bool = True) -> None:
        super().__init__(
            discord.ui.Button(
                label="Unlock Room" if is_locked else "Lock Room",
                style=discord.ButtonStyle.secondary if is_locked else discord.ButtonStyle.primary,
                emoji="🔓" if is_locked else "🔒",
                custom_id=f"overworld:vc_toggle:{channel_id}",
            )
        )
        self.channel_id = channel_id

    @classmethod
    async def from_custom_id(
        cls,
        interaction: discord.Interaction,
        item: discord.ui.Button,
        match: re.Match[str],
    ) -> ToggleLockRoomButton:
        is_locked = (item.label or "").startswith("Unlock")
        return cls(int(match.group("channel_id")), is_locked=is_locked)

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await safe_respond(interaction, "This control can only be used inside a server.")
            return

        bot: OverworldBot = interaction.client  # type: ignore[assignment]
        room = await bot.db.get_temp_voice_room(self.channel_id)
        if room is None:
            await safe_respond(interaction, "This preview room is no longer tracked.")
            return
        if interaction.user.id != room.owner_id and not is_founder(interaction.user):
            await safe_respond(interaction, "Only the room host or `Founder` can lock or unlock this room.")
            return

        channel = interaction.guild.get_channel(self.channel_id)
        if not isinstance(channel, discord.VoiceChannel):
            await bot.db.delete_temp_voice_room(self.channel_id)
            await safe_respond(interaction, "Voice channel no longer exists.")
            return

        await interaction.response.defer(ephemeral=True)
        new_locked = not room.is_locked

        for role_name in UNLOCK_VISIBLE_ROLES:
            role = find_role(interaction.guild, role_name)
            if role is None:
                continue
            if new_locked:
                # Remove public-tier overwrites so only owner + explicitly invited members remain
                await channel.set_permissions(role, overwrite=None, reason="Locked preview room")
            else:
                await channel.set_permissions(
                    role,
                    view_channel=True,
                    connect=True,
                    speak=True,
                    stream=True,
                    reason="Unlocked preview room",
                )

        updated = await bot.db.set_temp_voice_locked(self.channel_id, new_locked)
        if updated and interaction.message:
            try:
                await interaction.message.edit(
                    embed=build_temp_vc_embed(updated, f"<@{updated.owner_id}>"),
                    view=build_temp_vc_view(self.channel_id, is_locked=updated.is_locked),
                )
            except discord.HTTPException:
                pass

        state_text = "🔒 **Locked** (invite-only)" if new_locked else "🔓 **Unlocked** (accessible to verified/access roles)"
        await safe_respond(interaction, f"Preview room is now {state_text}.")


class InviteToRoomButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"overworld:vc_invite:(?P<channel_id>[0-9]+)",
):
    """Opens an ephemeral user selector to invite clients/devs into a private preview room."""

    def __init__(self, channel_id: int) -> None:
        super().__init__(
            discord.ui.Button(
                label="Invite Client / Dev",
                style=discord.ButtonStyle.success,
                emoji="➕",
                custom_id=f"overworld:vc_invite:{channel_id}",
            )
        )
        self.channel_id = channel_id

    @classmethod
    async def from_custom_id(
        cls,
        interaction: discord.Interaction,
        item: discord.ui.Button,
        match: re.Match[str],
    ) -> InviteToRoomButton:
        return cls(int(match.group("channel_id")))

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await safe_respond(interaction, "This control can only be used inside a server.")
            return

        bot: OverworldBot = interaction.client  # type: ignore[assignment]
        room = await bot.db.get_temp_voice_room(self.channel_id)
        if room is None:
            await safe_respond(interaction, "This preview room is no longer active.")
            return
        if interaction.user.id != room.owner_id and not is_founder(interaction.user):
            await safe_respond(interaction, "Only the room host or `Founder` can invite members.")
            return

        await safe_respond(
            interaction,
            "Pick the client(s) or developer(s) to grant voice & screen-share access:",
            view=InviteUserView(self.channel_id),
            ephemeral=True,
        )


class CloseRoomButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"overworld:vc_close:(?P<channel_id>[0-9]+)",
):
    """Allows the host or Founder to close and delete a temporary preview room."""

    def __init__(self, channel_id: int) -> None:
        super().__init__(
            discord.ui.Button(
                label="Close Room",
                style=discord.ButtonStyle.danger,
                emoji="🗑️",
                custom_id=f"overworld:vc_close:{channel_id}",
            )
        )
        self.channel_id = channel_id

    @classmethod
    async def from_custom_id(
        cls,
        interaction: discord.Interaction,
        item: discord.ui.Button,
        match: re.Match[str],
    ) -> CloseRoomButton:
        return cls(int(match.group("channel_id")))

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await safe_respond(interaction, "This control can only be used inside a server.")
            return

        bot: OverworldBot = interaction.client  # type: ignore[assignment]
        room = await bot.db.get_temp_voice_room(self.channel_id)
        if room is None:
            await safe_respond(interaction, "This preview room is already closed.")
            return
        if interaction.user.id != room.owner_id and not is_founder(interaction.user):
            await safe_respond(interaction, "Only the room host or `Founder` can close this room.")
            return

        channel = interaction.guild.get_channel(self.channel_id)
        await interaction.response.send_message("🗑️ Closing preview room...", ephemeral=True)
        await bot.db.delete_temp_voice_room(self.channel_id)
        if isinstance(channel, discord.VoiceChannel):
            try:
                await channel.delete(reason=f"Closed by {interaction.user}")
            except discord.HTTPException:
                pass


class TempVoiceCog(commands.Cog):
    """Auto-spawns private locked screen-share preview rooms and deletes them when empty."""

    def __init__(self, bot: OverworldBot) -> None:
        self.bot = bot
        self._guild_locks: dict[int, asyncio.Lock] = {}

    def _get_lock(self, guild_id: int) -> asyncio.Lock:
        lock = self._guild_locks.get(guild_id)
        if lock is None:
            lock = asyncio.Lock()
            self._guild_locks[guild_id] = lock
        return lock

    async def cleanup_orphaned_rooms(self) -> None:
        """Delete any empty tracked temp preview VCs left behind across restarts."""
        rooms = await self.bot.db.list_temp_voice_rooms()
        for room in rooms:
            guild = self.bot.get_guild(room.guild_id)
            if guild is None:
                await self.bot.db.delete_temp_voice_room(room.channel_id)
                continue
            channel = guild.get_channel(room.channel_id)
            if not isinstance(channel, discord.VoiceChannel):
                await self.bot.db.delete_temp_voice_room(room.channel_id)
                continue
            if len(channel.members) == 0:
                try:
                    await channel.delete(reason="Startup cleanup of empty temporary preview room")
                except discord.HTTPException as exc:
                    logger.warning("Failed deleting orphaned VC %s: %s", room.channel_id, exc)
                await self.bot.db.delete_temp_voice_room(room.channel_id)

    async def _spawn_preview_room(
        self, member: discord.Member, trigger_channel: discord.VoiceChannel
    ) -> None:
        guild = member.guild
        category = trigger_channel.category or find_category(guild, CAT_LIVE_DEMOS)

        overwrites: dict[discord.Role | discord.Member, discord.PermissionOverwrite] = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False, connect=False),
            member: discord.PermissionOverwrite(
                view_channel=True,
                connect=True,
                speak=True,
                stream=True,
                move_members=True,
                mute_members=True,
                send_messages=True,
                read_message_history=True,
            ),
        }
        if guild.me:
            overwrites[guild.me] = discord.PermissionOverwrite(
                view_channel=True,
                connect=True,
                speak=True,
                stream=True,
                manage_channels=True,
                move_members=True,
                send_messages=True,
            )
        for role_name in (ROLE_FOUNDER, ROLE_MARKETPLACE_BOT):
            role = find_role(guild, role_name)
            if role:
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True,
                    connect=True,
                    speak=True,
                    stream=True,
                    manage_channels=True,
                    move_members=True,
                    send_messages=True,
                )

        safe_name = f"🎬 Preview • {member.display_name}"[:100]
        try:
            new_vc = await guild.create_voice_channel(
                name=safe_name,
                category=category,
                overwrites=overwrites,
                video_quality_mode=discord.VideoQualityMode.full,
                reason=f"Auto-spawned private preview room for {member}",
            )
        except discord.Forbidden:
            logger.error("Bot lacks Manage Channels permission in guild %s to spawn temp VC.", guild.id)
            return

        room = await self.bot.db.register_temp_voice_room(
            channel_id=new_vc.id,
            guild_id=guild.id,
            owner_id=member.id,
            is_locked=True,
        )

        try:
            await member.move_to(new_vc, reason="Moved into private preview call")
        except discord.HTTPException:
            # Member disconnected before move completed; clean up immediately
            await self.bot.db.delete_temp_voice_room(new_vc.id)
            try:
                await new_vc.delete(reason="Creator disconnected before entering preview room")
            except discord.HTTPException:
                pass
            return

        try:
            ctrl_msg = await new_vc.send(
                content=f"{member.mention}",
                embed=build_temp_vc_embed(room, member.mention),
                view=build_temp_vc_view(new_vc.id, is_locked=True),
            )
            await self.bot.db.set_temp_voice_control_message(new_vc.id, ctrl_msg.id)
        except discord.HTTPException as exc:
            logger.warning("Could not post control panel in temp VC %s: %s", new_vc.id, exc)

    async def _cleanup_if_empty(self, channel: discord.abc.GuildChannel) -> None:
        if not isinstance(channel, discord.VoiceChannel):
            return
        room = await self.bot.db.get_temp_voice_room(channel.id)
        if room is None:
            return
        if len(channel.members) > 0:
            return

        await self.bot.db.delete_temp_voice_room(channel.id)
        try:
            await channel.delete(reason="Temporary preview room empty")
        except discord.NotFound:
            pass
        except discord.HTTPException as exc:
            logger.warning("Failed deleting empty temp VC %s: %s", channel.id, exc)

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        if member.bot:
            return

        async with self._get_lock(member.guild.id):
            if (
                after.channel is not None
                and isinstance(after.channel, discord.VoiceChannel)
                and after.channel.name == CH_JOIN_PREVIEW_CALL
                and before.channel != after.channel
            ):
                await self._spawn_preview_room(member, after.channel)

            if before.channel is not None and before.channel != after.channel:
                await self._cleanup_if_empty(before.channel)


async def setup(bot: OverworldBot) -> None:
    await bot.add_cog(TempVoiceCog(bot))
