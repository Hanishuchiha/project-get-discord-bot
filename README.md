# Project: GET Discord Marketplace Bot

Modular `discord.py` (v2.4+) + `aiosqlite` automation bot powering **Project: GET** — a Discord digital products storefront, 15% rev-share affiliate hub, and dual-protected custom development marketplace.

## Features

- **Native Server Onboarding (`cogs/onboarding.py`)**
  - Configures Discord's built-in **Channels & Roles** onboarding (`guild.edit_onboarding(...)`) via `/setup_native_onboarding` (and automatically on first boot) so new members unlock **Store & Tools**, **Hire Builders**, **Earn 15%**, and optional tech niche pings without any extra text channel.
- **Custom Build Tickets & Silent Bidding (`cogs/tickets_bidding.py`)**
  - Modal-driven **Request a Custom Build** flow creating private `order-xxxx` channels under `🎫 ACTIVE ORDER TICKETS` and anonymized briefs in `📋・dev-job-board`.
  - **Silent Bidding** delivered exclusively into the client's private ticket with automatic **85/15** (or **100% Founder Solo**) split breakdowns.
  - One-click bid acceptance locking the job board, inviting the winning dev into `order-xxxx`, and providing a **Ready for Live Preview** ping button + `/split_calc` & `/set_checkout_link`.
- **Verified Dev Onboarding & Client Vouches (`cogs/verification_vouches.py`)**
  - **Apply for Verified Dev** modal routed to `💬・dev-lounge` with persistent **Approve / Reject** controls.
  - `/complete_order` receipt generator and client **1–5★ Vouch** modal logging verified reviews to `🏆・completed-orders`.
- **15% Affiliate Partner Program (`cogs/affiliate_tools.py`)**
  - `/register_affiliate`, `/affiliate_calc`, Founder-only `/log_referral`, and `/affiliate_leaderboard`.
- **Storefront Publisher & Admin (`cogs/storefront_admin.py`)**
  - Founder-only `/publish_product` modal routing formatted Free Open-Source and Commercial cards to `🆓・free-open-source` / `🛒・commercial-storefront` (with optional niche pings & `📢・releases-and-updates` cross-posting), `/setup_all_panels`, and `/harden_server`.
- **Auto-Spawning Temporary Preview Rooms (`cogs/temp_voice.py`)**
  - Joining `➕ Join to Create Preview Call` automatically spawns a private, locked 720p screen-share voice room (`🎬 Preview • <user>`) with interactive **Lock/Unlock**, **Invite Client / Dev**, and **Close Room** buttons, and auto-deletes when empty.

## Project Structure

```text
project_overworld_bot/
├── main.py
├── config.py
├── database.py
├── assets/
│   ├── bot_avatar.png
│   └── server_icon.png
├── cogs/
│   ├── __init__.py
│   ├── onboarding.py
│   ├── tickets_bidding.py
│   ├── verification_vouches.py
│   ├── affiliate_tools.py
│   ├── storefront_admin.py
│   └── temp_voice.py
├── tests/
│   ├── test_business_logic.py
│   └── test_database.py
├── requirements.txt
├── .env.example
└── README.md
```

## Setup & Running

1. **Create and activate a virtual environment:**
   ```bash
   python -m venv .venv
   # Windows PowerShell:
   .\.venv\Scripts\Activate.ps1
   # Linux / macOS:
   source .venv/bin/activate
   ```

2. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

3. **Configure environment variables:**
   ```bash
   cp .env.example .env
   ```
   Edit `.env` and fill in `DISCORD_TOKEN` (and optionally `GUILD_ID` for instant guild-scoped slash command sync).

4. **Discord Developer Portal Requirements:**
   Enable **Server Members Intent** and **Message Content Intent** under **Bot → Privileged Gateway Intents**, and ensure the bot's top role sits above `Verified Dev`, `Verified Client`, `Affiliate Partner`, `Access: *`, and `Niche: *` in **Server Settings → Roles**.

5. **Run the bot:**
   ```bash
   python main.py
   ```
   On first ready, the bot automatically enables **Native Server Onboarding** and deploys the persistent interactive panels in `📝・request-a-build` and `🧑‍💻・apply-as-dev` (or run `/setup_all_panels` anytime).

## Running Tests

```bash
pytest -v
```
