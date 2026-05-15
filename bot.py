#!/usr/bin/env python3
"""
Personal Spiritual & Career Coach — Telegram Bot

Features:
  - Prayer alerts for all 5 daily prayers (Atlanta, GA) via Aladhan API
  - Dynamic dua engine — reads recent journal for context (family/stress)
  - /journal command backed by SQLite; bot remembers your journey
  - 9 AM & 2 PM hustle reminders toward the $125k goal
  - Daily Al-Fatiha learning text sent at Fajr, verse-by-verse

Setup:
  export TELEGRAM_BOT_TOKEN="your-token-from-BotFather"
  export TELEGRAM_CHAT_ID="your-numeric-chat-id"
  python3 bot.py

Requirements:
  pip install -r requirements.txt
  Python 3.9+ required (uses zoneinfo)
"""

import os
import logging
import sqlite3
from datetime import datetime, timedelta, time as dtime
from zoneinfo import ZoneInfo

import requests
from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import Application, CommandHandler, ContextTypes

# ═══════════════════════════════════════════════════════════════════
#  CONFIG — set via environment variables before running
# ═══════════════════════════════════════════════════════════════════
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
CHAT_ID   = int(os.getenv("TELEGRAM_CHAT_ID", "0"))

ATLANTA_TZ  = ZoneInfo("America/New_York")
ALADHAN_URL = "https://api.aladhan.com/v1/timingsByCity"
CALC_METHOD = 2    # ISNA — standard calculation method for North America
DB_PATH     = "journal.db"

logging.basicConfig(format="%(asctime)s [%(levelname)s] %(message)s", level=logging.INFO)
log = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════════
#  DUA LIBRARY
# ═══════════════════════════════════════════════════════════════════
DUAS: dict[str, dict] = {
    "protection": {
        "title":    "🛡️ Protection Dua — for Arlo",
        "phonetic": "A'oodhu bi kalimaatillaahi at-taammati min sharri maa khalaq",
        "english":  "I seek refuge in the perfect words of Allah from the evil of what He has created.",
        "note":     "Recite 3× every morning and evening to shield your family.",
    },
    "ease": {
        "title":    "🌊 Dua for Ease",
        "phonetic": "Allaahumma laa sahla illaa maa ja'altahu sahlan, wa anta taj'alul-hazna idhaa shi'ta sahlan",
        "english":  "O Allah, there is no ease except what You make easy, and You make grief easy if You wish.",
        "note":     "Say this when the weight feels too heavy.",
    },
    "fajr": {
        "title":    "🌅 Morning Remembrance",
        "phonetic": "Allaahumma bika asbahnaa wa bika amsaynaa wa bika nahyaa wa bika namootu wa ilayka an-nushoor",
        "english":  "O Allah, by You we enter the morning, by You we enter the evening, by You we live, by You we die, and to You is the resurrection.",
        "note":     "",
    },
    "dhuhr": {
        "title":    "☀️ Midday Dua",
        "phonetic": "Allaahumma antal-awwalu fa-laysa qablaka shay', wa antal-aakhiru fa-laysa ba'daka shay'",
        "english":  "O Allah, You are the First and nothing came before You; You are the Last and nothing comes after You.",
        "note":     "Pause, realign, remember who you're working for.",
    },
    "asr": {
        "title":    "🌤️ Afternoon Dua",
        "phonetic": "Subhaanallaahi wa bihamdihi, subhaanallaahil-'adheem",
        "english":  "Glory be to Allah and His is the praise; Glory be to Allah the Magnificent.",
        "note":     "Two phrases beloved to Allah — light on the tongue, heavy on the scale.",
    },
    "maghrib": {
        "title":    "🌇 Evening Dua",
        "phonetic": "Allaahumma innee as-aluka khayra haadhill-layli wa khayra maa feehi",
        "english":  "O Allah, I ask You for the good of this night and the good of what is in it.",
        "note":     "As the sun sets, hand the night to Allah.",
    },
    "isha": {
        "title":    "🌙 Night Dua",
        "phonetic": "Allaahumma bismika amootu wa ahyaa",
        "english":  "O Allah, in Your name I die and I live.",
        "note":     "Recite before sleep — surrender the night.",
    },
}


# ═══════════════════════════════════════════════════════════════════
#  AL-FATIHA — verse-by-verse daily Arabic learning
# ═══════════════════════════════════════════════════════════════════
AL_FATIHA: list[dict] = [
    {
        "verse":    1,
        "phonetic": "Bismillaahir-rahmaanir-raheem",
        "english":  "In the name of Allah, the Most Gracious, the Most Merciful.",
    },
    {
        "verse":    2,
        "phonetic": "Al-hamdu lillaahi rabbil-'aalameen",
        "english":  "All praise is due to Allah, Lord of all the worlds.",
    },
    {
        "verse":    3,
        "phonetic": "Ar-rahmaanir-raheem",
        "english":  "The Most Gracious, the Most Merciful.",
    },
    {
        "verse":    4,
        "phonetic": "Maaliki yawmid-deen",
        "english":  "Master of the Day of Judgment.",
    },
    {
        "verse":    5,
        "phonetic": "Iyyaaka na'budu wa iyyaaka nasta'een",
        "english":  "It is You we worship and You we ask for help.",
    },
    {
        "verse":    6,
        "phonetic": "Ihdinas-siraatal-mustaqeem",
        "english":  "Guide us to the straight path —",
    },
    {
        "verse":    7,
        "phonetic": "Siraatal-ladheena an'amta 'alayhim, ghayril-maghdoobi 'alayhim wa lad-daaalleen",
        "english":  "The path of those upon whom You have bestowed favor, not of those who earned anger, nor of those who are astray.",
    },
]


# ═══════════════════════════════════════════════════════════════════
#  DATABASE
# ═══════════════════════════════════════════════════════════════════
def init_db() -> None:
    con = sqlite3.connect(DB_PATH)
    con.executescript("""
        CREATE TABLE IF NOT EXISTS journal (
            id      INTEGER PRIMARY KEY AUTOINCREMENT,
            entry   TEXT NOT NULL,
            created TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS bot_state (
            key   TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
    """)
    con.commit()
    con.close()


def save_journal(text: str) -> None:
    now = datetime.now(ATLANTA_TZ).isoformat()
    con = sqlite3.connect(DB_PATH)
    con.execute("INSERT INTO journal (entry, created) VALUES (?, ?)", (text, now))
    con.commit()
    con.close()


def recent_entries(days: int = 7) -> list[str]:
    cutoff = (datetime.now(ATLANTA_TZ) - timedelta(days=days)).isoformat()
    con = sqlite3.connect(DB_PATH)
    rows = con.execute(
        "SELECT entry FROM journal WHERE created >= ? ORDER BY created DESC LIMIT 30",
        (cutoff,),
    ).fetchall()
    con.close()
    return [r[0] for r in rows]


def db_get(key: str, default: str = "") -> str:
    con = sqlite3.connect(DB_PATH)
    row = con.execute("SELECT value FROM bot_state WHERE key=?", (key,)).fetchone()
    con.close()
    return row[0] if row else default


def db_set(key: str, value: str) -> None:
    con = sqlite3.connect(DB_PATH)
    con.execute("INSERT OR REPLACE INTO bot_state (key, value) VALUES (?, ?)", (key, value))
    con.commit()
    con.close()


# ═══════════════════════════════════════════════════════════════════
#  DUA SELECTION — context-aware from journal content
# ═══════════════════════════════════════════════════════════════════
_FAMILY_KW = {"arlo", "son", "family", "child", "kid", "protect"}
_STRESS_KW = {
    "stress", "stressed", "anxiety", "anxious", "hard", "difficult",
    "struggling", "tough", "worried", "worry", "overwhelm", "overwhelmed",
    "tired", "exhausted", "broke", "lost", "scared",
}


def pick_dua(prayer_key: str) -> dict:
    words = set(" ".join(recent_entries(days=7)).lower().split())
    if words & _FAMILY_KW:
        return DUAS["protection"]
    if words & _STRESS_KW:
        return DUAS["ease"]
    return DUAS.get(prayer_key, DUAS["ease"])


# ═══════════════════════════════════════════════════════════════════
#  PRAYER TIMES — Aladhan API
# ═══════════════════════════════════════════════════════════════════
def fetch_timings(for_date: datetime | None = None) -> dict | None:
    d = for_date or datetime.now(ATLANTA_TZ)
    params = {
        "city":    "Atlanta",
        "country": "US",
        "state":   "Georgia",
        "method":  CALC_METHOD,
        "date":    d.strftime("%d-%m-%Y"),
    }
    try:
        r = requests.get(ALADHAN_URL, params=params, timeout=10)
        r.raise_for_status()
        return r.json()["data"]["timings"]
    except Exception as e:
        log.error(f"Aladhan API error: {e}")
        return None


def to_dt(time_str: str, reference: datetime) -> datetime:
    h, m = map(int, time_str.split(":"))
    return reference.replace(hour=h, minute=m, second=0, microsecond=0)


# ═══════════════════════════════════════════════════════════════════
#  MESSAGE BUILDERS
# ═══════════════════════════════════════════════════════════════════
_PRAYER_EMOJI = {
    "fajr": "🌅", "dhuhr": "☀️", "asr": "🌤️", "maghrib": "🌇", "isha": "🌙",
}
_PRAYER_INTRO = {
    "fajr":    "Rise before the world wakes. Allah sees every early sacrifice.",
    "dhuhr":   "Step away from the grind. Reconnect with your purpose.",
    "asr":     "The afternoon prayer — don't let the hustle cost you this one.",
    "maghrib": "The day is closing. Count at least one blessing from today.",
    "isha":    "End on remembrance. You showed up today. Rest.",
}


def build_prayer_msg(prayer: str, time_str: str) -> str:
    dua   = pick_dua(prayer)
    emoji = _PRAYER_EMOJI.get(prayer, "🕌")
    intro = _PRAYER_INTRO.get(prayer, "Time to pray.")
    parts = [
        f"{emoji} *{prayer.capitalize()} — {time_str}*",
        "",
        f"_{intro}_",
        "",
        "─────────────────────",
        f"*{dua['title']}*",
        "",
        f"_{dua['phonetic']}_",
        "",
        dua["english"],
    ]
    if dua.get("note"):
        parts += ["", f"📎 _{dua['note']}_"]
    return "\n".join(parts)


def build_learning_msg() -> str:
    idx   = int(db_get("fatiha_index", "0"))
    verse = AL_FATIHA[idx % len(AL_FATIHA)]
    db_set("fatiha_index", str((idx + 1) % len(AL_FATIHA)))
    return "\n".join([
        "📖 *Daily Arabic — Surah Al-Fatiha*",
        "",
        f"*Verse {verse['verse']} of {len(AL_FATIHA)}*",
        "",
        f"🔤 _{verse['phonetic']}_",
        "",
        f"🇺🇸 {verse['english']}",
        "",
        "_Say it slowly, three times. Understand every word._",
    ])


HUSTLE_MSG = (
    "💼 *Time to apply for jobs.*\n\n"
    "Remember the *$125,000 goal.* Every application is momentum.\n\n"
    "_Grant St. Store is the mission. Keep pushing._"
)


# ═══════════════════════════════════════════════════════════════════
#  SCHEDULER HELPER
# ═══════════════════════════════════════════════════════════════════
def schedule_today_prayers(jq) -> None:
    now     = datetime.now(ATLANTA_TZ)
    timings = fetch_timings(now)
    if not timings:
        log.error("Prayer time fetch failed — will retry at next daily refresh")
        return
    for prayer in ("Fajr", "Dhuhr", "Asr", "Maghrib", "Isha"):
        raw = timings.get(prayer, "")
        if not raw:
            continue
        when = to_dt(raw, now)
        if when <= now:
            log.info(f"Skipping {prayer} — already passed ({raw})")
            continue
        jq.run_once(
            job_prayer_alert,
            when=when,
            data={"prayer": prayer.lower(), "time_str": raw},
            name=f"prayer_{prayer.lower()}",
            chat_id=CHAT_ID,
        )
        log.info(f"Scheduled {prayer} at {raw}")


# ═══════════════════════════════════════════════════════════════════
#  JOB CALLBACKS
# ═══════════════════════════════════════════════════════════════════
async def job_prayer_alert(context: ContextTypes.DEFAULT_TYPE) -> None:
    data     = context.job.data
    prayer   = data["prayer"]
    time_str = data["time_str"]

    await context.bot.send_message(
        chat_id=CHAT_ID,
        text=build_prayer_msg(prayer, time_str),
        parse_mode=ParseMode.MARKDOWN,
    )

    if prayer == "fajr":
        await context.bot.send_message(
            chat_id=CHAT_ID,
            text=build_learning_msg(),
            parse_mode=ParseMode.MARKDOWN,
        )
        log.info("Fajr alert + learning text sent")
    else:
        log.info(f"{prayer.capitalize()} prayer alert sent")


async def job_hustle_reminder(context: ContextTypes.DEFAULT_TYPE) -> None:
    await context.bot.send_message(
        chat_id=CHAT_ID,
        text=HUSTLE_MSG,
        parse_mode=ParseMode.MARKDOWN,
    )
    log.info("Hustle reminder sent")


async def job_daily_prayer_refresh(context: ContextTypes.DEFAULT_TYPE) -> None:
    schedule_today_prayers(context.job_queue)


# ═══════════════════════════════════════════════════════════════════
#  COMMAND HANDLERS
# ═══════════════════════════════════════════════════════════════════
HELP_TEXT = (
    "🤲 *Your Spiritual & Career Coach*\n\n"
    "*Spirit & Prayer:*\n"
    "/prayers — Today's Atlanta prayer schedule\n"
    "/duas — Full dua library\n"
    "/learning — Today's Al-Fatiha verse\n\n"
    "*Journey & Hustle:*\n"
    "/journal <text> — Save a journal entry\n"
    "/recent — Your last 5 journal entries\n\n"
    "/help — This message"
)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(HELP_TEXT, parse_mode=ParseMode.MARKDOWN)


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(HELP_TEXT, parse_mode=ParseMode.MARKDOWN)


async def cmd_journal(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = " ".join(context.args).strip() if context.args else ""
    if not text:
        await update.message.reply_text(
            "✍️ Usage: `/journal <your thoughts here>`\n\n"
            "Example:\n`/journal Applied to 3 jobs today. Feeling good about Arlo's school situation.`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return
    save_journal(text)
    await update.message.reply_text(
        "✅ *Logged.*\n\n_Every day you write is a day you stay accountable to the journey._",
        parse_mode=ParseMode.MARKDOWN,
    )


async def cmd_recent(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    con  = sqlite3.connect(DB_PATH)
    rows = con.execute(
        "SELECT entry, created FROM journal ORDER BY created DESC LIMIT 5"
    ).fetchall()
    con.close()

    if not rows:
        await update.message.reply_text("No entries yet. Use /journal to start writing.")
        return

    lines = ["📓 Recent Journal Entries\n"]
    for i, (entry, created) in enumerate(rows, 1):
        date_str = created[:10]
        preview  = entry[:140] + ("…" if len(entry) > 140 else "")
        lines.append(f"{i}. [{date_str}]\n{preview}")

    # Plain text — user content, no Markdown parsing to avoid formatting conflicts
    await update.message.reply_text("\n\n".join(lines))


async def cmd_prayers(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text("⏳ Fetching Atlanta prayer times…")
    timings = fetch_timings()
    if not timings:
        await update.message.reply_text("⚠️ Couldn't reach the prayer API right now. Try again shortly.")
        return

    now     = datetime.now(ATLANTA_TZ)
    _emojis = {
        "Fajr": "🌅", "Sunrise": "🌄", "Dhuhr": "☀️",
        "Asr": "🌤️", "Maghrib": "🌇", "Isha": "🌙",
    }
    lines = [f"🕌 *Atlanta Prayer Times — {now.strftime('%A, %b %d')}*\n"]
    for p in ("Fajr", "Sunrise", "Dhuhr", "Asr", "Maghrib", "Isha"):
        t = timings.get(p, "—")
        try:
            marker = "✓" if to_dt(t, now) < now else "→"
        except Exception:
            marker = "•"
        lines.append(f"{_emojis.get(p, '•')} *{p}:* `{t}`  {marker}")

    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.MARKDOWN)


async def cmd_duas(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    lines = ["🤲 *Dua Library*\n"]
    for dua in DUAS.values():
        lines += [
            f"*{dua['title']}*",
            f"_{dua['phonetic']}_",
            dua["english"],
            "",
        ]
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.MARKDOWN)


async def cmd_learning(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(build_learning_msg(), parse_mode=ParseMode.MARKDOWN)


# ═══════════════════════════════════════════════════════════════════
#  STARTUP
# ═══════════════════════════════════════════════════════════════════
async def post_init(application: Application) -> None:
    init_db()
    log.info("Database initialized.")

    jq = application.job_queue

    # Schedule today's remaining prayers immediately on startup
    schedule_today_prayers(jq)

    # Refresh prayer schedule daily at 3:15 AM ET — safely before Fajr year-round in Atlanta
    jq.run_daily(
        job_daily_prayer_refresh,
        time=dtime(3, 15, tzinfo=ATLANTA_TZ),
        name="daily_prayer_refresh",
    )

    # Hustle reminders
    jq.run_daily(job_hustle_reminder, time=dtime(9,  0, tzinfo=ATLANTA_TZ), name="hustle_9am")
    jq.run_daily(job_hustle_reminder, time=dtime(14, 0, tzinfo=ATLANTA_TZ), name="hustle_2pm")

    log.info("All scheduled jobs registered.")

    await application.bot.send_message(
        chat_id=CHAT_ID,
        text=(
            "🌙 *Your Spiritual & Career Coach is online.*\n\n"
            "Prayer alerts scheduled. Hustle reminders set.\n"
            "Type /help to see all commands."
        ),
        parse_mode=ParseMode.MARKDOWN,
    )


# ═══════════════════════════════════════════════════════════════════
#  MAIN
# ═══════════════════════════════════════════════════════════════════
def main() -> None:
    if BOT_TOKEN == "YOUR_BOT_TOKEN_HERE" or CHAT_ID == 0:
        print(
            "ERROR: Bot token or chat ID not configured.\n"
            "Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID environment variables."
        )
        return

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .build()
    )

    app.add_handler(CommandHandler("start",    cmd_start))
    app.add_handler(CommandHandler("help",     cmd_help))
    app.add_handler(CommandHandler("journal",  cmd_journal))
    app.add_handler(CommandHandler("recent",   cmd_recent))
    app.add_handler(CommandHandler("prayers",  cmd_prayers))
    app.add_handler(CommandHandler("duas",     cmd_duas))
    app.add_handler(CommandHandler("learning", cmd_learning))

    log.info("Bot starting — polling mode")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
