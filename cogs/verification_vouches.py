"""Verified Developer applications, /complete_order receipts, and 1-5 star client vouches."""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Optional

import discord
from discord import app_commands
from discord.ext import commands

from config import (
    BRAND_NAME,
    CH_APPLY_AS_DEV,
    CH_COMPLETED_ORDERS,
    CH_DEV_JOB_BOARD,
    CH_DEV_LOUNGE,
    CH_DEV_PORTFOLIOS,
    COLOR_EMERALD,
    COLOR_GOLD,
    COLOR_PURPLE,
    COLOR_RED,
    ROLE_FOUNDER,
    ROLE_VERIFIED_CLIENT,
    ROLE_VERIFIED_DEV,
    find_role,
    find_text_channel,
    format_usd,
    has_any_role,
    is_founder,
    is_valid_http_url,
    parse_money_cents,
    safe_respond,
)
from database import DevApplicationRecord, OrderRecord

if TYPE_CHECKING:
    from main import OverworldBot

logger = logging.getLogger(__name__)


def build_apply_panel_embed(brand_name: str = BRAND_NAME) -> discord.Embed:
    """Build the persistent embed for #apply-as-dev."""
    embed = discord.Embed(
        title="🧑‍💻 Apply for Verified Dev Status",
        description=(
            f"Join our vetted roster of **{brand_name}** builders to access private custom build bounties, "
            "showcase your portfolio, and host live demos."
        ),
        color=COLOR_EMERALD,
    )
    embed.add_field(
        name="Verified Dev Perks (Whop & 85/15 Split)",
        value=(
            f"• Access private `#{CH_DEV_JOB_BOARD}` & submit **silent bids** on client orders\n"
            f"• Showcase past projects in `#{CH_DEV_PORTFOLIOS}`\n"
            "• Keep **85%** of every claimed custom build (**15%** server/finder fee; settled via **Whop**)\n"
            "• Present live demos on `🎙️ Product Showcase Stage` or private Preview Rooms"
        ),
        inline=False,
    )
    embed.add_field(
        name="Application Requirements",
        value=(
            "Provide a real portfolio URL (GitHub, BuiltByBit, live site, or video reel) and "
            "a concise summary of shipped projects."
        ),
        inline=False,
    )
    embed.set_footer(text=f"{brand_name} • Reviewed manually by Founder")
    return embed


def build_application_embed(
    app: DevApplicationRecord,
    applicant_mention: str,
    *,
    status_override: Optional[str] = None,
) -> discord.Embed:
    """Build the review card posted in #dev-lounge."""
    status = status_override or app.status
    color = COLOR_GOLD if status == "pending" else (COLOR_EMERALD if status == "approved" else COLOR_RED)
    badge = {
        "pending": "⏳ Pending Review",
        "approved": "✅ Approved",
        "rejected": "❌ Rejected",
    }.get(status, status.title())

    embed = discord.Embed(
        title=f"Developer Application #{app.app_id} • {badge}",
        description=f"**Applicant:** {applicant_mention} (`{app.applicant_id}`)",
        color=color,
    )
    embed.add_field(name="Primary Niche", value=app.primary_niche, inline=True)
    embed.add_field(name="Tech Stack", value=app.tech_stack, inline=True)
    embed.add_field(name="Portfolio", value=app.portfolio_url, inline=False)
    embed.add_field(name="Experience Summary", value=app.experience_summary[:1024], inline=False)
    if app.reviewer_id:
        review_line = f"<@{app.reviewer_id}>"
        if app.review_note:
            review_line += f" — {app.review_note}"
        embed.add_field(name="Decision", value=review_line, inline=False)
    embed.set_footer(text=f"Application #{app.app_id} • Submitted {app.created_at}")
    return embed


def build_completed_order_embed(
    order: OrderRecord,
    *,
    checkout_platform: str = "Verified Checkout",
    brand_name: str = BRAND_NAME,
) -> discord.Embed:
    """Build an official verified receipt / vouch embed for #completed-orders & tickets."""
    has_vouch = order.vouch_rating is not None
    stars = ("⭐" * (order.vouch_rating or 0)) if has_vouch else "Pending Client Vouch"
    title_suffix = f"({order.vouch_rating}/5 ★)" if has_vouch else "• Verified Receipt"

    embed = discord.Embed(
        title=f"🏆 Order Completed • {order.order_code.upper()} {title_suffix}",
        description=f"**Project:** {order.title}\n**Niche:** {order.niche}",
        color=COLOR_GOLD if has_vouch else COLOR_EMERALD,
    )
    embed.add_field(name="Client", value=f"<@{order.client_id}>", inline=True)
    dev_text = f"<@{order.winning_dev_id}>" if order.winning_dev_id else f"`{ROLE_FOUNDER}`"
    embed.add_field(name="Builder", value=dev_text, inline=True)
    embed.add_field(name="Settlement", value=checkout_platform, inline=True)

    if order.agreed_price_cents:
        split_label = (
            f"{format_usd(order.agreed_price_cents)} (100% Founder Solo)"
            if order.is_founder_solo
            else (
                f"{format_usd(order.agreed_price_cents)} "
                f"(85% Dev: {format_usd(order.dev_payout_cents or 0)} | "
                f"15% Fee: {format_usd(order.platform_fee_cents or 0)})"
            )
        )
        embed.add_field(name="Verified Total & Split", value=split_label, inline=False)

    if has_vouch:
        embed.add_field(name="Client Rating", value=stars, inline=True)
        embed.add_field(
            name="Client Review",
            value=order.vouch_comment or "No written comment provided.",
            inline=False,
        )

    embed.set_footer(text=f"{brand_name} • Verified Order #{order.order_id}")
    return embed


async def _try_dm(user: discord.abc.User, message: str) -> None:
    """Best-effort DM notification without failing if DMs are closed."""
    try:
        await user.send(message)
    except discord.HTTPException:
        pass


# ---------------------------------------------------------------------------
# Dynamic Items
# ---------------------------------------------------------------------------


class ApproveDevButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"overworld:dev_approve:(?P<app_id>[0-9]+)",
):
    """Founder button in #dev-lounge to approve a Verified Dev application."""

    def __init__(self, app_id: int, *, disabled: bool = False) -> None:
        super().__init__(
            discord.ui.Button(
                label="Approve Dev",
                style=discord.ButtonStyle.success,
                emoji="✅",
                custom_id=f"overworld:dev_approve:{app_id}",
                disabled=disabled,
            )
        )
        self.app_id = app_id

    @classmethod
    async def from_custom_id(
        cls,
        interaction: discord.Interaction,
        item: discord.ui.Button,
        match: re.Match[str],
    ) -> ApproveDevButton:
        return cls(int(match.group("app_id")), disabled=item.disabled)

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not is_founder(interaction.user):
            await safe_respond(interaction, f"Only `{ROLE_FOUNDER}` or an Administrator can approve developers.")
            return

        bot: OverworldBot = interaction.client  # type: ignore[assignment]
        await interaction.response.defer(ephemeral=True)
        try:
            updated = await bot.db.review_dev_application(
                self.app_id,
                status="approved",
                reviewer_id=interaction.user.id,
            )
        except ValueError as exc:
            await safe_respond(interaction, str(exc))
            return

        guild = interaction.guild
        applicant = guild.get_member(updated.applicant_id)
        if applicant is None:
            try:
                applicant = await guild.fetch_member(updated.applicant_id)
            except discord.HTTPException:
                applicant = None

        role_warning = ""
        verified_dev_role = find_role(guild, ROLE_VERIFIED_DEV)
        if applicant and verified_dev_role:
            try:
                await applicant.add_roles(
                    verified_dev_role,
                    reason=f"Verified Dev Application #{updated.app_id} approved by {interaction.user}",
                )
            except discord.Forbidden:
                role_warning = f"\n⚠️ Could not assign `{ROLE_VERIFIED_DEV}` due to bot role hierarchy."
        elif verified_dev_role is None:
            role_warning = f"\n⚠️ Role `{ROLE_VERIFIED_DEV}` was not found on the server."

        if interaction.message:
            done_view = discord.ui.View(timeout=None)
            done_view.add_item(ApproveDevButton(updated.app_id, disabled=True))
            done_view.add_item(RejectDevButton(updated.app_id, disabled=True))
            await interaction.message.edit(
                embed=build_application_embed(updated, f"<@{updated.applicant_id}>"),
                view=done_view,
            )

        if applicant:
            await _try_dm(
                applicant,
                f"🎉 Congratulations! Your **Verified Dev** application (#{updated.app_id}) on **{guild.name}** was approved! "
                f"You now have access to `#{CH_DEV_JOB_BOARD}` and `#{CH_DEV_LOUNGE}`.",
            )

        await safe_respond(
            interaction,
            f"✅ Application #{updated.app_id} approved for <@{updated.applicant_id}>.{role_warning}",
        )


class RejectDevButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"overworld:dev_reject:(?P<app_id>[0-9]+)",
):
    """Founder button in #dev-lounge to reject a Verified Dev application with an optional note."""

    def __init__(self, app_id: int, *, disabled: bool = False) -> None:
        super().__init__(
            discord.ui.Button(
                label="Reject",
                style=discord.ButtonStyle.danger,
                emoji="✖️",
                custom_id=f"overworld:dev_reject:{app_id}",
                disabled=disabled,
            )
        )
        self.app_id = app_id

    @classmethod
    async def from_custom_id(
        cls,
        interaction: discord.Interaction,
        item: discord.ui.Button,
        match: re.Match[str],
    ) -> RejectDevButton:
        return cls(int(match.group("app_id")), disabled=item.disabled)

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not is_founder(interaction.user):
            await safe_respond(interaction, f"Only `{ROLE_FOUNDER}` or an Administrator can reject applications.")
            return

        bot: OverworldBot = interaction.client  # type: ignore[assignment]
        app = await bot.db.get_dev_application(self.app_id)
        if app is None:
            await safe_respond(interaction, "Application record not found.")
            return
        if app.status != "pending":
            await safe_respond(interaction, f"Application #{app.app_id} was already `{app.status}`.")
            return

        await interaction.response.send_modal(RejectReasonModal(app.app_id, interaction.message.id if interaction.message else None))


class LeaveVouchButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"overworld:vouch_open:(?P<order_id>[0-9]+)",
):
    """Button on a completed order receipt allowing the client to submit a 1-5 star vouch."""

    def __init__(self, order_id: int, *, disabled: bool = False) -> None:
        super().__init__(
            discord.ui.Button(
                label="Leave 1-5★ Vouch",
                style=discord.ButtonStyle.primary,
                emoji="⭐",
                custom_id=f"overworld:vouch_open:{order_id}",
                disabled=disabled,
            )
        )
        self.order_id = order_id

    @classmethod
    async def from_custom_id(
        cls,
        interaction: discord.Interaction,
        item: discord.ui.Button,
        match: re.Match[str],
    ) -> LeaveVouchButton:
        return cls(int(match.group("order_id")), disabled=item.disabled)

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await safe_respond(interaction, "This button can only be used inside a server.")
            return

        bot: OverworldBot = interaction.client  # type: ignore[assignment]
        order = await bot.db.get_order(self.order_id)
        if order is None:
            await safe_respond(interaction, "Order record not found.")
            return
        if order.status != "completed":
            await safe_respond(interaction, "You can leave a vouch once the order is marked completed.")
            return
        if interaction.user.id != order.client_id:
            await safe_respond(interaction, "Only the ordering client can submit a vouch for this order.")
            return
        if order.vouch_rating is not None:
            await safe_respond(interaction, "You have already submitted a vouch for this order. Thank you!")
            return

        await interaction.response.send_modal(
            VouchModal(order.order_id, order.order_code, interaction.message.id if interaction.message else None)
        )


# ---------------------------------------------------------------------------
# Modals & Panel Views
# ---------------------------------------------------------------------------


class RejectReasonModal(discord.ui.Modal, title="Reject Developer Application"):
    """Collects an optional rejection reason when Founder rejects a dev application."""

    reason = discord.ui.TextInput(
        label="Feedback / Reason (Optional)",
        style=discord.TextStyle.paragraph,
        required=False,
        placeholder="e.g., Please include at least 2 live code/project examples before reapplying.",
        max_length=500,
    )

    def __init__(self, app_id: int, message_id: Optional[int]) -> None:
        super().__init__(title=f"Reject Application #{app_id}")
        self.app_id = app_id
        self.message_id = message_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not is_founder(interaction.user):
            await safe_respond(interaction, "Unauthorized.")
            return

        bot: OverworldBot = interaction.client  # type: ignore[assignment]
        note = str(self.reason.value).strip() or "No specific reason provided."
        try:
            updated = await bot.db.review_dev_application(
                self.app_id,
                status="rejected",
                reviewer_id=interaction.user.id,
                review_note=note,
            )
        except ValueError as exc:
            await safe_respond(interaction, str(exc))
            return

        if self.message_id and isinstance(interaction.channel, discord.TextChannel):
            try:
                msg = await interaction.channel.fetch_message(self.message_id)
                done_view = discord.ui.View(timeout=None)
                done_view.add_item(ApproveDevButton(updated.app_id, disabled=True))
                done_view.add_item(RejectDevButton(updated.app_id, disabled=True))
                await msg.edit(
                    embed=build_application_embed(updated, f"<@{updated.applicant_id}>"),
                    view=done_view,
                )
            except discord.HTTPException:
                pass

        applicant = interaction.guild.get_member(updated.applicant_id)
        if applicant:
            await _try_dm(
                applicant,
                f"Your **Verified Dev** application (#{updated.app_id}) on **{interaction.guild.name}** was not approved at this time.\n"
                f"**Feedback:** {note}",
            )

        await safe_respond(interaction, f"Application #{updated.app_id} marked as rejected.")


class VouchModal(discord.ui.Modal, title="Leave a 1-5★ Vouch"):
    """Client vouch modal logging verified reviews into #completed-orders."""

    rating = discord.ui.TextInput(
        label="Rating (1 to 5)",
        placeholder="Enter a number from 1 to 5 (e.g., 5)",
        max_length=1,
    )
    comment = discord.ui.TextInput(
        label="Review & Experience",
        style=discord.TextStyle.paragraph,
        placeholder="How was communication, preview proof, delivery speed, and code quality?",
        max_length=1000,
    )

    def __init__(self, order_id: int, order_code: str, receipt_message_id: Optional[int]) -> None:
        super().__init__(title=f"Vouch for {order_code.upper()}")
        self.order_id = order_id
        self.receipt_message_id = receipt_message_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await safe_respond(interaction, "This modal must be used inside a server.")
            return

        raw_rating = str(self.rating.value).strip()
        if not raw_rating.isdigit() or not (1 <= int(raw_rating) <= 5):
            await safe_respond(interaction, "❌ Rating must be a whole number between `1` and `5`.")
            return

        bot: OverworldBot = interaction.client  # type: ignore[assignment]
        order = await bot.db.get_order(self.order_id)
        if order is None or order.vouch_rating is not None:
            await safe_respond(interaction, "This order could not be updated or already has a vouch.")
            return

        await interaction.response.defer(ephemeral=True)
        updated = await bot.db.save_order_vouch(
            order.order_id,
            rating=int(raw_rating),
            comment=str(self.comment.value).strip(),
        )

        # Disable button on the receipt message inside the ticket
        if self.receipt_message_id and isinstance(interaction.channel, discord.TextChannel):
            try:
                receipt_msg = await interaction.channel.fetch_message(self.receipt_message_id)
                disabled_view = discord.ui.View(timeout=None)
                disabled_view.add_item(LeaveVouchButton(updated.order_id, disabled=True))
                await receipt_msg.edit(embed=build_completed_order_embed(updated), view=disabled_view)
            except discord.HTTPException:
                pass

        # Update existing #completed-orders receipt in place or post fresh if missing
        completed_channel = find_text_channel(interaction.guild, CH_COMPLETED_ORDERS)
        if completed_channel:
            vouch_embed = build_completed_order_embed(updated)
            updated_existing = False
            if updated.completed_message_id:
                try:
                    existing_log = await completed_channel.fetch_message(updated.completed_message_id)
                    await existing_log.edit(embed=vouch_embed)
                    updated_existing = True
                except discord.HTTPException:
                    pass
            if not updated_existing:
                log_msg = await completed_channel.send(embed=vouch_embed)
                await bot.db.set_order_channels(updated.order_id, completed_message_id=log_msg.id)

        await safe_respond(
            interaction,
            f"⭐ Thank you! Your **{updated.vouch_rating}/5** vouch for `{updated.order_code}` has been logged publicly.",
        )


class DevApplicationModal(discord.ui.Modal, title="Apply for Verified Dev"):
    """Modal submitted from #apply-as-dev."""

    primary_niche = discord.ui.TextInput(
        label="Primary Specialty Niche",
        placeholder="Minecraft Plugins, Web/Full-Stack, Flutter, AI/n8n, or 3D/Unreal",
        max_length=60,
    )
    portfolio_url = discord.ui.TextInput(
        label="Portfolio / GitHub / BuiltByBit URL",
        placeholder="https://github.com/yourhandle",
        max_length=250,
    )
    tech_stack = discord.ui.TextInput(
        label="Core Tech Stack & Languages",
        placeholder="Java/Paper, TypeScript/Next.js, Python, Flutter, Unreal 5...",
        max_length=200,
    )
    experience_summary = discord.ui.TextInput(
        label="Past Shipped Projects & Experience",
        style=discord.TextStyle.paragraph,
        placeholder="Share 2-3 real builds you shipped, links to live demos, and typical turnaround...",
        max_length=1200,
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await safe_respond(interaction, "This application must be submitted inside a server.")
            return

        if has_any_role(interaction.user, (ROLE_VERIFIED_DEV,)):
            await safe_respond(interaction, f"You already hold the `{ROLE_VERIFIED_DEV}` role!")
            return

        url = str(self.portfolio_url.value).strip()
        if not is_valid_http_url(url):
            await safe_respond(interaction, "❌ Please enter a valid `https://` or `http://` portfolio URL.")
            return

        bot: OverworldBot = interaction.client  # type: ignore[assignment]
        if await bot.db.has_pending_dev_application(interaction.user.id):
            await safe_respond(
                interaction,
                "⏳ You already have a pending Verified Dev application under review.",
            )
            return

        await interaction.response.defer(ephemeral=True)
        app = await bot.db.create_dev_application(
            applicant_id=interaction.user.id,
            primary_niche=str(self.primary_niche.value).strip(),
            portfolio_url=url,
            tech_stack=str(self.tech_stack.value).strip(),
            experience_summary=str(self.experience_summary.value).strip(),
        )

        dev_lounge = find_text_channel(interaction.guild, CH_DEV_LOUNGE)
        if dev_lounge is None:
            await safe_respond(
                interaction,
                f"Application #{app.app_id} saved, but `#{CH_DEV_LOUNGE}` was not found for review.",
            )
            return

        review_view = discord.ui.View(timeout=None)
        review_view.add_item(ApproveDevButton(app.app_id))
        review_view.add_item(RejectDevButton(app.app_id))

        founder_role = find_role(interaction.guild, ROLE_FOUNDER)
        ping_text = founder_role.mention if founder_role else f"`{ROLE_FOUNDER}`"
        msg = await dev_lounge.send(
            content=f"{ping_text} — new Verified Dev application received:",
            embed=build_application_embed(app, interaction.user.mention),
            view=review_view,
        )
        await bot.db.set_dev_application_message(app.app_id, msg.id)

        await safe_respond(
            interaction,
            f"✅ Application **#{app.app_id}** submitted! `Founder` will review your portfolio shortly.",
        )


class ApplyDevButton(discord.ui.Button["ApplyDevPanelView"]):
    """Persistent button in #apply-as-dev."""

    def __init__(self) -> None:
        super().__init__(
            custom_id="overworld:dev:apply",
            label="Apply for Verified Dev",
            style=discord.ButtonStyle.success,
            emoji="🧑‍💻",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(DevApplicationModal())


class ApplyDevPanelView(discord.ui.View):
    """Persistent view deployed in #apply-as-dev."""

    def __init__(self) -> None:
        super().__init__(timeout=None)
        self.add_item(ApplyDevButton())


class VerificationVouchesCog(commands.Cog):
    """Handles Verified Dev onboarding, order completion receipts, and client vouches."""

    def __init__(self, bot: OverworldBot) -> None:
        self.bot = bot

    async def ensure_panel(self, guild: discord.Guild, *, force_repost: bool = False) -> discord.Message:
        """Ensure #apply-as-dev has an active application panel."""
        channel = find_text_channel(guild, CH_APPLY_AS_DEV)
        if channel is None:
            raise RuntimeError(f"Channel #{CH_APPLY_AS_DEV} was not found in {guild.name}.")

        embed = build_apply_panel_embed(brand_name=self.bot.settings.brand_name)
        if not force_repost:
            saved = await self.bot.db.get_panel_message("apply_dev_panel")
            if saved and saved["channel_id"] == channel.id:
                try:
                    existing = await channel.fetch_message(saved["message_id"])
                    await existing.edit(embed=embed, view=ApplyDevPanelView())
                    return existing
                except discord.NotFound:
                    logger.info("Stored apply-as-dev panel missing; reposting.")
                except discord.HTTPException as exc:
                    logger.warning("Could not refresh apply-as-dev panel: %s", exc)

        msg = await channel.send(embed=embed, view=ApplyDevPanelView())
        await self.bot.db.set_panel_message("apply_dev_panel", channel_id=channel.id, message_id=msg.id)
        return msg

    @app_commands.command(
        name="setup_apply_panel",
        description="Post or refresh the Apply for Verified Dev panel.",
    )
    @app_commands.describe(repost="Post a fresh message even if a panel already exists.")
    async def setup_apply_panel(
        self, interaction: discord.Interaction, repost: bool = False
    ) -> None:
        if interaction.guild is None or not is_founder(interaction.user):
            await safe_respond(interaction, "Only `Founder` or an Administrator can run this command.")
            return

        await interaction.response.defer(ephemeral=True)
        try:
            msg = await self.ensure_panel(interaction.guild, force_repost=repost)
        except Exception as exc:
            await safe_respond(interaction, f"Could not deploy application panel: {exc}")
            return

        await safe_respond(
            interaction,
            f"✅ Verified Dev application panel active in <#{msg.channel.id}> ([Jump to message]({msg.jump_url})).",
        )

    @app_commands.command(
        name="complete_order",
        description="Finalize an order, post a verified receipt, and prompt the client for a 1-5★ vouch (Founder only).",
    )
    @app_commands.describe(
        order_code="Order code (e.g., order-0001). Optional if run inside the order ticket channel.",
        final_amount="Optional final USD price override (required if no silent bid was accepted).",
        founder_solo="Override revenue split to 100% Founder solo (true) or 85/15 split (false).",
        checkout_platform="Checkout provider used to settle this order (e.g., Whop, Lemon Squeezy, BuiltByBit).",
    )
    async def complete_order(
        self,
        interaction: discord.Interaction,
        order_code: Optional[str] = None,
        final_amount: Optional[str] = None,
        founder_solo: Optional[bool] = None,
        checkout_platform: str = "Verified Checkout",
    ) -> None:
        if interaction.guild is None or not is_founder(interaction.user):
            await safe_respond(interaction, f"Only `{ROLE_FOUNDER}` or an Administrator can complete orders.")
            return

        order: Optional[OrderRecord] = None
        if order_code:
            order = await self.bot.db.get_order_by_code(order_code)
        elif interaction.channel is not None:
            order = await self.bot.db.get_order_by_channel(interaction.channel.id)

        if order is None:
            await safe_respond(
                interaction,
                "Order not found. Run this inside an `order-xxxx` ticket or pass `order_code`.",
            )
            return

        override_cents: Optional[int] = None
        if final_amount is not None:
            try:
                override_cents = parse_money_cents(final_amount)
            except ValueError as exc:
                await safe_respond(interaction, f"❌ Invalid final amount: {exc}")
                return

        await interaction.response.defer(ephemeral=True)
        try:
            completed = await self.bot.db.complete_order(
                order.order_id,
                final_price_cents=override_cents,
                is_founder_solo=founder_solo,
            )
        except ValueError as exc:
            await safe_respond(interaction, f"❌ {exc}")
            return

        guild = interaction.guild
        # Ensure Verified Client role is assigned
        client_member = guild.get_member(completed.client_id)
        if client_member:
            client_role = find_role(guild, ROLE_VERIFIED_CLIENT)
            if client_role and client_role not in client_member.roles:
                try:
                    await client_member.add_roles(
                        client_role,
                        reason=f"Completed order {completed.order_code}",
                    )
                except discord.Forbidden:
                    logger.warning("Could not assign %s due to hierarchy.", ROLE_VERIFIED_CLIENT)

        # Ensure job board message reflects completion if still open
        if completed.job_board_message_id:
            from cogs.tickets_bidding import SubmitSilentBidButton, build_job_board_embed

            board_channel = find_text_channel(guild, CH_DEV_JOB_BOARD)
            if board_channel:
                try:
                    board_msg = await board_channel.fetch_message(completed.job_board_message_id)
                    closed_view = discord.ui.View(timeout=None)
                    closed_view.add_item(SubmitSilentBidButton(completed.order_id, disabled=True))
                    await board_msg.edit(
                        embed=build_job_board_embed(completed, closed_label="🏁 COMPLETED"),
                        view=closed_view,
                    )
                except discord.HTTPException:
                    pass

        receipt_embed = build_completed_order_embed(completed, checkout_platform=checkout_platform.strip())
        vouch_view = discord.ui.View(timeout=None)
        vouch_view.add_item(LeaveVouchButton(completed.order_id))

        ticket_channel = (
            guild.get_channel(completed.ticket_channel_id)
            if completed.ticket_channel_id
            else interaction.channel
        )
        if isinstance(ticket_channel, discord.TextChannel):
            await ticket_channel.send(
                content=f"<@{completed.client_id}> — order marked complete! Please share your 1–5★ vouch below:",
                embed=receipt_embed,
                view=vouch_view,
            )

        completed_channel = find_text_channel(guild, CH_COMPLETED_ORDERS)
        if completed_channel:
            log_msg = await completed_channel.send(embed=receipt_embed)
            await self.bot.db.set_order_channels(completed.order_id, completed_message_id=log_msg.id)

        await safe_respond(
            interaction,
            f"✅ `{completed.order_code}` marked completed and logged! Client prompted for a 1–5★ vouch.",
        )


async def setup(bot: OverworldBot) -> None:
    await bot.add_cog(VerificationVouchesCog(bot))
