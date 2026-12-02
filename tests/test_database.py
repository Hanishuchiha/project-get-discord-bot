"""Async SQLite CRUD and state-transition tests for database.py."""

from __future__ import annotations

from pathlib import Path

import pytest
import pytest_asyncio

from database import Database, POSTGRES_SCHEMA_SQL, to_pg_placeholders


@pytest_asyncio.fixture
async def db(tmp_path: Path) -> Database:
    database = Database(tmp_path / "test_project_get.db")
    await database.connect()
    try:
        yield database
    finally:
        await database.close()


@pytest.mark.asyncio
async def test_order_silent_bid_accept_complete_and_vouch_flow(db: Database) -> None:
    order = await db.create_order(
        client_id=1001,
        title="Custom Paper Dungeon Plugin",
        niche="Minecraft",
        budget_text="$200",
        budget_cents=20000,
        deadline="7 days",
        description="Procedural dungeons with custom loot tables.",
    )
    assert order.order_code == "order-0001"
    assert order.status == "open"

    await db.set_order_channels(order.order_id, ticket_channel_id=5001, job_board_message_id=6001)
    by_channel = await db.get_order_by_channel(5001)
    assert by_channel is not None and by_channel.order_id == order.order_id

    by_code = await db.get_order_by_code("1")
    assert by_code is not None and by_code.order_code == "order-0001"

    bid1 = await db.upsert_silent_bid(
        order_id=order.order_id,
        dev_id=2001,
        bid_cents=22000,
        timeline="5 days",
        pitch="Includes automated unit tests and live preview server.",
    )
    # Updating existing bid by same dev replaces in place rather than duplicating
    bid1_updated = await db.upsert_silent_bid(
        order_id=order.order_id,
        dev_id=2001,
        bid_cents=20000,
        timeline="5 days",
        pitch="Updated quote to match target budget.",
    )
    assert bid1_updated.bid_id == bid1.bid_id
    assert bid1_updated.bid_cents == 20000

    bid2 = await db.upsert_silent_bid(
        order_id=order.order_id,
        dev_id=2002,
        bid_cents=25000,
        timeline="3 days",
        pitch="Express delivery.",
    )

    locked_order, accepted_bid = await db.accept_bid(bid_id=bid1.bid_id, is_founder_solo=False)
    assert locked_order.status == "in_progress"
    assert locked_order.winning_dev_id == 2001
    assert locked_order.agreed_price_cents == 20000
    assert locked_order.dev_payout_cents == 17000
    assert locked_order.platform_fee_cents == 3000
    assert accepted_bid.status == "accepted"

    rejected_bid = await db.get_bid(bid2.bid_id)
    assert rejected_bid is not None and rejected_bid.status == "rejected"

    # Cannot accept a second bid after order is locked
    with pytest.raises(ValueError):
        await db.accept_bid(bid_id=bid2.bid_id)

    completed = await db.complete_order(order.order_id)
    assert completed.status == "completed"

    with pytest.raises(ValueError):
        await db.save_order_vouch(order.order_id, rating=6, comment="Invalid stars")

    vouched = await db.save_order_vouch(order.order_id, rating=5, comment="Fast preview and clean code!")
    assert vouched.vouch_rating == 5
    assert vouched.vouch_comment == "Fast preview and clean code!"


@pytest.mark.asyncio
async def test_dev_application_review_lifecycle(db: Database) -> None:
    app = await db.create_dev_application(
        applicant_id=3001,
        primary_niche="Web/Full-Stack",
        portfolio_url="https://github.com/example",
        tech_stack="Next.js, FastAPI, PostgreSQL",
        experience_summary="Built 6 SaaS dashboards.",
    )
    assert await db.has_pending_dev_application(3001) is True

    approved = await db.review_dev_application(app.app_id, status="approved", reviewer_id=999)
    assert approved.status == "approved"
    assert approved.reviewer_id == 999
    assert await db.has_pending_dev_application(3001) is False

    # Reviewing again fails cleanly
    with pytest.raises(ValueError):
        await db.review_dev_application(app.app_id, status="rejected", reviewer_id=999)


@pytest.mark.asyncio
async def test_affiliate_registration_referral_and_leaderboard(db: Database) -> None:
    await db.register_affiliate(
        user_id=4001,
        payout_handle="partner1@example.com",
        tracking_platform="Whop",
        tracking_link="https://whop.com/?a=partner1",
    )
    await db.register_affiliate(
        user_id=4002,
        payout_handle="partner2@example.com",
        tracking_platform="Lemon Squeezy",
    )

    ref1, aff1 = await db.log_referral(
        affiliate_id=4001,
        product_name="PulseCore",
        gross_cents=10000,
        platform="Whop",
        logged_by=999,
        reference_code="INV-101",
    )
    assert ref1.commission_cents == 1500
    assert aff1.total_sales_count == 1
    assert aff1.total_commission_cents == 1500

    _, aff2 = await db.log_referral(
        affiliate_id=4002,
        product_name="Flutter Starter Kit",
        gross_cents=20000,
        platform="Lemon Squeezy",
        logged_by=999,
    )
    assert aff2.total_commission_cents == 3000

    board = await db.get_affiliate_leaderboard(limit=10)
    assert [a.user_id for a in board] == [4002, 4001]

    totals = await db.get_affiliate_totals()
    assert totals == {
        "partner_count": 2,
        "total_sales": 2,
        "total_gross_cents": 30000,
        "total_commission_cents": 4500,
    }


@pytest.mark.asyncio
async def test_temp_voice_and_panel_tracking(db: Database) -> None:
    room = await db.register_temp_voice_room(
        channel_id=777001,
        guild_id=1577290693544779930,
        owner_id=1001,
        is_locked=True,
    )
    assert room.is_locked is True

    await db.set_temp_voice_control_message(777001, 888001)
    unlocked = await db.set_temp_voice_locked(777001, False)
    assert unlocked is not None
    assert unlocked.is_locked is False
    assert unlocked.control_message_id == 888001

    assert len(await db.list_temp_voice_rooms()) == 1
    await db.delete_temp_voice_room(777001)
    assert await db.get_temp_voice_room(777001) is None

    await db.set_panel_message("onboarding_panel", channel_id=111, message_id=222)
    panel = await db.get_panel_message("onboarding_panel")
    assert panel is not None and panel["message_id"] == 222


def test_postgres_placeholder_conversion_and_schema() -> None:
    sql = "SELECT * FROM orders WHERE client_id = ? AND status = ?"
    assert to_pg_placeholders(sql) == "SELECT * FROM orders WHERE client_id = $1 AND status = $2"
    assert "BIGSERIAL PRIMARY KEY" in POSTGRES_SCHEMA_SQL
    assert "BIGINT NOT NULL" in POSTGRES_SCHEMA_SQL
