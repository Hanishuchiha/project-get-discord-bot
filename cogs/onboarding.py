"""Discord Native Server Onboarding & optional fallback role-customizer cog."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Optional

import discord
from discord import app_commands
from discord.ext import commands

from config import (
    ALL_EXPERIENCE_ROLES,
    ALL_NICHE_ROLES,
    ALL_SELF_ASSIGNABLE_ROLES,
    BRAND_NAME,
    CH_AFFILIATE_HUB,
    CH_APPLY_AS_DEV,
    CH_COMMERCIAL_STOREFRONT,
    CH_COMMUNITY_LOUNGE,
    CH_COMPLETED_ORDERS,
    CH_DEV_PORTFOLIOS,
    CH_ESCROW_AND_SAFETY,
    CH_FREE_OPEN_SOURCE,
    CH_GENERAL_COMMUNITY,
    CH_HOW_TO_EARN,
    CH_JOIN_PREVIEW_CALL,
    CH_PRODUCT_SUPPORT_FORUM,
    CH_PROMO_MEDIA_KIT,
    CH_RELEASES_AND_UPDATES,
    CH_REQUEST_A_BUILD,
    CH_SHOWCASE_STAGE,
    CH_WELCOME_AND_RULES,
    COLOR_CYAN,
    EXPERIENCE_ROLE_OPTIONS,
    NICHE_ROLE_OPTIONS,
    ROLE_ACCESS_EARN,
    ROLE_ACCESS_HIRE,
    ROLE_ACCESS_STORE,
    ROLE_FOUNDER,
    find_channel_any,
    find_role,
    is_founder,
    safe_respond,
)

if TYPE_CHECKING:
    from main import OverworldBot

logger = logging.getLogger(__name__)

EXPERIENCE_VALUE_TO_ROLE = {item["value"]: item["role"] for item in EXPERIENCE_ROLE_OPTIONS}
NICHE_VALUE_TO_ROLE = {item["value"]: item["role"] for item in NICHE_ROLE_OPTIONS}


def _resolve_channels(guild: discord.Guild, names: tuple[str, ...]) -> list[discord.abc.GuildChannel]:
    channels: list[discord.abc.GuildChannel] = []
    for name in names:
        ch = find_channel_any(guild, name)
        if ch is not None:
            channels.append(ch)
        else:
            logger.warning("Onboarding channel '%s' not found in guild '%s'.", name, guild.name)
    return channels


def _resolve_roles(guild: discord.Guild, names: tuple[str, ...]) -> list[discord.Role]:
    roles: list[discord.Role] = []
    for name in names:
        role = find_role(guild, name)
        if role is not None:
            roles.append(role)
        else:
            logger.warning("Onboarding role '%s' not found in guild '%s'.", name, guild.name)
    return roles


def build_native_onboarding_payload(
    guild: discord.Guild,
    brand_name: str = BRAND_NAME,
) -> tuple[list[discord.abc.GuildChannel], list[discord.OnboardingPrompt]]:
    """Build Discord's native Server Onboarding default channels and prompts."""
    default_channels = _resolve_channels(
        guild,
        (CH_WELCOME_AND_RULES, CH_ESCROW_AND_SAFETY, CH_RELEASES_AND_UPDATES),
    )

    store_channels = _resolve_channels(
        guild,
        (
            CH_FREE_OPEN_SOURCE,
            CH_COMMERCIAL_STOREFRONT,
            CH_PRODUCT_SUPPORT_FORUM,
            CH_GENERAL_COMMUNITY,
            CH_SHOWCASE_STAGE,
            CH_COMMUNITY_LOUNGE,
        ),
    )
    hire_channels = _resolve_channels(
        guild,
        (
            CH_REQUEST_A_BUILD,
            CH_DEV_PORTFOLIOS,
            CH_COMPLETED_ORDERS,
            CH_APPLY_AS_DEV,
            CH_JOIN_PREVIEW_CALL,
        ),
    )
    earn_channels = _resolve_channels(
        guild,
        (CH_HOW_TO_EARN, CH_PROMO_MEDIA_KIT, CH_AFFILIATE_HUB),
    )

    experience_prompt = discord.OnboardingPrompt(
        type=discord.OnboardingPromptType.multiple_choice,
        title=f"What brings you to {brand_name}? (Choose your spaces)",
        single_select=False,
        required=True,
        in_onboarding=True,
        options=[
            discord.OnboardingPromptOption(
                title="Store & Tools",
                emoji="🛒",
                description="Free open-source utilities, paid releases, support & live demos",
                roles=_resolve_roles(guild, (ROLE_ACCESS_STORE,)),
                channels=store_channels,
            ),
            discord.OnboardingPromptOption(
                title="Hire Builders",
                emoji="🛠️",
                description="Custom build tickets, vetted dev portfolios, vouches & preview calls",
                roles=_resolve_roles(guild, (ROLE_ACCESS_HIRE,)),
                channels=hire_channels,
            ),
            discord.OnboardingPromptOption(
                title="Earn 15% Affiliate Rev-Share",
                emoji="💸",
                description="15% commission guide, promo media kit & affiliate leaderboard",
                roles=_resolve_roles(guild, (ROLE_ACCESS_EARN,)),
                channels=earn_channels,
            ),
        ],
    )

    niche_options = [
        discord.OnboardingPromptOption(
            title=item["label"],
            emoji=item["emoji"],
            description=item["description"][:100],
            roles=_resolve_roles(guild, (item["role"],)),
        )
        for item in NICHE_ROLE_OPTIONS
    ]
    niche_prompt = discord.OnboardingPrompt(
        type=discord.OnboardingPromptType.multiple_choice,
        title="Which tech niches & release pings interest you? (Optional)",
        single_select=False,
        required=False,
        in_onboarding=True,
        options=niche_options,
    )

    return default_channels, [experience_prompt, niche_prompt]


async def _sync_role_group(
    member: discord.Member,
    group_roles: tuple[str, ...],
    selected_role_names: set[str],
    *,
    reason: str,
) -> tuple[list[str], list[str], list[str]]:
    """Sync a member's roles within a controlled group; returns (added, removed, warnings)."""
    guild = member.guild
    bot_member = guild.me
    bot_top_pos = bot_member.top_role.position if bot_member else 0
    is_owner_bot = bot_member is not None and bot_member.id == guild.owner_id

    to_add: list[discord.Role] = []
    to_remove: list[discord.Role] = []
    warnings: list[str] = []

    current_role_ids = {r.id for r in member.roles}

    for role_name in group_roles:
        role = find_role(guild, role_name)
        if role is None:
            warnings.append(f"Role `{role_name}` was not found on the server.")
            continue
        if role.managed or (not is_owner_bot and role.position >= bot_top_pos):
            warnings.append(
                f"Cannot modify `{role.name}` because it sits above the bot's highest role."
            )
            continue

        should_have = role_name in selected_role_names
        currently_has = role.id in current_role_ids
        if should_have and not currently_has:
            to_add.append(role)
        elif not should_have and currently_has:
            to_remove.append(role)

    if to_add:
        await member.add_roles(*to_add, reason=reason)
    if to_remove:
        await member.remove_roles(*to_remove, reason=reason)

    return ([r.name for r in to_add], [r.name for r in to_remove], warnings)


def build_onboarding_embed(brand_name: str = BRAND_NAME) -> discord.Embed:
    """Build an optional fallback role-customizer embed if deployed manually."""
    embed = discord.Embed(
        title=f"🎛️ Customize Your {brand_name} Experience",
        description=(
            "Select the spaces you want to unlock and optional niche ping tags below. "
            "You can also adjust these anytime under **Channels & Roles** at the top of the server."
        ),
        color=COLOR_CYAN,
    )
    embed.add_field(
        name="1️⃣ Experience Access (Choose Any)",
        value=(
            "🛒 **Store & Tools** — Unlock free open-source tools, paid storefront & support forum\n"
            "🛠️ **Hire Builders** — Unlock custom build requests, dev portfolios & vouches\n"
            "💸 **Earn 15%** — Unlock the 15% affiliate guide, promo media kit & leaderboard"
        ),
        inline=False,
    )
    embed.add_field(
        name="2️⃣ Tech & Niche Pings (Optional)",
        value=(
            "⛏️ **Minecraft & Plugins** • 🌐 **Web & Apps**\n"
            "🤖 **AI & n8n Automations** • 🎮 **Game Assets & 3D**"
        ),
        inline=False,
    )
    embed.set_footer(text=f"{brand_name} • Instant role-based channel access")
    return embed


class ExperienceSelect(discord.ui.Select["OnboardingView"]):
    """Multi-select dropdown for unlocking Experience Access roles."""

    def __init__(self) -> None:
        options = [
            discord.SelectOption(
                label=item["label"],
                value=item["value"],
                description=item["description"],
                emoji=item["emoji"],
            )
            for item in EXPERIENCE_ROLE_OPTIONS
        ]
        super().__init__(
            custom_id="pget:onboarding:experience",
            placeholder="Step 1: Select experiences to unlock...",
            min_values=0,
            max_values=len(options),
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not isinstance(interaction.user, discord.Member):
            await safe_respond(interaction, "This control can only be used inside a server.")
            return

        bot: OverworldBot = interaction.client  # type: ignore[assignment]
        selected_roles = {EXPERIENCE_VALUE_TO_ROLE[v] for v in self.values if v in EXPERIENCE_VALUE_TO_ROLE}
        try:
            added, removed, warnings = await _sync_role_group(
                interaction.user,
                ALL_EXPERIENCE_ROLES,
                selected_roles,
                reason=f"{bot.settings.brand_name} experience customizer",
            )
        except discord.Forbidden:
            await safe_respond(
                interaction,
                "Missing `Manage Roles` permission or bot role hierarchy is too low to assign access roles.",
            )
            return

        lines: list[str] = ["**Experience Access Updated!**"]
        if selected_roles:
            lines.append("Unlocked: " + ", ".join(f"`{r}`" for r in sorted(selected_roles)))
        else:
            lines.append("All experience access roles cleared.")
        if added:
            lines.append("Added: " + ", ".join(f"`{r}`" for r in added))
        if removed:
            lines.append("Removed: " + ", ".join(f"`{r}`" for r in removed))
        if warnings:
            lines.append("⚠️ " + " ".join(warnings))

        await safe_respond(interaction, "\n".join(lines))


class NicheSelect(discord.ui.Select["OnboardingView"]):
    """Multi-select dropdown for optional niche ping roles."""

    def __init__(self) -> None:
        options = [
            discord.SelectOption(
                label=item["label"],
                value=item["value"],
                description=item["description"],
                emoji=item["emoji"],
            )
            for item in NICHE_ROLE_OPTIONS
        ]
        super().__init__(
            custom_id="pget:onboarding:niches",
            placeholder="Step 2: Pick optional niche interests...",
            min_values=0,
            max_values=len(options),
            options=options,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not isinstance(interaction.user, discord.Member):
            await safe_respond(interaction, "This control can only be used inside a server.")
            return

        bot: OverworldBot = interaction.client  # type: ignore[assignment]
        selected_roles = {NICHE_VALUE_TO_ROLE[v] for v in self.values if v in NICHE_VALUE_TO_ROLE}
        try:
            added, removed, warnings = await _sync_role_group(
                interaction.user,
                ALL_NICHE_ROLES,
                selected_roles,
                reason=f"{bot.settings.brand_name} niche customizer",
            )
        except discord.Forbidden:
            await safe_respond(
                interaction,
                "Missing `Manage Roles` permission or bot role hierarchy is too low to assign niche roles.",
            )
            return

        lines: list[str] = ["**Niche Preferences Updated!**"]
        if selected_roles:
            lines.append("Active niches: " + ", ".join(f"`{r}`" for r in sorted(selected_roles)))
        else:
            lines.append("All niche ping roles cleared.")
        if added:
            lines.append("Added: " + ", ".join(f"`{r}`" for r in added))
        if removed:
            lines.append("Removed: " + ", ".join(f"`{r}`" for r in removed))
        if warnings:
            lines.append("⚠️ " + " ".join(warnings))

        await safe_respond(interaction, "\n".join(lines))


class ResetRolesButton(discord.ui.Button["OnboardingView"]):
    """Button that removes only self-assignable experience & niche roles."""

    def __init__(self) -> None:
        super().__init__(
            custom_id="pget:onboarding:reset",
            style=discord.ButtonStyle.secondary,
            label="Reset Experience & Niche Roles",
            emoji="🧹",
            row=2,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not isinstance(interaction.user, discord.Member):
            await safe_respond(interaction, "This control can only be used inside a server.")
            return

        bot: OverworldBot = interaction.client  # type: ignore[assignment]
        try:
            _, removed, warnings = await _sync_role_group(
                interaction.user,
                ALL_SELF_ASSIGNABLE_ROLES,
                set(),
                reason=f"{bot.settings.brand_name} onboarding reset",
            )
        except discord.Forbidden:
            await safe_respond(
                interaction,
                "Missing `Manage Roles` permission or bot role hierarchy is too low to reset roles.",
            )
            return

        if removed:
            msg = "🧹 Reset complete. Removed: " + ", ".join(f"`{r}`" for r in removed)
        else:
            msg = "You had no Experience or Niche roles to clear."
        if warnings:
            msg += "\n⚠️ " + " ".join(warnings)
        await safe_respond(interaction, msg)


class OnboardingView(discord.ui.View):
    """Persistent fallback view if an admin also posts an embed-based customizer."""

    def __init__(self) -> None:
        super().__init__(timeout=None)
        self.add_item(ExperienceSelect())
        self.add_item(NicheSelect())
        self.add_item(ResetRolesButton())


class OnboardingCog(commands.Cog):
    """Configures Discord Native Server Onboarding (Channels & Roles) and fallback panels."""

    def __init__(self, bot: OverworldBot) -> None:
        self.bot = bot

    async def ensure_native_onboarding(
        self,
        guild: discord.Guild,
        *,
        force_update: bool = False,
    ) -> discord.Onboarding:
        """Configure and enable Discord's built-in Server Onboarding flow."""
        if not force_update:
            try:
                current = await guild.fetch_onboarding()
                if current.enabled and current.prompts:
                    return current
            except discord.HTTPException as exc:
                logger.debug("Could not fetch existing onboarding state: %s", exc)

        default_channels, prompts = build_native_onboarding_payload(
            guild, brand_name=self.bot.settings.brand_name
        )
        return await guild.edit_onboarding(
            prompts=prompts,
            default_channels=default_channels,
            enabled=True,
            mode=discord.OnboardingMode.advanced,
            reason=f"{self.bot.settings.brand_name} native Server Onboarding setup",
        )

    @app_commands.command(
        name="setup_native_onboarding",
        description="Configure & enable Discord's built-in Server Onboarding (Channels & Roles).",
    )
    @app_commands.describe(force="Overwrite existing onboarding prompts even if already enabled.")
    async def setup_native_onboarding(
        self, interaction: discord.Interaction, force: bool = True
    ) -> None:
        if interaction.guild is None or not is_founder(interaction.user):
            await safe_respond(
                interaction,
                f"Only `{ROLE_FOUNDER}` or an Administrator can configure Server Onboarding.",
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            onboarding = await self.ensure_native_onboarding(interaction.guild, force_update=force)
        except discord.HTTPException as exc:
            await safe_respond(interaction, f"❌ Failed to update Discord Onboarding: {exc}")
            return

        await safe_respond(
            interaction,
            f"✅ Native Discord Onboarding enabled (`{len(onboarding.prompts)}` prompts, "
            f"`{len(onboarding.default_channels)}` default channels). New members now see "
            "**Customize Your Experience** upon join and via **Channels & Roles**!",
        )

    @app_commands.command(
        name="setup_onboarding",
        description="(Optional fallback) Post an interactive role-customizer panel in a chosen channel.",
    )
    @app_commands.describe(channel="Text channel where the optional role-picker panel should be posted.")
    async def setup_onboarding(
        self,
        interaction: discord.Interaction,
        channel: Optional[discord.TextChannel] = None,
    ) -> None:
        if interaction.guild is None or not is_founder(interaction.user):
            await safe_respond(interaction, f"Only `{ROLE_FOUNDER}` or an Administrator can run this command.")
            return

        target_channel = channel or (
            interaction.channel if isinstance(interaction.channel, discord.TextChannel) else None
        )
        if target_channel is None:
            await safe_respond(interaction, "Please specify a text channel.")
            return

        await interaction.response.defer(ephemeral=True)
        msg = await target_channel.send(
            embed=build_onboarding_embed(self.bot.settings.brand_name),
            view=OnboardingView(),
        )
        await self.bot.db.set_panel_message("onboarding_panel", channel_id=target_channel.id, message_id=msg.id)
        await safe_respond(
            interaction,
            f"✅ Fallback role-customizer panel posted in <#{msg.channel.id}> ([Jump to message]({msg.jump_url})).",
        )


async def setup(bot: OverworldBot) -> None:
    await bot.add_cog(OnboardingCog(bot))
