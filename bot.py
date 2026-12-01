import asyncio
import io
import logging
import os
import time
from deep_translator import GoogleTranslator
from deep_translator.exceptions import TooManyRequests
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from converter import build_output_files

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
AUTO_START_SECONDS = 90

LANGUAGES = {
    "ne": ("Nepali", "🇳🇵"),
    "hi": ("Hindi", "🇮🇳"),
    "en": ("English", "🇬🇧"),
    "bn": ("Bengali", "🇮🇳"),
    "ta": ("Tamil", "🇮🇳"),
    "te": ("Telugu", "🇮🇳"),
    "mr": ("Marathi", "🇮🇳"),
    "gu": ("Gujarati", "🇮🇳"),
    "pa": ("Punjabi", "🇮🇳"),
    "es": ("Spanish", "🇪🇸"),
    "fr": ("French", "🇫🇷"),
    "de": ("German", "🇩🇪"),
    "ru": ("Russian", "🇷🇺"),
    "ja": ("Japanese", "🇯🇵"),
    "ko": ("Korean", "🇰🇷"),
    "zh-CN": ("Chinese", "🇨🇳"),
}


def get_defaults(context: ContextTypes.DEFAULT_TYPE) -> dict:
    return context.user_data.setdefault(
        "defaults",
        {
            "format": "SAME",
            "split": "0",
            "lang_code": "ne",
            "lang_name": "Nepali",
            "lang_flag": "🇳🇵",
        },
    )


def build_menu(state: dict) -> InlineKeyboardMarkup:
    sel_fmt = state.get("format", "SAME")
    sel_split = state.get("split", "0")

    def mark(active: bool, label: str) -> str:
        return f"• {label}" if active else label

    keyboard = [
        [InlineKeyboardButton(mark(sel_fmt == "SAME", "📄 Same as input"), callback_data="fmt:SAME")],
        [
            InlineKeyboardButton(mark(sel_fmt == "EPUB", "EPUB"), callback_data="fmt:EPUB"),
            InlineKeyboardButton(mark(sel_fmt == "PDF", "PDF"), callback_data="fmt:PDF"),
            InlineKeyboardButton(mark(sel_fmt == "DOCX", "DOCX"), callback_data="fmt:DOCX"),
        ],
        [
            InlineKeyboardButton(mark(sel_fmt == "TXT", "TXT"), callback_data="fmt:TXT"),
            InlineKeyboardButton(mark(sel_fmt == "HTML", "HTML"), callback_data="fmt:HTML"),
        ],
        [
            InlineKeyboardButton(mark(sel_split == "0", "✂️ No split"), callback_data="split:0"),
            InlineKeyboardButton(mark(sel_split == "10", "10 MB"), callback_data="split:10"),
            InlineKeyboardButton(mark(sel_split == "20", "20 MB"), callback_data="split:20"),
        ],
        [
            InlineKeyboardButton(mark(sel_split == "50", "50 MB"), callback_data="split:50"),
            InlineKeyboardButton("✏️ Custom...", callback_data="split:custom"),
        ],
        [InlineKeyboardButton("Start translation", callback_data="action:start")],
        [
            InlineKeyboardButton("Save as default", callback_data="action:save"),
            InlineKeyboardButton("Cancel", callback_data="action:cancel"),
        ],
    ]
    return InlineKeyboardMarkup(keyboard)


def build_language_menu() -> InlineKeyboardMarkup:
    rows = []
    codes = list(LANGUAGES.keys())
    for i in range(0, len(codes), 3):
        row = []
        for code in codes[i : i + 3]:
            name, flag = LANGUAGES[code]
            row.append(InlineKeyboardButton(f"{flag} {name}", callback_data=f"lang:{code}"))
        rows.append(row)
    return InlineKeyboardMarkup(rows)


def format_caption(state: dict, remaining: int = AUTO_START_SECONDS) -> str:
    fmt_label = "TXT (same as input)" if state["format"] == "SAME" else state["format"]
    split_label = "no split" if state["split"] == "0" else f"{state['split']} MB"
    return (
        f"📄 {state['file_name']}\n"
        f"⚙️ Output options\n\n"
        f"📁 {state['file_name']} ({state['size_mb']:.1f} MB) · 🌐 → {state['lang_flag']} {state['lang_name']}\n"
        f"📤 Format · {fmt_label}\n"
        f"✂️ Split · {split_label}\n\n"
        f"🚀 Pick your options and tap Start — or wait, it starts by itself in ~{remaining}s."
    )


def resolve_target_format(state: dict) -> str:
    if state["format"] != "SAME":
        return state["format"]
    ext = state["file_name"].rsplit(".", 1)[-1].upper() if "." in state["file_name"] else "TXT"
    return ext if ext in {"EPUB", "PDF", "DOCX", "TXT", "HTML"} else "TXT"


def translate_large_text(text: str, target: str = "ne") -> str:
    translator = GoogleTranslator(source="auto", target=target)
    chunks = []
    step = 4500
    for i in range(0, len(text), step):
        part = text[i : i + step]
        if part.strip():
            for attempt in range(3):
                try:
                    translated_part = translator.translate(part)
                    if translated_part:
                        chunks.append(translated_part)
                    break
                except TooManyRequests:
                    if attempt == 2:
                        raise
                    time.sleep(3 * (attempt + 1))
                except Exception:
                    if attempt == 2:
                        raise
                    time.sleep(2 * (attempt + 1))
            time.sleep(1.5)
    return "\n".join(chunks)


async def run_translation(chat_id: int, message_id: int, context: ContextTypes.DEFAULT_TYPE):
    job = context.user_data.get("active_job")
    if not job or job.get("started"):
        return
    job["started"] = True

    try:
        await context.bot.edit_message_text(
            chat_id=chat_id,
            message_id=message_id,
            text=f"⏳ Translating {job['file_name']} to {job['lang_name']}...",
        )

        tg_file = await context.bot.get_file(job["file_id"])
        raw_bytes = await tg_file.download_as_bytearray()
        text = raw_bytes.decode("utf-8", errors="ignore").strip()

        if not text:
            await context.bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text="⚠️ File is empty or readable text could not be extracted.",
            )
            return

        translated = await asyncio.to_thread(translate_large_text, text, job["lang_code"])
        target_fmt = resolve_target_format(job)

        files = await asyncio.to_thread(
            build_output_files,
            translated,
            target_fmt,
            f"translated_{job['file_name']}",
            job["split"],
        )

        total = len(files)
        for idx, (out_name, out_bytes) in enumerate(files, start=1):
            bio = io.BytesIO(out_bytes)
            bio.name = out_name
            caption = f"✅ Done ({idx}/{total}) — {target_fmt}" if total > 1 else f"✅ Translation complete ({target_fmt})!"
            await context.bot.send_document(chat_id=chat_id, document=bio, caption=caption)

    except TooManyRequests:
        logger.warning("Translation rate limit hit for chat_id=%s", chat_id)
        await context.bot.edit_message_text(
            chat_id=chat_id,
            message_id=message_id,
            text="⏳ Translation rate limit reached. Please try again in a few minutes or with a smaller file.",
        )
    except Exception:
        logger.exception("Translation failed for chat_id=%s", chat_id)
        await context.bot.edit_message_text(
            chat_id=chat_id,
            message_id=message_id,
            text="❌ Something went wrong while translating. Please try again.",
        )


async def auto_start_worker(chat_id: int, message_id: int, context: ContextTypes.DEFAULT_TYPE):
    await asyncio.sleep(AUTO_START_SECONDS)
    job = context.user_data.get("active_job")
    if job and not job.get("started") and not job.get("cancelled"):
        await run_translation(chat_id, message_id, context)


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    defaults = get_defaults(context)
    await update.message.reply_text(
        f"👋 Send a file to open Output options.\n"
        f"Current target language: {defaults['lang_flag']} {defaults['lang_name']}\n"
        f"Use /language to switch target language."
    )


async def language_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🌐 Choose target language:", reply_markup=build_language_menu())


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    doc = update.message.document
    defaults = get_defaults(context)

    state = {
        "file_id": doc.file_id,
        "file_name": doc.file_name or "untitled.txt",
        "size_mb": (doc.file_size or 0) / (1024 * 1024),
        "format": defaults["format"],
        "split": defaults["split"],
        "lang_code": defaults["lang_code"],
        "lang_name": defaults["lang_name"],
        "lang_flag": defaults["lang_flag"],
        "started": False,
        "cancelled": False,
    }
    context.user_data["active_job"] = state

    msg = await update.message.reply_text(
        format_caption(state),
        reply_markup=build_menu(state),
    )
    asyncio.create_task(auto_start_worker(update.effective_chat.id, msg.message_id, context))


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data

    if data.startswith("lang:"):
        code = data.split(":", 1)[1]
        if code in LANGUAGES:
            name, flag = LANGUAGES[code]
            defaults = get_defaults(context)
            defaults["lang_code"] = code
            defaults["lang_name"] = name
            defaults["lang_flag"] = flag

            job = context.user_data.get("active_job")
            if job and not job.get("started") and not job.get("cancelled"):
                job["lang_code"] = code
                job["lang_name"] = name
                job["lang_flag"] = flag

            await query.edit_message_text(f"✅ Target language set to {flag} {name}.")
        return

    job = context.user_data.get("active_job")
    if not job:
        return

    if data.startswith("fmt:"):
        job["format"] = data.split(":", 1)[1]
        await query.edit_message_text(format_caption(job), reply_markup=build_menu(job))
    elif data.startswith("split:"):
        val = data.split(":", 1)[1]
        if val == "custom":
            context.user_data["awaiting_custom_split"] = True
            await query.message.reply_text("✏️ Send custom split size in MB (for example: 15):")
            return
        job["split"] = val
        await query.edit_message_text(format_caption(job), reply_markup=build_menu(job))
    elif data == "action:save":
        defaults = get_defaults(context)
        defaults.update(
            {
                "format": job["format"],
                "split": job["split"],
                "lang_code": job["lang_code"],
                "lang_name": job["lang_name"],
                "lang_flag": job["lang_flag"],
            }
        )
        await query.answer("Saved as default!", show_alert=True)
    elif data == "action:cancel":
        job["cancelled"] = True
        await query.edit_message_text("❌ Translation cancelled.")
    elif data == "action:start":
        await run_translation(query.message.chat_id, query.message.message_id, context)


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.user_data.get("awaiting_custom_split"):
        context.user_data["awaiting_custom_split"] = False
        job = context.user_data.get("active_job")
        text = (update.message.text or "").strip()
        if job and text.isdigit() and int(text) > 0:
            job["split"] = text
            await update.message.reply_text(f"✅ Split size set to {job['split']} MB. Tap Start translation on the menu.")
        else:
            await update.message.reply_text("⚠️ Please enter a valid positive number in MB (for example: 15).")


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    logger.exception("Unhandled Telegram update error", exc_info=context.error)


def main():
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("language", language_cmd))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_error_handler(error_handler)
    app.run_polling()


if __name__ == "__main__":
    main()
    
    
