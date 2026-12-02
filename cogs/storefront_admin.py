"""Founder storefront product publisher and server panel administration cog."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Literal, Optional

import discord
from discord import app_commands
from discord.ext import commands

from config import (
    BRAND_NAME,
    CH_COMMERCIAL_STOREFRONT,
    CH_FREE_OPEN_SOURCE,
    CH_RELEASES_AND_UPDATES,
    COLOR_EMERALD,
    COLOR_GOLD,
    ROLE_FOUNDER,
    ROLE_NICHE_AI,
    ROLE_NICHE_GAME_3D,
    ROLE_NICHE_MINECRAFT,
    ROLE_NICHE_WEB,
    find_role,
    find_text_channel,
    is_founder,
    is_valid_http_url,
    safe_respond,
)

if TYPE_CHECKING:
    from main import OverworldBot

logger = logging.getLogger(__name__)

NICHE_LABEL_TO_ROLE = {
    "Minecraft & Plugins": ROLE_NICHE_MINECRAFT,
    "Web & Apps": ROLE_NICHE_WEB,
    "AI & n8n Automations": ROLE_NICHE_AI,
    "Game Assets & 3D": ROLE_NICHE_GAME_3D,
}


class PublishProductModal(discord.ui.Modal, title="Publish Marketplace Product"):
    """Modal opened by /publish_product to format and publish a storefront release card."""

    product_title = discord.ui.TextInput(
        label="Product Name",
        placeholder="e.g., mcset, PulseCore, or Flutter Starter Kit",
        max_length=80,
    )
    price_or_license = discord.ui.TextInput(
        label="Price or Open-Source License",
        placeholder="e.g., Free (MIT) or $29.99 USD",
        max_length=50,
    )
    platform_label = discord.ui.TextInput(
        label="Delivery / Checkout Platform",
        placeholder="e.g., GitHub, Whop, Lemon Squeezy, or BuiltByBit",
        max_length=50,
    )
    product_url = discord.ui.TextInput(
        label="Checkout or Repository URL",
        placeholder="https://...",
        max_length=300,
    )
    features = discord.ui.TextInput(
        label="Key Features & Release Notes",
        style=discord.TextStyle.paragraph,
        placeholder="Highlight core capabilities, compatibility, and what unlocks after download/checkout...",
        max_length=1500,
    )

    def __init__(
        self,
        *,
        tier: Literal["Free Open-Source", "Commercial"],
        niche_ping: Optional[str],
        announce_release: bool,
    ) -> None:
        super().__init__(title=f"Publish {tier} Release")
        self.tier = tier
        self.niche_ping = niche_ping
        self.announce_release = announce_release

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not is_founder(interaction.user):
            await safe_respond(interaction, f"Only `{ROLE_FOUNDER}` or an Administrator can publish products.")
            return

        url = str(self.product_url.value).strip()
        if not is_valid_http_url(url):
            await safe_respond(interaction, "❌ Product URL must start with `https://` or `http://`.")
            return

        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        is_free = self.tier == "Free Open-Source"
        target_name = CH_FREE_OPEN_SOURCE if is_free else CH_COMMERCIAL_STOREFRONT
        target_channel = find_text_channel(guild, target_name)

        if target_channel is None:
            await safe_respond(interaction, f"Channel `#{target_name}` was not found.")
            return

        title_text = str(self.product_title.value).strip()
        price_text = str(self.price_or_license.value).strip()
        platform_text = str(self.platform_label.value).strip()
        features_text = str(self.features.value).strip()

        badge = "🆓 Open-Source Release" if is_free else "💎 Commercial Release"
        embed = discord.Embed(
            title=f"{badge} • {title_text}",
            description=features_text,
            color=COLOR_EMERALD if is_free else COLOR_GOLD,
            url=url,
        )
        embed.add_field(name="Price / License", value=price_text, inline=True)
        embed.add_field(name="Platform", value=platform_text, inline=True)
        brand_name = getattr(getattr(interaction.client, "settings", None), "brand_name", BRAND_NAME)
        if not is_free:
            embed.add_field(
                name="15% Affiliate Friendly",
                value="Affiliates earn **15%** automatically via supported referral links.",
                inline=False,
            )
            embed.set_footer(text=f"{brand_name} • Checkout-Locked Delivery (No manual raw files)")
        else:
            embed.set_footer(text=f"{brand_name} • Free Open-Source Tooling")

        view = discord.ui.View()
        view.add_item(
            discord.ui.Button(
                label="Download / View Repository" if is_free else f"Checkout on {platform_text[:28]}",
                style=discord.ButtonStyle.link,
                url=url,
                emoji="📦" if is_free else "🛒",
            )
        )

        ping_content: Optional[str] = None
        if self.niche_ping and self.niche_ping in NICHE_LABEL_TO_ROLE:
            niche_role = find_role(guild, NICHE_LABEL_TO_ROLE[self.niche_ping])
            if niche_role:
                ping_content = niche_role.mention

        posted = await target_channel.send(
            content=ping_content,
            embed=embed,
            view=view,
            allowed_mentions=discord.AllowedMentions(roles=True),
        )

        announcement_note = ""
        if self.announce_release:
            releases_ch = find_text_channel(guild, CH_RELEASES_AND_UPDATES)
            if releases_ch:
                ann_embed = discord.Embed(
                    title=f"📢 New Release: {title_text}",
                    description=(
                        f"Check out our latest **{self.tier}** release in <#{target_channel.id}>!\n\n"
                        f"{features_text[:600]}"
                    ),
                    color=COLOR_EMERALD if is_free else COLOR_GOLD,
                )
                ann_embed.add_field(name="Price / License", value=price_text, inline=True)
                ann_embed.add_field(name="Direct Link", value=f"[Jump to Release]({posted.jump_url})", inline=True)
                await releases_ch.send(
                    content=ping_content,
                    embed=ann_embed,
                    allowed_mentions=discord.AllowedMentions(roles=True),
                )
                announcement_note = f" and cross-posted to <#{releases_ch.id}>"

        await safe_respond(
            interaction,
            f"✅ Published **{title_text}** to <#{target_channel.id}>{announcement_note} ([Jump to card]({posted.jump_url})).",
        )


class StorefrontAdminCog(commands.Cog):
    """Founder storefront publishing and one-click server administration utilities."""

    def __init__(self, bot: OverworldBot) -> None:
        self.bot = bot

    @app_commands.command(
        name="publish_product",
        description="Publish a formatted Free or Commercial product card to the storefront (Founder only).",
    )
    @app_commands.describe(
        tier="Target storefront tier.",
        niche_ping="Optional Niche role to ping on release.",
        announce_release="Also cross-post a release summary to #releases-and-updates.",
    )
    async def publish_product(
        self,
        interaction: discord.Interaction,
        tier: Literal["Free Open-Source", "Commercial"],
        niche_ping: Optional[
            Literal[
                "None",
                "Minecraft & Plugins",
                "Web & Apps",
                "AI & n8n Automations",
                "Game Assets & 3D",
            ]
        ] = "None",
        announce_release: bool = False,
    ) -> None:
        if interaction.guild is None or not is_founder(interaction.user):
            await safe_respond(interaction, f"Only `{ROLE_FOUNDER}` or an Administrator can publish products.")
            return

        selected_niche = None if niche_ping in (None, "None") else niche_ping
        await interaction.response.send_modal(
            PublishProductModal(
                tier=tier,
                niche_ping=selected_niche,
                announce_release=announce_release,
            )
        )

    @app_commands.command(
        name="setup_all_panels",
        description="Deploy or refresh all persistent interactive panels across the server (Founder only).",
    )
    @app_commands.describe(repost="Repost fresh panel messages instead of editing existing ones.")
    async def setup_all_panels(
        self, interaction: discord.Interaction, repost: bool = False
    ) -> None:
        if interaction.guild is None or not is_founder(interaction.user):
            await safe_respond(interaction, f"Only `{ROLE_FOUNDER}` or an Administrator can run this command.")
            return

        await interaction.response.defer(ephemeral=True)
        results: list[str] = []

        onboarding_cog = self.bot.get_cog("OnboardingCog")
        builds_cog = self.bot.get_cog("TicketsBiddingCog")
        verify_cog = self.bot.get_cog("VerificationVouchesCog")

        if onboarding_cog is not None and hasattr(onboarding_cog, "ensure_native_onboarding"):
            try:
                onb = await onboarding_cog.ensure_native_onboarding(interaction.guild, force_update=repost)  # type: ignore[attr-defined]
                results.append(
                    f"✅ **Native Server Onboarding**: Enabled ({len(onb.prompts)} prompts, {len(onb.default_channels)} defaults)"
                )
            except Exception as exc:
                results.append(f"❌ **Native Server Onboarding**: {exc}")
        else:
            results.append("⚠️ `OnboardingCog` cog not loaded.")

        for label, cog in (
            ("Request a Custom Build", builds_cog),
            ("Apply for Verified Dev", verify_cog),
        ):
            if cog is None or not hasattr(cog, "ensure_panel"):
                results.append(f"⚠️ `{label}` cog not loaded.")
                continue
            try:
                msg = await cog.ensure_panel(interaction.guild, force_repost=repost)  # type: ignore[attr-defined]
                results.append(f"✅ **{label}**: <#{msg.channel.id}> ([Jump]({msg.jump_url}))")
            except Exception as exc:
                results.append(f"❌ **{label}**: {exc}")

        await safe_respond(interaction, "\n".join(results), ephemeral=True)

    @app_commands.command(
        name="harden_server",
        description="Ensure @everyone cannot mention @everyone/@here server-wide (Founder only).",
    )
    async def harden_server(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not is_founder(interaction.user):
            await safe_respond(interaction, f"Only `{ROLE_FOUNDER}` or an Administrator can run this command.")
            return

        everyone = interaction.guild.default_role
        perms = everyone.permissions
        if not perms.mention_everyone:
            await safe_respond(interaction, "✅ `@everyone` already has `Mention Everyone` disabled.")
            return

        perms.update(mention_everyone=False)
        try:
            await everyone.edit(permissions=perms, reason=f"{self.bot.settings.brand_name} security hardening")
        except discord.Forbidden:
            await safe_respond(
                interaction,
                "❌ Bot lacks `Manage Roles` permission to update `@everyone`.",
            )
            return

        await safe_respond(interaction, "🛡️ Disabled `Mention Everyone` on `@everyone` server-wide.")


async def setup(bot: OverworldBot) -> None:
    await bot.add_cog(StorefrontAdminCog(bot))
