"""Tests for financial calculations, configuration, and persistent UI stability."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

import discord
import pytest

from cogs.onboarding import OnboardingView
from cogs.temp_voice import CloseRoomButton, InviteToRoomButton, ToggleLockRoomButton
from cogs.tickets_bidding import (
    AcceptBidButton,
    CancelOrderButton,
    ReadyForPreviewButton,
    RequestBuildPanelView,
    SubmitSilentBidButton,
)
from cogs.verification_vouches import (
    ApplyDevPanelView,
    ApproveDevButton,
    LeaveVouchButton,
    RejectDevButton,
)
from config import (
    BRAND_NAME,
    _slug_key,
    calculate_affiliate_commission,
    calculate_order_split,
    format_usd,
    is_valid_http_url,
    load_settings,
    parse_money_cents,
    try_parse_money_cents,
)
from main import EXTENSIONS, OverworldBot


def test_parse_money_cents_and_formatting() -> None:
    assert parse_money_cents("50") == 5000
    assert parse_money_cents("$149.99") == 14999
    assert parse_money_cents("1,250.5 USD") == 125050
    assert format_usd(14999) == "$149.99"
    assert format_usd(125050) == "$1,250.50"

    for bad in ("0", "-10", "abc", "", "12.345"):
        with pytest.raises(ValueError):
            parse_money_cents(bad)

    assert try_parse_money_cents("$150 - $300") == 15000
    assert try_parse_money_cents("Negotiable") is None


def test_order_split_85_15_and_founder_solo() -> None:
    # Evenly divisible
    split = calculate_order_split(10000, founder_solo=False)
    assert split.total_cents == 10000
    assert split.dev_payout_cents == 8500
    assert split.platform_fee_cents == 1500
    assert split.dev_payout_cents + split.platform_fee_cents == split.total_cents

    # Odd penny conservation ($99.99 -> 9999 cents * 0.15 = 1499.85 -> 1500 fee, 8499 dev)
    odd_split = calculate_order_split(9999, founder_solo=False)
    assert odd_split.platform_fee_cents == 1500
    assert odd_split.dev_payout_cents == 8499
    assert odd_split.dev_payout_cents + odd_split.platform_fee_cents == 9999

    # Founder solo keeps 100%
    solo = calculate_order_split(25000, founder_solo=True)
    assert solo.dev_payout_cents == 25000
    assert solo.platform_fee_cents == 0
    assert solo.is_founder_solo is True


def test_affiliate_commission_15_percent() -> None:
    payout = calculate_affiliate_commission(4999, quantity=3)
    assert payout.gross_cents == 14997
    # 14997 * 0.15 = 2249.55 -> 2250 cents ($22.50)
    assert payout.commission_cents == 2250


def test_url_validation_and_channel_slug_matching() -> None:
    assert is_valid_http_url("https://whop.com/project-get")
    assert is_valid_http_url("http://localhost:3000/demo")
    assert not is_valid_http_url("ftp://example.com/file.zip")
    assert not is_valid_http_url("not a url")
    assert not is_valid_http_url("javascript:alert(1)")

    assert _slug_key("📝・request-a-build") == "request-a-build"
    assert _slug_key("request-a-build") == "request-a-build"
    assert _slug_key("🏛️ START HERE & TRUST") == "🏛️ start here & trust"


def test_load_settings_missing_token_raises(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("DISCORD_TOKEN", raising=False)
    monkeypatch.setenv("DISCORD_TOKEN", "your_discord_bot_token_here")
    with pytest.raises(RuntimeError):
        load_settings(require_token=True)

    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.db"))
    cfg = load_settings(require_token=False)
    assert cfg.database_path == (tmp_path / "test.db").resolve()
    assert cfg.brand_name == BRAND_NAME == "Project: GET"


@pytest.mark.asyncio
async def test_persistent_views_and_bot_cog_loading(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISCORD_TOKEN", "dummy-token-for-unit-test")
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "bot_test.db"))
    settings = load_settings(require_token=False)

    bot = OverworldBot(settings)
    await bot.db.connect()
    try:
        for ext in EXTENSIONS:
            await bot.load_extension(ext)

        assert len(bot.cogs) == len(EXTENSIONS)

        onboarding_view = OnboardingView()
        build_view = RequestBuildPanelView()
        apply_view = ApplyDevPanelView()
        assert onboarding_view.timeout is None
        assert build_view.timeout is None
        assert apply_view.timeout is None
        assert all(getattr(item, "custom_id", None) for item in onboarding_view.children)
        assert all(getattr(item, "custom_id", None) for item in build_view.children)
        assert all(getattr(item, "custom_id", None) for item in apply_view.children)

        # Register persistent views & dynamic items directly on the bot
        bot.add_view(onboarding_view)
        bot.add_view(build_view)
        bot.add_view(apply_view)
        bot.add_dynamic_items(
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

        # Verify every DynamicItem compiled regex matches its own generated custom_id
        dynamic_samples = [
            SubmitSilentBidButton(42),
            AcceptBidButton(7),
            ReadyForPreviewButton(42),
            CancelOrderButton(42),
            ApproveDevButton(11),
            RejectDevButton(11),
            LeaveVouchButton(42),
            ToggleLockRoomButton(987654321, is_locked=True),
            InviteToRoomButton(987654321),
            CloseRoomButton(987654321),
        ]
        for dyn in dynamic_samples:
            cid = dyn.custom_id
            compiled = dyn.__discord_ui_compiled_template__  # type: ignore[attr-defined]
            assert compiled.fullmatch(cid) is not None
    finally:
        await bot.close()
        # Allow any pending loop callbacks to settle cleanly
        await asyncio.sleep(0)
