"""15% Affiliate Partner registration, commission estimator, referral logging, and leaderboard."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Optional

import discord
from discord import app_commands
from discord.ext import commands

from config import (
    CH_AFFILIATE_HUB,
    CH_PROMO_MEDIA_KIT,
    COLOR_EMERALD,
    COLOR_GOLD,
    COLOR_PURPLE,
    ROLE_ACCESS_EARN,
    ROLE_AFFILIATE_PARTNER,
    ROLE_FOUNDER,
    calculate_affiliate_commission,
    find_role,
    find_text_channel,
    format_usd,
    is_founder,
    is_valid_http_url,
    parse_money_cents,
    safe_respond,
)

if TYPE_CHECKING:
    from main import OverworldBot

logger = logging.getLogger(__name__)


class AffiliateToolsCog(commands.Cog):
    """Manages 15% rev-share affiliates, commission estimation, and attribution."""

    def __init__(self, bot: OverworldBot) -> None:
        self.bot = bot

    @app_commands.command(
        name="register_affiliate",
        description="Register as a 15% Affiliate Partner and unlock your hoisted Partner role.",
    )
    @app_commands.describe(
        payout_handle="Your payout handle or email on the payment platform (kept private).",
        platform="Tracking platform you use (for example: Whop, Lemon Squeezy, BuiltByBit).",
        tracking_link="Optional personal affiliate tracking URL for your own reference.",
    )
    async def register_affiliate(
        self,
        interaction: discord.Interaction,
        payout_handle: str,
        platform: str = "Whop",
        tracking_link: Optional[str] = None,
    ) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await safe_respond(interaction, "This command can only be used inside a server.")
            return

        cleaned_link = tracking_link.strip() if tracking_link else None
        if cleaned_link and not is_valid_http_url(cleaned_link):
            await safe_respond(interaction, "❌ `tracking_link` must start with `https://` or `http://`.")
            return

        await interaction.response.defer(ephemeral=True)
        record = await self.bot.db.register_affiliate(
            user_id=interaction.user.id,
            payout_handle=payout_handle.strip(),
            tracking_platform=platform.strip(),
            tracking_link=cleaned_link,
        )

        # Grant Affiliate Partner + Access: Earn 15% roles
        role_warnings: list[str] = []
        to_add: list[discord.Role] = []
        for role_name in (ROLE_AFFILIATE_PARTNER, ROLE_ACCESS_EARN):
            role = find_role(interaction.guild, role_name)
            if role is None:
                role_warnings.append(f"Role `{role_name}` not found.")
            elif role not in interaction.user.roles:
                to_add.append(role)

        if to_add:
            try:
                await interaction.user.add_roles(
                    *to_add,
                    reason="Registered via /register_affiliate",
                )
            except discord.Forbidden:
                role_warnings.append("Bot lacks role hierarchy to assign Affiliate Partner role.")

        kit_ch = find_text_channel(interaction.guild, CH_PROMO_MEDIA_KIT)
        kit_mention = f"<#{kit_ch.id}>" if kit_ch else f"`#{CH_PROMO_MEDIA_KIT}`"

        embed = discord.Embed(
            title="🤝 15% Affiliate Partner Registered",
            description=(
                f"Welcome to the partner roster, {interaction.user.mention}! "
                f"Grab launch banners, GIFs, and templates in {kit_mention}."
            ),
            color=COLOR_PURPLE,
        )
        embed.add_field(name="Platform", value=record.tracking_platform, inline=True)
        embed.add_field(name="Commission Rate", value="15% Rev-Share", inline=True)
        embed.add_field(
            name="Lifetime Stats",
            value=f"{record.total_sales_count} sale(s) • {format_usd(record.total_commission_cents)} earned",
            inline=False,
        )
        if role_warnings:
            embed.add_field(name="Warnings", value="\n".join(role_warnings), inline=False)

        await safe_respond(interaction, embed=embed, ephemeral=True)

    @app_commands.command(
        name="affiliate_calc",
        description="Estimate your 15% affiliate commission for a product price and sales volume.",
    )
    @app_commands.describe(
        sale_price="Product or order price in USD (for example: 29.99 or 150)",
        quantity="Number of referred purchases (default: 1)",
    )
    async def affiliate_calc(
        self,
        interaction: discord.Interaction,
        sale_price: str,
        quantity: app_commands.Range[int, 1, 10000] = 1,
    ) -> None:
        try:
            unit_cents = parse_money_cents(sale_price)
        except ValueError as exc:
            await safe_respond(interaction, f"❌ {exc}")
            return

        payout = calculate_affiliate_commission(unit_cents, quantity=quantity)
        per_sale = calculate_affiliate_commission(unit_cents, quantity=1)

        embed = discord.Embed(
            title="💸 15% Affiliate Commission Estimator",
            color=COLOR_PURPLE,
        )
        embed.add_field(name="Unit Price", value=format_usd(payout.unit_price_cents), inline=True)
        embed.add_field(name="Referred Sales", value=f"{payout.quantity:,}", inline=True)
        embed.add_field(name="Gross Volume", value=format_usd(payout.gross_cents), inline=True)
        embed.add_field(
            name="Commission Per Sale (15%)",
            value=format_usd(per_sale.commission_cents),
            inline=True,
        )
        embed.add_field(
            name="Your Total Payout (15%)",
            value=f"**{format_usd(payout.commission_cents)}**",
            inline=True,
        )
        await safe_respond(interaction, embed=embed, ephemeral=True)

    @app_commands.command(
        name="log_referral",
        description="Log a verified affiliate referral sale and credit 15% commission (Founder only).",
    )
    @app_commands.describe(
        affiliate="The Affiliate Partner who referred this buyer.",
        product_name="Product or package purchased.",
        gross_amount="Gross sale amount in USD (for example: 49.99).",
        platform="Checkout provider where the sale cleared (for example: Whop, Lemon Squeezy).",
        reference_code="Optional external receipt or invoice reference.",
    )
    async def log_referral(
        self,
        interaction: discord.Interaction,
        affiliate: discord.Member,
        product_name: str,
        gross_amount: str,
        platform: str = "Whop",
        reference_code: Optional[str] = None,
    ) -> None:
        if interaction.guild is None or not is_founder(interaction.user):
            await safe_respond(interaction, f"Only `{ROLE_FOUNDER}` or an Administrator can log referrals.")
            return

        try:
            gross_cents = parse_money_cents(gross_amount)
        except ValueError as exc:
            await safe_respond(interaction, f"❌ {exc}")
            return

        await interaction.response.defer(ephemeral=True)
        referral, updated_affiliate = await self.bot.db.log_referral(
            affiliate_id=affiliate.id,
            product_name=product_name.strip(),
            gross_cents=gross_cents,
            platform=platform.strip(),
            logged_by=interaction.user.id,
            reference_code=reference_code.strip() if reference_code else None,
        )

        # Ensure member holds Affiliate Partner role
        partner_role = find_role(interaction.guild, ROLE_AFFILIATE_PARTNER)
        if partner_role and partner_role not in affiliate.roles:
            try:
                await affiliate.add_roles(partner_role, reason="Credited verified affiliate referral")
            except discord.Forbidden:
                logger.warning("Could not assign %s to %s due to hierarchy.", ROLE_AFFILIATE_PARTNER, affiliate.id)

        # Announce milestone in #affiliate-hub (without sensitive payout handles)
        hub = find_text_channel(interaction.guild, CH_AFFILIATE_HUB)
        if hub:
            hub_embed = discord.Embed(
                title="🎉 Verified 15% Affiliate Commission Logged!",
                description=(
                    f"{affiliate.mention} earned **{format_usd(referral.commission_cents)}** (15%) "
                    f"from referring **{referral.product_name}**!"
                ),
                color=COLOR_EMERALD,
            )
            hub_embed.add_field(name="Sale Gross", value=format_usd(referral.gross_cents), inline=True)
            hub_embed.add_field(name="Platform", value=referral.platform, inline=True)
            hub_embed.add_field(
                name="Partner Lifetime Earned",
                value=f"{format_usd(updated_affiliate.total_commission_cents)} ({updated_affiliate.total_sales_count} sales)",
                inline=False,
            )
            await hub.send(embed=hub_embed)

        try:
            await affiliate.send(
                f"💸 You were credited **{format_usd(referral.commission_cents)}** (15% commission) "
                f"for **{referral.product_name}** via {referral.platform}!"
            )
        except discord.HTTPException:
            pass

        await safe_respond(
            interaction,
            f"✅ Logged referral #{referral.referral_id} for {affiliate.mention}: "
            f"**{format_usd(referral.commission_cents)}** (15% of {format_usd(referral.gross_cents)}).",
        )

    @app_commands.command(
        name="affiliate_leaderboard",
        description="View the top 15% Affiliate Partners ranked by commission earned.",
    )
    async def affiliate_leaderboard(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await safe_respond(interaction, "This command can only be used inside a server.")
            return

        await interaction.response.defer()
        leaders = await self.bot.db.get_affiliate_leaderboard(limit=10)
        totals = await self.bot.db.get_affiliate_totals()

        embed = discord.Embed(
            title=f"🏆 {self.bot.settings.brand_name} 15% Affiliate Leaderboard",
            color=COLOR_GOLD,
        )
        if not leaders:
            embed.description = (
                "No affiliate partners registered yet. Run `/register_affiliate` to claim your spot!"
            )
        else:
            medals = ("🥇", "🥈", "🥉")
            lines: list[str] = []
            for idx, partner in enumerate(leaders):
                prefix = medals[idx] if idx < 3 else f"**#{idx + 1}**"
                lines.append(
                    f"{prefix} <@{partner.user_id}> — "
                    f"**{format_usd(partner.total_commission_cents)}** earned "
                    f"({partner.total_sales_count} sales • {format_usd(partner.total_gross_cents)} gross)"
                )
            embed.description = "\n".join(lines)

        embed.add_field(
            name="Program Totals",
            value=(
                f"Partners: **{totals['partner_count']}** • "
                f"Verified Sales: **{totals['total_sales']}** • "
                f"Total 15% Payouts: **{format_usd(totals['total_commission_cents'])}**"
            ),
            inline=False,
        )
        embed.set_footer(text="Use /register_affiliate to join • /affiliate_calc to estimate payouts")
        await interaction.followup.send(embed=embed)


async def setup(bot: OverworldBot) -> None:
    await bot.add_cog(AffiliateToolsCog(bot))
