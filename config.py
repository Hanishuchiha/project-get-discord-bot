"""Central configuration, constants, financial math, and Discord helper utilities."""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Iterable, Optional, TypeVar
from urllib.parse import urlparse

import discord
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB_PATH = BASE_DIR / "data" / "project_get.db"
BRAND_NAME = "Project: GET"

# Financial rates (Decimal to avoid floating-point drift)
AFFILIATE_COMMISSION_RATE = Decimal("0.15")
DEV_SHARE_RATE = Decimal("0.85")
PLATFORM_FEE_RATE = Decimal("0.15")

# Role Names (must match Discord server hierarchy)
ROLE_FOUNDER = "Founder"
ROLE_MARKETPLACE_BOT = "Marketplace Bot"
ROLE_VERIFIED_DEV = "Verified Dev"
ROLE_VERIFIED_CLIENT = "Verified Client"
ROLE_AFFILIATE_PARTNER = "Affiliate Partner"

ROLE_ACCESS_STORE = "Access: Store & Tools"
ROLE_ACCESS_HIRE = "Access: Hire Builders"
ROLE_ACCESS_EARN = "Access: Earn 15%"

ROLE_NICHE_MINECRAFT = "Niche: Minecraft & Plugins"
ROLE_NICHE_WEB = "Niche: Web & Apps"
ROLE_NICHE_AI = "Niche: AI & n8n Automations"
ROLE_NICHE_GAME_3D = "Niche: Game Assets & 3D"

EXPERIENCE_ROLE_OPTIONS: tuple[dict[str, str], ...] = (
    {
        "value": "store",
        "label": "Store & Tools",
        "role": ROLE_ACCESS_STORE,
        "emoji": "🛒",
        "description": "Unlock free open-source tools, paid storefront & support forum",
    },
    {
        "value": "hire",
        "label": "Hire Builders",
        "role": ROLE_ACCESS_HIRE,
        "emoji": "🛠️",
        "description": "Unlock custom build requests, dev portfolios & completed vouches",
    },
    {
        "value": "earn",
        "label": "Earn 15%",
        "role": ROLE_ACCESS_EARN,
        "emoji": "💸",
        "description": "Unlock 15% affiliate guide, promo media kit & leaderboard",
    },
)

NICHE_ROLE_OPTIONS: tuple[dict[str, str], ...] = (
    {
        "value": "minecraft",
        "label": "Minecraft & Plugins",
        "role": ROLE_NICHE_MINECRAFT,
        "emoji": "⛏️",
        "description": "Paper/Spigot/Fabric plugins, mods, configs & server tools",
    },
    {
        "value": "web",
        "label": "Web & Apps",
        "role": ROLE_NICHE_WEB,
        "emoji": "🌐",
        "description": "Full-stack web apps, SaaS kits, Flutter & mobile apps",
    },
    {
        "value": "ai",
        "label": "AI & n8n Automations",
        "role": ROLE_NICHE_AI,
        "emoji": "🤖",
        "description": "AI agents, n8n workflows, bots & automation pipelines",
    },
    {
        "value": "game3d",
        "label": "Game Assets & 3D",
        "role": ROLE_NICHE_GAME_3D,
        "emoji": "🎮",
        "description": "Unreal Engine packs, Blockbench/Blender 3D models & VFX",
    },
)

ALL_EXPERIENCE_ROLES: tuple[str, ...] = tuple(item["role"] for item in EXPERIENCE_ROLE_OPTIONS)
ALL_NICHE_ROLES: tuple[str, ...] = tuple(item["role"] for item in NICHE_ROLE_OPTIONS)
ALL_SELF_ASSIGNABLE_ROLES: tuple[str, ...] = ALL_EXPERIENCE_ROLES + ALL_NICHE_ROLES

# Category Names (matching the live Project: GET Discord hierarchy)
CAT_ONBOARDING = "🏛️ START HERE & TRUST"
CAT_PRODUCTS = "💎 PRODUCTS & SUPPORT"
CAT_AFFILIATE = "💸 AFFILIATE PROGRAM • 15%"
CAT_CUSTOM_BUILDS = "🛠️ CUSTOM BUILDS & VOUCHES"
CAT_LIVE_DEMOS = "🎙️ LIVE DEMOS & PREVIEW ROOMS"
CAT_DEV_HUB = "🔒 DEV HUB (PRIVATE)"
CAT_ACTIVE_TICKETS = "🎫 ACTIVE ORDER TICKETS"

# Channel Names (find_* helpers also match slug suffixes after '・')
CH_WELCOME_AND_RULES = "📜・welcome-and-rules"
CH_ESCROW_AND_SAFETY = "🛡️・escrow-and-safety"
CH_RELEASES_AND_UPDATES = "📢・releases-and-updates"

CH_FREE_OPEN_SOURCE = "🆓・free-open-source"
CH_COMMERCIAL_STOREFRONT = "🛒・commercial-storefront"
CH_PRODUCT_SUPPORT_FORUM = "🧩・product-support"
CH_GENERAL_COMMUNITY = "💬・general-community"

CH_HOW_TO_EARN = "📘・how-to-earn-15-percent"
CH_PROMO_MEDIA_KIT = "🎬・promo-media-kit"
CH_AFFILIATE_HUB = "📈・affiliate-hub"

CH_REQUEST_A_BUILD = "📝・request-a-build"
CH_DEV_PORTFOLIOS = "🎨・dev-portfolios"
CH_COMPLETED_ORDERS = "🏆・completed-orders"
CH_APPLY_AS_DEV = "🧑‍💻・apply-as-dev"

CH_SHOWCASE_STAGE = "🎙️ Product Showcase Stage"
CH_COMMUNITY_LOUNGE = "🔊 Community Lounge"
CH_JOIN_PREVIEW_CALL = "➕ Join to Create Preview Call"

CH_DEV_JOB_BOARD = "📋・dev-job-board"
CH_DEV_LOUNGE = "💬・dev-lounge"

# Embed Theme Colors
COLOR_GOLD = discord.Color(0xF59E0B)
COLOR_BLUE = discord.Color(0x3B82F6)
COLOR_EMERALD = discord.Color(0x10B981)
COLOR_CYAN = discord.Color(0x06B6D4)
COLOR_PURPLE = discord.Color(0x8B5CF6)
COLOR_SKY = discord.Color(0x0EA5E9)
COLOR_SLATE = discord.Color(0x64748B)
COLOR_RED = discord.Color(0xEF4444)

DEFAULT_PAYMENT_PROVIDERS: tuple[str, ...] = ("Whop", "Lemon Squeezy", "BuiltByBit")


@dataclass(frozen=True)
class Settings:
    """Runtime settings loaded from environment variables."""

    discord_token: str
    guild_id: Optional[int]
    database_path: Path
    database_url: Optional[str]
    http_port: Optional[int]
    payment_providers: tuple[str, ...]
    brand_name: str
    log_level: str


def load_settings(*, require_token: bool = True) -> Settings:
    """Load configuration from `.env` and environment variables."""
    load_dotenv(BASE_DIR / ".env")

    token = os.getenv("DISCORD_TOKEN", "").strip()
    if require_token and (not token or token == "your_discord_bot_token_here"):
        raise RuntimeError(
            "DISCORD_TOKEN is missing or still set to the placeholder value. "
            "Copy .env.example to .env and provide a valid bot token."
        )

    guild_raw = os.getenv("GUILD_ID", "").strip()
    guild_id: Optional[int] = None
    if guild_raw:
        if not guild_raw.isdigit():
            raise RuntimeError(f"Invalid GUILD_ID '{guild_raw}'; expected a numeric Discord guild ID.")
        guild_id = int(guild_raw)

    db_url_raw = os.getenv("DATABASE_URL", "").strip()
    database_url: Optional[str] = db_url_raw or None
    if database_url and not database_url.startswith(("postgres://", "postgresql://")):
        raise RuntimeError("DATABASE_URL must start with 'postgres://' or 'postgresql://'.")

    db_raw = os.getenv("DATABASE_PATH", "").strip()
    db_path = Path(db_raw).expanduser().resolve() if db_raw else DEFAULT_DB_PATH

    port_raw = os.getenv("PORT", "").strip()
    http_port: Optional[int] = None
    if port_raw:
        if not port_raw.isdigit():
            raise RuntimeError(f"Invalid PORT '{port_raw}'; expected an integer port.")
        http_port = int(port_raw)

    providers_raw = os.getenv("PAYMENT_PROVIDERS", "").strip()
    if providers_raw:
        providers = tuple(p.strip() for p in providers_raw.split(",") if p.strip())
    else:
        providers = DEFAULT_PAYMENT_PROVIDERS

    brand_name = os.getenv("BRAND_NAME", "").strip() or BRAND_NAME
    log_level = os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO"

    return Settings(
        discord_token=token,
        guild_id=guild_id,
        database_path=db_path,
        database_url=database_url,
        http_port=http_port,
        payment_providers=providers,
        brand_name=brand_name,
        log_level=log_level,
    )


def configure_logging(level_name: str = "INFO") -> None:
    """Configure root logging cleanly without leaking sensitive credentials."""
    level = getattr(logging, level_name.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


@dataclass(frozen=True)
class OrderSplit:
    """Breakdown of a custom build order payout in integer USD cents."""

    total_cents: int
    dev_payout_cents: int
    platform_fee_cents: int
    is_founder_solo: bool


@dataclass(frozen=True)
class AffiliatePayout:
    """Breakdown of an affiliate 15% commission payout in integer USD cents."""

    unit_price_cents: int
    quantity: int
    gross_cents: int
    commission_cents: int


_MONEY_PATTERN = re.compile(r"^\$?\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(?:usd)?$", re.IGNORECASE)


def parse_money_cents(raw: str) -> int:
    """Parse a positive USD string like '$149.99' into integer cents."""
    cleaned = raw.strip()
    match = _MONEY_PATTERN.match(cleaned)
    if not match:
        raise ValueError("Enter a valid positive USD amount (for example: 150 or 49.99).")

    numeric_str = match.group(1).replace(",", "")
    try:
        dec = Decimal(numeric_str)
    except InvalidOperation as exc:
        raise ValueError("Enter a valid numeric USD amount.") from exc

    if dec <= Decimal("0"):
        raise ValueError("Amount must be greater than $0.00.")

    cents = int((dec * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return cents


def try_parse_money_cents(raw: str) -> Optional[int]:
    """Best-effort parse of the first dollar value inside free-form budget text."""
    try:
        return parse_money_cents(raw)
    except ValueError:
        match = re.search(r"([0-9][0-9,]*(?:\.[0-9]{1,2})?)", raw)
        if not match:
            return None
        try:
            return parse_money_cents(match.group(1))
        except ValueError:
            return None


def format_usd(cents: int) -> str:
    """Format integer cents as a clean USD currency string."""
    sign = "-" if cents < 0 else ""
    abs_cents = abs(cents)
    dollars, rem = divmod(abs_cents, 100)
    return f"{sign}${dollars:,}.{rem:02d}"


def calculate_order_split(total_cents: int, *, founder_solo: bool = False) -> OrderSplit:
    """Calculate 100% (Founder solo) or 85% Dev / 15% Server split using exact cents."""
    if total_cents <= 0:
        raise ValueError("Order total must be greater than $0.00.")

    if founder_solo:
        return OrderSplit(
            total_cents=total_cents,
            dev_payout_cents=total_cents,
            platform_fee_cents=0,
            is_founder_solo=True,
        )

    platform_fee_cents = int(
        (Decimal(total_cents) * PLATFORM_FEE_RATE).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    )
    dev_payout_cents = total_cents - platform_fee_cents
    return OrderSplit(
        total_cents=total_cents,
        dev_payout_cents=dev_payout_cents,
        platform_fee_cents=platform_fee_cents,
        is_founder_solo=False,
    )


def calculate_affiliate_commission(unit_price_cents: int, quantity: int = 1) -> AffiliatePayout:
    """Calculate the 15% affiliate rev-share payout in integer USD cents."""
    if unit_price_cents <= 0:
        raise ValueError("Product price must be greater than $0.00.")
    if quantity <= 0:
        raise ValueError("Quantity must be at least 1.")

    gross_cents = unit_price_cents * quantity
    commission_cents = int(
        (Decimal(gross_cents) * AFFILIATE_COMMISSION_RATE).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    )
    return AffiliatePayout(
        unit_price_cents=unit_price_cents,
        quantity=quantity,
        gross_cents=gross_cents,
        commission_cents=commission_cents,
    )


def is_valid_http_url(value: str) -> bool:
    """Return True if value is a well-formed http(s) URL."""
    parsed = urlparse(value.strip())
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


# ---------------------------------------------------------------------------
# Discord Lookup & Authorization Helpers
# ---------------------------------------------------------------------------

_TNamed = TypeVar("_TNamed", discord.Role, discord.abc.GuildChannel)


def _slug_key(name: str) -> str:
    """Normalize a channel/category name by stripping optional leading '<emoji>・' prefix."""
    stripped = name.split("・", 1)[-1].strip()
    return stripped.casefold()


def _find_named(items: Iterable[_TNamed], name: str) -> Optional[_TNamed]:
    """Find a Discord object by exact name, case-insensitive name, or slug suffix."""
    item_list = list(items)
    exact = next((item for item in item_list if item.name == name), None)
    if exact is not None:
        return exact
    lowered = name.casefold()
    ci_match = next((item for item in item_list if item.name.casefold() == lowered), None)
    if ci_match is not None:
        return ci_match
    target_slug = _slug_key(name)
    return next((item for item in item_list if _slug_key(item.name) == target_slug), None)


def find_role(guild: discord.Guild, name: str) -> Optional[discord.Role]:
    """Find a role by exact name (case-sensitive first, then case-insensitive)."""
    return _find_named(guild.roles, name)


def find_category(guild: discord.Guild, name: str) -> Optional[discord.CategoryChannel]:
    """Find a category channel by exact name, case-insensitive match, or slug suffix."""
    return _find_named(guild.categories, name)


def find_text_channel(guild: discord.Guild, name: str) -> Optional[discord.TextChannel]:
    """Find a text/announcement channel by exact name, case-insensitive match, or slug suffix."""
    return _find_named(guild.text_channels, name)


def find_voice_channel(guild: discord.Guild, name: str) -> Optional[discord.VoiceChannel]:
    """Find a voice channel by exact name, case-insensitive match, or slug suffix."""
    return _find_named(guild.voice_channels, name)


def find_channel_any(guild: discord.Guild, name: str) -> Optional[discord.abc.GuildChannel]:
    """Find any non-category channel (text, forum, stage, voice) by name or slug."""
    non_categories = [c for c in guild.channels if not isinstance(c, discord.CategoryChannel)]
    return _find_named(non_categories, name)


def has_any_role(member: discord.abc.User, role_names: Iterable[str]) -> bool:
    """Return True if a guild Member holds any role from role_names."""
    if not isinstance(member, discord.Member):
        return False
    wanted = {name.casefold() for name in role_names}
    return any(role.name.casefold() in wanted for role in member.roles)


def is_founder(member: discord.abc.User) -> bool:
    """Return True if member is the server owner, Administrator, or holds Founder."""
    if not isinstance(member, discord.Member):
        return False
    if member.id == member.guild.owner_id:
        return True
    if member.guild_permissions.administrator:
        return True
    return has_any_role(member, (ROLE_FOUNDER,))


async def safe_respond(
    interaction: discord.Interaction,
    content: Optional[str] = None,
    *,
    embed: Optional[discord.Embed] = None,
    view: Optional[discord.ui.View] = None,
    ephemeral: bool = True,
) -> None:
    """Send or follow up on an interaction regardless of whether it was already deferred."""
    kwargs: dict = {"ephemeral": ephemeral}
    if content is not None:
        kwargs["content"] = content
    if embed is not None:
        kwargs["embed"] = embed
    if view is not None:
        kwargs["view"] = view

    if interaction.response.is_done():
        await interaction.followup.send(**kwargs)
    else:
        await interaction.response.send_message(**kwargs)
