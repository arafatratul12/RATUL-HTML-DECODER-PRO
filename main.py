import os
import re
import html
import base64
import binascii
import gzip
import zlib
import sqlite3
import logging
import asyncio
from datetime import datetime, timezone
from urllib.parse import unquote
from io import BytesIO
from aiohttp import web

from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup,
    ReplyKeyboardMarkup, KeyboardButton, InputFile
)
from telegram.constants import ChatAction
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    ContextTypes, filters
)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
BOT_NAME = os.getenv("BOT_NAME", "RATUL HTML DECODER PRO")
MAX_FILE_MB = int(os.getenv("MAX_FILE_MB", "20"))
MAX_FILE_BYTES = MAX_FILE_MB * 1024 * 1024
MAX_OUTPUT_BYTES = int(os.getenv("MAX_OUTPUT_MB", "60")) * 1024 * 1024
DEVELOPER_LINK = os.getenv("DEVELOPER_LINK", "https://t.me/ARAFAT_RATUL_99")
SUPPORT_LINK = os.getenv("SUPPORT_LINK", DEVELOPER_LINK)
DB_PATH = os.getenv("DB_PATH", "data/bot.sqlite3")

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO
)
log = logging.getLogger("ratul-decoder")

MENU = ReplyKeyboardMarkup(
    [
        [KeyboardButton("🔐 DECODE HTML")],
        [KeyboardButton("📊 MY STATS"), KeyboardButton("📜 HISTORY")],
        [KeyboardButton("🧩 SUPPORTED"), KeyboardButton("⚙️ MEDIA MODE")],
        [KeyboardButton("💳 PLAN"), KeyboardButton("ℹ️ HELP")],
        [KeyboardButton("👨‍💻 DEVELOPER")]
    ],
    resize_keyboard=True
)

def db():
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.execute("""CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY, first_name TEXT, total_files INTEGER DEFAULT 0,
        total_bytes INTEGER DEFAULT 0, joined_at TEXT
    )""")
    con.execute("""CREATE TABLE IF NOT EXISTS history (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, filename TEXT,
        input_bytes INTEGER, output_bytes INTEGER, layers TEXT, created_at TEXT
    )""")
    con.commit()
    return con

def register_user(user):
    with db() as con:
        con.execute(
            "INSERT OR IGNORE INTO users(user_id, first_name, joined_at) VALUES(?,?,?)",
            (user.id, user.first_name or "User", datetime.now(timezone.utc).isoformat())
        )
        con.execute("UPDATE users SET first_name=? WHERE user_id=?",
                    (user.first_name or "User", user.id))

def add_history(user, filename, in_size, out_size, layers):
    with db() as con:
        con.execute("UPDATE users SET total_files=total_files+1, total_bytes=total_bytes+? WHERE user_id=?",
                    (in_size, user.id))
        con.execute(
            "INSERT INTO history(user_id,filename,input_bytes,output_bytes,layers,created_at) VALUES(?,?,?,?,?,?)",
            (user.id, filename[:250], in_size, out_size, ", ".join(layers) or "No transform detected",
             datetime.now(timezone.utc).isoformat())
        )

def stats_for(user_id):
    with db() as con:
        row = con.execute("SELECT total_files,total_bytes FROM users WHERE user_id=?", (user_id,)).fetchone()
        return row or (0, 0)

def history_for(user_id, limit=8):
    with db() as con:
        return con.execute(
            "SELECT filename,input_bytes,output_bytes,layers,created_at FROM history WHERE user_id=? ORDER BY id DESC LIMIT ?",
            (user_id, limit)
        ).fetchall()

def printable_size(n):
    units = ["B", "KB", "MB", "GB"]
    value = float(n)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.1f} {unit}"
        value /= 1024

def looks_like_text(data):
    if not data:
        return True
    sample = data[:4096]
    if b"\x00" in sample:
        return False
    allowed = sum((b in (9, 10, 13) or 32 <= b <= 126 or b >= 128) for b in sample)
    return allowed / len(sample) > 0.85

def decode_base64_whole(data):
    stripped = data.strip()
    if len(stripped) < 16 or len(stripped) % 4 not in (0, 2, 3):
        return None
    try:
        compact = re.sub(rb"\s+", b"", stripped)
        if not re.fullmatch(rb"[A-Za-z0-9+/=_-]+", compact):
            return None
        compact = compact.replace(b"-", b"+").replace(b"_", b"/")
        compact += b"=" * ((4 - len(compact) % 4) % 4)
        decoded = base64.b64decode(compact, validate=True)
        if decoded and looks_like_text(decoded):
            return decoded
    except (binascii.Error, ValueError):
        pass
    return None

def decode_js_escapes(text):
    # Decode common JS string escapes without evaluating JavaScript.
    def unicode4(m):
        try: return chr(int(m.group(1), 16))
        except ValueError: return m.group(0)
    def unicode_braced(m):
        try: return chr(int(m.group(1), 16))
        except (ValueError, OverflowError): return m.group(0)
    out = re.sub(r"\\u\{([0-9a-fA-F]{1,6})\}", unicode_braced, text)
    out = re.sub(r"\\u([0-9a-fA-F]{4})", unicode4, out)
    out = re.sub(r"\\x([0-9a-fA-F]{2})",
                 lambda m: chr(int(m.group(1), 16)), out)
    out = out.replace(r"\/", "/")
    out = out.replace(r"\n", "\n").replace(r"\r", "\r").replace(r"\t", "\t")
    out = out.replace(r"\"", '"').replace(r"\'", "'").replace(r"\\", "\\")
    return out

def transform_once(data):
    layers = []
    # Compressed payloads
    for name, fn in (("GZIP", gzip.decompress), ("ZLIB", zlib.decompress)):
        try:
            out = fn(data)
            if out and len(out) <= MAX_OUTPUT_BYTES and looks_like_text(out):
                return out, name
        except Exception:
            pass

    # Whole-file Base64
    out = decode_base64_whole(data)
    if out is not None:
        return out, "BASE64"

    # Text transforms
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = data.decode("latin-1")
        except Exception:
            return data, None

    new = html.unescape(text)
    if new != text:
        return new.encode("utf-8"), "HTML ENTITIES"

    new = unquote(text)
    if new != text:
        return new.encode("utf-8"), "URL/PERCENT"

    new = decode_js_escapes(text)
    if new != text:
        return new.encode("utf-8"), "JS ESCAPES"

    # Decode obvious Base64 data URIs embedded in HTML/JS, but only if
    # decoded content is printable and bounded. This is not a full JS deobfuscator.
    pattern = re.compile(r"data:[^;,]+;base64,([A-Za-z0-9+/=_-]{24,})")
    def repl(match):
        try:
            raw = match.group(1).encode()
            raw += b"=" * ((4 - len(raw) % 4) % 4)
            dec = base64.b64decode(raw, validate=True)
            if len(dec) <= MAX_OUTPUT_BYTES and looks_like_text(dec):
                return dec.decode("utf-8", "replace")
        except Exception:
            pass
        return match.group(0)
    embedded = pattern.sub(repl, text)
    if embedded != text:
        return embedded.encode("utf-8"), "EMBEDDED BASE64 DATA"
    return data, None

def decode_file(original):
    current = original
    layers = []
    # Repeatedly apply recognized reversible layers, with hard bounds.
    for _ in range(12):
        updated, layer = transform_once(current)
        if not layer or updated == current:
            break
        if len(updated) > MAX_OUTPUT_BYTES:
            raise ValueError("Decoded output exceeded the configured size limit.")
        current = updated
        layers.append(layer)
    return current, layers

def safe_filename(name):
    base = os.path.basename(name or "decoded.html")
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    if not base:
        base = "decoded.html"
    stem, ext = os.path.splitext(base)
    if ext.lower() not in (".html", ".htm", ".txt"):
        ext = ".html"
    return f"{stem or 'decoded'}_DECODED{ext}"

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    register_user(update.effective_user)
    msg = (
        f"🔒 {BOT_NAME}\n\n"
        f"স্বাগতম {update.effective_user.first_name or 'User'}!\n"
        "HTML ফাইল পাঠান অথবা নিচের DECODE HTML বাটনে চাপ দিন।\n\n"
        f"📁 Supported: .html / .htm / .txt\n"
        f"📦 Max file size: {MAX_FILE_MB} MB\n"
        "⚠️ বট কোনো ফাইল execute করে না; শুধু পরিচিত reversible encoding খুলে দেখার চেষ্টা করে।"
    )
    await update.message.reply_text(msg, reply_markup=MENU)

async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "ℹ️ HELP\n\n"
        "1) 🔐 DECODE HTML চাপুন\n"
        "2) .html / .htm / .txt ফাইল পাঠান\n"
        "3) Decode result হিসেবে নতুন ফাইল পাবেন\n\n"
        "সাপোর্ট না পাওয়া encryption বা server-side code স্বয়ংক্রিয়ভাবে উদ্ধার করা সম্ভব নাও হতে পারে।",
        reply_markup=MENU
    )

async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    register_user(update.effective_user)
    text = (update.message.text or "").strip()
    if text == "🔐 DECODE HTML":
        context.user_data["awaiting_file"] = True
        await update.message.reply_text(
            f"📤 এখন HTML ফাইল পাঠান।\nAllowed: .html, .htm, .txt | Max: {MAX_FILE_MB} MB",
            reply_markup=MENU
        )
    elif text == "📊 MY STATS":
        count, total = stats_for(update.effective_user.id)
        await update.message.reply_text(
            f"📊 MY STATS\n\n✅ Decoded files: {count}\n📦 Total input: {printable_size(total)}",
            reply_markup=MENU
        )
    elif text == "📜 HISTORY":
        rows = history_for(update.effective_user.id)
        if not rows:
            body = "এখনো কোনো decode history নেই।"
        else:
            body = "\n\n".join(
                f"📄 {r[0]}\n{printable_size(r[1])} → {printable_size(r[2])}\n🔓 {r[3]}"
                for r in rows
            )
        await update.message.reply_text("📜 RECENT HISTORY\n\n" + body, reply_markup=MENU)
    elif text == "🧩 SUPPORTED":
        await update.message.reply_text(
            "🧩 SUPPORTED METHODS\n\n"
            "• Base64 (whole-file)\n• HTML entities\n• URL/percent encoding\n"
            "• JavaScript Unicode/hex escapes\n• GZIP / ZLIB payloads\n"
            "• Embedded Base64 data URI (printable payloads)\n\n"
            "নোট: Custom encryption, packed JavaScript, runtime-generated code বা server-side protection সবসময় decode করা যায় না।",
            reply_markup=MENU
        )
    elif text == "⚙️ MEDIA MODE":
        await update.message.reply_text(
            "⚙️ MEDIA MODE\n\nএই সংস্করণে HTML source-এর মধ্যে থাকা media reference অপরিবর্তিত রাখা হয়। "
            "Media download/extraction আলাদা করে চালু করা হয়নি।",
            reply_markup=MENU
        )
    elif text == "💳 PLAN":
        await update.message.reply_text(
            "💳 PLAN\n\nবর্তমানে: FREE ACCESS\nFile limit: 30 MB",
            reply_markup=MENU
        )
    elif text == "ℹ️ HELP":
        await help_cmd(update, context)
    elif text == "👨‍💻 DEVELOPER":
        keyboard = InlineKeyboardMarkup([[InlineKeyboardButton("👨‍💻 CONTACT DEVELOPER", url=DEVELOPER_LINK)]])
        await update.message.reply_text("Developer support:", reply_markup=keyboard)
    else:
        await update.message.reply_text("Menu থেকে একটি option বেছে নিন অথবা HTML ফাইল পাঠান।", reply_markup=MENU)

async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    register_user(update.effective_user)
    doc = update.message.document
    filename = doc.file_name or "upload.html"
    ext = os.path.splitext(filename)[1].lower()
    if ext not in (".html", ".htm", ".txt"):
        await update.message.reply_text("❌ শুধু .html, .htm অথবা .txt ফাইল পাঠান।", reply_markup=MENU)
        return
    if doc.file_size and doc.file_size > MAX_FILE_BYTES:
        await update.message.reply_text(f"❌ ফাইল {MAX_FILE_MB} MB-এর বেশি।", reply_markup=MENU)
        return

    status = await update.message.reply_text("⏳ ফাইল গ্রহণ করা হয়েছে। Decode হচ্ছে...")
    try:
        await context.bot.send_chat_action(update.effective_chat.id, ChatAction.TYPING)
        tg_file = await context.bot.get_file(doc.file_id)
        buf = BytesIO()
        await tg_file.download_to_memory(out=buf)
        raw = buf.getvalue()
        if len(raw) > MAX_FILE_BYTES:
            raise ValueError(f"File exceeds {MAX_FILE_MB} MB limit.")
        decoded, layers = await asyncio.to_thread(decode_file, raw)
        out_name = safe_filename(filename)
        output = BytesIO(decoded)
        output.name = out_name
        output.seek(0)
        add_history(update.effective_user, filename, len(raw), len(decoded), layers)
        layer_text = ", ".join(layers) if layers else "No supported encoding layer detected"
        await status.edit_text(
            "✅ DECODE PROCESS COMPLETE\n\n"
            f"📄 File: {filename}\n"
            f"📦 Input: {printable_size(len(raw))}\n"
            f"📦 Output: {printable_size(len(decoded))}\n"
            f"🔓 Layers: {layer_text}\n\n"
            "নোট: ফাইলটি সম্পূর্ণ original source কিনা তা manually verify করুন।"
        )
        await update.message.reply_document(
            document=InputFile(output, filename=out_name),
            caption="🔓 RATUL HTML DECODER PRO\nDecoded output"
        )
    except Exception as e:
        log.exception("File processing failed")
        await status.edit_text(f"❌ Decode করা যায়নি: {str(e)[:300]}")

async def post_init(app: Application):
    db()
    log.info("Bot initialized")

async def webhook_handler(request: web.Request):
    secret = os.getenv("WEBHOOK_SECRET", "").strip()
    if secret and request.headers.get("X-Telegram-Bot-Api-Secret-Token", "") != secret:
        return web.Response(status=403, text="Forbidden")
    try:
        data = await request.json()
        update = Update.de_json(data, telegram_app.bot)
        await telegram_app.process_update(update)
        return web.Response(text="OK")
    except Exception:
        log.exception("Webhook update failed")
        return web.Response(status=500, text="Update error")

async def health_handler(request: web.Request):
    return web.json_response({"status": "ok", "bot": BOT_NAME})

async def on_web_startup(app: web.Application):
    await telegram_app.initialize()
    await telegram_app.start()
    public_url = (os.getenv("RENDER_EXTERNAL_URL", "") or os.getenv("PUBLIC_URL", "")).strip().rstrip("/")
    if public_url:
        kwargs = {"url": public_url + "/telegram", "allowed_updates": Update.ALL_TYPES}
        secret = os.getenv("WEBHOOK_SECRET", "").strip()
        if secret:
            kwargs["secret_token"] = secret
        await telegram_app.bot.set_webhook(**kwargs)
        log.info("Telegram webhook configured")
    else:
        log.warning("Public URL missing; Telegram webhook not registered")

async def on_web_cleanup(app: web.Application):
    try:
        await telegram_app.bot.delete_webhook(drop_pending_updates=False)
    except Exception:
        log.exception("Webhook cleanup failed")
    await telegram_app.stop()
    await telegram_app.shutdown()

def create_web_app():
    app = web.Application(client_max_size=MAX_FILE_BYTES + 1024 * 1024)
    app.router.add_get("/", health_handler)
    app.router.add_get("/health", health_handler)
    app.router.add_post("/telegram", webhook_handler)
    app.on_startup.append(on_web_startup)
    app.on_cleanup.append(on_web_cleanup)
    return app

telegram_app = None

def main():
    global telegram_app
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN is missing. Add it in Render Environment Variables.")
    telegram_app = Application.builder().token(BOT_TOKEN).updater(None).build()
    telegram_app.add_handler(CommandHandler("start", start))
    telegram_app.add_handler(CommandHandler("help", help_cmd))
    telegram_app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    telegram_app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    db()
    web.run_app(create_web_app(), host="0.0.0.0", port=int(os.getenv("PORT", "10000")))

if __name__ == "__main__":
    main()
