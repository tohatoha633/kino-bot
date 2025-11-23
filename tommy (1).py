"""anime_bot.py"""
import os
import json
import logging
from typing import Dict, List, Any, Optional
from datetime import datetime

import difflib

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputFile
)
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    CallbackQueryHandler,
    filters
)

# Optional fuzzy search
try:
    from rapidfuzz import fuzz
    HAS_RAPIDFUZZ = True
except Exception:
    fuzz = None
    HAS_RAPIDFUZZ = False

# ===== CONFIG =====
TOKEN = os.getenv("TOKEN") or "8466480502:AAFElOqpQvamDfzAkxinq0s8iZdkD_ChSxI"
ADMIN_USERNAME = "khasanov_326,TOMMY_VPN_1"  # comma-separated usernames
DB_PATH = "./database.json"  # Variant A — JSON fayl shu papkada

# ===== LOGGING =====
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# ===== IN-MEMORY DB =====
# Structure:
# {
#   "<code>": {
#       "category": "anime",
#       "names": {"en":"Naruto", "ru":"Наруто", ...},
#       "videos": [
#           {"file_id": "...", "added_at": "2025-11-22T10:00:00"},
#           ...
#       ],
#       "code": "<code>"
#   },
#   ...
# }
data_list: Dict[str, Dict[str, Any]] = {}

# ===== HELPERS =====
def is_admin_username(username: Optional[str]) -> bool:
    if not username:
        return False
    return username in [u.strip() for u in ADMIN_USERNAME.split(",") if u.strip()]

def is_admin_update(update: Update) -> bool:
    user = update.effective_user
    return user is not None and is_admin_username(getattr(user, "username", None))

def load_db() -> None:
    global data_list
    if not os.path.exists(DB_PATH):
        data_list = {}
        save_db()  # create file
        return
    try:
        with open(DB_PATH, "r", encoding="utf-8") as f:
            data_list = json.load(f)
            # ensure compatibility: if videos was list of file_id strings, convert to dicts
            for code, item in list(data_list.items()):
                videos = item.get("videos", [])
                new_videos = []
                for v in videos:
                    if isinstance(v, str):
                        new_videos.append({"file_id": v, "added_at": datetime.utcnow().isoformat()})
                    elif isinstance(v, dict):
                        new_videos.append(v)
                item["videos"] = new_videos
    except Exception as e:
        logger.exception("load_db error")
        data_list = {}

def save_db() -> None:
    try:
        with open(DB_PATH, "w", encoding="utf-8") as f:
            json.dump(data_list, f, ensure_ascii=False, indent=2)
    except Exception:
        logger.exception("save_db error")

def auto_save(func):
    """Decorator to auto-save DB after function that mutates data_list"""
    async def wrapper(*args, **kwargs):
        res = await func(*args, **kwargs)
        save_db()
        return res
    return wrapper

def parse_lang_names(args: List[str]) -> Dict[str, str]:
    """
    Parse args like ["en:Naruto", "ru:Наруто", "SomeName"] -> {'en':'Naruto','ru':'Наруто','en':'SomeName'}
    If plain words provided without lang:, they go to 'en' (append).
    """
    names: Dict[str, str] = {}
    for a in args:
        if ":" in a:
            parts = a.split(":", 1)
            lang = parts[0].strip().lower()
            val = parts[1].strip()
            if lang and val:
                names[lang] = val
        else:
            val = a.strip()
            if not val:
                continue
            if "en" in names:
                names["en"] = f"{names['en']} {val}"
            else:
                names["en"] = val
    return names

def fuzzy_score(a: str, b: str) -> float:
    if HAS_RAPIDFUZZ:
        try:
            return fuzz.WRatio(a, b)
        except Exception:
            pass
    # fallback
    return difflib.SequenceMatcher(None, a, b).ratio() * 100

def find_by_query(query: str, threshold: float = 70.0):
    q = query.strip().lower()
    if not q:
        return []
    # exact code match
    exact = data_list.get(q)
    if exact:
        return [(100.0, exact)]
    results = []
    for it in data_list.values():
        best = 0.0
        for name in it.get("names", {}).values():
            if not isinstance(name, str):
                continue
            name_l = name.lower()
            if q in name_l:
                best = max(best, 95.0)
            else:
                s = fuzzy_score(q, name_l)
                if s > best:
                    best = s
        if best >= threshold:
            results.append((best, it))
    results.sort(key=lambda x: x[0], reverse=True)
    return results

def format_names(names: Dict[str, str]) -> str:
    return ", ".join(f"{k}:{v}" for k, v in names.items())

# ===== COMMANDS =====
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    logger.info(f"/start called by {getattr(user,'username',None)}")
    await update.message.reply_text(
        "🍿 Assalomu alaykum!\n"
        "Bu bot orqali animelarni kod orqali yuborish yoki qidirish mumkin.\n\n"
        "Foydalanish:\n"
        "- Kod yuboring (masalan: 1234) → barcha qismlar yuboriladi\n"
        "- /list anime → barcha animelar va videolar soni\n"
        "- /search <nom> → nom bo‘yicha qidiruv\n\n"
        "Adminlar uchun:\n"
        "- Video qo‘shish: REPLY qilib /addvideo <kod> [lang:Nom ...]\n"
        "- /delete <kod> (butun kod va barcha videolar o‘chadi)\n"
        "- /getall <kod> → kodga tegishli hamma qismlarni yuboradi\n"
        "- /admin → admin panel\n"
    )

async def admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin_update(update):
        await update.message.reply_text("❌ Bu buyruq faqat admin uchun.")
        return

    keyboard = [
        [InlineKeyboardButton("🌟 Roʻyxat", callback_data="admin_list")],
        [InlineKeyboardButton("➕ Qism qoʻshish (reply)", callback_data="admin_addvideo_help")],
        [InlineKeyboardButton("🗑 Kod oʻchirish", callback_data="admin_delete_help")],
        [InlineKeyboardButton("📦 Zaxira /backup", callback_data="admin_backup")],
    ]
    await update.message.reply_text("📌 Admin panel:", reply_markup=InlineKeyboardMarkup(keyboard))

@auto_save
async def addvideo_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin_update(update):
        await update.message.reply_text("❌ Bu buyruq faqat adminlar uchun.")
        return

    # must be reply to a message with video or document (video as video or as document)
    if not update.message.reply_to_message:
        await update.message.reply_text("🎥 Video xabarga reply qilib: /addvideo <kod> [lang:Nom]\nMasalan: /addvideo 1234 en:Naruto ru:Наруто")
        return

    # accept video, document (video as document), or animation (gifs)
    replied = update.message.reply_to_message
    file_id = None
    if replied.video:
        file_id = replied.video.file_id
    elif replied.document:
        # document can be a video file
        file_id = replied.document.file_id
    elif replied.animation:
        file_id = replied.animation.file_id

    if not file_id:
        await update.message.reply_text("❗ Reply qilgan xabarda video/topiladigan fayl topilmadi.")
        return

    if not context.args:
        await update.message.reply_text("❗ Kod kiriting. Misol: /addvideo 1234 en:Naruto")
        return

    code = context.args[0].strip()
    if not code:
        await update.message.reply_text("❗ Kod notoʻgʻri.")
        return

    names = parse_lang_names(context.args[1:])
    now = datetime.utcnow().isoformat()

    if code in data_list:
        item = data_list[code]
        # avoid duplicate file_id
        if not any(v.get("file_id") == file_id for v in item.get("videos", [])):
            item.setdefault("videos", []).append({"file_id": file_id, "added_at": now})
        # merge names
        item.setdefault("names", {}).update(names)
        await update.message.reply_text(f"✅ Video qoʻshildi. Kod: {code} — jami videolar: {len(item['videos'])}")
    else:
        data_list[code] = {
            "category": "anime",
            "names": names or {"en": code},
            "videos": [{"file_id": file_id, "added_at": now}],
            "code": code
        }
        await update.message.reply_text(f"✅ Anime yaratildi va video yuklandi! Kod: {code}")

@auto_save
async def delete_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin_update(update):
        await update.message.reply_text("❌ Bu buyruq faqat adminlar uchun.")
        return

    if not context.args:
        await update.message.reply_text("Foydalanish: /delete <kod>")
        return

    code = context.args[0].strip()
    if not code:
        await update.message.reply_text("❗ Kod notoʻgʻri.")
        return

    if code in data_list:
        data_list.pop(code)
        await update.message.reply_text(f"🗑 Oʻchirildi: {code}")
    else:
        await update.message.reply_text("❌ Bunday kod topilmadi.")

async def list_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args or context.args[0].lower() != "anime":
        await update.message.reply_text("Foydalanish: /list anime")
        return
    filtered = [it for it in data_list.values() if it.get("category") == "anime"]
    if not filtered:
        await update.message.reply_text("Hozircha anime yoʻq.")
        return
    lines = [
        f"🎬 Kod:{it['code']} | {format_names(it.get('names', {}))} | videolar: {len(it.get('videos', []))}"
        for it in filtered
    ]
    # if too long, send as a file
    full = "\n".join(lines)
    if len(full) > 4000:
        # send as txt file
        with open("anime_list.txt", "w", encoding="utf-8") as f:
            f.write(full)
        await update.message.reply_document(InputFile("anime_list.txt"))
        os.remove("anime_list.txt")
    else:
        await update.message.reply_text(full)

async def search_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Foydalanish: /search <nom>")
        return
    query = " ".join(context.args)
    matches = find_by_query(query)
    if not matches:
        await update.message.reply_text("❌ Hech narsa topilmadi.")
        return
    lines = []
    for score, it in matches[:10]:
        names = format_names(it.get("names", {}))
        lines.append(f"🎯 Anime: {names}\nKod: {it['code']} — Qismlar: {len(it.get('videos', []))} — score:{int(score)}")
    await update.message.reply_text("\n\n".join(lines))

async def getall_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/getall <kod> -> yuboradi: barcha qismlar tartibda"""
    if not context.args:
        await update.message.reply_text("Foydalanish: /getall <kod>")
        return
    code = context.args[0].strip()
    it = data_list.get(code)
    if not it:
        await update.message.reply_text("❌ Bunday kod topilmadi.")
        return
    videos = it.get("videos", [])
    if not videos:
        await update.message.reply_text("❌ Bu kod uchun video topilmadi.")
        return

    # header
    await update.message.reply_text(
        f"📺 {format_names(it.get('names', {}))}\nKod: {it['code']}\nQismlar soni: {len(videos)}\nYuborilmoqda..."
    )
    for i, v in enumerate(videos, start=1):
        await update.message.reply_text(f"▶️ {i}-qism")
        try:
            await update.message.reply_video(v.get("file_id"))
        except Exception:
            # fallback: send as document if video fails
            try:
                await update.message.reply_document(v.get("file_id"))
            except Exception:
                logger.exception("send video failed for %s", code)

# MESSAGE handler: code or text
async def code_or_text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text:
        return
    text = update.message.text.strip()
    # if digits -> treat as code
    if text.isdigit():
        matches = find_by_query(text, threshold=0)
        if matches:
            score, it = matches[0]
            videos = it.get("videos", [])
            if not videos:
                await update.message.reply_text("❌ Bu kod uchun video topilmadi.")
                return
            # send header
            await update.message.reply_text(
                f"✅ Topildi: {format_names(it.get('names', {}))}\n"
                f"Kod: {it['code']}\nQismlar soni: {len(videos)}\nYuborilmoqda..."
            )
            for i, v in enumerate(videos, start=1):
                await update.message.reply_text(f"▶️ {i}-qism")
                try:
                    await update.message.reply_video(v.get("file_id"))
                except Exception:
                    try:
                        await update.message.reply_document(v.get("file_id"))
                    except Exception:
                        logger.exception("send video failed")
            return
        else:
            await update.message.reply_text("❌ Bunday kod topilmadi.")
            return

    # otherwise treat as name query
    matches = find_by_query(text, threshold=60)
    if not matches:
        await update.message.reply_text("❌ Topilmadi.")
        return
    lines = []
    for score, it in matches[:10]:
        lines.append(
            f"🎬 Anime: {format_names(it.get('names', {}))}\nKod: {it['code']}\nQismlar: {len(it.get('videos', []))} — score:{int(score)}"
        )
    await update.message.reply_text("\n\n".join(lines))

# ===== ADMIN CALLBACKS =====
async def callback_query_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data or ""
    user = query.from_user

    if data == "admin_list":
        # show short list with buttons to manage each code
        if not is_admin_username(user.username):
            await query.edit_message_text("❌ Faqat adminlar uchun.")
            return
        filtered = [it for it in data_list.values() if it.get("category") == "anime"]
        if not filtered:
            await query.edit_message_text("Hozircha anime yoʻq.")
            return
        # build keyboard: each row -> code button
        kb = []
        for it in filtered[:40]:
            kb.append([InlineKeyboardButton(f"{it['code']} — {list(it.get('names', {}).values())[:1]}", callback_data=f"manage:{it['code']}")])
        kb.append([InlineKeyboardButton("Orqaga", callback_data="admin_back")])
        await query.edit_message_text("🔧 Kodlarni tanlang:", reply_markup=InlineKeyboardMarkup(kb))
        return

    if data.startswith("manage:"):
        code = data.split(":", 1)[1]
        if not is_admin_username(user.username):
            await query.edit_message_text("❌ Faqat adminlar uchun.")
            return
        it = data_list.get(code)
        if not it:
            await query.edit_message_text("❌ Bunday kod topilmadi.")
            return
        names = format_names(it.get("names", {}))
        videos = it.get("videos", [])
        text = f"🔎 Kod: {code}\nNomi: {names}\nQismlar: {len(videos)}"
        kb = [
            [InlineKeyboardButton("➕ Qism qoʻshish (reply)", callback_data=f"addreply:{code}")],
            [InlineKeyboardButton("🗑 Kodni oʻchirish", callback_data=f"delcode:{code}")],
            [InlineKeyboardButton("❌ Qismni oʻchirish", callback_data=f"delpart:{code}")],
            [InlineKeyboardButton("◀️ Orqaga", callback_data="admin_list")]
        ]
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))
        return

    if data.startswith("addreply:"):
        code = data.split(":", 1)[1]
        await query.edit_message_text(f"📌 Endi admin bu chatda anime qismiga video REPLY qilib /addvideo {code} yozishi kerak.")
        return

    if data.startswith("delcode:"):
        code = data.split(":", 1)[1]
        if code in data_list:
            data_list.pop(code)
            save_db()
            await query.edit_message_text(f"🗑 Kod {code} oʻchirildi.")
        else:
            await query.edit_message_text("❌ Bunday kod topilmadi.")
        return

    if data.startswith("delpart:"):
        # show list of parts to delete
        code = data.split(":", 1)[1]
        it = data_list.get(code)
        if not it:
            await query.edit_message_text("❌ Bunday kod topilmadi.")
            return
        videos = it.get("videos", [])
        if not videos:
            await query.edit_message_text("❌ Bu kodda video yoʻq.")
            return
        kb = []
        for idx, v in enumerate(videos, start=1):
            added = v.get("added_at", "")[:19]
            kb.append([InlineKeyboardButton(f"{idx}-qism ({added})", callback_data=f"delpart_confirm:{code}:{idx-1}")])
        kb.append([InlineKeyboardButton("Bekor qilish", callback_data=f"manage:{code}")])
        await query.edit_message_text("🔽 Qaysi qismni oʻchirmoqchisiz?", reply_markup=InlineKeyboardMarkup(kb))
        return

    if data.startswith("delpart_confirm:"):
        _, code, idxs = data.split(":", 2)
        try:
            idx = int(idxs)
        except Exception:
            await query.edit_message_text("❗ Indeks xato.")
            return
        it = data_list.get(code)
        if not it:
            await query.edit_message_text("❌ Bunday kod topilmadi.")
            return
        videos = it.get("videos", [])
        if 0 <= idx < len(videos):
            removed = videos.pop(idx)
            save_db()
            await query.edit_message_text(f"🗑 {code} — {idx+1}-qism oʻchirildi.")
        else:
            await query.edit_message_text("❌ Notoʻgʻri indeks.")
        return

    if data == "admin_addvideo_help":
        await query.edit_message_text("🎥 Video qoʻshish: video xabarga REPLY qilib:\n/addvideo <kod> [lang:Name ...]\nMasalan: /addvideo 1234 en:Naruto ru:Наруто")
        return

    if data == "admin_delete_help":
        await query.edit_message_text("Kodni oʻchirish uchun:\n/delete <kod>\nYoki admin paneldan kodni tanlab oʻchirishingiz mumkin.")
        return

    if data == "admin_backup":
        # send db file
        if not is_admin_username(user.username):
            await query.edit_message_text("❌ Faqat adminlar uchun.")
            return
        try:
            await query.edit_message_text("📦 Zaxira tayyorlanmoqda...")
            await context.bot.send_document(chat_id=user.id, document=InputFile(DB_PATH))
            await query.edit_message_text("✅ Zaxira shaxsan sizga yuborildi.")
        except Exception:
            logger.exception("backup failed")
            await query.edit_message_text("❌ Zaxira yuborilmadi — xatolik yuz berdi.")
        return

    if data == "admin_back":
        await query.edit_message_text("📌 Admin panelga qaytildi.")
        return

# /backup command - send DB file to admin
async def backup_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin_update(update):
        await update.message.reply_text("❌ Bu buyruq faqat adminlar uchun.")
        return
    try:
        await update.message.reply_text("📦 Zaxira tayyorlanmoqda...")
        await update.effective_user.send_document(InputFile(DB_PATH))
        await update.message.reply_text("✅ Zaxira sizga yuborildi (privat chatga).")
    except Exception:
        logger.exception("backup command failed")
        await update.message.reply_text("❌ Zaxira yuborilmadi — xatolik yuz berdi.")

# ===== MAIN =====
def main():
    load_db()
    print(f"Token: {TOKEN[:20]}...")
    app = ApplicationBuilder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("admin", admin_command))
    app.add_handler(CommandHandler("addvideo", addvideo_command))
    app.add_handler(CommandHandler("delete", delete_command))
    app.add_handler(CommandHandler("list", list_command))
    app.add_handler(CommandHandler("search", search_command))
    app.add_handler(CommandHandler("getall", getall_command))
    app.add_handler(CommandHandler("backup", backup_command))

    app.add_handler(CallbackQueryHandler(callback_query_handler))

    # message handlers
    app.add_handler(MessageHandler(filters.TEXT & (~filters.COMMAND), code_or_text_handler))

    print("Bot ishga tushdi...")
    app.run_polling()

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nBot to`xtadi")
    except Exception:
        logger.exception("Fatal error")
