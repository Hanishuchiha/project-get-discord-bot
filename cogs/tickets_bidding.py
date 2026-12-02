"""Custom build request tickets, anonymized job board, silent bidding, and 85/15 split cog."""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Optional

import discord
from discord import app_commands
from discord.ext import commands

from config import (
    BRAND_NAME,
    CAT_ACTIVE_TICKETS,
    CH_DEV_JOB_BOARD,
    CH_JOIN_PREVIEW_CALL,
    CH_REQUEST_A_BUILD,
    COLOR_BLUE,
    COLOR_CYAN,
    COLOR_EMERALD,
    COLOR_GOLD,
    COLOR_RED,
    COLOR_SLATE,
    ROLE_FOUNDER,
    ROLE_MARKETPLACE_BOT,
    ROLE_VERIFIED_CLIENT,
    ROLE_VERIFIED_DEV,
    calculate_order_split,
    find_category,
    find_role,
    find_text_channel,
    find_voice_channel,
    format_usd,
    has_any_role,
    is_founder,
    is_valid_http_url,
    parse_money_cents,
    safe_respond,
    try_parse_money_cents,
)
from database import OrderRecord, SilentBidRecord

if TYPE_CHECKING:
    from main import OverworldBot

logger = logging.getLogger(__name__)


def build_request_panel_embed(
    providers: tuple[str, ...],
    brand_name: str = BRAND_NAME,
) -> discord.Embed:
    """Create the persistent #request-a-build panel embed."""
    provider_text = ", ".join(providers) if providers else "Whop Checkout"
    embed = discord.Embed(
        title="🛠️ Request a Custom Build",
        description=(
            "Post your custom build brief with your **exact budget ($) and timeline (days)**—we'll "
            "connect you privately with vetted `@Verified Dev` builders on **"
            f"{brand_name}**."
        ),
        color=COLOR_BLUE,
    )
    embed.add_field(
        name="How It Works (Private & Zero Spam)",
        value=(
            "1️⃣ Click **Request a Custom Build** below and enter your project, **budget ($)**, and **timeline (days)**.\n"
            "2️⃣ A **private `order-xxxx` ticket** opens immediately—visible **only to you and Founder**.\n"
            "3️⃣ Your brief is posted **anonymously** to `📋・dev-job-board` for `@Verified Dev` builders.\n"
            "4️⃣ Developers send **silent bids** (price, days, & 85/15 split) privately into your ticket.\n"
            "5️⃣ Accept a bid to **grant only that winning dev** access to talk in your ticket."
        ),
        inline=False,
    )
    embed.add_field(
        name="Whop Escrow & 85/15 Revenue Split",
        value=(
            "• **Pre-Payment Live Proof:** Inspect a live URL, video, or locked Preview Call before paying.\n"
            f"• **Checkout-Locked Delivery ({provider_text}):** Final files unlock automatically on **Whop**.\n"
            "• **Transparent Split:** `@Verified Dev` keeps **85%** (15% server fee); `@Founder` solo builds keep **100%**."
        ),
        inline=False,
    )
    embed.set_footer(text=f"{brand_name} • Whop Dual-Protection Protocol")
    return embed


def build_job_board_embed(order: OrderRecord, *, closed_label: Optional[str] = None) -> discord.Embed:
    """Create an anonymized job card for #dev-job-board (no client identity leaked)."""
    title_prefix = "📋 Open Build Request" if closed_label is None else closed_label
    color = COLOR_EMERALD if closed_label is None else COLOR_SLATE
    embed = discord.Embed(
        title=f"{title_prefix} • {order.order_code.upper()}",
        description=f"**{order.title}**\n\n{order.description[:1500]}",
        color=color,
    )
    embed.add_field(name="Niche", value=order.niche, inline=True)
    embed.add_field(name="Target Budget", value=order.budget_text, inline=True)
    embed.add_field(name="Deadline", value=order.deadline, inline=True)
    embed.set_footer(
        text="Client identity is hidden • Submit a silent bid privately into their ticket (85% Dev / 15% Server Fee)"
    )
    return embed


def build_bid_card_embed(
    order: OrderRecord,
    bid: SilentBidRecord,
    dev_mention: str,
    *,
    is_founder_solo: bool,
) -> discord.Embed:
    """Build the private silent-bid embed delivered inside the client's order ticket."""
    split = calculate_order_split(bid.bid_cents, founder_solo=is_founder_solo)
    split_summary = (
        f"**{format_usd(split.dev_payout_cents)}** to Founder (100% solo build)"
        if split.is_founder_solo
        else (
            f"**{format_usd(split.dev_payout_cents)}** to Dev (85%) • "
            f"**{format_usd(split.platform_fee_cents)}** Server/Finder Fee (15%)"
        )
    )

    embed = discord.Embed(
        title=f"💼 New Silent Bid #{bid.bid_id} • {order.order_code.upper()}",
        description=f"**Builder:** {dev_mention}\n\n**Technical Approach / Pitch:**\n{bid.pitch}",
        color=COLOR_CYAN,
    )
    embed.add_field(name="Quoted Total", value=format_usd(bid.bid_cents), inline=True)
    embed.add_field(name="Estimated Timeline", value=bid.timeline, inline=True)
    embed.add_field(name="Revenue Split Breakdown", value=split_summary, inline=False)
    embed.set_footer(text=f"Bid #{bid.bid_id} • Private to this ticket")
    return embed


# ---------------------------------------------------------------------------
# Dynamic Items (Stateless, Persistent Across Bot Restarts)
# ---------------------------------------------------------------------------


class SubmitSilentBidButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"overworld:bid_submit:(?P<order_id>[0-9]+)",
):
    """Button on anonymized #dev-job-board job cards to submit a silent bid."""

    def __init__(self, order_id: int, *, disabled: bool = False) -> None:
        super().__init__(
            discord.ui.Button(
                label="Submit Silent Bid",
                style=discord.ButtonStyle.primary,
                emoji="💼",
                custom_id=f"overworld:bid_submit:{order_id}",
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
    ) -> SubmitSilentBidButton:
        return cls(int(match.group("order_id")), disabled=item.disabled)

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await safe_respond(interaction, "This button can only be used inside a server.")
            return

        if not (is_founder(interaction.user) or has_any_role(interaction.user, (ROLE_VERIFIED_DEV,))):
            await safe_respond(
                interaction,
                f"Only `{ROLE_VERIFIED_DEV}` builders or `{ROLE_FOUNDER}` can submit silent bids.",
            )
            return

        bot: OverworldBot = interaction.client  # type: ignore[assignment]
        order = await bot.db.get_order(self.order_id)
        if order is None:
            await safe_respond(interaction, "This build order no longer exists.")
            return
        if order.status != "open":
            await safe_respond(
                interaction,
                f"Bidding on `{order.order_code}` is closed (current status: `{order.status}`).",
            )
            return
        if interaction.user.id == order.client_id and not is_founder(interaction.user):
            await safe_respond(interaction, "You cannot submit a developer bid on your own build request.")
            return

        await interaction.response.send_modal(SilentBidModal(order.order_id, order.order_code))


class AcceptBidButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"overworld:bid_accept:(?P<bid_id>[0-9]+)",
):
    """Button inside private order-xxxx ticket allowing client/Founder to accept a silent bid."""

    def __init__(self, bid_id: int, *, disabled: bool = False) -> None:
        super().__init__(
            discord.ui.Button(
                label="Accept This Bid",
                style=discord.ButtonStyle.success,
                emoji="✅",
                custom_id=f"overworld:bid_accept:{bid_id}",
                disabled=disabled,
            )
        )
        self.bid_id = bid_id

    @classmethod
    async def from_custom_id(
        cls,
        interaction: discord.Interaction,
        item: discord.ui.Button,
        match: re.Match[str],
    ) -> AcceptBidButton:
        return cls(int(match.group("bid_id")), disabled=item.disabled)

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await safe_respond(interaction, "This button can only be used inside a server.")
            return

        bot: OverworldBot = interaction.client  # type: ignore[assignment]
        bid = await bot.db.get_bid(self.bid_id)
        if bid is None:
            await safe_respond(interaction, "That bid record could not be found.")
            return

        order = await bot.db.get_order(bid.order_id)
        if order is None:
            await safe_respond(interaction, "Associated order not found.")
            return

        if interaction.user.id != order.client_id and not is_founder(interaction.user):
            await safe_respond(
                interaction,
                "Only the ticket client or `Founder` can accept a developer bid.",
            )
            return

        if order.status != "open":
            await safe_respond(
                interaction,
                f"`{order.order_code}` has already been locked (status: `{order.status}`).",
            )
            return

        await interaction.response.defer(ephemeral=True)

        guild = interaction.guild
        dev_member = guild.get_member(bid.dev_id)
        if dev_member is None:
            try:
                dev_member = await guild.fetch_member(bid.dev_id)
            except discord.HTTPException:
                dev_member = None

        if dev_member is None:
            await safe_respond(
                interaction,
                "Could not find that developer on the server anymore. Please select another bid.",
            )
            return

        founder_solo = is_founder(dev_member)
        try:
            updated_order, _ = await bot.db.accept_bid(bid_id=bid.bid_id, is_founder_solo=founder_solo)
        except ValueError as exc:
            await safe_respond(interaction, str(exc))
            return

        # Grant winning dev access to the private ticket channel
        ticket_channel = (
            guild.get_channel(updated_order.ticket_channel_id)
            if updated_order.ticket_channel_id
            else None
        )
        if isinstance(ticket_channel, discord.TextChannel):
            await ticket_channel.set_permissions(
                dev_member,
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True,
                reason=f"Accepted bid #{bid.bid_id} for {updated_order.order_code}",
            )

        # Grant Verified Client role to client if missing
        client_member = guild.get_member(updated_order.client_id)
        if client_member is not None:
            verified_client_role = find_role(guild, ROLE_VERIFIED_CLIENT)
            if verified_client_role and verified_client_role not in client_member.roles:
                try:
                    await client_member.add_roles(
                        verified_client_role,
                        reason=f"Accepted build bid on {updated_order.order_code}",
                    )
                except discord.Forbidden:
                    logger.warning("Insufficient role hierarchy to assign %s.", ROLE_VERIFIED_CLIENT)

        # Disable button on the bid message itself
        if interaction.message:
            disabled_view = discord.ui.View(timeout=None)
            disabled_view.add_item(AcceptBidButton(bid.bid_id, disabled=True))
            try:
                await interaction.message.edit(view=disabled_view)
            except discord.HTTPException as exc:
                logger.warning("Failed to disable accepted bid button: %s", exc)

        # Update anonymized job board card to closed
        if updated_order.job_board_message_id:
            board_channel = find_text_channel(guild, CH_DEV_JOB_BOARD)
            if board_channel:
                try:
                    board_msg = await board_channel.fetch_message(updated_order.job_board_message_id)
                    closed_view = discord.ui.View(timeout=None)
                    closed_view.add_item(SubmitSilentBidButton(updated_order.order_id, disabled=True))
                    await board_msg.edit(
                        embed=build_job_board_embed(
                            updated_order, closed_label="🔒 CLAIMED / BIDDING CLOSED"
                        ),
                        view=closed_view,
                    )
                except discord.HTTPException as exc:
                    logger.warning("Could not update job board message: %s", exc)

        # Post locked agreement inside ticket
        if isinstance(ticket_channel, discord.TextChannel):
            split_line = (
                f"**{format_usd(updated_order.dev_payout_cents or 0)}** to Founder (100% solo)"
                if updated_order.is_founder_solo
                else (
                    f"**{format_usd(updated_order.dev_payout_cents or 0)}** to Dev (85%) • "
                    f"**{format_usd(updated_order.platform_fee_cents or 0)}** Server Fee (15%)"
                )
            )
            lock_embed = discord.Embed(
                title=f"🤝 Bid Accepted • {updated_order.order_code.upper()} Locked In!",
                description=(
                    f"<@{updated_order.client_id}> accepted {dev_member.mention}'s proposal for "
                    f"**{updated_order.title}**."
                ),
                color=COLOR_GOLD,
            )
            lock_embed.add_field(
                name="Agreed Total",
                value=format_usd(updated_order.agreed_price_cents or 0),
                inline=True,
            )
            lock_embed.add_field(name="Timeline", value=bid.timeline, inline=True)
            lock_embed.add_field(name="Revenue Split", value=split_line, inline=False)
            lock_embed.add_field(
                name="Next Milestone (Dual-Protection)",
                value=(
                    "1. Build & test the deliverable.\n"
                    "2. Click **Ready for Live Preview** on the ticket header to notify the client "
                    "and demo via hosted URL, unlisted video, or a locked Preview Room.\n"
                    "3. Final files unlock only after checkout settlement."
                ),
                inline=False,
            )
            await ticket_channel.send(
                content=f"<@{updated_order.client_id}> {dev_member.mention}",
                embed=lock_embed,
            )

        await safe_respond(
            interaction,
            f"✅ Bid #{bid.bid_id} accepted! {dev_member.mention} now has access to `{updated_order.order_code}`.",
        )


class ReadyForPreviewButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"overworld:ticket_preview:(?P<order_id>[0-9]+)",
):
    """Button inside order-xxxx ticket for Winning Dev / Founder to ping Client for live proof."""

    def __init__(self, order_id: int, *, disabled: bool = False) -> None:
        super().__init__(
            discord.ui.Button(
                label="Ready for Live Preview",
                style=discord.ButtonStyle.success,
                emoji="📺",
                custom_id=f"overworld:ticket_preview:{order_id}",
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
    ) -> ReadyForPreviewButton:
        return cls(int(match.group("order_id")), disabled=item.disabled)

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await safe_respond(interaction, "This button can only be used inside a server.")
            return

        bot: OverworldBot = interaction.client  # type: ignore[assignment]
        order = await bot.db.get_order(self.order_id)
        if order is None:
            await safe_respond(interaction, "Order record not found.")
            return

        if interaction.user.id != order.winning_dev_id and not is_founder(interaction.user):
            await safe_respond(
                interaction,
                "Only the winning developer for this ticket or `Founder` can trigger the preview ping.",
            )
            return

        if order.status in {"completed", "cancelled"}:
            await safe_respond(interaction, f"This order is already `{order.status}`.")
            return

        await bot.db.update_order_status(order.order_id, "preview_ready")
        preview_vc = find_voice_channel(interaction.guild, CH_JOIN_PREVIEW_CALL)
        vc_hint = f"<#{preview_vc.id}>" if preview_vc else f"`{CH_JOIN_PREVIEW_CALL}`"

        embed = discord.Embed(
            title=f"📺 Live Preview Ready • {order.order_code.upper()}",
            description=(
                f"{interaction.user.mention} reports that **{order.title}** is ready for **Pre-Payment Live Proof**!"
            ),
            color=COLOR_EMERALD,
        )
        embed.add_field(
            name="Verify Before Final Payment",
            value=(
                "• Inspect the hosted staging URL or unlisted screen-recorded demo posted below, **or**\n"
                f"• Join {vc_hint} to spawn a locked private `Preview Room` with live screen-sharing.\n"
                "• Once verified, `Founder` will drop your checkout-locked delivery link."
            ),
            inline=False,
        )
        await interaction.response.send_message(
            content=f"<@{order.client_id}>",
            embed=embed,
        )


class CancelOrderButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"overworld:ticket_cancel:(?P<order_id>[0-9]+)",
):
    """Button inside order-xxxx ticket to cancel an open order or close/archive it as Founder."""

    def __init__(self, order_id: int, *, disabled: bool = False) -> None:
        super().__init__(
            discord.ui.Button(
                label="Cancel Order",
                style=discord.ButtonStyle.danger,
                emoji="✖️",
                custom_id=f"overworld:ticket_cancel:{order_id}",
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
    ) -> CancelOrderButton:
        return cls(int(match.group("order_id")), disabled=item.disabled)

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await safe_respond(interaction, "This button can only be used inside a server.")
            return

        bot: OverworldBot = interaction.client  # type: ignore[assignment]
        order = await bot.db.get_order(self.order_id)
        if order is None:
            await safe_respond(interaction, "Order record not found.")
            return

        founder = is_founder(interaction.user)
        if not founder and interaction.user.id != order.client_id:
            await safe_respond(interaction, "Only the client or `Founder` can cancel this order.")
            return
        if not founder and order.status != "open":
            await safe_respond(
                interaction,
                "A developer is already locked in. Ask `Founder` to cancel or arbitrate this ticket.",
            )
            return
        if order.status in {"completed", "cancelled"}:
            await safe_respond(interaction, f"Order is already `{order.status}`.")
            return

        await interaction.response.defer(ephemeral=True)
        await bot.db.update_order_status(order.order_id, "cancelled")

        if order.job_board_message_id:
            board_channel = find_text_channel(interaction.guild, CH_DEV_JOB_BOARD)
            if board_channel:
                try:
                    board_msg = await board_channel.fetch_message(order.job_board_message_id)
                    closed_view = discord.ui.View(timeout=None)
                    closed_view.add_item(SubmitSilentBidButton(order.order_id, disabled=True))
                    await board_msg.edit(
                        embed=build_job_board_embed(order, closed_label="❌ CANCELLED"),
                        view=closed_view,
                    )
                except discord.HTTPException:
                    pass

        if interaction.message:
            disabled_view = discord.ui.View(timeout=None)
            disabled_view.add_item(ReadyForPreviewButton(order.order_id, disabled=True))
            disabled_view.add_item(CancelOrderButton(order.order_id, disabled=True))
            try:
                await interaction.message.edit(view=disabled_view)
            except discord.HTTPException:
                pass

        if isinstance(interaction.channel, discord.TextChannel):
            await interaction.channel.send(
                embed=discord.Embed(
                    title=f"❌ Order Cancelled • {order.order_code.upper()}",
                    description=f"Cancelled by {interaction.user.mention}. Job board listing closed.",
                    color=COLOR_RED,
                )
            )
        await safe_respond(interaction, f"Order `{order.order_code}` has been cancelled.")


# ---------------------------------------------------------------------------
# Modals & Panel Views
# ---------------------------------------------------------------------------


class SilentBidModal(discord.ui.Modal, title="Submit Silent Bid"):
    """Private bid modal opened from #dev-job-board."""

    bid_amount = discord.ui.TextInput(
        label="Quote Amount (USD)",
        placeholder="e.g., 150 or 249.99",
        max_length=20,
    )
    timeline = discord.ui.TextInput(
        label="Estimated Delivery Timeline",
        placeholder="e.g., 4 days",
        max_length=80,
    )
    pitch = discord.ui.TextInput(
        label="Technical Plan & Relevant Experience",
        style=discord.TextStyle.paragraph,
        placeholder="Outline your architecture, milestones, and how you will demo live proof...",
        max_length=1200,
    )

    def __init__(self, order_id: int, order_code: str) -> None:
        super().__init__(title=f"Silent Bid • {order_code.upper()}")
        self.order_id = order_id
        self.order_code = order_code

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await safe_respond(interaction, "This modal must be submitted inside a server.")
            return

        try:
            bid_cents = parse_money_cents(str(self.bid_amount.value))
        except ValueError as exc:
            await safe_respond(interaction, f"❌ Invalid bid amount: {exc}")
            return

        bot: OverworldBot = interaction.client  # type: ignore[assignment]
        order = await bot.db.get_order(self.order_id)
        if order is None or order.status != "open":
            await safe_respond(interaction, "This order is no longer open for bidding.")
            return

        await interaction.response.defer(ephemeral=True)
        bid = await bot.db.upsert_silent_bid(
            order_id=order.order_id,
            dev_id=interaction.user.id,
            bid_cents=bid_cents,
            timeline=str(self.timeline.value).strip(),
            pitch=str(self.pitch.value).strip(),
        )

        ticket_channel = (
            interaction.guild.get_channel(order.ticket_channel_id)
            if order.ticket_channel_id
            else None
        )
        if not isinstance(ticket_channel, discord.TextChannel):
            await safe_respond(
                interaction,
                "Your bid was recorded, but the client's ticket channel could not be found.",
            )
            return

        founder_solo = is_founder(interaction.user)
        bid_embed = build_bid_card_embed(
            order,
            bid,
            interaction.user.mention,
            is_founder_solo=founder_solo,
        )
        bid_view = discord.ui.View(timeout=None)
        bid_view.add_item(AcceptBidButton(bid.bid_id))

        await ticket_channel.send(
            content=f"<@{order.client_id}> — new private proposal received:",
            embed=bid_embed,
            view=bid_view,
        )

        split = calculate_order_split(bid.bid_cents, founder_solo=founder_solo)
        payout_note = (
            f"100% net ({format_usd(split.dev_payout_cents)})"
            if split.is_founder_solo
            else f"85% net ({format_usd(split.dev_payout_cents)}) after 15% server fee ({format_usd(split.platform_fee_cents)})"
        )
        await safe_respond(
            interaction,
            f"✅ Your silent bid (**{format_usd(bid.bid_cents)}** | {payout_note}) was sent privately to the client's ticket for `{order.order_code}`.",
        )


class BuildRequestModal(discord.ui.Modal, title="Request a Custom Build"):
    """Modal opened when a member clicks Request a Custom Build."""

    project_title = discord.ui.TextInput(
        label="Project Title",
        placeholder="e.g., Custom Paper 1.21 RPG Economy Plugin",
        max_length=80,
    )
    niche = discord.ui.TextInput(
        label="Category / Tech Stack",
        placeholder="Minecraft, Web/Full-Stack, Flutter/Mobile, AI/n8n, or 3D/Unreal",
        max_length=60,
    )
    budget = discord.ui.TextInput(
        label="Target Budget (USD)",
        placeholder="e.g., $200 or $150 - $300",
        max_length=40,
    )
    deadline = discord.ui.TextInput(
        label="Target Timeline / Deadline",
        placeholder="e.g., Within 10 days",
        max_length=60,
    )
    description = discord.ui.TextInput(
        label="Detailed Requirements",
        style=discord.TextStyle.paragraph,
        placeholder="Describe features, integrations, target platforms, and deliverables...",
        max_length=1500,
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await safe_respond(interaction, "This modal must be submitted inside a server.")
            return

        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        bot: OverworldBot = interaction.client  # type: ignore[assignment]

        tickets_cat = find_category(guild, CAT_ACTIVE_TICKETS)
        job_board = find_text_channel(guild, CH_DEV_JOB_BOARD)
        if tickets_cat is None:
            await safe_respond(
                interaction,
                f"Category `{CAT_ACTIVE_TICKETS}` was not found on the server. Notify `Founder`.",
            )
            return

        budget_raw = str(self.budget.value).strip()
        order = await bot.db.create_order(
            client_id=interaction.user.id,
            title=str(self.project_title.value).strip(),
            niche=str(self.niche.value).strip(),
            budget_text=budget_raw,
            budget_cents=try_parse_money_cents(budget_raw),
            deadline=str(self.deadline.value).strip(),
            description=str(self.description.value).strip(),
        )

        # Build private ticket channel overwrites
        overwrites: dict[discord.Role | discord.Member, discord.PermissionOverwrite] = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            interaction.user: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True,
            ),
        }
        if guild.me:
            overwrites[guild.me] = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                manage_channels=True,
                manage_messages=True,
                read_message_history=True,
            )
        for role_name in (ROLE_FOUNDER, ROLE_MARKETPLACE_BOT):
            role = find_role(guild, role_name)
            if role:
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    manage_channels=True,
                    manage_messages=True,
                    read_message_history=True,
                )

        try:
            ticket_channel = await guild.create_text_channel(
                name=order.order_code,
                category=tickets_cat,
                overwrites=overwrites,
                topic=f"Private build ticket {order.order_code} | Status: open | Client ID: {order.client_id}",
                reason=f"Custom build ticket {order.order_code} opened by {interaction.user}",
            )
        except discord.Forbidden:
            await bot.db.update_order_status(order.order_id, "cancelled")
            await safe_respond(
                interaction,
                "The bot lacks `Manage Channels` permission to create your private ticket channel.",
            )
            return

        # Post ticket header with persistent dynamic buttons
        ticket_embed = discord.Embed(
            title=f"🎫 Private Order Ticket • {order.order_code.upper()}",
            description=(
                f"Welcome {interaction.user.mention}! Your request has been posted **anonymously** "
                "to verified developers. Silent bids will arrive here privately.\n\n"
                f"**{order.title}**\n{order.description}"
            ),
            color=COLOR_GOLD,
        )
        ticket_embed.add_field(name="Niche", value=order.niche, inline=True)
        ticket_embed.add_field(name="Target Budget", value=order.budget_text, inline=True)
        ticket_embed.add_field(name="Target Deadline", value=order.deadline, inline=True)
        ticket_embed.set_footer(
            text="Dual-Protection Protocol: Inspect live proof before final checkout settlement."
        )

        ticket_view = discord.ui.View(timeout=None)
        ticket_view.add_item(ReadyForPreviewButton(order.order_id))
        ticket_view.add_item(CancelOrderButton(order.order_id))
        await ticket_channel.send(content=f"{interaction.user.mention}", embed=ticket_embed, view=ticket_view)

        job_msg_id: Optional[int] = None
        if job_board is not None:
            job_view = discord.ui.View(timeout=None)
            job_view.add_item(SubmitSilentBidButton(order.order_id))
            job_msg = await job_board.send(embed=build_job_board_embed(order), view=job_view)
            job_msg_id = job_msg.id
        else:
            logger.warning("Channel #%s missing; could not post job card for %s.", CH_DEV_JOB_BOARD, order.order_code)

        await bot.db.set_order_channels(
            order.order_id,
            ticket_channel_id=ticket_channel.id,
            job_board_message_id=job_msg_id,
        )

        await safe_respond(
            interaction,
            f"✅ Created your private ticket <#{ticket_channel.id}> (`{order.order_code}`) and posted an anonymized brief to developers!",
        )


class RequestBuildButton(discord.ui.Button["RequestBuildPanelView"]):
    """Persistent button in #request-a-build that opens BuildRequestModal."""

    def __init__(self) -> None:
        super().__init__(
            custom_id="overworld:builds:request",
            label="Request a Custom Build",
            style=discord.ButtonStyle.primary,
            emoji="🛠️",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(BuildRequestModal())


class RequestBuildPanelView(discord.ui.View):
    """Persistent view deployed in #request-a-build."""

    def __init__(self) -> None:
        super().__init__(timeout=None)
        self.add_item(RequestBuildButton())


class TicketsBiddingCog(commands.Cog):
    """Manages custom build requests, private tickets, silent bids, and split calculators."""

    def __init__(self, bot: OverworldBot) -> None:
        self.bot = bot

    async def ensure_panel(self, guild: discord.Guild, *, force_repost: bool = False) -> discord.Message:
        """Ensure #request-a-build has an active interactive panel without duplicates."""
        channel = find_text_channel(guild, CH_REQUEST_A_BUILD)
        if channel is None:
            raise RuntimeError(f"Channel #{CH_REQUEST_A_BUILD} was not found in {guild.name}.")

        embed = build_request_panel_embed(
            self.bot.settings.payment_providers,
            brand_name=self.bot.settings.brand_name,
        )
        if not force_repost:
            saved = await self.bot.db.get_panel_message("request_build_panel")
            if saved and saved["channel_id"] == channel.id:
                try:
                    existing = await channel.fetch_message(saved["message_id"])
                    await existing.edit(embed=embed, view=RequestBuildPanelView())
                    return existing
                except discord.NotFound:
                    logger.info("Stored request-a-build panel missing; reposting.")
                except discord.HTTPException as exc:
                    logger.warning("Could not refresh request-a-build panel: %s", exc)

        msg = await channel.send(embed=embed, view=RequestBuildPanelView())
        await self.bot.db.set_panel_message("request_build_panel", channel_id=channel.id, message_id=msg.id)
        return msg

    @app_commands.command(
        name="setup_build_panel",
        description="Post or refresh the Request a Custom Build panel.",
    )
    @app_commands.describe(repost="Post a new panel message even if one already exists.")
    async def setup_build_panel(
        self, interaction: discord.Interaction, repost: bool = False
    ) -> None:
        if interaction.guild is None or not is_founder(interaction.user):
            await safe_respond(interaction, "Only `Founder` or an Administrator can run this command.")
            return

        await interaction.response.defer(ephemeral=True)
        try:
            msg = await self.ensure_panel(interaction.guild, force_repost=repost)
        except Exception as exc:
            await safe_respond(interaction, f"Could not deploy build panel: {exc}")
            return

        await safe_respond(
            interaction,
            f"✅ Build request panel active in <#{msg.channel.id}> ([Jump to message]({msg.jump_url})).",
        )

    @app_commands.command(
        name="split_calc",
        description="Calculate the 85/15 Verified Dev split or 100% Founder solo payout.",
    )
    @app_commands.describe(
        amount="Order amount in USD (for example: 250 or 199.99)",
        founder_solo="Set true if completed solo by Founder (100% payout).",
    )
    async def split_calc(
        self,
        interaction: discord.Interaction,
        amount: str,
        founder_solo: bool = False,
    ) -> None:
        try:
            cents = parse_money_cents(amount)
        except ValueError as exc:
            await safe_respond(interaction, f"❌ {exc}")
            return

        split = calculate_order_split(cents, founder_solo=founder_solo)
        embed = discord.Embed(
            title=f"🧮 {self.bot.settings.brand_name} Order Split Calculator",
            color=COLOR_GOLD if split.is_founder_solo else COLOR_EMERALD,
        )
        embed.add_field(name="Gross Order Total", value=format_usd(split.total_cents), inline=True)
        embed.add_field(
            name="Builder Payout",
            value=f"{format_usd(split.dev_payout_cents)} ({'100%' if split.is_founder_solo else '85%'})",
            inline=True,
        )
        embed.add_field(
            name="Server / Finder Fee",
            value=f"{format_usd(split.platform_fee_cents)} ({'0%' if split.is_founder_solo else '15%'})",
            inline=True,
        )
        await safe_respond(interaction, embed=embed, ephemeral=True)

    @app_commands.command(
        name="set_checkout_link",
        description="Attach a verified checkout-locked delivery URL inside an order ticket (Founder only).",
    )
    @app_commands.describe(
        checkout_url="Verified Whop / Lemon Squeezy / BuiltByBit checkout URL.",
        provider="Payment platform name (for example: Whop, Lemon Squeezy, BuiltByBit).",
        order_code="Optional order code (auto-detected if run inside an order-xxxx ticket).",
    )
    async def set_checkout_link(
        self,
        interaction: discord.Interaction,
        checkout_url: str,
        provider: str = "Official Checkout",
        order_code: Optional[str] = None,
    ) -> None:
        if interaction.guild is None or not is_founder(interaction.user):
            await safe_respond(interaction, "Only `Founder` or an Administrator can set checkout delivery links.")
            return

        if not is_valid_http_url(checkout_url):
            await safe_respond(interaction, "❌ Please provide a valid `https://` or `http://` URL.")
            return

        order: Optional[OrderRecord] = None
        if order_code:
            order = await self.bot.db.get_order_by_code(order_code)
        elif interaction.channel is not None:
            order = await self.bot.db.get_order_by_channel(interaction.channel.id)

        if order is None:
            await safe_respond(
                interaction,
                "Could not find that order. Run this inside an `order-xxxx` ticket or pass `order_code`.",
            )
            return

        updated = await self.bot.db.set_order_checkout_url(order.order_id, checkout_url.strip())
        ticket_channel = (
            interaction.guild.get_channel(updated.ticket_channel_id)
            if updated.ticket_channel_id
            else interaction.channel
        )
        if not isinstance(ticket_channel, discord.TextChannel):
            await safe_respond(interaction, "Saved checkout link, but ticket channel was not found.")
            return

        embed = discord.Embed(
            title=f"🔐 Checkout-Locked Delivery Ready • {updated.order_code.upper()}",
            description=(
                f"<@{updated.client_id}>, your verified **{provider.strip()}** checkout link is ready.\n"
                "Final deliverables unlock automatically once checkout completes!"
            ),
            color=COLOR_BLUE,
        )
        if updated.agreed_price_cents:
            embed.add_field(name="Order Total", value=format_usd(updated.agreed_price_cents), inline=True)
        embed.add_field(name="Platform", value=provider.strip(), inline=True)

        link_view = discord.ui.View()
        link_view.add_item(
            discord.ui.Button(
                label=f"Pay & Unlock via {provider.strip()[:30]}",
                style=discord.ButtonStyle.link,
                url=checkout_url.strip(),
                emoji="💳",
            )
        )
        await ticket_channel.send(content=f"<@{updated.client_id}>", embed=embed, view=link_view)
        await safe_respond(interaction, f"✅ Checkout link posted in <#{ticket_channel.id}>.")


async def setup(bot: OverworldBot) -> None:
    await bot.add_cog(TicketsBiddingCog(bot))
