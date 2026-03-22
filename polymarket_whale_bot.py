#!/usr/bin/env python3
"""
Polymarket Whale Tracker — Telegram Bot
----------------------------------------
Tracks large trades and whale wallet activity on Polymarket.
Supports slash commands: /leaderboard, /status, /threshold, /keywords, /help

Requires: pip install "python-telegram-bot[job-queue]" requests

Setup:
  1. Create a bot via @BotFather on Telegram
  2. Get your Chat ID from @userinfobot
  3. Set BOT_TOKEN and CHAT_ID below
  4. Run: python3 polymarket_whale_bot.py
"""

import os
import logging
import requests
from datetime import datetime, timezone

try:
    import asyncio
    from telegram import Update
    from telegram.constants import ParseMode
    from telegram.ext import Application, CommandHandler, ContextTypes
except ImportError:
    print('Missing dependency. Run:  pip install "python-telegram-bot[job-queue]" requests')
    exit(1)

# ═══════════════════════════════════════════════════════════════════
#  CONFIG
# ═══════════════════════════════════════════════════════════════════
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "8211329121:AAF5lgjbN9w0j7sdmHKLGGY9XHhVKfxtmY4")
CHAT_ID   = os.getenv("TELEGRAM_CHAT_ID",   "520941602")

# Minimum USD value of a trade to trigger a whale alert (size * price)
WHALE_THRESHOLD = 5_000

# How often to poll (seconds)
POLL_INTERVAL = 60

# Wallet addresses to always track regardless of size
WATCH_WALLETS: list[str] = [
    # "0xYourWalletHere",
]

# Keywords to highlight — all whale trades come through, matching ones get ⭐
KEYWORDS: list[str] = [
    "Trump",
    "Bitcoin",
    "election",
    "Fed",
    "crypto",
    "politician",
    "impeached",
    "out",
    "Kash Patel",
    "oil",
]

# ═══════════════════════════════════════════════════════════════════
#  API
# ═══════════════════════════════════════════════════════════════════
DATA_API  = "https://data-api.polymarket.com"
GAMMA_API = "https://gamma-api.polymarket.com"

logging.basicConfig(format="%(asctime)s [%(levelname)s] %(message)s", level=logging.INFO)
log = logging.getLogger(__name__)

state = {
    "whale_threshold": WHALE_THRESHOLD,
    "seen_trade_ids": set(),
    "seen_wallet_trade_ids": set(),
    "alerts_sent": 0,
    "started_at": datetime.now(timezone.utc),
}


# ───────────────────────────────────────────────────────────────────
#  API helpers
# ───────────────────────────────────────────────────────────────────

def get_recent_trades(limit: int = 200) -> list[dict]:
    try:
        r = requests.get(f"{DATA_API}/trades", params={"limit": limit}, timeout=10)
        r.raise_for_status()
        return r.json() or []
    except Exception as e:
        log.warning(f"Failed to fetch trades: {e}")
        return []


def get_wallet_trades(address: str, limit: int = 20) -> list[dict]:
    try:
        r = requests.get(f"{DATA_API}/trades", params={"maker": address, "limit": limit}, timeout=10)
        r.raise_for_status()
        return r.json() or []
    except Exception as e:
        log.warning(f"Failed to fetch wallet trades: {e}")
        return []


def get_leaderboard_data(limit: int = 10) -> list[dict]:
    try:
        r = requests.get(f"{DATA_API}/leaderboard", params={"limit": limit, "window": "monthly"}, timeout=10)
        r.raise_for_status()
        data = r.json()
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            return data.get("data", data.get("leaderboard", []))
        return []
    except Exception as e:
        log.warning(f"Failed to fetch leaderboard: {e}")
        return []


# ───────────────────────────────────────────────────────────────────
#  Helpers
# ───────────────────────────────────────────────────────────────────

def fmt_usd(value) -> str:
    try:
        return f"${float(value):,.2f}"
    except Exception:
        return str(value)


def fmt_pct(value) -> str:
    try:
        return f"{float(value)*100:.1f}%"
    except Exception:
        return str(value)


def fmt_wallet(addr: str) -> str:
    if addr and len(addr) > 10:
        return f"`{addr[:6]}...{addr[-4:]}`"
    return f"`{addr}`"


def check_keywords(title: str) -> list[str]:
    if not KEYWORDS or not title:
        return []
    title_lower = title.lower()
    return [kw for kw in KEYWORDS if kw.lower() in title_lower]


def get_trade_usd(trade: dict) -> float:
    """Calculate USD value of a trade using size * price."""
    try:
        return float(trade.get("size", 0)) * float(trade.get("price", 0))
    except Exception:
        return 0.0


def get_trade_id(trade: dict) -> str:
    """Get a unique ID for a trade — use transactionHash if no id field."""
    return trade.get("id") or trade.get("transactionHash") or ""


def build_whale_alert(trade: dict) -> str:
    usd_value  = get_trade_usd(trade)
    side       = trade.get("side", "?").upper()
    outcome    = trade.get("outcome", "?")
    wallet     = trade.get("proxyWallet") or trade.get("maker", "")
    title      = trade.get("title", "Unknown Market")
    slug       = trade.get("eventSlug") or trade.get("slug", "")
    name       = trade.get("name") or trade.get("pseudonym") or ""
    price      = trade.get("price", 0)
    side_emoji = "🟢" if side == "BUY" else "🔴"
    ts         = datetime.now(timezone.utc).strftime("%H:%M UTC")
    matched    = check_keywords(title)
    url        = f"https://polymarket.com/event/{slug}" if slug else "https://polymarket.com"

    header = (
        f"⭐ *KEYWORD MATCH: {', '.join(matched)}*\n🐋 *Whale Trade Detected*  {side_emoji}"
        if matched else
        f"🐋 *Whale Trade Detected*  {side_emoji}"
    )

    trader_line = f"👤 *Trader:* {name} ({fmt_wallet(wallet)})" if name else f"👤 *Wallet:* {fmt_wallet(wallet)}"

    return "\n".join([
        header,
        "",
        f"📊 *Market:* {title}",
        f"💰 *Size:* {fmt_usd(usd_value)}",
        f"📈 *Price:* {fmt_pct(price)} on *{outcome}*",
        trader_line,
        f"⏰ {ts}",
        "",
        f"[View on Polymarket]({url})",
    ])


def build_wallet_alert(trade: dict, label: str = "") -> str:
    usd_value  = get_trade_usd(trade)
    side       = trade.get("side", "?").upper()
    outcome    = trade.get("outcome", "?")
    wallet     = trade.get("proxyWallet") or trade.get("maker", "")
    title      = trade.get("title", "Unknown Market")
    slug       = trade.get("eventSlug") or trade.get("slug", "")
    price      = trade.get("price", 0)
    side_emoji = "🟢" if side == "BUY" else "🔴"
    display    = label or fmt_wallet(wallet)
    url        = f"https://polymarket.com/event/{slug}" if slug else "https://polymarket.com"

    return "\n".join([
        f"👁️ *Watched Wallet Activity*  {side_emoji}",
        "",
        f"👤 *Wallet:* {display}",
        f"📊 *Market:* {title}",
        f"💰 *Size:* {fmt_usd(usd_value)}",
        f"📈 *Price:* {fmt_pct(price)} on *{outcome}*",
        "",
        f"[View on Polymarket]({url})",
    ])


def build_leaderboard_msg(entries: list[dict]) -> str:
    if not entries:
        return "⚠️ Could not load leaderboard right now. Try again in a moment."

    medal = ["🥇", "🥈", "🥉"]
    lines = ["🏆 *Polymarket Top Traders — Monthly*", ""]

    for i, entry in enumerate(entries[:10]):
        icon    = medal[i] if i < 3 else f"{i+1}."
        name    = entry.get("name") or entry.get("pseudonym") or entry.get("username") or ""
        addr    = entry.get("proxyWallet") or entry.get("address") or entry.get("wallet") or ""
        pnl     = entry.get("pnl") or entry.get("profit") or entry.get("profitLoss") or 0
        vol     = entry.get("volume") or entry.get("totalVolume") or 0
        display = name if name else fmt_wallet(addr)
        lines.append(f"{icon} {display}")
        lines.append(f"   💵 P&L: *{fmt_usd(pnl)}*  |  Vol: {fmt_usd(vol)}")

    lines += ["", "[Full Leaderboard](https://polymarket.com/leaderboard)"]
    return "\n".join(lines)


# ───────────────────────────────────────────────────────────────────
#  Command handlers
# ───────────────────────────────────────────────────────────────────

async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = (
        "🤖 *Polymarket Whale Tracker*\n\n"
        "Alerts you when big money moves on Polymarket.\n\n"
        "*Commands:*\n"
        "/leaderboard — Top traders this month\n"
        "/status — Bot stats and settings\n"
        "/keywords — List active keyword filters\n"
        "/threshold 10000 — Set whale minimum to $10k\n"
        "/help — Show this message"
    )
    await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)


async def cmd_leaderboard(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("⏳ Fetching leaderboard...")
    entries = get_leaderboard_data(limit=10)
    msg = build_leaderboard_msg(entries)
    await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN, disable_web_page_preview=True)


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uptime = datetime.now(timezone.utc) - state["started_at"]
    hours, rem = divmod(int(uptime.total_seconds()), 3600)
    minutes = rem // 60
    msg = (
        f"📡 *Bot Status*\n\n"
        f"🟢 Running for {hours}h {minutes}m\n"
        f"🐋 Whale threshold: *{fmt_usd(state['whale_threshold'])}*\n"
        f"🔔 Alerts sent: *{state['alerts_sent']}*\n"
        f"👁️ Watched wallets: *{len(WATCH_WALLETS)}*\n"
        f"⏱️ Poll interval: *{POLL_INTERVAL}s*"
    )
    await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)


async def cmd_keywords(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not KEYWORDS:
        await update.message.reply_text("No keywords set.")
        return
    kw_list = "\n".join(f"• {kw}" for kw in KEYWORDS)
    msg = f"⭐ *Active Keywords*\n\n{kw_list}\n\n_Matching trades get a ⭐ highlight._"
    await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)


async def cmd_threshold(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text(
            f"Current threshold: *{fmt_usd(state['whale_threshold'])}*\nUsage: `/threshold 10000`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return
    try:
        new_val = float(context.args[0].replace("$", "").replace(",", ""))
        if new_val < 1:
            await update.message.reply_text("⚠️ Minimum threshold is $1.")
            return
        state["whale_threshold"] = new_val
        await update.message.reply_text(
            f"✅ Whale threshold updated to *{fmt_usd(new_val)}*",
            parse_mode=ParseMode.MARKDOWN,
        )
    except ValueError:
        await update.message.reply_text("❌ Invalid. Example: `/threshold 10000`", parse_mode=ParseMode.MARKDOWN)


# ───────────────────────────────────────────────────────────────────
#  Polling job
# ───────────────────────────────────────────────────────────────────

async def poll_job(context: ContextTypes.DEFAULT_TYPE):
    bot = context.bot

    async def send(text: str):
        try:
            await bot.send_message(
                chat_id=CHAT_ID,
                text=text,
                parse_mode=ParseMode.MARKDOWN,
                disable_web_page_preview=True,
            )
        except Exception as e:
            log.warning(f"Failed to send message: {e}")

    # Whale trades
    trades = get_recent_trades(limit=200)
    new_alerts = 0
    for trade in trades:
        tid = get_trade_id(trade)
        if not tid or tid in state["seen_trade_ids"]:
            continue
        state["seen_trade_ids"].add(tid)

        usd_value = get_trade_usd(trade)
        if usd_value >= state["whale_threshold"]:
            await send(build_whale_alert(trade))
            state["alerts_sent"] += 1
            new_alerts += 1
            log.info(f"Whale alert sent: {fmt_usd(usd_value)} — {trade.get('title', '')}")
            await asyncio.sleep(0.5)

    if new_alerts == 0:
        log.info(f"Poll complete — no new trades above {fmt_usd(state['whale_threshold'])}")

    # Watched wallets
    for addr in WATCH_WALLETS:
        for trade in get_wallet_trades(addr, limit=20):
            tid = get_trade_id(trade)
            if not tid or tid in state["seen_wallet_trade_ids"]:
                continue
            state["seen_wallet_trade_ids"].add(tid)
            await send(build_wallet_alert(trade, label=fmt_wallet(addr)))
            state["alerts_sent"] += 1
            log.info(f"Wallet alert: {addr[:8]}...")
            await asyncio.sleep(0.5)

    # Memory guard
    if len(state["seen_trade_ids"]) > 50_000:
        state["seen_trade_ids"] = set(list(state["seen_trade_ids"])[-10_000:])


# ───────────────────────────────────────────────────────────────────
#  Startup
# ───────────────────────────────────────────────────────────────────

async def post_init(application: Application):
    log.info("Seeding existing trade IDs to avoid startup flood...")
    trades = get_recent_trades(limit=200)
    for t in trades:
        tid = get_trade_id(t)
        if tid:
            state["seen_trade_ids"].add(tid)
    for addr in WATCH_WALLETS:
        for t in get_wallet_trades(addr, limit=20):
            tid = get_trade_id(t)
            if tid:
                state["seen_wallet_trade_ids"].add(tid)
    log.info(f"Seeded {len(state['seen_trade_ids'])} trades. Watching for trades >= {fmt_usd(state['whale_threshold'])}")

    await application.bot.send_message(
        chat_id=CHAT_ID,
        text=(
            f"🤖 *Polymarket Whale Tracker started!*\n"
            f"Whale threshold: {fmt_usd(state['whale_threshold'])}\n"
            f"Keywords active: {len(KEYWORDS)}\n"
            f"Type /help for all commands."
        ),
        parse_mode=ParseMode.MARKDOWN,
    )


# ───────────────────────────────────────────────────────────────────
#  Main
# ───────────────────────────────────────────────────────────────────

def main():
    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .build()
    )

    app.add_handler(CommandHandler("help",        cmd_help))
    app.add_handler(CommandHandler("start",       cmd_help))
    app.add_handler(CommandHandler("leaderboard", cmd_leaderboard))
    app.add_handler(CommandHandler("status",      cmd_status))
    app.add_handler(CommandHandler("threshold",   cmd_threshold))
    app.add_handler(CommandHandler("keywords",    cmd_keywords))

    app.job_queue.run_repeating(poll_job, interval=POLL_INTERVAL, first=5)

    log.info("Bot starting...")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
