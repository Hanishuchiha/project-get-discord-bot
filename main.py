"""Entry point for the Project: GET Discord marketplace bot."""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

from aiohttp import web
import discord
from discord import app_commands
from discord.ext import commands

from cogs.onboarding import OnboardingCog, OnboardingView
from cogs.temp_voice import (
    CloseRoomButton,
    InviteToRoomButton,
    TempVoiceCog,
    ToggleLockRoomButton,
)
from cogs.tickets_bidding import (
    AcceptBidButton,
    CancelOrderButton,
    ReadyForPreviewButton,
    RequestBuildPanelView,
    SubmitSilentBidButton,
    TicketsBiddingCog,
)
from cogs.verification_vouches import (
    ApplyDevPanelView,
    ApproveDevButton,
    LeaveVouchButton,
    RejectDevButton,
    VerificationVouchesCog,
)
from config import Settings, configure_logging, load_settings, safe_respond
from database import Database

logger = logging.getLogger(__name__)

EXTENSIONS: tuple[str, ...] = (
    "cogs.onboarding",
    "cogs.tickets_bidding",
    "cogs.verification_vouches",
    "cogs.affiliate_tools",
    "cogs.storefront_admin",
    "cogs.temp_voice",
)


class OverworldBot(commands.Bot):
    """Modular Discord bot for Project: GET."""

    def __init__(self, settings: Settings) -> None:
        intents = discord.Intents.default()
        intents.members = True
        intents.message_content = True
        intents.voice_states = True

        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=intents,
            activity=discord.Activity(
                type=discord.ActivityType.watching,
                name=f"{settings.brand_name} Marketplace",
            ),
        )
        self.settings = settings
        self.db = Database(settings.database_path, database_url=settings.database_url)
        self._startup_done = False
        self._health_runner: Optional[web.AppRunner] = None

    async def _start_health_server(self, port: int) -> None:
        """Start a lightweight HTTP healthcheck endpoint for Render Web Services."""
        app = web.Application()

        async def health_handler(_request: web.Request) -> web.Response:
            return web.json_response(
                {
                    "status": "ok",
                    "brand": self.settings.brand_name,
                    "ready": self.is_ready(),
                    "guilds": len(self.guilds),
                    "database": "postgres" if self.db.is_postgres else "sqlite",
                }
            )

        app.router.add_get("/", health_handler)
        app.router.add_get("/health", health_handler)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", port)
        await site.start()
        self._health_runner = runner
        logger.info("Healthcheck HTTP server listening on 0.0.0.0:%d", port)

    async def setup_hook(self) -> None:
        """Connect database, start health server if PORT set, load cogs, and sync commands."""
        if self.settings.http_port is not None:
            await self._start_health_server(self.settings.http_port)

        await self.db.connect()
        if self.db.is_postgres:
            logger.info("Connected to Postgres/Supabase database.")
        else:
            logger.info("Connected to SQLite database at %s", self.settings.database_path)

        for ext in EXTENSIONS:
            await self.load_extension(ext)
            logger.info("Loaded extension: %s", ext)

        # Persistent singleton panels
        self.add_view(OnboardingView())
        self.add_view(RequestBuildPanelView())
        self.add_view(ApplyDevPanelView())

        # Persistent stateless dynamic items (order tickets, bids, dev reviews, vouches, temp VCs)
        self.add_dynamic_items(
            SubmitSilentBidButton,
            AcceptBidButton,
            ReadyForPreviewButton,
            CancelOrderButton,
            ApproveDevButton,
            RejectDevButton,
            LeaveVouchButton,
            ToggleLockRoomButton,
            InviteToRoomButton,
            CloseRoomButton,
        )

        # Register global app command error handler
        self.tree.on_error = self.on_app_command_error

        if self.settings.guild_id:
            target_guild = discord.Object(id=self.settings.guild_id)
            self.tree.copy_global_to(guild=target_guild)
            synced = await self.tree.sync(guild=target_guild)
            logger.info("Synced %d slash command(s) to guild %s", len(synced), self.settings.guild_id)
        else:
            synced = await self.tree.sync()
            logger.info("Synced %d global slash command(s)", len(synced))

    async def on_ready(self) -> None:
        """Run one-time startup reconciliation once gateway cache is ready."""
        logger.info("Logged in as %s (ID: %s)", self.user, self.user.id if self.user else "?")
        if self._startup_done:
            return
        self._startup_done = True

        temp_vc_cog = self.get_cog("TempVoiceCog")
        if isinstance(temp_vc_cog, TempVoiceCog):
            try:
                await temp_vc_cog.cleanup_orphaned_rooms()
            except Exception as exc:
                logger.warning("Orphaned temp VC cleanup skipped: %s", exc)

        # Auto-seed interactive panels on first boot if configured channels exist
        target_guilds = (
            [g for g in self.guilds if g.id == self.settings.guild_id]
            if self.settings.guild_id
            else list(self.guilds)
        )
        logger.info("Reconciling panels for %d target guild(s).", len(target_guilds))
        for guild in target_guilds:
            await self._ensure_guild_panels(guild)

    async def _ensure_guild_panels(self, guild: discord.Guild) -> None:
        builds = self.get_cog("TicketsBiddingCog")
        verify = self.get_cog("VerificationVouchesCog")

        for cog in (builds, verify):
            if isinstance(cog, (TicketsBiddingCog, VerificationVouchesCog)):
                try:
                    msg = await asyncio.wait_for(cog.ensure_panel(guild, force_repost=False), timeout=15.0)
                    logger.info("Ensured panel for %s in #%s (msg %s).", cog.__cog_name__, msg.channel.name, msg.id)
                except Exception as exc:
                    logger.warning("Panel auto-setup skipped for %s in %s: %s", cog.__cog_name__, guild.name, exc)

        onboarding = self.get_cog("OnboardingCog")
        if isinstance(onboarding, OnboardingCog):
            try:
                await asyncio.wait_for(
                    onboarding.ensure_native_onboarding(guild, force_update=False),
                    timeout=10.0,
                )
                logger.info("Verified native Server Onboarding in %s.", guild.name)
            except Exception as exc:
                logger.warning("Native onboarding auto-setup skipped in %s: %s", guild.name, exc)

    async def on_app_command_error(
        self,
        interaction: discord.Interaction,
        error: app_commands.AppCommandError,
    ) -> None:
        """Catch slash command failures gracefully and inform the caller."""
        if isinstance(error, app_commands.CheckFailure):
            await safe_respond(interaction, "❌ You do not have permission to use this command.")
            return

        original = getattr(error, "original", error)
        logger.exception("Unhandled slash command error in %s: %s", interaction.command, original)
        await safe_respond(
            interaction,
            "⚠️ Something went wrong while running that command. Check bot logs for details.",
        )

    async def close(self) -> None:
        """Ensure clean shutdown of Discord gateway, HTTP healthcheck, and database."""
        try:
            await super().close()
        finally:
            if self._health_runner is not None:
                await self._health_runner.cleanup()
                self._health_runner = None
            await self.db.close()
            logger.info("Closed database connection.")


async def run_bot() -> None:
    """Load configuration and run the bot until interrupted."""
    settings = load_settings(require_token=True)
    configure_logging(settings.log_level)
    bot = OverworldBot(settings)
    async with bot:
        await bot.start(settings.discord_token)


def main() -> None:
    """Synchronous CLI entrypoint."""
    try:
        asyncio.run(run_bot())
    except KeyboardInterrupt:
        logger.info("Shutdown requested via keyboard interrupt.")
    except RuntimeError as exc:
        print(f"Configuration error: {exc}")
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
