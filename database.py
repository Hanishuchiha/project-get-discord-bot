"""Async database persistence layer for Project: GET (Supabase Postgres + local SQLite)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional

import aiosqlite
import asyncpg

from config import calculate_affiliate_commission, calculate_order_split


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp string."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def to_pg_placeholders(sql: str) -> str:
    """Convert SQLite '?' placeholders to Postgres '$1, $2, ...' parameters."""
    parts = sql.split("?")
    if len(parts) == 1:
        return sql
    out: list[str] = [parts[0]]
    for idx, tail in enumerate(parts[1:], start=1):
        out.append(f"${idx}")
        out.append(tail)
    return "".join(out)


SQLITE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS orders (
    order_id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_code TEXT UNIQUE NOT NULL,
    client_id INTEGER NOT NULL,
    winning_dev_id INTEGER,
    title TEXT NOT NULL,
    niche TEXT NOT NULL,
    budget_text TEXT NOT NULL,
    budget_cents INTEGER,
    deadline TEXT NOT NULL,
    description TEXT NOT NULL,
    ticket_channel_id INTEGER,
    job_board_message_id INTEGER,
    status TEXT NOT NULL DEFAULT 'open',
    agreed_price_cents INTEGER,
    is_founder_solo INTEGER NOT NULL DEFAULT 0,
    dev_payout_cents INTEGER,
    platform_fee_cents INTEGER,
    checkout_url TEXT,
    completed_message_id INTEGER,
    vouch_rating INTEGER,
    vouch_comment TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS silent_bids (
    bid_id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders(order_id) ON DELETE CASCADE,
    dev_id INTEGER NOT NULL,
    bid_cents INTEGER NOT NULL,
    timeline TEXT NOT NULL,
    pitch TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    UNIQUE(order_id, dev_id)
);

CREATE TABLE IF NOT EXISTS dev_applications (
    app_id INTEGER PRIMARY KEY AUTOINCREMENT,
    applicant_id INTEGER NOT NULL,
    primary_niche TEXT NOT NULL,
    portfolio_url TEXT NOT NULL,
    tech_stack TEXT NOT NULL,
    experience_summary TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    reviewer_id INTEGER,
    review_note TEXT,
    review_message_id INTEGER,
    created_at TEXT NOT NULL,
    reviewed_at TEXT
);

CREATE TABLE IF NOT EXISTS affiliates (
    user_id INTEGER PRIMARY KEY,
    payout_handle TEXT NOT NULL,
    tracking_platform TEXT NOT NULL,
    tracking_link TEXT,
    total_sales_count INTEGER NOT NULL DEFAULT 0,
    total_gross_cents INTEGER NOT NULL DEFAULT 0,
    total_commission_cents INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS referrals (
    referral_id INTEGER PRIMARY KEY AUTOINCREMENT,
    affiliate_id INTEGER NOT NULL REFERENCES affiliates(user_id) ON DELETE CASCADE,
    product_name TEXT NOT NULL,
    gross_cents INTEGER NOT NULL,
    commission_cents INTEGER NOT NULL,
    platform TEXT NOT NULL,
    reference_code TEXT,
    logged_by INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS temp_voice_rooms (
    channel_id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    owner_id INTEGER NOT NULL,
    control_message_id INTEGER,
    is_locked INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS panel_messages (
    panel_key TEXT PRIMARY KEY,
    channel_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);
"""

POSTGRES_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS orders (
    order_id BIGSERIAL PRIMARY KEY,
    order_code TEXT UNIQUE NOT NULL,
    client_id BIGINT NOT NULL,
    winning_dev_id BIGINT,
    title TEXT NOT NULL,
    niche TEXT NOT NULL,
    budget_text TEXT NOT NULL,
    budget_cents BIGINT,
    deadline TEXT NOT NULL,
    description TEXT NOT NULL,
    ticket_channel_id BIGINT,
    job_board_message_id BIGINT,
    status TEXT NOT NULL DEFAULT 'open',
    agreed_price_cents BIGINT,
    is_founder_solo INTEGER NOT NULL DEFAULT 0,
    dev_payout_cents BIGINT,
    platform_fee_cents BIGINT,
    checkout_url TEXT,
    completed_message_id BIGINT,
    vouch_rating INTEGER,
    vouch_comment TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS silent_bids (
    bid_id BIGSERIAL PRIMARY KEY,
    order_id BIGINT NOT NULL REFERENCES orders(order_id) ON DELETE CASCADE,
    dev_id BIGINT NOT NULL,
    bid_cents BIGINT NOT NULL,
    timeline TEXT NOT NULL,
    pitch TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    UNIQUE(order_id, dev_id)
);

CREATE TABLE IF NOT EXISTS dev_applications (
    app_id BIGSERIAL PRIMARY KEY,
    applicant_id BIGINT NOT NULL,
    primary_niche TEXT NOT NULL,
    portfolio_url TEXT NOT NULL,
    tech_stack TEXT NOT NULL,
    experience_summary TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    reviewer_id BIGINT,
    review_note TEXT,
    review_message_id BIGINT,
    created_at TEXT NOT NULL,
    reviewed_at TEXT
);

CREATE TABLE IF NOT EXISTS affiliates (
    user_id BIGINT PRIMARY KEY,
    payout_handle TEXT NOT NULL,
    tracking_platform TEXT NOT NULL,
    tracking_link TEXT,
    total_sales_count INTEGER NOT NULL DEFAULT 0,
    total_gross_cents BIGINT NOT NULL DEFAULT 0,
    total_commission_cents BIGINT NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS referrals (
    referral_id BIGSERIAL PRIMARY KEY,
    affiliate_id BIGINT NOT NULL REFERENCES affiliates(user_id) ON DELETE CASCADE,
    product_name TEXT NOT NULL,
    gross_cents BIGINT NOT NULL,
    commission_cents BIGINT NOT NULL,
    platform TEXT NOT NULL,
    reference_code TEXT,
    logged_by BIGINT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS temp_voice_rooms (
    channel_id BIGINT PRIMARY KEY,
    guild_id BIGINT NOT NULL,
    owner_id BIGINT NOT NULL,
    control_message_id BIGINT,
    is_locked INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS panel_messages (
    panel_key TEXT PRIMARY KEY,
    channel_id BIGINT NOT NULL,
    message_id BIGINT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_orders_ticket_channel_id ON orders(ticket_channel_id);
CREATE INDEX IF NOT EXISTS idx_silent_bids_order_id ON silent_bids(order_id);
CREATE INDEX IF NOT EXISTS idx_dev_apps_applicant_status ON dev_applications(applicant_id, status);
CREATE INDEX IF NOT EXISTS idx_referrals_affiliate_id ON referrals(affiliate_id);
"""


@dataclass(frozen=True)
class OrderRecord:
    """Represents a custom build order and its private ticket state."""

    order_id: int
    order_code: str
    client_id: int
    winning_dev_id: Optional[int]
    title: str
    niche: str
    budget_text: str
    budget_cents: Optional[int]
    deadline: str
    description: str
    ticket_channel_id: Optional[int]
    job_board_message_id: Optional[int]
    status: str
    agreed_price_cents: Optional[int]
    is_founder_solo: bool
    dev_payout_cents: Optional[int]
    platform_fee_cents: Optional[int]
    checkout_url: Optional[str]
    completed_message_id: Optional[int]
    vouch_rating: Optional[int]
    vouch_comment: Optional[str]
    created_at: str
    updated_at: str

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> OrderRecord:
        return cls(
            order_id=int(row["order_id"]),
            order_code=row["order_code"],
            client_id=int(row["client_id"]),
            winning_dev_id=int(row["winning_dev_id"]) if row["winning_dev_id"] is not None else None,
            title=row["title"],
            niche=row["niche"],
            budget_text=row["budget_text"],
            budget_cents=int(row["budget_cents"]) if row["budget_cents"] is not None else None,
            deadline=row["deadline"],
            description=row["description"],
            ticket_channel_id=(
                int(row["ticket_channel_id"]) if row["ticket_channel_id"] is not None else None
            ),
            job_board_message_id=(
                int(row["job_board_message_id"]) if row["job_board_message_id"] is not None else None
            ),
            status=row["status"],
            agreed_price_cents=(
                int(row["agreed_price_cents"]) if row["agreed_price_cents"] is not None else None
            ),
            is_founder_solo=bool(row["is_founder_solo"]),
            dev_payout_cents=(
                int(row["dev_payout_cents"]) if row["dev_payout_cents"] is not None else None
            ),
            platform_fee_cents=(
                int(row["platform_fee_cents"]) if row["platform_fee_cents"] is not None else None
            ),
            checkout_url=row["checkout_url"],
            completed_message_id=(
                int(row["completed_message_id"]) if row["completed_message_id"] is not None else None
            ),
            vouch_rating=int(row["vouch_rating"]) if row["vouch_rating"] is not None else None,
            vouch_comment=row["vouch_comment"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )


@dataclass(frozen=True)
class SilentBidRecord:
    """Represents a private developer bid on a custom build order."""

    bid_id: int
    order_id: int
    dev_id: int
    bid_cents: int
    timeline: str
    pitch: str
    status: str
    created_at: str

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> SilentBidRecord:
        return cls(
            bid_id=int(row["bid_id"]),
            order_id=int(row["order_id"]),
            dev_id=int(row["dev_id"]),
            bid_cents=int(row["bid_cents"]),
            timeline=row["timeline"],
            pitch=row["pitch"],
            status=row["status"],
            created_at=row["created_at"],
        )


@dataclass(frozen=True)
class DevApplicationRecord:
    """Represents a Verified Developer application."""

    app_id: int
    applicant_id: int
    primary_niche: str
    portfolio_url: str
    tech_stack: str
    experience_summary: str
    status: str
    reviewer_id: Optional[int]
    review_note: Optional[str]
    review_message_id: Optional[int]
    created_at: str
    reviewed_at: Optional[str]

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> DevApplicationRecord:
        return cls(
            app_id=int(row["app_id"]),
            applicant_id=int(row["applicant_id"]),
            primary_niche=row["primary_niche"],
            portfolio_url=row["portfolio_url"],
            tech_stack=row["tech_stack"],
            experience_summary=row["experience_summary"],
            status=row["status"],
            reviewer_id=int(row["reviewer_id"]) if row["reviewer_id"] is not None else None,
            review_note=row["review_note"],
            review_message_id=(
                int(row["review_message_id"]) if row["review_message_id"] is not None else None
            ),
            created_at=row["created_at"],
            reviewed_at=row["reviewed_at"],
        )


@dataclass(frozen=True)
class AffiliateRecord:
    """Represents a registered 15% Affiliate Partner."""

    user_id: int
    payout_handle: str
    tracking_platform: str
    tracking_link: Optional[str]
    total_sales_count: int
    total_gross_cents: int
    total_commission_cents: int
    created_at: str
    updated_at: str

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> AffiliateRecord:
        return cls(
            user_id=int(row["user_id"]),
            payout_handle=row["payout_handle"],
            tracking_platform=row["tracking_platform"],
            tracking_link=row["tracking_link"],
            total_sales_count=int(row["total_sales_count"]),
            total_gross_cents=int(row["total_gross_cents"]),
            total_commission_cents=int(row["total_commission_cents"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )


@dataclass(frozen=True)
class ReferralRecord:
    """Represents a single verified affiliate-referred purchase."""

    referral_id: int
    affiliate_id: int
    product_name: str
    gross_cents: int
    commission_cents: int
    platform: str
    reference_code: Optional[str]
    logged_by: int
    created_at: str

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> ReferralRecord:
        return cls(
            referral_id=int(row["referral_id"]),
            affiliate_id=int(row["affiliate_id"]),
            product_name=row["product_name"],
            gross_cents=int(row["gross_cents"]),
            commission_cents=int(row["commission_cents"]),
            platform=row["platform"],
            reference_code=row["reference_code"],
            logged_by=int(row["logged_by"]),
            created_at=row["created_at"],
        )


@dataclass(frozen=True)
class TempVoiceRoomRecord:
    """Represents a dynamically spawned private preview voice room."""

    channel_id: int
    guild_id: int
    owner_id: int
    control_message_id: Optional[int]
    is_locked: bool
    created_at: str

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> TempVoiceRoomRecord:
        return cls(
            channel_id=int(row["channel_id"]),
            guild_id=int(row["guild_id"]),
            owner_id=int(row["owner_id"]),
            control_message_id=(
                int(row["control_message_id"]) if row["control_message_id"] is not None else None
            ),
            is_locked=bool(row["is_locked"]),
            created_at=row["created_at"],
        )


class Database:
    """Async repository supporting Supabase Postgres (DATABASE_URL) and local SQLite."""

    def __init__(self, db_path: Path, *, database_url: Optional[str] = None) -> None:
        self.db_path = Path(db_path)
        self.database_url = database_url
        self._sqlite_conn: Optional[aiosqlite.Connection] = None
        self._pg_pool: Optional[asyncpg.Pool] = None

    @property
    def is_postgres(self) -> bool:
        return self.database_url is not None

    async def connect(self) -> None:
        """Open the Postgres pool or local SQLite connection and ensure schema exists."""
        if self.database_url is not None:
            ssl_mode = "require" if "supabase" in self.database_url.lower() else None
            self._pg_pool = await asyncpg.create_pool(
                dsn=self.database_url,
                min_size=1,
                max_size=5,
                statement_cache_size=0,
                ssl=ssl_mode,
            )
            async with self._pg_pool.acquire() as conn:
                await conn.execute(POSTGRES_SCHEMA_SQL)
            return

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._sqlite_conn = await aiosqlite.connect(self.db_path)
        self._sqlite_conn.row_factory = aiosqlite.Row
        await self._sqlite_conn.execute("PRAGMA journal_mode = WAL;")
        await self._sqlite_conn.execute("PRAGMA foreign_keys = ON;")
        await self._sqlite_conn.executescript(SQLITE_SCHEMA_SQL)
        await self._sqlite_conn.commit()

    async def close(self) -> None:
        """Close active database connections cleanly."""
        if self._pg_pool is not None:
            await self._pg_pool.close()
            self._pg_pool = None
        if self._sqlite_conn is not None:
            await self._sqlite_conn.close()
            self._sqlite_conn = None

    # ------------------------------------------------------------------
    # Unified Query Helpers
    # ------------------------------------------------------------------

    async def _execute(self, sql: str, *params: Any) -> None:
        if self._pg_pool is not None:
            async with self._pg_pool.acquire() as conn:
                await conn.execute(to_pg_placeholders(sql), *params)
            return
        if self._sqlite_conn is None:
            raise RuntimeError("Database has not been initialized. Call await db.connect() first.")
        await self._sqlite_conn.execute(sql, params)
        await self._sqlite_conn.commit()

    async def _insert_returning_id(self, sql: str, pk_column: str, *params: Any) -> int:
        if self._pg_pool is not None:
            pg_sql = f"{to_pg_placeholders(sql)} RETURNING {pk_column}"
            async with self._pg_pool.acquire() as conn:
                val = await conn.fetchval(pg_sql, *params)
                return int(val)
        if self._sqlite_conn is None:
            raise RuntimeError("Database has not been initialized. Call await db.connect() first.")
        cursor = await self._sqlite_conn.execute(sql, params)
        await self._sqlite_conn.commit()
        assert cursor.lastrowid is not None
        return int(cursor.lastrowid)

    async def _fetchone(self, sql: str, *params: Any) -> Optional[Mapping[str, Any]]:
        if self._pg_pool is not None:
            async with self._pg_pool.acquire() as conn:
                row = await conn.fetchrow(to_pg_placeholders(sql), *params)
                return dict(row) if row is not None else None
        if self._sqlite_conn is None:
            raise RuntimeError("Database has not been initialized. Call await db.connect() first.")
        async with self._sqlite_conn.execute(sql, params) as cur:
            row = await cur.fetchone()
            return dict(row) if row is not None else None

    async def _fetchall(self, sql: str, *params: Any) -> list[Mapping[str, Any]]:
        if self._pg_pool is not None:
            async with self._pg_pool.acquire() as conn:
                rows = await conn.fetch(to_pg_placeholders(sql), *params)
                return [dict(r) for r in rows]
        if self._sqlite_conn is None:
            raise RuntimeError("Database has not been initialized. Call await db.connect() first.")
        async with self._sqlite_conn.execute(sql, params) as cur:
            rows = await cur.fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Orders & Silent Bidding
    # ------------------------------------------------------------------

    async def create_order(
        self,
        *,
        client_id: int,
        title: str,
        niche: str,
        budget_text: str,
        budget_cents: Optional[int],
        deadline: str,
        description: str,
    ) -> OrderRecord:
        """Create a new build order and assign a sequential order-xxxx code."""
        now = utc_now_iso()
        temp_code = f"pending-{now}-{client_id}"
        order_id = await self._insert_returning_id(
            """
            INSERT INTO orders (
                order_code, client_id, title, niche, budget_text, budget_cents,
                deadline, description, status, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)
            """,
            "order_id",
            temp_code,
            client_id,
            title,
            niche,
            budget_text,
            budget_cents,
            deadline,
            description,
            now,
            now,
        )
        order_code = f"order-{order_id:04d}"
        await self._execute(
            "UPDATE orders SET order_code = ? WHERE order_id = ?",
            order_code,
            order_id,
        )
        order = await self.get_order(order_id)
        assert order is not None
        return order

    async def set_order_channels(
        self,
        order_id: int,
        *,
        ticket_channel_id: Optional[int] = None,
        job_board_message_id: Optional[int] = None,
        completed_message_id: Optional[int] = None,
    ) -> None:
        """Attach Discord ticket channel and job-board/log message IDs to an order."""
        now = utc_now_iso()
        await self._execute(
            """
            UPDATE orders
            SET ticket_channel_id = COALESCE(?, ticket_channel_id),
                job_board_message_id = COALESCE(?, job_board_message_id),
                completed_message_id = COALESCE(?, completed_message_id),
                updated_at = ?
            WHERE order_id = ?
            """,
            ticket_channel_id,
            job_board_message_id,
            completed_message_id,
            now,
            order_id,
        )

    async def get_order(self, order_id: int) -> Optional[OrderRecord]:
        row = await self._fetchone("SELECT * FROM orders WHERE order_id = ?", order_id)
        return OrderRecord.from_row(row) if row else None

    async def get_order_by_code(self, order_code: str) -> Optional[OrderRecord]:
        normalized = order_code.strip().lower()
        if normalized.isdigit():
            normalized = f"order-{int(normalized):04d}"
        elif normalized.startswith("#") and normalized[1:].isdigit():
            normalized = f"order-{int(normalized[1:]):04d}"
        row = await self._fetchone("SELECT * FROM orders WHERE lower(order_code) = ?", normalized)
        return OrderRecord.from_row(row) if row else None

    async def get_order_by_channel(self, channel_id: int) -> Optional[OrderRecord]:
        row = await self._fetchone("SELECT * FROM orders WHERE ticket_channel_id = ?", channel_id)
        return OrderRecord.from_row(row) if row else None

    async def upsert_silent_bid(
        self,
        *,
        order_id: int,
        dev_id: int,
        bid_cents: int,
        timeline: str,
        pitch: str,
    ) -> SilentBidRecord:
        """Insert or update a developer's silent bid while the order is open."""
        now = utc_now_iso()
        await self._execute(
            """
            INSERT INTO silent_bids (order_id, dev_id, bid_cents, timeline, pitch, status, created_at)
            VALUES (?, ?, ?, ?, ?, 'pending', ?)
            ON CONFLICT(order_id, dev_id) DO UPDATE SET
                bid_cents = excluded.bid_cents,
                timeline = excluded.timeline,
                pitch = excluded.pitch,
                status = 'pending',
                created_at = excluded.created_at
            """,
            order_id,
            dev_id,
            bid_cents,
            timeline,
            pitch,
            now,
        )
        row = await self._fetchone(
            "SELECT * FROM silent_bids WHERE order_id = ? AND dev_id = ?",
            order_id,
            dev_id,
        )
        assert row is not None
        return SilentBidRecord.from_row(row)

    async def get_bid(self, bid_id: int) -> Optional[SilentBidRecord]:
        row = await self._fetchone("SELECT * FROM silent_bids WHERE bid_id = ?", bid_id)
        return SilentBidRecord.from_row(row) if row else None

    async def list_bids_for_order(self, order_id: int) -> list[SilentBidRecord]:
        rows = await self._fetchall(
            "SELECT * FROM silent_bids WHERE order_id = ? ORDER BY bid_id ASC",
            order_id,
        )
        return [SilentBidRecord.from_row(r) for r in rows]

    async def accept_bid(
        self, *, bid_id: int, is_founder_solo: bool = False
    ) -> tuple[OrderRecord, SilentBidRecord]:
        """Atomically accept a silent bid, lock the order, and compute the 100% or 85/15 split."""
        bid = await self.get_bid(bid_id)
        if bid is None:
            raise ValueError("Bid not found.")
        order = await self.get_order(bid.order_id)
        if order is None:
            raise ValueError("Associated order not found.")
        if order.status != "open":
            raise ValueError(f"Order {order.order_code} is no longer open for bidding (status: {order.status}).")

        split = calculate_order_split(bid.bid_cents, founder_solo=is_founder_solo)
        now = utc_now_iso()

        if self._pg_pool is not None:
            async with self._pg_pool.acquire() as conn:
                async with conn.transaction():
                    await conn.execute(
                        "UPDATE silent_bids SET status = 'accepted' WHERE bid_id = $1",
                        bid_id,
                    )
                    await conn.execute(
                        "UPDATE silent_bids SET status = 'rejected' WHERE order_id = $1 AND bid_id != $2",
                        order.order_id,
                        bid_id,
                    )
                    await conn.execute(
                        """
                        UPDATE orders
                        SET winning_dev_id = $1,
                            status = 'in_progress',
                            agreed_price_cents = $2,
                            is_founder_solo = $3,
                            dev_payout_cents = $4,
                            platform_fee_cents = $5,
                            updated_at = $6
                        WHERE order_id = $7
                        """,
                        bid.dev_id,
                        split.total_cents,
                        1 if split.is_founder_solo else 0,
                        split.dev_payout_cents,
                        split.platform_fee_cents,
                        now,
                        order.order_id,
                    )
        else:
            assert self._sqlite_conn is not None
            await self._sqlite_conn.execute(
                "UPDATE silent_bids SET status = 'accepted' WHERE bid_id = ?",
                (bid_id,),
            )
            await self._sqlite_conn.execute(
                "UPDATE silent_bids SET status = 'rejected' WHERE order_id = ? AND bid_id != ?",
                (order.order_id, bid_id),
            )
            await self._sqlite_conn.execute(
                """
                UPDATE orders
                SET winning_dev_id = ?,
                    status = 'in_progress',
                    agreed_price_cents = ?,
                    is_founder_solo = ?,
                    dev_payout_cents = ?,
                    platform_fee_cents = ?,
                    updated_at = ?
                WHERE order_id = ?
                """,
                (
                    bid.dev_id,
                    split.total_cents,
                    1 if split.is_founder_solo else 0,
                    split.dev_payout_cents,
                    split.platform_fee_cents,
                    now,
                    order.order_id,
                ),
            )
            await self._sqlite_conn.commit()

        updated_order = await self.get_order(order.order_id)
        updated_bid = await self.get_bid(bid_id)
        assert updated_order is not None and updated_bid is not None
        return updated_order, updated_bid

    async def update_order_status(self, order_id: int, status: str) -> OrderRecord:
        now = utc_now_iso()
        await self._execute(
            "UPDATE orders SET status = ?, updated_at = ? WHERE order_id = ?",
            status,
            now,
            order_id,
        )
        order = await self.get_order(order_id)
        assert order is not None
        return order

    async def set_order_checkout_url(self, order_id: int, checkout_url: str) -> OrderRecord:
        now = utc_now_iso()
        await self._execute(
            "UPDATE orders SET checkout_url = ?, updated_at = ? WHERE order_id = ?",
            checkout_url,
            now,
            order_id,
        )
        order = await self.get_order(order_id)
        assert order is not None
        return order

    async def complete_order(
        self,
        order_id: int,
        *,
        final_price_cents: Optional[int] = None,
        is_founder_solo: Optional[bool] = None,
    ) -> OrderRecord:
        """Finalize an order as completed with verified split amounts."""
        order = await self.get_order(order_id)
        if order is None:
            raise ValueError("Order not found.")

        price = final_price_cents if final_price_cents is not None else order.agreed_price_cents
        if price is None or price <= 0:
            raise ValueError("Final order amount must be provided because no accepted bid price is stored.")

        solo_flag = order.is_founder_solo if is_founder_solo is None else is_founder_solo
        split = calculate_order_split(price, founder_solo=solo_flag)
        now = utc_now_iso()
        await self._execute(
            """
            UPDATE orders
            SET status = 'completed',
                agreed_price_cents = ?,
                is_founder_solo = ?,
                dev_payout_cents = ?,
                platform_fee_cents = ?,
                updated_at = ?
            WHERE order_id = ?
            """,
            split.total_cents,
            1 if split.is_founder_solo else 0,
            split.dev_payout_cents,
            split.platform_fee_cents,
            now,
            order_id,
        )
        updated = await self.get_order(order_id)
        assert updated is not None
        return updated

    async def save_order_vouch(self, order_id: int, *, rating: int, comment: str) -> OrderRecord:
        """Save the client's 1-5 star rating and review on a completed order."""
        if not 1 <= rating <= 5:
            raise ValueError("Rating must be between 1 and 5.")
        now = utc_now_iso()
        await self._execute(
            """
            UPDATE orders
            SET vouch_rating = ?,
                vouch_comment = ?,
                updated_at = ?
            WHERE order_id = ?
            """,
            rating,
            comment,
            now,
            order_id,
        )
        updated = await self.get_order(order_id)
        assert updated is not None
        return updated

    # ------------------------------------------------------------------
    # Verified Dev Applications
    # ------------------------------------------------------------------

    async def has_pending_dev_application(self, applicant_id: int) -> bool:
        row = await self._fetchone(
            "SELECT 1 AS found FROM dev_applications WHERE applicant_id = ? AND status = 'pending' LIMIT 1",
            applicant_id,
        )
        return row is not None

    async def create_dev_application(
        self,
        *,
        applicant_id: int,
        primary_niche: str,
        portfolio_url: str,
        tech_stack: str,
        experience_summary: str,
    ) -> DevApplicationRecord:
        now = utc_now_iso()
        app_id = await self._insert_returning_id(
            """
            INSERT INTO dev_applications (
                applicant_id, primary_niche, portfolio_url, tech_stack,
                experience_summary, status, created_at
            )
            VALUES (?, ?, ?, ?, ?, 'pending', ?)
            """,
            "app_id",
            applicant_id,
            primary_niche,
            portfolio_url,
            tech_stack,
            experience_summary,
            now,
        )
        record = await self.get_dev_application(app_id)
        assert record is not None
        return record

    async def set_dev_application_message(self, app_id: int, message_id: int) -> None:
        await self._execute(
            "UPDATE dev_applications SET review_message_id = ? WHERE app_id = ?",
            message_id,
            app_id,
        )

    async def get_dev_application(self, app_id: int) -> Optional[DevApplicationRecord]:
        row = await self._fetchone("SELECT * FROM dev_applications WHERE app_id = ?", app_id)
        return DevApplicationRecord.from_row(row) if row else None

    async def review_dev_application(
        self,
        app_id: int,
        *,
        status: str,
        reviewer_id: int,
        review_note: Optional[str] = None,
    ) -> DevApplicationRecord:
        if status not in {"approved", "rejected"}:
            raise ValueError("Invalid review status.")
        app = await self.get_dev_application(app_id)
        if app is None:
            raise ValueError("Application not found.")
        if app.status != "pending":
            raise ValueError(f"Application #{app_id} was already {app.status}.")
        now = utc_now_iso()
        await self._execute(
            """
            UPDATE dev_applications
            SET status = ?,
                reviewer_id = ?,
                review_note = ?,
                reviewed_at = ?
            WHERE app_id = ?
            """,
            status,
            reviewer_id,
            review_note,
            now,
            app_id,
        )
        updated = await self.get_dev_application(app_id)
        assert updated is not None
        return updated

    # ------------------------------------------------------------------
    # Affiliate Program (15% Rev-Share)
    # ------------------------------------------------------------------

    async def register_affiliate(
        self,
        *,
        user_id: int,
        payout_handle: str,
        tracking_platform: str,
        tracking_link: Optional[str] = None,
    ) -> AffiliateRecord:
        now = utc_now_iso()
        await self._execute(
            """
            INSERT INTO affiliates (
                user_id, payout_handle, tracking_platform, tracking_link,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                payout_handle = excluded.payout_handle,
                tracking_platform = excluded.tracking_platform,
                tracking_link = COALESCE(excluded.tracking_link, affiliates.tracking_link),
                updated_at = excluded.updated_at
            """,
            user_id,
            payout_handle,
            tracking_platform,
            tracking_link,
            now,
            now,
        )
        rec = await self.get_affiliate(user_id)
        assert rec is not None
        return rec

    async def get_affiliate(self, user_id: int) -> Optional[AffiliateRecord]:
        row = await self._fetchone("SELECT * FROM affiliates WHERE user_id = ?", user_id)
        return AffiliateRecord.from_row(row) if row else None

    async def log_referral(
        self,
        *,
        affiliate_id: int,
        product_name: str,
        gross_cents: int,
        platform: str,
        logged_by: int,
        reference_code: Optional[str] = None,
    ) -> tuple[ReferralRecord, AffiliateRecord]:
        """Log a verified referral sale and atomically increment 15% commission totals."""
        payout = calculate_affiliate_commission(gross_cents, quantity=1)
        now = utc_now_iso()

        await self._execute(
            """
            INSERT INTO affiliates (user_id, payout_handle, tracking_platform, created_at, updated_at)
            VALUES (?, 'Pending Setup', ?, ?, ?)
            ON CONFLICT(user_id) DO NOTHING
            """,
            affiliate_id,
            platform,
            now,
            now,
        )

        referral_id = await self._insert_returning_id(
            """
            INSERT INTO referrals (
                affiliate_id, product_name, gross_cents, commission_cents,
                platform, reference_code, logged_by, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            "referral_id",
            affiliate_id,
            product_name,
            payout.gross_cents,
            payout.commission_cents,
            platform,
            reference_code,
            logged_by,
            now,
        )

        await self._execute(
            """
            UPDATE affiliates
            SET total_sales_count = total_sales_count + 1,
                total_gross_cents = total_gross_cents + ?,
                total_commission_cents = total_commission_cents + ?,
                updated_at = ?
            WHERE user_id = ?
            """,
            payout.gross_cents,
            payout.commission_cents,
            now,
            affiliate_id,
        )

        ref_row = await self._fetchone("SELECT * FROM referrals WHERE referral_id = ?", referral_id)
        assert ref_row is not None
        referral = ReferralRecord.from_row(ref_row)

        affiliate = await self.get_affiliate(affiliate_id)
        assert affiliate is not None
        return referral, affiliate

    async def get_affiliate_leaderboard(self, limit: int = 10) -> list[AffiliateRecord]:
        rows = await self._fetchall(
            """
            SELECT * FROM affiliates
            ORDER BY total_commission_cents DESC, total_sales_count DESC, updated_at ASC
            LIMIT ?
            """,
            limit,
        )
        return [AffiliateRecord.from_row(r) for r in rows]

    async def get_affiliate_totals(self) -> dict[str, int]:
        row = await self._fetchone(
            """
            SELECT COUNT(*) AS partner_count,
                   COALESCE(SUM(total_sales_count), 0) AS total_sales,
                   COALESCE(SUM(total_gross_cents), 0) AS total_gross_cents,
                   COALESCE(SUM(total_commission_cents), 0) AS total_commission_cents
            FROM affiliates
            """
        )
        assert row is not None
        return {
            "partner_count": int(row["partner_count"]),
            "total_sales": int(row["total_sales"]),
            "total_gross_cents": int(row["total_gross_cents"]),
            "total_commission_cents": int(row["total_commission_cents"]),
        }

    # ------------------------------------------------------------------
    # Temporary Preview Voice Rooms
    # ------------------------------------------------------------------

    async def register_temp_voice_room(
        self,
        *,
        channel_id: int,
        guild_id: int,
        owner_id: int,
        control_message_id: Optional[int] = None,
        is_locked: bool = True,
    ) -> TempVoiceRoomRecord:
        now = utc_now_iso()
        await self._execute(
            """
            INSERT INTO temp_voice_rooms (channel_id, guild_id, owner_id, control_message_id, is_locked, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(channel_id) DO UPDATE SET
                owner_id = excluded.owner_id,
                control_message_id = COALESCE(excluded.control_message_id, temp_voice_rooms.control_message_id),
                is_locked = excluded.is_locked
            """,
            channel_id,
            guild_id,
            owner_id,
            control_message_id,
            1 if is_locked else 0,
            now,
        )
        rec = await self.get_temp_voice_room(channel_id)
        assert rec is not None
        return rec

    async def set_temp_voice_control_message(self, channel_id: int, message_id: int) -> None:
        await self._execute(
            "UPDATE temp_voice_rooms SET control_message_id = ? WHERE channel_id = ?",
            message_id,
            channel_id,
        )

    async def set_temp_voice_locked(self, channel_id: int, is_locked: bool) -> Optional[TempVoiceRoomRecord]:
        await self._execute(
            "UPDATE temp_voice_rooms SET is_locked = ? WHERE channel_id = ?",
            1 if is_locked else 0,
            channel_id,
        )
        return await self.get_temp_voice_room(channel_id)

    async def get_temp_voice_room(self, channel_id: int) -> Optional[TempVoiceRoomRecord]:
        row = await self._fetchone("SELECT * FROM temp_voice_rooms WHERE channel_id = ?", channel_id)
        return TempVoiceRoomRecord.from_row(row) if row else None

    async def delete_temp_voice_room(self, channel_id: int) -> None:
        await self._execute("DELETE FROM temp_voice_rooms WHERE channel_id = ?", channel_id)

    async def list_temp_voice_rooms(self) -> list[TempVoiceRoomRecord]:
        rows = await self._fetchall("SELECT * FROM temp_voice_rooms")
        return [TempVoiceRoomRecord.from_row(r) for r in rows]

    # ------------------------------------------------------------------
    # Persistent Panel Tracking
    # ------------------------------------------------------------------

    async def set_panel_message(self, panel_key: str, *, channel_id: int, message_id: int) -> None:
        now = utc_now_iso()
        await self._execute(
            """
            INSERT INTO panel_messages (panel_key, channel_id, message_id, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(panel_key) DO UPDATE SET
                channel_id = excluded.channel_id,
                message_id = excluded.message_id,
                updated_at = excluded.updated_at
            """,
            panel_key,
            channel_id,
            message_id,
            now,
        )

    async def get_panel_message(self, panel_key: str) -> Optional[dict[str, Any]]:
        row = await self._fetchone(
            "SELECT panel_key, channel_id, message_id, updated_at FROM panel_messages WHERE panel_key = ?",
            panel_key,
        )
        return dict(row) if row is not None else None
